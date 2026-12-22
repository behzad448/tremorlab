"""Session metadata, sensor maps and on-disk layout.

Layout (append-only): sessions/<patient>/<YYYYmmdd_HHMMSS>/{raw.parquet, meta.json, events.json}
Per-patient sensor map: sessions/<patient>/sensor_map.json
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import __version__

TEMPLATES = {
    "default": ["L wrist", "R wrist", "L ankle", "R ankle", "sternum", "head"],
    "tapping": ["L index", "R index", "L ankle", "R ankle", "sternum", "head"],
    "intraop": ["L hand", "R hand", "L index", "R index", "unused", "unused"],
}

_PSEUDO = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def validate_pseudonym(p: str) -> str:
    if not _PSEUDO.match(p or ""):
        raise ValueError("pseudonym: 1-32 characters, letters, digits, _ or - (no names, no PHI)")
    return p


@dataclass
class SessionMeta:
    patient: str
    protocol: str
    medication: str = "NA"  # ON | OFF | NA
    dbs: str = "NA"  # on | off | NA
    dbs_settings: str = ""
    notes: str = ""
    sensor_map: dict[str, str] = field(default_factory=dict)  # str(node) -> site
    demux: str = ""
    port: str = ""
    nominal_hz: float = 100.0
    t0_ns: int = 0  # host monotonic clock at session start (raw.idx uses the same clock)
    started: str = ""
    ended: str = ""
    app_version: str = __version__
    tasks: list[dict] = field(default_factory=list)
    # sensor IDs written to raw.parquet; None = all. raw.bin always keeps every sensor.
    recorded_nodes: list[int] | None = None
    # intraoperative sessions only: battery, tested side, target and battery settings
    intraop: dict | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def default_map(template: str = "default", nodes=(1, 2, 3, 4, 5, 6)) -> dict[str, str]:
    sites = TEMPLATES.get(template, TEMPLATES["default"])
    return {str(n): sites[i] if i < len(sites) else f"node {n}" for i, n in enumerate(nodes)}


def load_sensor_map(root: Path, patient: str) -> dict[str, str] | None:
    p = Path(root) / patient / "sensor_map.json"
    if p.exists():
        return json.loads(p.read_text())
    return None


def save_sensor_map(root: Path, patient: str, m: dict[str, str]) -> Path:
    p = Path(root) / patient / "sensor_map.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, indent=2))
    return p


def new_session_dir(root: Path | str, patient: str) -> Path:
    validate_pseudonym(patient)
    base = Path(root) / patient
    stamp = time.strftime("%Y%m%d_%H%M%S")
    d = base / stamp
    k = 1
    while d.exists():  # never overwrite
        d = base / f"{stamp}_{k}"
        k += 1
    d.mkdir(parents=True)
    return d


def list_sessions(root: Path | str) -> list[Path]:
    root = Path(root)
    if not root.exists():
        return []
    return sorted(p.parent for p in root.glob("*/*/meta.json"))


def intraop_config(battery, side: str, target: str) -> dict:
    """What the analysis of an intraoperative session needs to know, for ``SessionMeta``."""
    return {
        "side": side,
        "target": target,
        "washout_min_s": float(battery.intraop.get("washout_min_s", 120)),
        "core_task": battery.core_task.name,
        "tasks": [{"name": t.name, "analysis": t.analysis} for t in battery.tasks],
    }
