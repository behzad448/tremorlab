"""Headless recorder: source -> hub -> runner -> writer. Same path the GUI uses."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from ..stream.hub import StreamHub
from .protocols import Protocol
from .rawlog import RawLog
from .runner import ProtocolRunner
from .session import SessionMeta, new_session_dir
from .writer import SessionWriter


class Recording:
    """Owns runner + writer for one session. Call ``pump(samples)`` from the consumer loop."""

    def __init__(
        self,
        root: Path | str,
        meta: SessionMeta,
        protocol: Protocol,
        clock=time.monotonic,
        hub: StreamHub | None = None,
        runner: ProtocolRunner | None = None,
    ):
        self.dir = new_session_dir(root, meta.patient)
        meta.started = datetime.now().isoformat(timespec="seconds")
        meta.tasks = [t.__dict__ for t in protocol.tasks]
        self.meta = meta
        self.runner = runner or ProtocolRunner(protocol, clock)
        meta.t0_ns = time.monotonic_ns()
        self.writer = SessionWriter(self.dir, meta, t0_ns=meta.t0_ns)
        # keep the bytes as received, so the session can be re-demuxed later
        self.hub = hub
        self.rawlog = RawLog(self.dir) if hub is not None else None
        if hub is not None:
            hub.raw_sinks.append(self.rawlog)
        self.log(self.runner.start())

    def log(self, events) -> None:
        """Store events. Intraoperative sessions save them at once: a trial's stimulation
        settings must survive a crash that comes seconds later."""
        if not events:
            return
        self.writer.add_events(events)
        if self.meta.intraop is not None:
            self.meta.tasks = [dict(t.__dict__) for t in self.runner.protocol.tasks]
            self.writer.checkpoint()

    def pump(self, samples) -> list:
        ev = self.runner.tick()
        self.log(ev)
        if samples:
            self.writer.add(samples, self.runner.task_name())
        if self.rawlog is not None:
            self.rawlog.flush()
        return ev

    def marker(self, label: str = ""):
        e = self.runner.marker(label)
        if e:
            self.writer.add_events([e])
        return e

    def next_task(self):
        ev = self.runner.next_task()
        self.writer.add_events(ev)
        return ev

    def reject_task(self, repeat: bool = False):
        ev = self.runner.reject_current(repeat)
        self.writer.add_events(ev)
        return ev

    def add_event(self, event) -> None:
        self.writer.add_events([event])

    @property
    def done(self) -> bool:
        return self.runner.done

    def close(self) -> Path:
        self.writer.add_events(self.runner.stop())
        if self.rawlog is not None:
            self.hub.raw_sinks.remove(self.rawlog)
            self.rawlog.close()
            self.rawlog = None
        return self.writer.close(datetime.now().isoformat(timespec="seconds"))


def record_headless(
    source,
    hub: StreamHub,
    root,
    meta: SessionMeta,
    protocol: Protocol,
    max_seconds: float | None = None,
    poll_s: float = 0.05,
    verbose=print,
) -> Path:
    source.start()
    rec = Recording(root, meta, protocol, hub=hub)
    t_start = time.monotonic()
    last_task = None
    try:
        while not rec.done:
            samples = hub.feed_many(source.drain())
            rec.pump(samples)
            if rec.runner.task_name() != last_task and not rec.done:
                last_task = rec.runner.task_name()
                if verbose:
                    t = rec.runner.current
                    length = "until stopped" if t.open_ended else f"{t.duration_s:.0f}s"
                    verbose(f"[{rec.runner.elapsed():6.1f}s] {t.name} ({length}): {t.prompt}")
            if max_seconds is not None and time.monotonic() - t_start >= max_seconds:
                break
            time.sleep(poll_s)
        rec.pump(hub.feed_many(source.drain()))
    except KeyboardInterrupt:  # the normal way to end a free run; the session is kept
        pass
    finally:
        source.stop()
        path = rec.close()
    return path
