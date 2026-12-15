"""Channel panel: which sensors, signals and axes the live view shows. Display only."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..analysis.report import SERIES

SIGNALS = {"acc": "Accel (g)", "gyro": "Gyro (°/s)", "angle": "Angle (°)"}
# X/Y/Z are roll/pitch/yaw on the angle plot
AXES = {"x": "X / roll", "y": "Y / pitch", "z": "Z / yaw", "mag": "Magnitude"}
AXIS_COLORS = {"x": SERIES[0], "y": SERIES[1], "z": SERIES[2], "mag": "#9aa7bd"}
WINDOWS_S = (5, 10, 20, 30)
SETTINGS_FILE = "ui_settings.json"


@dataclass
class View:
    hidden: list[int] = field(default_factory=list)  # sensors switched off
    signals: list[str] = field(default_factory=lambda: ["acc", "gyro"])
    axes: list[str] = field(default_factory=lambda: ["x", "y", "z"])
    window_s: int = 10
    same_scale: bool = False
    psd_source: str = "gyro"

    def save(self, root: Path | str) -> None:
        p = Path(root) / SETTINGS_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def load(cls, root: Path | str) -> View:
        """Saved view, or the defaults when the file is missing or unusable."""
        v = cls()
        try:
            d = json.loads((Path(root) / SETTINGS_FILE).read_text())
            v.hidden = [int(n) for n in d["hidden"]]
            v.signals = [s for s in SIGNALS if s in d["signals"]]
            v.axes = [a for a in AXES if a in d["axes"]]
            v.window_s = d["window_s"] if d["window_s"] in WINDOWS_S else 10
            v.same_scale = bool(d["same_scale"])
            v.psd_source = "acc" if d["psd_source"] == "acc" else "gyro"
        except (OSError, ValueError, KeyError, TypeError):
            return cls()
        return v


class ChannelPanel(QWidget):
    changed = Signal()

    def __init__(self, view: View, parent=None):
        super().__init__(parent)
        self.view = view
        v = QVBoxLayout(self)

        g = QGroupBox("Sensors")
        gl = QVBoxLayout(g)
        self.sensors = QListWidget()
        self.sensors.setToolTip("Tick to show. Double-click to show only that sensor.")
        self.sensors.itemChanged.connect(self._sensors_changed)
        self.sensors.itemDoubleClicked.connect(lambda it: self.solo(it.data(Qt.UserRole)))
        row = QHBoxLayout()
        for label, on in (("All", True), ("None", False)):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, on=on: self.set_all(on))
            row.addWidget(b)
        gl.addWidget(self.sensors)
        gl.addLayout(row)
        v.addWidget(g, 1)

        g = QGroupBox("Signals")
        gl = QVBoxLayout(g)
        self.signal_boxes = {k: QCheckBox(t) for k, t in SIGNALS.items()}
        for k, c in self.signal_boxes.items():
            c.setChecked(k in view.signals)
            gl.addWidget(c)
        v.addWidget(g)

        g = QGroupBox("Axes")
        gl = QVBoxLayout(g)
        self.axis_boxes = {k: QCheckBox(t) for k, t in AXES.items()}
        for k, c in self.axis_boxes.items():
            c.setChecked(k in view.axes)
            h = QHBoxLayout()
            key = QWidget()  # colour key, so every plot does not need its own legend
            key.setFixedSize(14, 4)
            key.setStyleSheet(f"background:{AXIS_COLORS[k]}")
            h.addWidget(key)
            h.addWidget(c, 1)
            gl.addLayout(h)
        v.addWidget(g)

        g = QGroupBox("Display")
        f = QFormLayout(g)
        self.window = QComboBox()
        for s in WINDOWS_S:
            self.window.addItem(f"{s} s", s)
        self.window.setCurrentIndex(WINDOWS_S.index(view.window_s))
        self.psd_source = QComboBox()
        self.psd_source.addItem("Gyro", "gyro")
        self.psd_source.addItem("Accel", "acc")
        self.psd_source.setCurrentIndex(self.psd_source.findData(view.psd_source))
        self.same_scale = QCheckBox("Same scale for all")
        self.same_scale.setChecked(view.same_scale)
        self.same_scale.setToolTip("Use one y range per signal so sensors can be compared.")
        f.addRow("Time", self.window)
        f.addRow("Spectrum", self.psd_source)
        f.addRow(self.same_scale)
        v.addWidget(g)

        for c in (*self.signal_boxes.values(), *self.axis_boxes.values(), self.same_scale):
            c.toggled.connect(self._options_changed)
        for c in (self.window, self.psd_source):
            c.currentIndexChanged.connect(self._options_changed)
        # Space and M are marker keys; keep them away from these controls
        for w in self.findChildren(QWidget):
            w.setFocusPolicy(Qt.NoFocus)

    def _item(self, node: int) -> QListWidgetItem | None:
        for i in range(self.sensors.count()):
            if self.sensors.item(i).data(Qt.UserRole) == node:
                return self.sensors.item(i)
        return None

    def set_sensors(self, sites: dict[int, str]) -> None:
        """Update the list; called whenever a sensor appears or is renamed."""
        self.sensors.blockSignals(True)
        for n, site in sorted(sites.items()):
            it = self._item(n)
            if it is None:
                it = QListWidgetItem()
                it.setData(Qt.UserRole, n)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked if n in self.view.hidden else Qt.Checked)
                self.sensors.addItem(it)
            it.setText(f"{n}: {site}")
        self.sensors.blockSignals(False)

    def is_shown(self, node: int) -> bool:
        return node not in self.view.hidden

    def set_all(self, on: bool) -> None:
        self._check(lambda n: on)

    def solo(self, node: int) -> None:
        self._check(lambda n: n == node)

    def _check(self, shown) -> None:
        self.sensors.blockSignals(True)
        for i in range(self.sensors.count()):
            it = self.sensors.item(i)
            it.setCheckState(Qt.Checked if shown(it.data(Qt.UserRole)) else Qt.Unchecked)
        self.sensors.blockSignals(False)
        self._sensors_changed()

    def _sensors_changed(self, *_):
        for i in range(self.sensors.count()):
            it = self.sensors.item(i)
            n, on = it.data(Qt.UserRole), it.checkState() == Qt.Checked
            if on and n in self.view.hidden:
                self.view.hidden.remove(n)
            elif not on and n not in self.view.hidden:
                self.view.hidden.append(n)
        self.changed.emit()

    def _options_changed(self, *_):
        self.view.signals = [k for k, c in self.signal_boxes.items() if c.isChecked()]
        self.view.axes = [k for k, c in self.axis_boxes.items() if c.isChecked()]
        self.view.window_s = self.window.currentData()
        self.view.psd_source = self.psd_source.currentData()
        self.view.same_scale = self.same_scale.isChecked()
        self.changed.emit()
