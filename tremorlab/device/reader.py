"""Serial acquisition thread.

The thread only timestamps and queues raw bytes (select + os.read). Parsing, demux,
buffering and writing happen on the consumer side, so rendering cannot starve the link.
"""

from __future__ import annotations

import contextlib
import os
import queue
import select
import threading
import time

from . import protocol as P


class ByteSource:
    """Interface: a thread that puts (host_ts_ns, bytes) into ``self.q``."""

    def __init__(self):
        self.q: queue.Queue[tuple[int, bytes]] = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str | None = None
        self.bytes_read = 0

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=type(self).__name__, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def drain(self, max_items: int = 100000) -> list[tuple[int, bytes]]:
        out = []
        try:
            for _ in range(max_items):
                out.append(self.q.get_nowait())
        except queue.Empty:
            pass
        return out

    def write(self, data: bytes) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def _run(self):  # pragma: no cover - overridden
        raise NotImplementedError


class SerialReader(ByteSource):
    def __init__(self, port: str, baud: int = P.DEFAULT_BAUD):
        super().__init__()
        self.port = port
        self.baud = baud
        self.ser = None
        self._wlock = threading.Lock()

    def open(self):
        import serial

        self.ser = serial.Serial(self.port, self.baud, timeout=0)
        with contextlib.suppress(Exception):
            self.ser.reset_input_buffer()

    def start(self):
        if self.ser is None:
            self.open()
        super().start()

    def stop(self):
        super().stop()
        if self.ser is not None:
            with contextlib.suppress(Exception):
                self.ser.close()
            self.ser = None

    def write(self, data: bytes) -> None:
        if self.ser is None:
            raise RuntimeError("port not open")
        with self._wlock:
            self.ser.write(data)
            self.ser.flush()

    def _run(self):
        fd = self.ser.fileno()
        put = self.q.put
        while not self._stop.is_set():
            try:
                r, _, _ = select.select([fd], [], [], 0.1)
                if not r:
                    continue
                data = os.read(fd, 65536)
            except OSError as e:
                self.error = str(e)
                break
            if data:
                self.bytes_read += len(data)
                put((time.monotonic_ns(), data))
            else:
                time.sleep(0.005)
