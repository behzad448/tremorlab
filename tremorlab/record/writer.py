"""Parquet + JSON session writer and reader.

raw.parquet is long format: sensor_id, site, host_ts_ns, t_s, task, ax..yaw.
Rows are buffered and written in row groups so a crash loses at most one buffer.
"""

from __future__ import annotations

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
        self._pq = pq.ParquetWriter(self.dir / "raw.parquet", SCHEMA, compression="zstd")
        self._write_meta()

    def _write_meta(self):
        (self.dir / "meta.json").write_text(self.meta.to_json())

    def add(self, samples, task: str) -> None:
        sm = self.meta.sensor_map
        for s in samples:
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
        self._pq.write_table(pa.Table.from_arrays(arrays, schema=SCHEMA))
        self.n_rows += len(self.rows)
        self.rows.clear()
        (self.dir / "events.json").write_text(json.dumps(self.events, indent=2))

    def close(self, ended: str = "") -> Path:
        self.flush()
        self._pq.close()
        self.meta.ended = ended
        self._write_meta()
        (self.dir / "events.json").write_text(json.dumps(self.events, indent=2))
        return self.dir


def read_session(session_dir: Path | str) -> tuple[pd.DataFrame, dict, list[dict]]:
    d = Path(session_dir)
    df = pq.read_table(d / "raw.parquet").to_pandas()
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


def sensor_frame(df: pd.DataFrame, sensor_id: int, task: str | None = None) -> pd.DataFrame:
    m = df["sensor_id"] == sensor_id
    if task is not None:
        m &= df["task"] == task
    return df.loc[m].sort_values("host_ts_ns")


def per_sensor_rate(df: pd.DataFrame) -> dict[int, float]:
    out = {}
    for sid, g in df.groupby("sensor_id"):
        t = g["t_s"].to_numpy()
        out[int(sid)] = float((len(t) - 1) / (t.max() - t.min())) if len(t) > 1 else 0.0
    return out


__all__ = ["SessionWriter", "read_session", "task_windows", "sensor_frame", "per_sensor_rate", "np"]
