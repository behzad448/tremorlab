"""Raw byte log for a session, and re-demultiplexing from it.

The demux strategy is a guess until it is confirmed on the bench. So every recording also
keeps the bytes exactly as they came off the port:

  raw.bin   the byte stream
  raw.idx   one little-endian (int64 host_ts_ns, int64 offset) pair per read chunk

If the demux turns out to be wrong, ``redemux_session`` rebuilds the samples from these
files with another strategy instead of losing the session.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

from ..device.demux import make_demux
from ..stream.hub import StreamHub
from .session import SessionMeta
from .writer import SessionWriter, task_windows

IDX = struct.Struct("<qq")


class RawLog:
    def __init__(self, session_dir: Path | str):
        d = Path(session_dir)
        self._bin = open(d / "raw.bin", "wb")  # noqa: SIM115 - lives as long as the session
        self._idx = open(d / "raw.idx", "wb")  # noqa: SIM115
        self.offset = 0

    def __call__(self, ts_ns: int, data: bytes) -> None:
        self._idx.write(IDX.pack(ts_ns, self.offset))
        self._bin.write(data)
        self.offset += len(data)

    def flush(self) -> None:
        self._bin.flush()
        self._idx.flush()

    def close(self) -> None:
        self._bin.close()
        self._idx.close()


def read_raw(session_dir: Path | str):
    """Yield (host_ts_ns, bytes) chunks as they were read from the port."""
    d = Path(session_dir)
    data = (d / "raw.bin").read_bytes()
    idx = (d / "raw.idx").read_bytes()
    entries = [IDX.unpack_from(idx, i) for i in range(0, len(idx) - IDX.size + 1, IDX.size)]
    for k, (ts, off) in enumerate(entries):
        end = entries[k + 1][1] if k + 1 < len(entries) else len(data)
        yield ts, data[off:end]


def redemux_session(session_dir: Path | str, demux: str, **demux_kw) -> Path:
    """Rebuild a session from its raw byte log with another demux strategy.

    Writes a new sibling folder ``<session>_<demux>``; the original is not touched.
    Sensor IDs can differ between strategies, so check the sensor map afterwards.
    """
    src = Path(session_dir)
    if not (src / "raw.bin").exists():
        raise FileNotFoundError(f"{src} has no raw.bin (recorded before raw logging was added)")
    meta_d = json.loads((src / "meta.json").read_text())
    events = json.loads((src / "events.json").read_text())
    t0_ns = int(meta_d.get("t0_ns", 0))
    known = SessionMeta.__dataclass_fields__
    meta = SessionMeta(**{k: v for k, v in meta_d.items() if k in known})
    meta.demux = demux
    meta.recorded_nodes = None  # IDs can change with the strategy, so keep every sensor
    meta.notes = (meta.notes + f" [re-demuxed from {src.name}]").strip()

    out = src.with_name(f"{src.name}_{demux}")
    k = 1
    while out.exists():
        out = src.with_name(f"{src.name}_{demux}_{k}")
        k += 1
    out.mkdir()

    windows = task_windows(events)

    def task_at(t_s: float) -> str:
        for name, a, b in windows:
            if a <= t_s < b:
                return name
        return ""

    hub = StreamHub(make_demux(demux, **demux_kw), nominal_hz=meta.nominal_hz)
    writer = SessionWriter(out, meta, t0_ns)
    writer.add_events(events)
    for ts, chunk in read_raw(src):
        samples = hub.feed(ts, chunk)
        if samples:
            writer.add(samples, task_at((ts - t0_ns) / 1e9))
    writer.close(meta.ended)
    return out
