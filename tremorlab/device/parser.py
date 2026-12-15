"""Streaming frame parser with resync and accounting.

The parser knows nothing about which sensor a frame came from. It records the bytes that
preceded each header (``gap``) so a demux strategy can use them (e.g. a device-ID prefix).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from . import protocol as P


@dataclass(slots=True)
class Frame:
    ftype: int
    data: bytes  # 8 bytes (standard), 18 (combined) or 26 (nRF52 record)
    gap: bytes  # bytes skipped since the previous frame
    ts_ns: int  # host timestamp of the chunk that completed the frame
    offset: int = 0  # absolute byte offset of the header in the stream


@dataclass
class ParserStats:
    bytes_in: int = 0
    frames: int = 0
    checksum_fail: int = 0
    skipped: int = 0  # gap bytes not explained as an expected prefix
    prefix_bytes: int = 0
    types: Counter = field(default_factory=Counter)
    gap_hist: Counter = field(default_factory=Counter)


class FrameParser:
    """Incremental parser. Feed it chunks; it returns complete frames.

    ``known_types``: header type bytes accepted as standard 11-byte frames. Add extended
    type bytes here for a type-offset demux scheme.
    ``expected_prefix``: number of gap bytes per frame that are expected (e.g. 1 for a
    device-ID byte). They are counted as ``prefix_bytes`` instead of ``skipped``.
    """

    def __init__(
        self,
        known_types=None,
        accept_combined: bool = True,
        expected_prefix: int = 0,
        max_gap: int = 64,
        combined_len: int = P.COMBINED_LEN,
    ):
        self.combined_len = combined_len
        self.known_types = frozenset(P.STANDARD_TYPES if known_types is None else known_types)
        self.accept_combined = accept_combined
        self.expected_prefix = expected_prefix
        self.max_gap = max_gap
        self.buf = bytearray()
        self.base = 0  # absolute stream offset of buf[0]
        self.pos = 0  # resume scan position within buf (bytes before it were rejected)
        self.stats = ParserStats()

    def reset(self) -> None:
        self.buf.clear()
        self.base = 0
        self.pos = 0
        self.stats = ParserStats()

    def _account_gap(self, gap: bytes) -> None:
        n = len(gap)
        self.stats.gap_hist[min(n, self.max_gap)] += 1
        pre = min(n, self.expected_prefix)
        self.stats.prefix_bytes += pre
        self.stats.skipped += n - pre

    def feed(self, chunk: bytes, ts_ns: int = 0) -> list[Frame]:
        self.stats.bytes_in += len(chunk)
        self.buf += chunk
        buf = self.buf
        out: list[Frame] = []
        i = self.pos  # scan position
        start = 0  # first byte not yet consumed
        n = len(buf)
        while True:
            i = buf.find(P.HEADER, i)
            if i < 0:
                # keep at most max_gap trailing bytes as potential prefix
                keep_from = max(start, n - self.max_gap)
                if keep_from > start:
                    self._account_gap(bytes(buf[start:keep_from]))
                    start = keep_from
                break
            if i + 1 >= n:
                break
            t = buf[i + 1]
            if t in self.known_types:
                if i + P.FRAME_LEN > n:
                    break
                if P.checksum(buf[i : i + 10]) == buf[i + 10]:
                    gap = bytes(buf[start:i])
                    self._account_gap(gap)
                    out.append(Frame(t, bytes(buf[i + 2 : i + 10]), gap, ts_ns, self.base + i))
                    self.stats.frames += 1
                    self.stats.types[t] += 1
                    i += P.FRAME_LEN
                    start = i
                    continue
                self.stats.checksum_fail += 1
            elif self.accept_combined and t == P.T_COMBINED:
                nxt = i + self.combined_len
                if nxt > n:
                    break
                # No checksum. Where a record is followed by neither the next one (after its
                # ID byte) nor a register reply, bytes were lost: skip it and resync.
                if (
                    self.combined_len != P.COMBINED_LEN
                    and n >= nxt + 3
                    and buf[nxt + 1 : nxt + 3] != bytes((P.HEADER, P.T_COMBINED))
                    and buf[nxt : nxt + 2] != bytes((P.HEADER, P.T_REPLY))
                ):
                    self.stats.checksum_fail += 1
                    i += 1
                    continue
                gap = bytes(buf[start:i])
                self._account_gap(gap)
                out.append(Frame(t, bytes(buf[i + 2 : nxt]), gap, ts_ns, self.base + i))
                self.stats.frames += 1
                self.stats.types[t] += 1
                i = nxt
                start = i
                continue
            i += 1
        self.pos = max(i, start) - start
        if start:
            del buf[:start]
            self.base += start
        return out
