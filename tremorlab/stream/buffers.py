"""Per-sensor ring buffers, rate estimation and gap/drop detection."""

from __future__ import annotations

import numpy as np

# column layout of a sample row
COLS = ("ax", "ay", "az", "gx", "gy", "gz", "roll", "pitch", "yaw")


class RingBuffer:
    """Fixed-capacity ring of (ts_ns, 9 values)."""

    def __init__(self, capacity: int = 3000):
        self.cap = capacity
        self.ts = np.zeros(capacity, dtype=np.int64)
        self.val = np.full((capacity, len(COLS)), np.nan, dtype=np.float32)
        self.n = 0  # total pushed

    def push(self, ts_ns: int, row) -> None:
        i = self.n % self.cap
        self.ts[i] = ts_ns
        self.val[i] = row
        self.n += 1

    def __len__(self) -> int:
        return min(self.n, self.cap)

    def last(self, k: int | None = None) -> tuple[np.ndarray, np.ndarray]:
        m = len(self)
        k = m if k is None else min(k, m)
        if k == 0:
            return self.ts[:0].copy(), self.val[:0].copy()
        end = self.n % self.cap
        idx = (np.arange(end - k, end)) % self.cap
        return self.ts[idx], self.val[idx]


class RateEstimator:
    """Samples per second over a sliding window of host timestamps.

    Host timestamps arrive in bursts (one serial chunk carries several samples), so the
    rate is count / span over a window of at least ``window_s``.
    """

    def __init__(self, window_s: float = 2.0):
        self.window_ns = int(window_s * 1e9)
        self.times: list[int] = []

    def add(self, ts_ns: int) -> None:
        self.times.append(ts_ns)
        cut = ts_ns - self.window_ns
        if self.times[0] < cut:
            j = 0
            while j < len(self.times) and self.times[j] < cut:
                j += 1
            del self.times[:j]

    def rate(self) -> float:
        """Rate over the retained window; samples in a burst count individually."""
        if len(self.times) < 2:
            return 0.0
        span = self.times[-1] - self.times[0]
        # bursts compress the span: never divide by less than half the window once full
        if span < self.window_ns // 2 and len(self.times) > 20:
            span = max(span, self.window_ns // 2)
        return (len(self.times) - 1) * 1e9 / max(span, 1)


class GapDetector:
    """Flags host-time gaps longer than ``factor`` nominal periods."""

    def __init__(self, nominal_hz: float = 100.0, factor: float = 3.0):
        self.limit_ns = int(factor * 1e9 / nominal_hz)
        self.last: int | None = None
        self.gaps = 0
        self.longest_ns = 0

    def add(self, ts_ns: int) -> bool:
        gap = False
        if self.last is not None:
            d = ts_ns - self.last
            if d > self.limit_ns:
                self.gaps += 1
                gap = True
            self.longest_ns = max(self.longest_ns, d)
        self.last = ts_ns
        return gap
