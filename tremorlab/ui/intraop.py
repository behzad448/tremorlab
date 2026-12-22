"""Intraop mode: operator-paced tremor testing during awake DBS surgery.

The panel drives an ``IntraopRunner``. All numbers come from ``analysis.intraop``, the code
that also writes the report. Settings are logged here, never sent to the stimulator.
"""

from __future__ import annotations

import time

import numpy as np
import pandas as pd
import pyqtgraph as pg
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..analysis import constants as C
from ..analysis import intraop as IO
from ..analysis.preprocess import sensor_arrays
from ..record import protocols
from ..record.intraop import MAX_AMPLITUDE, SCALES, SIDE_EFFECTS, STAGES, TRACKS, IntraopRunner
from ..record.session import TEMPLATES, default_map, validate_pseudonym
from ..stream.buffers import COLS
from . import theme
from .tiles import COLUMNS, card, label, live_spectrum, set_chip

LIVE_S = 5.0
TRACE_S = 10.0
SHARED_ID_HZ = 180.0  # one 100 Hz sensor cannot deliver this much
ANODES = ("case", "0", "1", "2", "3", "4", "5", "6", "7", "8")
TRIAL_COLS = ["Trial", "Stage", "Task", "Settings", "RMS (°/s)", "Peak (Hz)", "Reduction", "Status"]


def pretty(name: str) -> str:
    return name.replace("_", " ").capitalize()


def mmss(s: float) -> str:
    return f"{int(s) // 60:02d}:{int(s) % 60:02d}"


def _button(text, slot, name="", checkable=False) -> QPushButton:
    b = QPushButton(text)
    b.setFocusPolicy(Qt.NoFocus)  # Space must reach the shortcut
    if name:
        b.setObjectName(name)
    b.setCheckable(checkable)
    b.clicked.connect(lambda _=False: slot())
    return b


def _spin(lo, hi, step, value, suffix="", decimals=1) -> QDoubleSpinBox:
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(decimals)
    w.setSingleStep(step)
    w.setValue(value)
    w.setSuffix(suffix)
    w.setFocusPolicy(Qt.ClickFocus)
    w.setKeyboardTracking(False)
    return w


def _combo(items, editable=False) -> QComboBox:
    w = QComboBox()
    w.addItems([str(i) for i in items])
    w.setEditable(editable)
    w.setFocusPolicy(Qt.ClickFocus)
    return w


def problems(patient: str, side: str, sites: dict[int, str]) -> str:
    """Why a session cannot start with these entries; "" when it can."""
    try:
        validate_pseudonym(patient)
    except ValueError as e:
        return str(e)
    if side not in ("left", "right"):
        return "Choose the tested arm."
    used = [s for s in sites.values() if s != "unused"]
    twice = {s for s in used if used.count(s) > 1}
    if twice:
        return f"Two sensors are set to {', '.join(sorted(twice))}."
    if IO.tested_site(used, side) is None:
        return f"No sensor is on the {side} hand, index finger or wrist."
    return ""


class IntraopDialog(QDialog):
    """Start of a session. ``rates``: {sensor ID: Hz} of the sensors now streaming."""

    def __init__(self, rates: dict[int, float], parent=None, protocol_dir=None, patient=""):
        super().__init__(parent)
        self.setWindowTitle("Start intraoperative session")
        f = QFormLayout(self)
        self.patient = QLineEdit(patient)
        self.patient.setPlaceholderText("pseudonym only, e.g. P001")
        self.battery = QComboBox()
        self.batteries = {
            n: protocols.get(n, protocol_dir) for n in protocols.intraop(protocol_dir)
        }
        for n, b in self.batteries.items():
            self.battery.addItem(n, n)
            self.battery.setItemData(self.battery.count() - 1, b.description, Qt.ToolTipRole)
        self.side = QComboBox()
        self.side.addItems(["choose", "left", "right"])  # no default: the wrong arm ruins a case
        self.target = QComboBox()
        self.med = QComboBox()
        self.med.addItems(["NA", "ON", "OFF"])
        self.notes = QPlainTextEdit()
        self.notes.setMaximumHeight(60)
        self.battery.currentIndexChanged.connect(self._battery)
        self._battery()
        f.addRow("Patient", self.patient)
        f.addRow("Battery", self.battery)
        f.addRow("Tested arm", self.side)
        f.addRow("Target", self.target)
        f.addRow("Medication", self.med)
        self.sites: dict[int, QComboBox] = {}
        choices = sorted({s for t in TEMPLATES.values() for s in t})
        start = default_map("intraop", sorted(rates))
        for n in sorted(rates):
            c = self.sites[n] = QComboBox()
            c.addItems(choices)
            c.setCurrentText(start[str(n)] if start[str(n)] in choices else "unused")
            row = QVBoxLayout()
            row.addWidget(c)
            if rates[n] > SHARED_ID_HZ:
                w = QLabel(f"{rates[n]:.0f} Hz: several sensors may share this ID")
                w.setStyleSheet(f"color:{theme.RED}")
                row.addWidget(w)
            f.addRow(f"Sensor {n}", row)
        f.addRow("Notes", self.notes)
        t = QLabel("Research use. Settings are logged by hand, not read from the stimulator.")
        t.setObjectName("muted")
        f.addRow(t)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _battery(self):
        self.target.clear()
        self.target.addItems(self.batteries[self.battery.currentData()].intraop["targets"])

    def _ok(self):
        v = self.values()
        why = problems(v["patient"], v["side"], {n: c.currentText() for n, c in self.sites.items()})
        if why:
            QMessageBox.warning(self, "Intraop", why)
            return
        self.accept()

    def values(self) -> dict:
        return {
            "patient": self.patient.text().strip(),
            "battery": self.battery.currentData(),
            "side": self.side.currentText(),
            "target": self.target.currentText(),
            "medication": self.med.currentText(),
            "notes": self.notes.toPlainText(),
            "sensor_map": {str(n): c.currentText() for n, c in self.sites.items()},
        }


class TrialDialog(QDialog):
    """Clinician score and corrected settings of one finished trial."""

    def __init__(self, trial: dict, parent=None):
        super().__init__(parent)
        self.trial = trial
        self.setWindowTitle(f"Trial {trial['trial']}: {pretty(trial['task'])}")
        f = QFormLayout(self)
        s = trial["score"] or {}
        self.scale = QComboBox()
        self.scale.addItems(SCALES)
        self.scale.setCurrentText(s.get("scale", SCALES[0]))
        self.item = QLineEdit(s.get("item", ""))
        self.item.setPlaceholderText("item, e.g. 3.17")
        self.has_score = QCheckBox("score")
        self.has_score.setChecked(bool(s))
        self.value = _spin(0, 4, 0.5, float(s.get("value", 0)))
        row = QHBoxLayout()
        for w in (self.has_score, self.scale, self.item, self.value):
            row.addWidget(w)
        f.addRow("Clinician", row)
        self.track = _combo(TRACKS)
        self.track.setCurrentText(trial["track"])
        self.depth = _spin(-30, 30, 0.5, trial["depth_mm"], " mm")
        self.cathode = QLineEdit(trial["cathode"])
        self.anode = QLineEdit(trial["anode"])
        on = trial["amplitude"] > 0
        self.amp = _spin(0.1 if on else 0, MAX_AMPLITUDE, 0.5, trial["amplitude"], decimals=2)
        self.amp.setEnabled(on)
        self.amp.setToolTip("On and off cannot be swapped afterwards. Reject the trial and repeat.")
        for name, w in (
            ("Track", self.track),
            ("Depth", self.depth),
            ("Cathode (-)", self.cathode),
            ("Anode (+)", self.anode),
            (f"Amplitude ({trial['unit']})", self.amp),
        ):
            f.addRow(name, w)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def changes(self) -> dict:
        """Arguments for ``IntraopRunner.update_trial``; empty when nothing changed."""
        new = {
            "track": self.track.currentText(),
            "depth_mm": self.depth.value(),
            "cathode": self.cathode.text().strip(),
            "anode": self.anode.text().strip(),
            "amplitude": self.amp.value(),
        }
        out = {}
        stim = {k: v for k, v in new.items() if v != self.trial[k]}
        if stim:
            out["stim"] = stim
        score = None
        if self.has_score.isChecked():
            score = {
                "scale": self.scale.currentText(),
                "item": self.item.text().strip(),
                "value": self.value.value(),
            }
        if score != self.trial["score"]:
            out["score"] = score
        return out


class DosePlot(pg.PlotWidget):
    """Reduction against amplitude, one line per configuration, side effects as triangles."""

    def __init__(self):
        super().__init__()
        self.setMenuEnabled(False)
        self.setMouseEnabled(x=False, y=False)
        self.hideButtons()
        self.setLabel("left", "tremor reduction (%)")
        self.setYRange(-20, 105, padding=0)
        self.setMinimumHeight(200)
        self.items_: list = []
        for y in (0, *C.INTRAOP_REDUCTION_CUTS):
            pen = pg.mkPen(theme.BORDER if y == 0 else theme.MUTED, style=Qt.DashLine)
            self.addLine(y=y, pen=pen)

    def set_data(self, doses: list[dict], current: tuple, unit: str):
        for it in self.items_:
            self.removeItem(it)
        self.items_ = []
        self.setLabel("bottom", f"amplitude ({unit}). Triangle: side effect, filled = limiting")
        top = 3.0
        for i, d in enumerate(doses):
            here = tuple(d[k] for k in ("track", "depth_mm", "cathode", "anode")) == current
            color = pg.mkColor(theme.CHANNEL_COLORS[i % len(theme.CHANNEL_COLORS)])
            if not here:
                color.setAlpha(110)
            top = max(top, d["max_tested"])
            if d["curve"]:
                a, r, _ = zip(*d["curve"], strict=True)
                pen = pg.mkPen(color, width=3 if here else 1)
                self.items_.append(
                    self.plot(a, r, pen=pen, symbol="o", symbolSize=9, symbolBrush=color)
                )
                t = pg.TextItem(
                    f"{d['track']} {d['depth_mm']:+.1f}, {d['cathode']}-/{d['anode']}+",
                    color=color,
                    anchor=(0, 0.5),
                )
                t.setPos(a[-1] + 0.08, r[-1])
                self.addItem(t)
                self.items_.append(t)
            for e in d["effects"]:
                m = pg.ScatterPlotItem(
                    [e["amplitude"]],
                    [-10],
                    symbol="t",
                    size=13,
                    pen=pg.mkPen(color, width=2),
                    brush=color if e["limiting"] else None,
                )
                self.addItem(m)
                self.items_.append(m)
        self.setXRange(0, top + 1.2, padding=0)


class IntraopPanel(QWidget):
    """``win`` provides ``hub``, ``source`` and ``rec``; ``start`` is called once per session."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.runner: IntraopRunner | None = None
        self.sites: dict[str, str] = {}
        self.trials: list[dict] = []
        self.metrics: dict[int, dict] = {}
        self.buf: dict[int, list] = {}
        self.task = ""
        self.effects: list[dict] = []
        self.ref: dict | None = None  # see _reference
        self.setFocusPolicy(Qt.ClickFocus)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        h.addWidget(self._build_settings())
        h.addLayout(self._build_main(), 1)
        self.refresh()

    # ------------------------------------------------------------------ build
    def _build_settings(self):
        w = QWidget()
        w.setFixedWidth(290)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addWidget(label("STAGE", "section"))
        self.stage_group = QButtonGroup(self)
        self.stage_buttons = {}
        grid = QGridLayout()
        grid.setSpacing(4)
        for i, (k, text) in enumerate(STAGES.items()):
            b = _button(text, lambda k=k: self.set_stage(k), "pill", True)
            self.stage_group.addButton(b)
            self.stage_buttons[k] = b
            grid.addWidget(b, i // 2, i % 2)
        v.addLayout(grid)

        v.addSpacing(6)
        v.addWidget(label("STIMULATION (LOGGED, NOT SENT)", "section"))
        box = card()
        g = QGridLayout(box)
        self.l_amp = label("Off")
        self.l_amp.setStyleSheet("font-size:30px;font-weight:700")
        g.addWidget(self.l_amp, 0, 0, 1, 2)
        steps = QHBoxLayout()
        self.b_down = _button("-  ↓", lambda: self.step(-1))
        self.b_up = _button("+  ↑", lambda: self.step(1))
        self.b_off = _button("Off (W)", self.washout)
        for b in (self.b_down, self.b_up, self.b_off):
            steps.addWidget(b)
        g.addLayout(steps, 1, 0, 1, 2)
        self.amp = _spin(0, MAX_AMPLITUDE, 0.5, 0, decimals=2)
        self.track = _combo(TRACKS)
        self.depth = _spin(-30, 30, 0.5, 0, " mm")
        self.depth.setToolTip("Relative to target, positive above")
        self.cathode = _combo(range(9), editable=True)
        self.anode = _combo(ANODES, editable=True)
        self.pw = _spin(10, 500, 10, 60, " us", 0)
        self.freq = _spin(2, 250, 5, 130, " Hz", 0)
        self.fields = {
            "amplitude": self.amp,
            "track": self.track,
            "depth_mm": self.depth,
            "cathode": self.cathode,
            "anode": self.anode,
            "pulse_width_us": self.pw,
            "frequency_hz": self.freq,
        }
        names = ("Amplitude", "Track", "Depth", "Cathode (-)", "Anode (+)", "Pulse", "Frequency")
        for i, (name, x) in enumerate(zip(names, self.fields.values(), strict=True)):
            g.addWidget(label(name, "muted"), 2 + i, 0)
            g.addWidget(x, 2 + i, 1)
            if isinstance(x, QDoubleSpinBox):
                x.editingFinished.connect(self._edited)
            else:
                x.activated.connect(self._edited)
                if x.isEditable():
                    x.lineEdit().editingFinished.connect(self._edited)
        v.addWidget(box)
        self.l_wash = label("")
        self.l_wash.setWordWrap(True)
        v.addWidget(self.l_wash)

        v.addSpacing(6)
        v.addWidget(label("SIDE EFFECTS AT THESE SETTINGS", "section"))
        row = QHBoxLayout()
        self.b_effect = _button("Side effect (E)", self.effect_menu)
        self.b_undo = _button("Undo last", self.undo_effect)
        row.addWidget(self.b_effect)
        row.addWidget(self.b_undo)
        v.addLayout(row)
        self.l_effects = label("", "muted")
        self.l_effects.setWordWrap(True)
        v.addWidget(self.l_effects)
        v.addStretch(1)
        return w

    def _build_main(self):
        v = QVBoxLayout()
        v.setSpacing(8)
        self.task_row = QHBoxLayout()
        self.task_group = QButtonGroup(self)
        self.task_buttons: dict[str, QPushButton] = {}
        v.addLayout(self.task_row)

        head = card(active=True)
        hh = QHBoxLayout(head)
        hh.setContentsMargins(14, 10, 14, 10)
        left = QVBoxLayout()
        self.l_state = label("", "section")
        self.l_task = label("")
        self.l_task.setStyleSheet("font-size:32px;font-weight:700")
        self.l_prompt = label("")
        self.l_prompt.setStyleSheet("font-size:16px")
        self.l_prompt.setWordWrap(True)
        for x in (self.l_state, self.l_task, self.l_prompt):
            left.addWidget(x)
        hh.addLayout(left, 1)
        mid = QVBoxLayout()
        self.l_timer = label("")
        self.l_timer.setStyleSheet("font-size:32px;font-weight:700")
        self.l_timer.setAlignment(Qt.AlignRight)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(170)
        mid.addWidget(self.l_timer)
        mid.addWidget(self.progress)
        hh.addLayout(mid)
        acts = QVBoxLayout()
        self.b_go = _button("Start (Space)", self.toggle_trial, "primary")
        self.b_base = _button("Stim-off baseline (B)", self.baseline)
        self.b_reject = _button("Reject (X)", self.reject_trial)
        for b in (self.b_go, self.b_base, self.b_reject):
            acts.addWidget(b)
        hh.addLayout(acts)
        v.addWidget(head)

        self.l_msg = label("")
        self.l_msg.setWordWrap(True)
        v.addWidget(self.l_msg)

        live = card()
        lv = QVBoxLayout(live)
        self.l_live = label("")
        self.l_live.setStyleSheet("font-size:18px;font-weight:600")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 100)
        self.bar.setStyleSheet("max-height:16px;min-height:16px;border-radius:4px")
        self.trace = pg.PlotWidget()
        self.trace.setMenuEnabled(False)
        self.trace.setMouseEnabled(x=False, y=False)
        self.trace.hideButtons()
        self.trace.hideAxis("bottom")
        self.trace.setLabel("left", "gyro (°/s)")
        self.trace.setXRange(-TRACE_S, 0, padding=0)
        self.trace.setFixedHeight(110)
        self.curves = [self.trace.plot(pen=pg.mkPen(c, width=1)) for c in theme.CHANNEL_COLORS[:3]]
        for x in (self.l_live, self.bar, self.trace):
            lv.addWidget(x)
        v.addWidget(live)

        self.dose = DosePlot()
        v.addWidget(self.dose, 3)

        row = QHBoxLayout()
        row.addWidget(label("TRIALS, LATEST FIRST", "section"))
        row.addStretch(1)
        self.b_edit = _button("Score / correct…", self.edit_trial)
        self.b_report = _button("Write report", self.win.write_report)
        row.addWidget(self.b_edit)
        row.addWidget(self.b_report)
        v.addLayout(row)
        self.table = QTableWidget(0, len(TRIAL_COLS))
        self.table.setHorizontalHeaderLabels(TRIAL_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft)
        for i, px in enumerate((60, 130, 150, 230, 80, 80, 80)):
            self.table.setColumnWidth(i, px)
        self.table.doubleClicked.connect(lambda _: self.edit_trial())
        v.addWidget(self.table, 2)
        return v

    # ---------------------------------------------------------------- session
    @property
    def active(self) -> bool:
        rec = self.win.rec
        return self.runner is not None and rec is not None and rec.runner is self.runner

    @property
    def busy(self) -> bool:
        return self.active and self.runner.running

    @property
    def main_site(self) -> str | None:
        return IO.tested_site(set(self.sites.values()), self.runner.side) if self.runner else None

    def _node(self, site) -> int | None:
        return next((int(n) for n, s in self.sites.items() if s == site), None)

    def start(self, runner: IntraopRunner, sites: dict[str, str]):
        """Called when ``win.rec`` has just been created around ``runner``."""
        self.runner = runner
        self.sites = {n: s for n, s in sites.items() if s != "unused"}
        self.kinds = {t.name: t.analysis for t in runner.battery.tasks}
        self.trials, self.effects, self.metrics, self.buf = [], [], {}, {}
        self.task = runner.battery.core_task.name
        for b in self.task_buttons.values():
            self.task_group.removeButton(b)
            self.task_row.removeWidget(b)
            b.deleteLater()
        self.task_buttons = {}
        for t in runner.battery.tasks:
            text = pretty(t.name) + (" (every step)" if t.core else "")
            b = _button(text, lambda n=t.name: self.select_task(n), checkable=True)
            self.task_group.addButton(b)
            self.task_row.addWidget(b)
            self.task_buttons[t.name] = b
        self.amp.setSingleStep(runner.step)
        self._simulate()
        self.say("")
        self.setFocus()
        self.refresh()

    def stopped(self):
        """The recording was closed: keep the results on screen, stop taking input."""
        self._finish_buffer()
        self._assess()
        self.refresh()

    def feed(self, events, samples):
        """After every ``Recording.pump``."""
        if self.busy:
            for s in samples:
                row = (s.ts_ns, *s.acc, *s.gyro, *s.angle)
                self.buf.setdefault(s.node, []).append(row)
        if events:
            self._after()

    def _do(self, events) -> bool:
        if not events:
            return False
        self.win.rec.log(events)
        self._after()
        return True

    def _after(self):
        if not self.runner.running:
            self._finish_buffer()
        self._simulate()
        self._assess()
        self.refresh()

    def _simulate(self):
        if hasattr(self.win.source, "set_stim"):
            self.win.source.set_stim(self.runner.stage, self.runner.stim.amplitude)

    # --------------------------------------------------------------- numbers
    def _finish_buffer(self):
        """Measure the trial that has just ended."""
        n = len(self.runner.protocol.tasks)
        buf, self.buf = self.buf, {}
        if not n or n in self.metrics:
            return
        base = self.runner.protocol.tasks[-1].name.split("_", 1)[1]
        kind = self.kinds[base]
        order = IO.TAP_SITES if kind == "brady_tapping" else IO.TREMOR_SITES
        site = IO.tested_site(set(self.sites.values()), self.runner.side, order)
        rows = buf.get(self._node(site), [])
        if len(rows) < 20:
            self.metrics[n] = {"quality": "no sensor data"}
            return
        df = pd.DataFrame(rows, columns=["host_ts_ns", *COLS]).sort_values(
            "host_ts_ns", kind="stable"
        )
        df["t_s"] = (df["host_ts_ns"] - df["host_ts_ns"].iloc[0]) / 1e9
        ends = [e.t_s for e in self.runner.events if e.kind == "task_end"]
        self.metrics[n] = IO.trial_metrics(
            sensor_arrays(df), kind, expect_s=ends[-1] - self.runner.task_t0
        )

    def _assess(self):
        events = [e.as_dict() for e in self.runner.events]
        self.trials = IO.trials_from_events(events)
        self.effects = IO.side_effects_from_events(events)
        for t in self.trials:
            t["m"] = self.metrics.get(t["trial"])
        IO.assess(self.trials, self.kinds, self.runner.washout_min_s)

    def _reference(self) -> dict | None:
        """The trial that the live bar and the next stimulation trial are compared with."""
        r = self.runner
        s = r.stim
        ref = IO.usable_reference(
            self.trials, self.task, r.side, s.track, s.depth_mm, r.washout_min_s
        )
        if ref is None and r.stage in ("post_mer", "post_lead"):
            pre = [t for t in self.trials if t["stage"] == "pre_insertion"]
            pre = [t for t in pre if t["task"] == self.task and t["status"] == "before insertion"]
            ref = pre[-1] if pre else None
        return ref

    # ---------------------------------------------------------------- actions
    def say(self, text: str, warn: bool = False):
        self.l_msg.setText(text)
        self.l_msg.setStyleSheet(f"color:{theme.AMBER if warn else theme.MUTED};font-size:14px")

    def typing(self) -> bool:
        """A settings box has the keyboard, so single keys belong to it."""
        w = QApplication.focusWidget()
        inside = w is not None and self.isAncestorOf(w)
        if inside and isinstance(w, (QAbstractSpinBox, QComboBox, QLineEdit)):
            self.say("Finish the entry with Return first.", True)
            return True
        return False

    def key(self, slot):
        if self.active and not self.typing():
            slot()

    def _locked(self) -> bool:
        if not self.active:
            return True
        if self.runner.running:
            self.say("Settings are fixed during a trial. Stop it first (Space).", True)
            return True
        return False

    def select_task(self, name: str):
        if self.active and not self.runner.running:
            self.task = name
        self.refresh()

    def set_stage(self, stage: str):
        if not self._locked():
            self._do(self.runner.set_stage(stage))
        self.refresh()

    def _typed(self) -> dict:
        out = {}
        for k, w in self.fields.items():
            if isinstance(w, QDoubleSpinBox):
                w.interpretText()
                v = w.value()
            else:
                v = w.currentText().strip()
            if v != getattr(self.runner.stim, k):
                out[k] = v
        return out

    def _edited(self, *_):
        if not self.active:
            return
        new = self._typed()
        self.setFocus()
        if new:
            self.apply(**new)

    def apply(self, **changes):
        if self._locked():
            self.refresh()
            return
        if changes.get("amplitude", 0) > 0 and self.runner.stage == "pre_insertion":
            self.say("Choose a stage after insertion before logging stimulation.", True)
            self.refresh()
            return
        was_on = self.runner.stim.on
        if self._do(self.runner.set_stim(**changes)):
            off = was_on and not self.runner.stim.on
            self.say("Position or contacts changed: stimulation is logged as off." if off else "")
        self.refresh()

    def step(self, n: int):
        self.apply(amplitude=max(0.0, self.runner.stim.amplitude + n * self.runner.step))

    def washout(self):
        if self.active and self._do(self.runner.washout()):
            self.say("Stimulation logged as off. Washout timer started.")

    def toggle_trial(self):
        if not self.active:
            return
        if self.runner.running:
            self._do(self.runner.end_trial())
            return
        new = self._typed()
        if new:  # typed but not confirmed: never record under settings nobody has seen applied
            self.setFocus()
            self.apply(**new)
            self.say("New settings applied. Check them, then start.", True)
            return
        self.say("")
        self._do(self.runner.begin_trial(self.task))

    def baseline(self):
        """A stim-off trial of the core task."""
        if self._locked():
            return
        if self.runner.stim.on:
            self.say("Stimulation is logged as on. Switch it off and press W first.", True)
            return
        left = self.runner.washout_left()
        self.task = self.runner.battery.core_task.name
        self.toggle_trial()
        if left > 0 and self.runner.running:
            self.say(f"{mmss(left)} of washout left: this trial will not be a reference.", True)

    def reject_trial(self):
        if self.active:
            self._do(self.runner.toggle_reject())

    def effect_menu(self):
        if not self.active:
            return
        m = QMenu(self)
        for persistent in (False, True):
            m.addSection("Persistent" if persistent else "Transient")
            for k in SIDE_EFFECTS:
                m.addAction(
                    f"{pretty(k)}{', persistent' if persistent else ''}",
                    lambda k=k, p=persistent: self.effect(k, p),
                )
        m.exec(self.b_effect.mapToGlobal(QPoint(0, self.b_effect.height())))

    def effect(self, name: str, persistent: bool = False):
        self._do(self.runner.side_effect(name, persistent))

    def undo_effect(self):
        if self.active:
            self._do(self.runner.undo_side_effect())

    def edit_trial(self):
        if not self.active or not self.trials:
            return
        row = max(0, self.table.currentRow())
        t = self.trials[::-1][row]
        d = TrialDialog(t, self)
        if d.exec() and (ch := d.changes()):
            self._do(self.runner.update_trial(t["trial"], **ch))

    # ---------------------------------------------------------------- display
    def refresh(self):
        """Everything that changes with an event. The clock and the live bar are in tick()."""
        on = self.active
        idle = on and not self.runner.running
        for w in (*self.fields.values(), *self.stage_buttons.values(), self.b_down, self.b_up):
            w.setEnabled(idle)
        for w in (*self.task_buttons.values(), self.b_base):
            w.setEnabled(idle)
        for w in (self.b_go, self.b_effect):
            w.setEnabled(on)
        self.b_off.setEnabled(on and self.runner.stim.on)
        self.b_undo.setEnabled(on and bool(self.effects))
        self.b_reject.setEnabled(on and bool(self.runner.protocol.tasks))
        self.b_edit.setEnabled(on and bool(self.trials))
        self.b_report.setEnabled(not on and bool(self.trials))
        if self.runner is None:
            self.l_task.setText("No session")
            self.l_prompt.setText("Start the stream, then Start intraop session (top right).")
            self.l_live.setText("Live tremor")
            return
        r, s = self.runner, self.runner.stim
        self.stage_buttons[r.stage].setChecked(True)
        if self.task in self.task_buttons:
            self.task_buttons[self.task].setChecked(True)
        self.l_amp.setText(f"{s.amplitude:g} {s.unit}" if s.on else "Off")
        color = theme.AMBER if s.on else theme.TEXT
        self.l_amp.setStyleSheet(f"font-size:30px;font-weight:700;color:{color}")
        for k, w in self.fields.items():
            w.blockSignals(True)
            v = getattr(s, k)
            if isinstance(w, QDoubleSpinBox):
                w.setValue(v)
            else:
                w.setCurrentText(v)
            w.blockSignals(False)
        here = [
            f"{e['effect']} at {e['amplitude']:g} {e['unit']}"
            + (" (persistent)" if e["persistent"] else "")
            for e in self.effects
            if all(e[k] == getattr(s, k) for k in ("track", "depth_mm", "cathode", "anode"))
        ]
        self.l_effects.setText("\n".join(here) or "None logged for these contacts.")
        self.b_go.setText("Stop (Space)" if self.busy else "Start (Space)")
        last = [e for e in r.events if e.kind == "epoch_qc"]
        name = r.protocol.tasks[-1].name if r.protocol.tasks else ""
        rejected = bool(last) and last[-1].task == name and last[-1].data["status"] == "reject"
        self.b_reject.setText("Restore last (X)" if rejected and not self.busy else "Reject (X)")
        self.ref = self._reference()
        self._table()
        doses = IO.dose_response(self.trials, self.effects, r.battery.core_task.name)
        self.dose.set_data(doses, (s.track, s.depth_mm, s.cathode, s.anode), s.unit)
        self.tick()

    def _table(self):
        def f(v, fmt):
            return format(v, fmt) if v is not None and np.isfinite(v) else "-"

        self.table.setRowCount(len(self.trials))
        for i, t in enumerate(reversed(self.trials)):
            m = t["m"] or {}
            amp = f"{t['amplitude']:g} {t['unit']}" if t["amplitude"] else "off"
            red = t["reduction_pct"]
            status = "; ".join([t["status"], *t["flags"]])
            if t["score"]:
                status += f"; {t['score']['scale']} {t['score']['item']}: {t['score']['value']:g}"
            if self.kinds.get(t["task"]) == "brady_tapping" and m.get("quality") == IO.OK:
                status = (
                    f"{f(m['tap_freq_hz'], '.1f')} Hz, {f(m['amp_mean_deg'], '.0f')} deg, "
                    f"decrement {f(m['decrement_slope_pct'], '.1f')} %/cycle"
                )
            cells = [
                f"T{t['trial']:03d}",
                STAGES[t["stage"]],
                pretty(t["task"]),
                f"{t['track']} {t['depth_mm']:+.1f}, {t['cathode']}-/{t['anode']}+, {amp}",
                f(m.get("gyro_rms_dps"), ".1f"),
                f(m.get("peak_hz"), ".1f"),
                f"{red:.0f} %" if np.isfinite(red) else "-",
                status,
            ]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if not t["accepted"]:
                    it.setForeground(Qt.darkGray)
                self.table.setItem(i, c, it)

    def live_rms(self) -> float:
        """3-12 Hz gyro RMS of the main sensor over the last seconds; NaN without fresh data."""
        n = self._node(self.main_site)
        if not self.win.hub or n not in self.win.hub.nodes:
            return float("nan")
        ts, val = self.win.hub.nodes[n].ring.last()
        now = time.monotonic_ns()
        if not len(ts) or now - ts[-1] > 1e9:
            return float("nan")
        m = ts >= now - int(LIVE_S * 1e9)
        res = live_spectrum(ts[m], val[m][:, COLUMNS["gyro"]].astype(float))
        return float(res[3]) if res else float("nan")

    def tick(self):
        """Clock, washout and trace: every plot frame."""
        if self.runner is None:
            return
        r = self.runner
        battery_task = next(t for t in r.battery.tasks if t.name == self.task)
        self.l_task.setText(pretty(self.task))
        self.l_prompt.setText(battery_task.prompt)
        n = len(r.protocol.tasks)
        arm = f"{r.side.upper()} ARM, {r.stim.target}"
        if not self.active:
            self.l_state.setText(f"SESSION CLOSED, {arm}, {n} TRIALS")
            self.l_timer.setText("")
            self.l_wash.setText("")
            self.progress.setValue(0)
            return
        if r.running:
            el = min(r.elapsed() - r.task_t0, r.current.duration_s)
            self.l_state.setText(f"RECORDING TRIAL {n}, {arm}")
            self.l_timer.setText(f"{mmss(el)} / {mmss(r.current.duration_s)}")
            self.progress.setValue(int(100 * el / r.current.duration_s))
        else:
            self.l_state.setText(f"READY FOR TRIAL {n + 1}, {arm}")
            self.l_timer.setText(mmss(battery_task.duration_s))
            self.progress.setValue(0)
        off, left = r.since_off(), r.washout_left()
        if r.stim.on:
            ref = self.ref
            text = (
                f"Reference: T{ref['trial']:03d}" if ref else "No usable stim-off trial here: no %"
            )
            color = theme.MUTED if ref else theme.AMBER
        elif off is None:
            text, color = "No stimulation yet", theme.MUTED
        elif left > 0:
            text, color = f"Off for {mmss(off)}, washout {mmss(left)} left", theme.AMBER
        else:
            text, color = f"Off for {mmss(off)}, washout complete", theme.GREEN
        self.l_wash.setText(text)
        self.l_wash.setStyleSheet(f"color:{color};font-size:13px;font-weight:600")
        self._trace()

    def _trace(self):
        n = self._node(self.main_site)
        if not self.win.hub or n not in self.win.hub.nodes:
            return
        ts, val = self.win.hub.nodes[n].ring.last()
        t = (ts - time.monotonic_ns()) / 1e9
        m = t >= -TRACE_S
        for k, c in enumerate(self.curves):
            c.setData(t[m], val[m][:, 3 + k])

    def tick_live(self):
        """Live tremor against the reference: once a second."""
        if not self.active:
            return
        rms = self.live_rms()
        ref = self.ref
        if not np.isfinite(rms):
            text, pct = f"{self.main_site}: no data", 0
        elif ref is None:
            text, pct = f"{self.main_site}: {rms:.1f} °/s. No reference for this task here.", 0
        else:
            pct = 100 * rms / ref["m"]["gyro_rms_dps"]
            text = f"{self.main_site}: {rms:.1f} °/s, {pct:.0f} % of T{ref['trial']:03d}"
            if not ref["m"].get("tremor_present"):
                text, pct = f"{self.main_site}: {rms:.1f} °/s. No tremor in the reference.", 0
        self.l_live.setText(text)
        self.l_live.setStyleSheet(
            f"font-size:18px;font-weight:600;color:{theme.TEXT if np.isfinite(rms) else theme.RED}"
        )
        self.bar.setValue(int(min(100, pct)))

    def set_links(self, chip: QLabel, status: dict[int, dict]):
        """Link chip: counts the sensors in use, not a fixed six."""
        want = [int(n) for n in self.sites] if self.active else list(status)
        bad = [n for n in want if status.get(n, {"warn": True})["warn"]]
        kind = "chipRed" if bad or not want else "chipGreen"
        set_chip(chip, f"{len(want) - len(bad)} / {len(want)} IMUs", kind)
        chip.setToolTip(", ".join(self.sites.get(str(n), f"sensor {n}") for n in bad))
