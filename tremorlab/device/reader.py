"""Serial acquisition thread.

The thread only timestamps and queues raw bytes (select + os.read). Parsing, demux,
buffering and writing happen on the consumer side, so rendering cannot starve the link.
"""

from __future__ import annotations

import contextlib
import os
import queue
import select
import termios
import threading
import time

from . import protocol as P

RECONNECT_TIMEOUT_S = 15.0
RECONNECT_RETRY_S = 0.5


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
    """``reopen_after_s``: close and reopen the port after this long without data (None: never).

    Also makes the reader survive the receiver leaving the USB bus and coming back, which
    the nRF52 receiver does when it restarts; see ``ports.reopen_after``.
    """

    def __init__(self, port: str, baud: int = P.DEFAULT_BAUD, reopen_after_s: float | None = None):
        super().__init__()
        self.reopen_after_s = reopen_after_s
        self.reopens = 0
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

    def _reopen(self) -> int:
        """Close and reopen, retrying while the receiver is away from the USB bus."""
        with self._wlock:  # a command write must not hit a closed port
            give_up = time.monotonic() + RECONNECT_TIMEOUT_S
            while True:
                if self.ser is not None:
                    with contextlib.suppress(Exception):
                        self.ser.close()
                    self.ser = None
                try:
                    self.open()
                    self.reopens += 1
                    return self.ser.fileno()
                except (OSError, termios.error):
                    if time.monotonic() > give_up or self._stop.wait(RECONNECT_RETRY_S):
                        raise

    def _run(self):
        fd = self.ser.fileno()
        put = self.q.put
        last = time.monotonic()
        lost = False
        while not self._stop.is_set():
            try:
                if lost or (self.reopen_after_s and time.monotonic() - last > self.reopen_after_s):
                    lost = True
                    fd = self._reopen()
                    lost = False
                    last = time.monotonic()
                r, _, _ = select.select([fd], [], [], 0.1)
                if not r:
                    continue
                data = os.read(fd, 65536)
            except (OSError, termios.error) as e:
                if self._stop.is_set():
                    break
                if self.reopen_after_s and not lost:
                    lost = True  # receiver left the bus: reconnect instead of giving up
                    continue
                self.error = str(e)
                break
            if data:
                last = time.monotonic()
                self.bytes_read += len(data)
                put((time.monotonic_ns(), data))
            else:
                time.sleep(0.005)
