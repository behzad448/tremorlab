"""StreamHub: bytes -> frames -> samples -> per-node buffers and stats. No Qt."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..device.demux import Demux, Sample, SampleAssembler, make_demux
from ..device.parser import FrameParser
from .buffers import GapDetector, RateEstimator, RingBuffer

NOMINAL_HZ = 100.0
LOW_RATE_WARN_HZ = 90.0


@dataclass
class NodeState:
    node: int
    ring: RingBuffer
    rate: RateEstimator
    gaps: GapDetector
    samples: int = 0
    partial: int = 0  # samples with a missing part (NaN)
    last_ts: int = 0
    gap_flags: list = field(default_factory=list)


class StreamHub:
    def __init__(
        self, demux: Demux | None = None, capacity: int = 3000, nominal_hz: float = NOMINAL_HZ
    ):
        self.demux = demux or make_demux()
        self.parser = FrameParser(
            known_types=self.demux.known_types,
            expected_prefix=self.demux.expected_prefix,
            combined_len=self.demux.combined_len,
        )
        self.asm = SampleAssembler()
        self.capacity = capacity
        self.nominal_hz = nominal_hz
        self.nodes: dict[int, NodeState] = {}
        self.dropped_frames = 0
        self.listeners = []  # callables(list[Sample])
        self.raw_sinks = []  # callables(ts_ns, bytes): see record.rawlog

    def node(self, nid: int) -> NodeState:
        st = self.nodes.get(nid)
        if st is None:
            st = NodeState(
                nid, RingBuffer(self.capacity), RateEstimator(), GapDetector(self.nominal_hz)
            )
            self.nodes[nid] = st
        return st

    def feed(self, ts_ns: int, data: bytes) -> list[Sample]:
        for sink in self.raw_sinks:
            sink(ts_ns, data)
        out: list[Sample] = []
        for fr in self.parser.feed(data, ts_ns):
            a = self.demux.assign(fr)
            if a is None:
                self.dropped_frames += 1
                continue
            s = self.asm.push(a[0], a[1], fr)
            if s is not None:
                out.append(s)
        for s in out:
            st = self.node(s.node)
            st.ring.push(s.ts_ns, (*s.acc, *s.gyro, *s.angle))
            st.rate.add(s.ts_ns)
            st.gaps.add(s.ts_ns)
            st.samples += 1
            st.last_ts = s.ts_ns
            if s.acc[0] != s.acc[0] or s.gyro[0] != s.gyro[0] or s.angle[0] != s.angle[0]:
                st.partial += 1
        for cb in self.listeners:
            cb(out)
        return out

    def feed_many(self, items) -> list[Sample]:
        out = []
        for ts, data in items:
            out += self.feed(ts, data)
        return out

    def rates(self) -> dict[int, float]:
        return {n: st.rate.rate() for n, st in sorted(self.nodes.items())}

    def status(self, now_ns: int | None = None) -> dict[int, dict]:
        out = {}
        for n, st in sorted(self.nodes.items()):
            r = st.rate.rate()
            stale = (
                now_ns is not None
                and st.last_ts
                and (now_ns - st.last_ts) > 3e9 / self.nominal_hz * 10
            )
            if now_ns is not None and now_ns - st.last_ts > 2e9:
                r = 0.0  # silent: the last known rate would be misleading
            out[n] = {
                "rate_hz": r,
                "samples": st.samples,
                "gaps": st.gaps.gaps,
                "partial": st.partial,
                "warn": r < LOW_RATE_WARN_HZ or bool(stale),
            }
        return out
