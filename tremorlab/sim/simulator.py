"""Fake RF receiver: encodes scenario signals into WitMotion frames in real time.

``SimSource`` is an in-process ByteSource for the GUI and recorder. ``serve_pty`` serves
the same stream on a pseudo-terminal the real app opens like a serial port.
"""

from __future__ import annotations

import os
import threading
import time

import numpy as np

from ..device import protocol as P
from ..device.reader import ByteSource
from . import scenarios as S


class FrameEncoder:
    """Turn per-node samples into bytes under a given tagging scheme."""

    def __init__(
        self,
        scenario: str = "pd_rest_tremor",
        nodes=(1, 2, 3, 4, 5, 6),
        rate_hz: float = 100.0,
        scheme: str = "prefix_id",
        combined: bool = False,
        seed: int = 0,
        type_stride: int = 0x10,
    ):
        self.scenario = scenario
        self.nodes = tuple(nodes)
        self.rate = rate_hz
        self.scheme = scheme
        self.combined = combined
        self.seed = seed
        self.type_stride = type_stride
        self.fault = S.FAULTS.get(scenario)
        self.rng = np.random.default_rng(seed + 12345)
        self.k = 0  # next sample index
        self.gain = 1.0  # tremor on the treated side, intraop scenarios only
        self.noise = {n: np.random.default_rng(seed * 100 + n) for n in self.nodes}

    def encode(self, k0: int, k1: int) -> bytes:
        if k1 <= k0:
            return b""
        t = np.arange(k0, k1) / self.rate
        per_node = {
            n: S.generate(self.scenario, n, t, self.seed, self.noise[n], self.gain)
            for n in self.nodes
        }
        out = bytearray()
        for i in range(k1 - k0):
            for idx, n in enumerate(self.nodes):
                acc, gyro, ang = (a[i] for a in per_node[n])
                ra = tuple(P.to_raw(v, P.ACC_RANGE_G) for v in acc)
                rg = tuple(P.to_raw(v, P.GYRO_RANGE_DPS) for v in gyro)
                rn = tuple(P.to_raw(v, P.ANGLE_RANGE_DEG) for v in ang)
                if self.combined:
                    frames = [P.build_combined(ra + rg + rn)]
                else:
                    frames = [
                        P.build_frame(P.T_ACC, (*ra, 0)),
                        P.build_frame(P.T_GYRO, (*rg, 0)),
                        P.build_frame(P.T_ANGLE, (*rn, 0)),
                    ]
                for fr in frames:
                    fr = bytearray(fr)
                    corrupt = False
                    if self.fault and self.rng.random() < self.fault[1]:
                        if self.fault[0] == "drop":
                            continue
                        corrupt = True
                    if self.scheme == "prefix_id":
                        out.append(n)
                    elif self.scheme == "type_offset" and not self.combined:
                        fr[1] = (fr[1] + idx * self.type_stride) & 0xFF
                        fr[-1] = P.checksum(fr)
                    if corrupt:
                        fr[-1] ^= 0xFF
                    out += fr
        return bytes(out)

    def next_until(self, elapsed_s: float) -> bytes:
        k1 = int(elapsed_s * self.rate)
        data = self.encode(self.k, k1)
        self.k = max(self.k, k1)
        return data


class SimSource(ByteSource):
    """Real-time in-process simulator. ``speed`` > 1 runs faster than real time."""

    def __init__(
        self, scenario: str = "pd_rest_tremor", tick_s: float = 0.01, speed: float = 1.0, **kw
    ):
        super().__init__()
        self.enc = FrameEncoder(scenario, **kw)
        self.tick_s = tick_s
        self.speed = speed
        self.written: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def set_stim(self, stage: str, amplitude: float) -> None:
        """Let the planted tremor follow the logged settings (intraop scenarios)."""
        self.enc.gain = S.intraop_gain(stage, amplitude)

    def _run(self):
        t0 = time.monotonic()
        while not self._stop.is_set():
            data = self.enc.next_until((time.monotonic() - t0) * self.speed)
            if data:
                self.bytes_read += len(data)
                self.q.put((time.monotonic_ns(), data))
            time.sleep(self.tick_s)


def open_pty():
    """Return (master_fd, slave_name) with the slave in raw mode."""
    import tty

    master, slave = os.openpty()
    tty.setraw(slave)
    name = os.ttyname(slave)
    return master, slave, name


def serve_pty(
    scenario: str,
    seconds: float | None = None,
    on_ready=None,
    stop: threading.Event | None = None,
    tick_s: float = 0.01,
    **kw,
) -> None:
    master, slave, name = open_pty()
    enc = FrameEncoder(scenario, **kw)
    if on_ready:
        on_ready(name)
    t0 = time.monotonic()
    try:
        while True:
            el = time.monotonic() - t0
            if seconds is not None and el >= seconds:
                break
            if stop is not None and stop.is_set():
                break
            data = enc.next_until(el)
            if data:
                try:
                    os.write(master, data)
                except BlockingIOError:
                    pass
                except OSError:
                    break
            # discard anything the app writes (config commands)
            try:
                import select

                r, _, _ = select.select([master], [], [], 0)
                if r:
                    os.read(master, 4096)
            except OSError:
                pass
            time.sleep(tick_s)
    finally:
        os.close(master)
        os.close(slave)
