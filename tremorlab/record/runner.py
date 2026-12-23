"""Protocol runner: walks through tasks on a clock, emits events and markers.

Time comes from an injected clock (seconds, float) so tests can drive it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .protocols import Protocol, Task


@dataclass
class Event:
    # session_start | task_start | task_end | marker | skip | epoch_qc | session_end
    kind: str
    t_s: float  # seconds since session start
    task: str = ""
    label: str = ""
    # epoch_qc: {"epoch_t0", "status", "trim", "note"}; intraop events: see record.intraop
    data: dict | None = None

    def as_dict(self):
        d = {
            "kind": self.kind,
            "t_s": round(self.t_s, 4),
            "task": self.task,
            "label": self.label,
        }
        if self.data is not None:
            d["data"] = self.data
        return d


def qc_event(t_s, task, epoch_t0, status="accept", trim=None, note="") -> Event:
    """QC decision for one epoch (one run of a task). The last one per epoch wins."""
    data = {
        "epoch_t0": round(float(epoch_t0), 4),
        "status": status,  # accept | reject
        "trim": [round(float(trim[0]), 4), round(float(trim[1]), 4)] if trim else None,
        "note": note,
    }
    return Event("epoch_qc", t_s, task, status, data)


class ProtocolRunner:
    def __init__(self, protocol: Protocol, clock=time.monotonic):
        self.protocol = protocol
        self.clock = clock
        self.t0: float | None = None
        self.idx = -1
        self.task_t0 = 0.0
        self.events: list[Event] = []
        self.done = False

    # -- state
    @property
    def started(self) -> bool:
        return self.t0 is not None

    @property
    def current(self) -> Task | None:
        if self.done or self.idx < 0 or self.idx >= len(self.protocol.tasks):
            return None
        return self.protocol.tasks[self.idx]

    def elapsed(self) -> float:
        return 0.0 if self.t0 is None else self.clock() - self.t0

    def remaining(self) -> float:
        t = self.current
        if t is None or t.open_ended:
            return 0.0
        return max(0.0, t.duration_s - (self.elapsed() - self.task_t0))

    def task_name(self) -> str:
        t = self.current
        return t.name if t else ""

    # -- transitions
    def start(self) -> list[Event]:
        self.t0 = self.clock()
        ev = [self._ev("session_start")]
        ev += self._enter(0, 0.0)
        return ev

    def _ev(self, kind, task="", label="", t=None, data=None) -> Event:
        e = Event(kind, self.elapsed() if t is None else t, task, label, data)
        self.events.append(e)
        return e

    def _enter(self, idx: int, t: float) -> list[Event]:
        self.idx = idx
        self.task_t0 = t
        if idx >= len(self.protocol.tasks):
            self.done = True
            return [self._ev("session_end", t=t)]
        return [self._ev("task_start", self.protocol.tasks[idx].name, t=t)]

    def tick(self) -> list[Event]:
        """Advance on the clock. Returns events emitted since the last tick."""
        out: list[Event] = []
        if not self.started or self.done:
            return out
        now = self.elapsed()
        while not self.done:
            t = self.current
            if t.open_ended:
                break
            end = self.task_t0 + t.duration_s
            if now < end:
                break
            out.append(self._ev("task_end", t.name, t=end))
            out += self._enter(self.idx + 1, end)
        return out

    def next_task(self) -> list[Event]:
        if not self.started or self.done:
            return []
        now = self.elapsed()
        t = self.current
        out = [self._ev("skip", t.name, t=now), self._ev("task_end", t.name, t=now)]
        return out + self._enter(self.idx + 1, now)

    def reject_current(self, repeat: bool = False) -> list[Event]:
        """Reject the running epoch. ``repeat`` restarts the same task, else move on."""
        if not self.started or self.done:
            return []
        now = self.elapsed()
        t = self.current
        ev = qc_event(now, t.name, self.task_t0, "reject")
        self.events.append(ev)
        out = [ev, self._ev("task_end", t.name, t=now)]
        return out + self._enter(self.idx if repeat else self.idx + 1, now)

    def marker(self, label: str = "") -> Event | None:
        if not self.started:
            return None
        return self._ev("marker", self.task_name(), label)

    def stop(self) -> list[Event]:
        if not self.started or self.done:
            return []
        now = self.elapsed()
        out = []
        if self.current:
            out.append(self._ev("task_end", self.current.name, t=now))
        self.done = True
        out.append(self._ev("session_end", t=now))
        return out
