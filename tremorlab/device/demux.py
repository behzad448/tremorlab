"""Pluggable demultiplexing: decide which sensor node a frame came from.

How the WitMotion RF receiver tags frames per sensor is UNVERIFIED. ``PrefixIdDemux``
(one device-ID byte before each 0x55 frame) is the default guess. Run
``tremorlab capture --raw`` first and set ``DEFAULT_DEMUX`` from its suggestion.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import protocol as P
from .parser import Frame


class Demux:
    name = "base"
    expected_prefix = 0
    known_types: frozenset[int] = P.STANDARD_TYPES
    combined_len = P.COMBINED_LEN

    def assign(self, frame: Frame) -> tuple[int, int] | None:
        """Return (node_id, base_type) or None to drop the frame."""
        raise NotImplementedError

    def reset(self) -> None:  # noqa: B027 - optional hook
        pass


class PrefixIdDemux(Demux):
    """One device-ID byte immediately before the 0x55 header."""

    name = "prefix_id"
    expected_prefix = 1

    def __init__(self, valid_ids: set[int] | None = None):
        self.valid_ids = set(valid_ids) if valid_ids else None

    def assign(self, frame: Frame):
        if not frame.gap:
            return None
        nid = frame.gap[-1]
        if self.valid_ids is not None and nid not in self.valid_ids:
            return None
        return nid, frame.ftype


class TypeOffsetDemux(Demux):
    """Each node uses its own block of type bytes: node k sends 0x51 + k*stride, ..."""

    name = "type_offset"

    def __init__(self, stride: int = 0x10, n_nodes: int = 6, base: int = P.T_ACC):
        self.stride = stride
        self.n_nodes = n_nodes
        self.base = base
        types = set()
        for k in range(n_nodes):
            for t in (P.T_ACC, P.T_GYRO, P.T_ANGLE, P.T_MAG, P.T_QUAT):
                types.add((t + k * stride) & 0xFF)
        self.known_types = frozenset(types)

    def assign(self, frame: Frame):
        for k in range(self.n_nodes):
            bt = (frame.ftype - k * self.stride) & 0xFF
            if bt in (P.T_ACC, P.T_GYRO, P.T_ANGLE, P.T_MAG, P.T_QUAT):
                return k + 1, bt
        return None


class RoundRobinDemux(Demux):
    """Untagged frames; nodes take turns, one full sample group each, in fixed order.

    A new node starts whenever an accel frame (``group_start``) arrives.
    """

    name = "round_robin"

    def __init__(self, n_nodes: int = 6, group_start: int = P.T_ACC):
        self.n_nodes = n_nodes
        self.group_start = group_start
        self.cur = 0

    def reset(self):
        self.cur = 0

    def assign(self, frame: Frame):
        if frame.ftype in (self.group_start, P.T_COMBINED):
            self.cur = self.cur % self.n_nodes + 1
        if self.cur == 0:
            return None
        return self.cur, frame.ftype


class SingleNodeDemux(Demux):
    name = "single"

    def __init__(self, node_id: int = 1):
        self.node_id = node_id

    def assign(self, frame: Frame):
        return self.node_id, frame.ftype


class Nrf52Demux(Demux):
    """29-byte records from the nRF52 USB receiver; the last two bytes are the tag.

    Which tag byte is the sensor ID is unknown: both read 1 on the two sensors tested, so
    those two CANNOT be told apart and land on one node. Any difference in either byte gives
    a separate node, so sensors with distinct IDs are never merged.
    """

    name = "nrf52"
    known_types = frozenset()
    combined_len = P.NRF52_RECORD_LEN

    def assign(self, frame: Frame):
        lo, hi = frame.data[-2:]
        if not (1 <= lo <= P.MAX_NODE_ID and 1 <= hi <= P.MAX_NODE_ID):
            return None  # corrupt record
        return (lo if hi == 1 else hi * 256 + lo), frame.ftype


DEMUXES = {
    "nrf52": Nrf52Demux,
    "prefix_id": PrefixIdDemux,
    "type_offset": TypeOffsetDemux,
    "round_robin": RoundRobinDemux,
    "single": SingleNodeDemux,
}

DEFAULT_DEMUX = "prefix_id"  # GUESS - change after the raw capture analysis


def make_demux(name: str | None = None, **kw) -> Demux:
    return DEMUXES[name or DEFAULT_DEMUX](**kw)


@dataclass(slots=True)
class Sample:
    node: int
    ts_ns: int
    acc: tuple[float, float, float]
    gyro: tuple[float, float, float]
    angle: tuple[float, float, float]


class SampleAssembler:
    """Combine accel/gyro/angle frames of one node into a Sample.

    A sample is emitted when the node has accel, gyro and angle since its last sample
    (any order), or immediately for a combined 0x61 frame. Missing parts are NaN when a
    new accel frame arrives before the group completed.
    """

    NAN3 = (float("nan"),) * 3

    def __init__(self):
        self.pending: dict[int, dict[int, tuple]] = {}

    def push(self, node: int, btype: int, frame: Frame) -> Sample | None:
        if btype == P.T_COMBINED:
            import struct

            if len(frame.data) == P.NRF52_RECORD_LEN - 2:  # magnetometer sits before the angles
                v = struct.unpack_from("<12h", frame.data)
                v = v[:6] + v[9:]
            else:
                v = struct.unpack("<9h", frame.data)
            return Sample(
                node, frame.ts_ns, P.scale_acc(v[0:3]), P.scale_gyro(v[3:6]), P.scale_angle(v[6:9])
            )
        if btype not in (P.T_ACC, P.T_GYRO, P.T_ANGLE):
            return None
        raw = P.unpack4(frame.data)
        g = self.pending.setdefault(node, {})
        out = None
        if btype in g:  # group restarted before completing: flush partial
            out = self._emit(node, g, frame.ts_ns)
            g = self.pending[node] = {}
        if btype == P.T_ACC:
            g[btype] = P.scale_acc(raw)
        elif btype == P.T_GYRO:
            g[btype] = P.scale_gyro(raw)
        else:
            g[btype] = P.scale_angle(raw)
        g.setdefault("ts", frame.ts_ns)
        if all(k in g for k in (P.T_ACC, P.T_GYRO, P.T_ANGLE)):
            out = self._emit(node, g, g["ts"])
            self.pending[node] = {}
        return out

    def _emit(self, node, g, ts):
        return Sample(
            node,
            g.get("ts", ts),
            g.get(P.T_ACC, self.NAN3),
            g.get(P.T_GYRO, self.NAN3),
            g.get(P.T_ANGLE, self.NAN3),
        )
