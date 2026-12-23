"""Operator-paced runner for intraoperative DBS testing. No Qt.

Every trial is its own task ("T007_rest_counting"), so runs at different stimulation settings
are never pooled. The settings in force are stored with the trial's ``task_start`` event:

    data = {"trial", "task", "side", "stage", "stim", "since_off_s"}

``since_off_s`` counts from the last time stimulation stopped (None: never on so far). In a
trial with stimulation on it is the time since the previous settings were switched off.

Amplitude 0 means stimulation off. Settings are typed in by the operator: nothing here talks
to the stimulator.

Other events: ``stim`` (settings changed), ``stage``, ``side_effect`` / ``side_effect_void``,
``trial_update`` (clinician score or corrected settings) and ``epoch_qc`` (reject / accept).
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, replace

from .protocols import Protocol, Task
from .runner import Event, ProtocolRunner, qc_event

STAGES = {
    "pre_insertion": "Before insertion",
    "post_mer": "After MER, stim off",
    "post_lead": "Lead in, stim off",
    "stimulation": "Stimulation steps",
    "washout": "Washout",
    "final": "Final lead check",
}
SIDE_EFFECTS = (
    "paresthesia",
    "dysarthria",
    "capsular",
    "oculomotor",
    "phosphenes",
    "ataxia",
    "other",
)
TRACKS = ("central", "anterior", "posterior", "medial", "lateral")
SCALES = ("MDS-UPDRS", "TETRAS", "FTM")
MAX_AMPLITUDE = 10.0
# changing any of these means stimulation was stopped to do it
POSITION_FIELDS = ("track", "depth_mm", "cathode", "anode")


@dataclass(frozen=True)
class Stim:
    target: str = ""
    track: str = "central"
    depth_mm: float = 0.0  # relative to target, positive above
    cathode: str = "0"
    anode: str = "case"
    amplitude: float = 0.0  # 0: off
    unit: str = "mA"
    pulse_width_us: float = 60.0
    frequency_hz: float = 130.0

    @property
    def on(self) -> bool:
        return self.amplitude > 0

    def label(self) -> str:
        where = f"{self.track} {self.depth_mm:+.1f} mm"
        if not self.on:
            return f"{where}, off"
        return f"{where}, {self.cathode}-/{self.anode}+, {self.amplitude:g} {self.unit}"


class IntraopRunner(ProtocolRunner):
    """Idle between trials. ``protocol.tasks`` grows by one uniquely named task per trial."""

    def __init__(self, battery: Protocol, side: str, target: str = "", clock=time.monotonic):
        if battery.intraop is None:
            raise ValueError(f"{battery.name} is not an intraoperative battery")
        if side not in ("left", "right"):
            raise ValueError("tested side must be left or right")
        super().__init__(
            Protocol(
                battery.name, battery.description, battery.sensor_template, [], battery.intraop
            ),
            clock,
        )
        cfg = battery.intraop
        self.battery = battery
        self.side = side
        self.step = float(cfg.get("amplitude_step", 0.5))
        self.washout_min_s = float(cfg.get("washout_min_s", 120))
        self.stim = Stim(
            target=target,
            unit=str(cfg.get("amplitude_unit", "mA")),
            pulse_width_us=float(cfg.get("pulse_width_us", 60)),
            frequency_hz=float(cfg.get("frequency_hz", 130)),
        )
        self.stage = "pre_insertion"
        self.off_t: float | None = None  # when stimulation last stopped; None: never on yet
        self.n_side_effects = 0

    # -- state
    @property
    def running(self) -> bool:
        return self.current is not None

    def since_off(self) -> float | None:
        """Seconds since stimulation stopped. None while it is on or was never on."""
        if self.stim.on or self.off_t is None:
            return None
        return self.elapsed() - self.off_t

    def washout_left(self) -> float:
        s = self.since_off()
        return 0.0 if s is None else max(0.0, self.washout_min_s - s)

    # -- clock
    def start(self) -> list[Event]:
        self.t0 = self.clock()
        return [self._ev("session_start"), self._ev("stage", label=self.stage), self._stim_ev()]

    def tick(self) -> list[Event]:
        if not self.running or self.elapsed() < self.task_t0 + self.current.duration_s:
            return []
        return self._end(self.task_t0 + self.current.duration_s)

    # -- trials
    def begin_trial(self, name: str) -> list[Event]:
        if not self.started or self.done or self.running:
            return []
        base = next(t for t in self.battery.tasks if t.name == name)
        now = self.elapsed()
        n = len(self.protocol.tasks) + 1
        task: Task = replace(base, name=f"T{n:03d}_{base.name}", side=self.side)
        self.protocol.tasks.append(task)
        self.idx = n - 1
        self.task_t0 = now
        data = {
            "trial": n,
            "task": base.name,
            "side": self.side,
            "stage": self.stage,
            "stim": asdict(self.stim),
            "since_off_s": None if self.off_t is None else round(now - self.off_t, 2),
        }
        return [self._ev("task_start", task.name, t=now, data=data)]

    def end_trial(self) -> list[Event]:
        return self._end(self.elapsed()) if self.running else []

    def _end(self, t: float) -> list[Event]:
        name = self.current.name
        self.idx = -1
        return [self._ev("task_end", name, t=t)]

    def toggle_reject(self) -> list[Event]:
        """Reject the running trial (and stop it), or flip the last finished one."""
        if not self.protocol.tasks:
            return []
        out = []
        reject = True
        name = self.protocol.tasks[-1].name
        if self.running:
            out += self.end_trial()
        else:
            last = [e for e in self.events if e.kind == "epoch_qc" and e.task == name]
            reject = not (last and last[-1].data["status"] == "reject")
        ev = qc_event(self.elapsed(), name, self.task_t0, "reject" if reject else "accept")
        self.events.append(ev)
        return [*out, ev]

    def update_trial(self, trial: int, **fields) -> list[Event]:
        """``score={"scale", "item", "value"}`` and / or ``stim={field: corrected value}``."""
        name = self.protocol.tasks[trial - 1].name
        return [self._ev("trial_update", name, data={"trial": trial, **fields})]

    # -- settings
    def set_stage(self, stage: str) -> list[Event]:
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage!r}")
        if self.running or stage == self.stage:
            return []
        out = []
        if stage not in ("stimulation", "final") and self.stim.on:
            out += self._apply(replace(self.stim, amplitude=0.0))
        self.stage = stage
        return [*out, self._ev("stage", label=stage)]

    def set_stim(self, **changes) -> list[Event]:
        """Change the logged settings. Refused during a trial, whose settings are fixed."""
        if self.running or self.done:
            return []
        if "amplitude" in changes:
            a = round(min(MAX_AMPLITUDE, max(0.0, float(changes["amplitude"]))), 2)
            changes["amplitude"] = a
        new = replace(self.stim, **changes)
        moved = any(getattr(new, f) != getattr(self.stim, f) for f in POSITION_FIELDS)
        if moved and "amplitude" not in changes:
            new = replace(new, amplitude=0.0)
        if new == self.stim or (new.on and self.stage == "pre_insertion"):
            return []
        out = self._apply(new)
        if new.on and self.stage not in ("stimulation", "final"):
            self.stage = "stimulation"
            out.append(self._ev("stage", label=self.stage))
        return out

    def step_amplitude(self, n: int) -> list[Event]:
        return self.set_stim(amplitude=self.stim.amplitude + n * self.step)

    def washout(self) -> list[Event]:
        """Stimulation has been switched off: end a running trial and start the timer."""
        if not self.stim.on:
            return []
        out = self.end_trial()
        if self.stage == "final":
            return out + self._apply(replace(self.stim, amplitude=0.0))
        return out + self.set_stage("washout")

    def _apply(self, new: Stim) -> list[Event]:
        now = self.elapsed()
        if self.stim.on and not new.on:
            self.off_t = now
        self.stim = new
        return [self._stim_ev(now)]

    def _stim_ev(self, t=None) -> Event:
        return self._ev("stim", self.task_name(), self.stim.label(), t=t, data=asdict(self.stim))

    # -- side effects
    def side_effect(self, name: str, persistent: bool = False, note: str = "") -> list[Event]:
        """Logged against the settings in force, during a trial or between trials."""
        if name not in SIDE_EFFECTS:
            raise ValueError(f"unknown side effect {name!r}")
        if not self.started or self.done:
            return []
        self.n_side_effects += 1
        data = {
            "id": self.n_side_effects,
            "effect": name,
            "persistent": bool(persistent),
            "note": note,
            "side": self.side,
            "trial": len(self.protocol.tasks) if self.running else None,
            "stim": asdict(self.stim),
        }
        return [self._ev("side_effect", self.task_name(), name, data=data)]

    def undo_side_effect(self) -> list[Event]:
        void = {e.data["id"] for e in self.events if e.kind == "side_effect_void"}
        ids = [e.data["id"] for e in self.events if e.kind == "side_effect"]
        left = [i for i in ids if i not in void]
        return [self._ev("side_effect_void", data={"id": left[-1]})] if left else []

    # -- the fixed-sequence transitions do not apply here
    def next_task(self) -> list[Event]:
        return self.end_trial()

    def reject_current(self, repeat: bool = False) -> list[Event]:
        return self.toggle_reject() if self.running else []
