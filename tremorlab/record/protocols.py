"""YAML task protocols."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

ANALYSES = (
    "tremor_rest",
    "tremor_postural",
    "tremor_kinetic",
    "tremor_orthostatic",
    "tremor_free",
    "brady_tapping",
    "gait",
    "none",
)
BUILTIN_DIR = Path(__file__).resolve().parent.parent / "protocols"


@dataclass
class Task:
    name: str
    prompt: str
    duration_s: float  # 0: open-ended, runs until it is stopped
    analysis: str = "none"
    optional: bool = False
    side: str = ""  # "left" | "right" | "": limb under test, where the task has one
    core: bool = False  # intraop batteries: the task repeated at every stimulation step

    @property
    def open_ended(self) -> bool:
        return self.duration_s <= 0


@dataclass
class Protocol:
    name: str
    description: str = ""
    sensor_template: str = "default"
    tasks: list[Task] = field(default_factory=list)
    intraop: dict | None = None  # settings of an operator-paced intraoperative battery

    @property
    def core_task(self) -> Task:
        return next((t for t in self.tasks if t.core), self.tasks[0])

    @property
    def total_s(self) -> float:
        return sum(t.duration_s for t in self.tasks)

    def without_optional(self) -> Protocol:
        return Protocol(
            self.name,
            self.description,
            self.sensor_template,
            [t for t in self.tasks if not t.optional],
            self.intraop,
        )


def parse(d: dict) -> Protocol:
    tasks = []
    for t in d.get("tasks", []):
        a = t.get("analysis", "none")
        if a not in ANALYSES:
            raise ValueError(f"task {t.get('name')}: unknown analysis {a!r}")
        side = str(t.get("side", "")).lower()
        if side not in ("", "left", "right"):
            raise ValueError(f"task {t.get('name')}: side must be left or right, got {side!r}")
        tasks.append(
            Task(
                t["name"],
                t.get("prompt", ""),
                float(t["duration_s"]),
                a,
                bool(t.get("optional", False)),
                side,
                bool(t.get("core", False)),
            )
        )
    if not tasks:
        raise ValueError("protocol has no tasks")
    intraop = d.get("intraop")
    if intraop is not None and any(t.open_ended for t in tasks):
        raise ValueError("intraoperative tasks need a duration")
    return Protocol(
        d["name"], d.get("description", ""), d.get("sensor_template", "default"), tasks, intraop
    )


def load(path: Path | str) -> Protocol:
    return parse(yaml.safe_load(Path(path).read_text()))


def available(extra_dir: Path | str | None = None) -> dict[str, Path]:
    out = {p.stem: p for p in sorted(BUILTIN_DIR.glob("*.yaml"))}
    if extra_dir:
        out.update({p.stem: p for p in sorted(Path(extra_dir).glob("*.yaml"))})
    return out


def is_intraop(path: Path | str) -> bool:
    try:
        return bool((yaml.safe_load(Path(path).read_text()) or {}).get("intraop"))
    except (OSError, yaml.YAMLError, AttributeError):
        return False  # a broken file is reported when it is loaded


def timed(extra_dir: Path | str | None = None) -> list[str]:
    """Protocols that run on the clock."""
    return [n for n, p in available(extra_dir).items() if not is_intraop(p)]


def intraop(extra_dir: Path | str | None = None) -> list[str]:
    """Operator-paced intraoperative batteries."""
    return [n for n, p in available(extra_dir).items() if is_intraop(p)]


def get(name: str, extra_dir: Path | str | None = None) -> Protocol:
    p = Path(name)
    if p.suffix in (".yaml", ".yml") and p.exists():
        return load(p)
    av = available(extra_dir)
    if name not in av:
        raise KeyError(f"protocol {name!r} not found; available: {', '.join(av)}")
    return load(av[name])
