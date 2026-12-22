"""Parquet + JSON session writer and reader.

raw.parquet is long format: sensor_id, site, host_ts_ns, t_s, task, ax..yaw.

Crash safety: a Parquet file is unreadable until its footer is written, so during a
recording each flush goes to its own complete file under ``parts/``. ``close`` merges
the parts into ``raw.parquet``. If the app dies mid-session, ``read_session`` reads the
parts directly and at most one buffer (about 10 s) is lost; ``recover_session`` writes
the merged file.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from ..stream.buffers import COLS
from .session import SessionMeta

SCHEMA = pa.schema(
    [
        ("sensor_id", pa.int16()),
        ("site", pa.string()),
        ("host_ts_ns", pa.int64()),
        ("t_s", pa.float64()),
        ("task", pa.string()),
    ]
    + [(c, pa.float32()) for c in COLS]
)


PARTS_DIR = "parts"


def _replace_text(path: Path, text: str) -> None:
    """Write via a temporary file, so a crash cannot leave a half-written JSON behind."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def _read_parts(d: Path) -> pa.Table | None:
    parts = sorted((d / PARTS_DIR).glob("part-*.parquet"))
    tables = []
    for p in parts:
        try:
            tables.append(pq.read_table(p))
        except Exception:  # a part cut off by a crash; skip it
            continue
    if not tables:
        return None
    return pa.concat_tables(tables)


def merge_parts(session_dir: Path | str) -> Path | None:
    """Merge parts/ into raw.parquet. Parts are kept until the merged file is on disk."""
    d = Path(session_dir)
    table = _read_parts(d)
    out = d / "raw.parquet"
    if table is None:
        if not out.exists():
            pq.write_table(SCHEMA.empty_table(), out, compression="zstd")
        return out
    tmp = d / "raw.parquet.tmp"
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(out)
    for p in (d / PARTS_DIR).glob("part-*.parquet"):
        p.unlink()
    with contextlib.suppress(OSError):
        (d / PARTS_DIR).rmdir()
    return out


def recover_session(session_dir: Path | str) -> Path | None:
    """Finish a session that was interrupted before ``close``."""
    d = Path(session_dir)
    if (d / "raw.parquet").exists() or not (d / PARTS_DIR).exists():
        return None
    return merge_parts(d)


class SessionWriter:
    def __init__(
        self, session_dir: Path | str, meta: SessionMeta, t0_ns: int, flush_rows: int = 6000
    ):
        self.dir = Path(session_dir)
        self.meta = meta
        self.t0_ns = t0_ns
        self.flush_rows = flush_rows
        self.rows: list[tuple] = []
        self.n_rows = 0
        self.events: list[dict] = []
        self.parts_dir = self.dir / PARTS_DIR
        self.parts_dir.mkdir(exist_ok=True)
        self.n_parts = 0
        self._write_meta()

    def _write_meta(self):
        _replace_text(self.dir / "meta.json", self.meta.to_json())

    def _write_events(self):
        _replace_text(self.dir / "events.json", json.dumps(self.events, indent=2))

    def checkpoint(self) -> None:
        """Bring the files on disk up to date with everything received so far."""
        self.flush()
        self._write_meta()
        self._write_events()

    def add(self, samples, task: str) -> None:
        sm = self.meta.sensor_map
        keep = self.meta.recorded_nodes
        for s in samples:
            if keep is not None and s.node not in keep:
                continue
            self.rows.append(
                (
                    s.node,
                    sm.get(str(s.node), f"node {s.node}"),
                    s.ts_ns,
                    (s.ts_ns - self.t0_ns) / 1e9,
                    task,
                    *s.acc,
                    *s.gyro,
                    *s.angle,
                )
            )
        if len(self.rows) >= self.flush_rows:
            self.flush()

    def add_events(self, events) -> None:
        self.events += [e.as_dict() if hasattr(e, "as_dict") else e for e in events]

    def flush(self) -> None:
        if not self.rows:
            return
        cols = list(zip(*self.rows, strict=True))
        arrays = [pa.array(c, type=f.type) for c, f in zip(cols, SCHEMA, strict=True)]
        part = self.parts_dir / f"part-{self.n_parts:05d}.parquet"
        pq.write_table(pa.Table.from_arrays(arrays, schema=SCHEMA), part, compression="zstd")
        self.n_parts += 1
        self.n_rows += len(self.rows)
        self.rows.clear()
        self._write_events()

    def close(self, ended: str = "") -> Path:
        self.flush()
        merge_parts(self.dir)
        self.meta.ended = ended
        self._write_meta()
        self._write_events()
        return self.dir


def read_session(session_dir: Path | str) -> tuple[pd.DataFrame, dict, list[dict]]:
    d = Path(session_dir)
    raw = d / "raw.parquet"
    if raw.exists():
        table = pq.read_table(raw)
    else:  # interrupted session: read the parts as they are
        table = _read_parts(d)
        if table is None:
            table = SCHEMA.empty_table()
    df = table.to_pandas()
    meta = json.loads((d / "meta.json").read_text())
    ev_path = d / "events.json"
    events = json.loads(ev_path.read_text()) if ev_path.exists() else []
    return df, meta, events


def task_windows(events: list[dict]) -> list[tuple[str, float, float]]:
    """(task, t_start, t_end) from task_start/task_end events."""
    out = []
    open_: dict[str, float] = {}
    for e in events:
        if e["kind"] == "task_start":
            open_[e["task"]] = e["t_s"]
        elif e["kind"] == "task_end" and e["task"] in open_:
            out.append((e["task"], open_.pop(e["task"]), e["t_s"]))
    return out


def epoch_qc_state(events: list[dict]) -> dict[tuple[str, float], dict]:
    """Latest QC decision per epoch, keyed by (task, epoch start)."""
    out = {}
    for e in events:
        if e["kind"] == "epoch_qc" and e.get("data"):
            out[(e["task"], round(e["data"]["epoch_t0"], 3))] = e["data"]
    return out


def apply_qc(df: pd.DataFrame, events: list[dict]):
    """Drop rejected epochs and trimmed margins from analysis.

    Returns (df, windows): rows outside the accepted span get an empty task label, and
    ``windows`` lists the accepted (task, t_start, t_end) spans.
    """
    state = epoch_qc_state(events)
    df = df.copy()
    t = df["t_s"].to_numpy()
    blank = np.zeros(len(df), dtype=bool)
    windows = []
    for task, a, b in task_windows(events):
        st = state.get((task, round(a, 3)))
        lo, hi = a, b
        if st and st["status"] == "reject":
            lo = hi = b
        elif st and st.get("trim"):
            lo, hi = max(a, st["trim"][0]), min(b, st["trim"][1])
        blank |= (t >= a) & (t < b) & ~((t >= lo) & (t < hi))
        if hi > lo:
            windows.append((task, lo, hi))
    df.loc[blank, "task"] = ""
    return df, windows


def append_events(session_dir: Path | str, events) -> None:
    """Add events (e.g. a QC decision made in review) to a finished session."""
    p = Path(session_dir) / "events.json"
    cur = json.loads(p.read_text()) if p.exists() else []
    cur += [e.as_dict() if hasattr(e, "as_dict") else e for e in events]
    p.write_text(json.dumps(cur, indent=2))


def sensor_frame(df: pd.DataFrame, sensor_id: int, task: str | None = None) -> pd.DataFrame:
    m = df["sensor_id"] == sensor_id
    if task is not None:
        m &= df["task"] == task
    return df.loc[m].sort_values("host_ts_ns", kind="stable")


def per_sensor_rate(df: pd.DataFrame) -> dict[int, float]:
    out = {}
    for sid, g in df.groupby("sensor_id"):
        t = g["t_s"].to_numpy()
        out[int(sid)] = float((len(t) - 1) / (t.max() - t.min())) if len(t) > 1 else 0.0
    return out


__all__ = ["SessionWriter", "read_session", "task_windows", "sensor_frame", "per_sensor_rate", "np"]
