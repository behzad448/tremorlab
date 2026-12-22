"""Import sessions recorded with the iPad app (see ipad/README.md).

meta.json and events.json have the same layout as here. samples.bin holds 32-byte records with
the raw counts of the sensor; they become raw.parquet, and every tool works from there.
"""

from __future__ import annotations

import json
import re
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ..stream.buffers import COLS
from .session import validate_pseudonym
from .writer import SCHEMA

FORMAT = "tremorlab-ipad-1"
FILES = ("meta.json", "events.json", "samples.bin")
RECORD = np.dtype(
    [("ns", "<i8"), ("node", "<u2"), ("run", "<u2"), ("raw", "<i2", 9), ("pad", "<u2")]
)
SCALE = np.repeat([16.0, 2000.0, 180.0], 3) / 32768  # g, deg/s, deg
_STAMP = re.compile(r"^\d{8}_\d{6}(_\d+)?$")


def _find(src: Path) -> dict[str, dict[str, bytes]]:
    """{session folder name: {file name: content}} in a folder or a zip file."""
    out: dict[str, dict[str, bytes]] = {}
    if src.is_dir():
        for meta in sorted(src.rglob("meta.json")):
            files = {n: meta.with_name(n) for n in FILES}
            if files["samples.bin"].exists():
                key = str(meta.parent.resolve())
                out[key] = {n: p.read_bytes() for n, p in files.items() if p.exists()}
        return out
    with zipfile.ZipFile(BytesIO(src.read_bytes())) as z:
        for name in z.namelist():
            p = PurePosixPath(name)
            if p.name in FILES and "__MACOSX" not in p.parts:
                # a zip of the folder's content has no folder inside: use the name of the zip
                key = str(p.parent) if p.parent.name else src.stem
                out.setdefault(key, {})[p.name] = z.read(name)
    return {k: v for k, v in out.items() if {"meta.json", "samples.bin"} <= set(v)}


def _table(files: dict[str, bytes], meta: dict, events: list[dict]) -> pa.Table:
    data = files["samples.bin"]
    # a crash can cut the last record
    rec = np.frombuffer(data, RECORD, count=len(data) // RECORD.itemsize)
    runs = [e["task"] for e in events if e["kind"] == "task_start"]
    names = np.array([*runs, ""], dtype=object)
    task = names[np.minimum(rec["run"].astype(int), len(runs))]
    sites = meta.get("sensor_map", {})
    x = (rec["raw"] * SCALE).astype(np.float32)
    cols = [
        rec["node"].astype(np.int16),
        [sites.get(str(n), f"node {n}") for n in rec["node"]],
        rec["ns"],
        (rec["ns"] - meta["t0_ns"]) / 1e9,
        task,
        *(x[:, k] for k in range(len(COLS))),
    ]
    arrays = [pa.array(c, type=f.type) for c, f in zip(cols, SCHEMA, strict=True)]
    return pa.Table.from_arrays(arrays, schema=SCHEMA)


def import_ipad(src: Path | str, root: Path | str) -> list[Path]:
    """Copy every iPad session in ``src`` (folder or zip) to ``root/<patient>/<timestamp>``.

    Sessions that are already there are skipped. Returns the new session folders."""
    src, new = Path(src), []
    found = _find(src)
    if not found:
        raise ValueError(f"no iPad session in {src}")
    for key, files in found.items():
        meta = json.loads(files["meta.json"])
        if meta.get("format") != FORMAT:
            raise ValueError(f"{key}: not an iPad session (format {meta.get('format')!r})")
        stamp = PurePosixPath(key).name
        if not _STAMP.match(stamp):
            stamp = re.sub(r"[-:]", "", meta["started"]).replace("T", "_")
            if not _STAMP.match(stamp):
                raise ValueError(f"{key}: no start time in meta.json")
        events = json.loads(files.get("events.json", b"[]"))
        out = Path(root) / validate_pseudonym(meta["patient"]) / stamp
        if out.exists():
            continue
        table = _table(files, meta, events)
        out.mkdir(parents=True)
        pq.write_table(table, out / "raw.parquet", compression="zstd")
        for name in FILES:  # the original stays next to the converted data
            if name in files:
                (out / name).write_bytes(files[name])
        new.append(out)
    return new
