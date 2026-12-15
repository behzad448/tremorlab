"""Session wizard, sensor map and device configuration dialogs."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..device import protocol as P
from ..record import protocols
from ..record.protocols import ANALYSES, Task
from ..record.session import TEMPLATES, default_map, validate_pseudonym

FREE_RUN = "free_run"
SITE_CHOICES = sorted({s for t in TEMPLATES.values() for s in t} | {"unused"})


class SessionWizard(QDialog):
    """``free_run``: no protocol choice; ``sensors`` {id: (site, ticked)} picks what is saved."""

    def __init__(
        self, parent=None, protocol_dir=None, last_patient: str = "", free_run=False, sensors=None
    ):
        super().__init__(parent)
        self.free_run = free_run
        self.setWindowTitle("Start free run" if free_run else "Start protocol recording")
        f = QFormLayout(self)
        self.patient = QLineEdit(last_patient)
        self.patient.setPlaceholderText("pseudonym only, e.g. P001")
        self.med = QComboBox()
        self.med.addItems(["NA", "ON", "OFF"])
        self.dbs = QComboBox()
        self.dbs.addItems(["NA", "on", "off"])
        self.dbs_settings = QLineEdit()
        self.dbs_settings.setPlaceholderText("contacts, amplitude, pulse width, frequency")
        self.protocol = QComboBox()
        self.protocol.addItems([p for p in protocols.available(protocol_dir) if p != FREE_RUN])
        if self.protocol.findText("tremor_battery") >= 0:
            self.protocol.setCurrentText("tremor_battery")
        self.skip_optional = QCheckBox("skip optional tasks")
        self.notes = QPlainTextEdit()
        self.notes.setMaximumHeight(70)
        f.addRow("Patient", self.patient)
        f.addRow("Medication", self.med)
        f.addRow("DBS", self.dbs)
        f.addRow("DBS settings", self.dbs_settings)
        self.sensor_boxes: dict[int, QCheckBox] = {}
        if free_run:
            col = QVBoxLayout()
            for n, (site, on) in sorted((sensors or {}).items()):
                c = self.sensor_boxes[n] = QCheckBox(f"{n}: {site}")
                c.setChecked(on)
                col.addWidget(c)
            f.addRow("Save sensors", col)
        else:
            f.addRow("Protocol", self.protocol)
            f.addRow("", self.skip_optional)
        f.addRow("Notes", self.notes)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _ok(self):
        try:
            validate_pseudonym(self.patient.text().strip())
        except ValueError as e:
            QMessageBox.warning(self, "Patient", str(e))
            return
        if self.sensor_boxes and not any(c.isChecked() for c in self.sensor_boxes.values()):
            QMessageBox.warning(self, "Sensors", "Select at least one sensor to save.")
            return
        self.accept()

    def recorded_nodes(self) -> list[int] | None:
        """Chosen sensor IDs; None (everything, also late arrivals) when all are ticked."""
        on = [n for n, c in self.sensor_boxes.items() if c.isChecked()]
        return None if len(on) == len(self.sensor_boxes) else on

    def values(self) -> dict:
        return {
            "patient": self.patient.text().strip(),
            "medication": self.med.currentText(),
            "dbs": self.dbs.currentText(),
            "dbs_settings": self.dbs_settings.text(),
            "protocol": FREE_RUN if self.free_run else self.protocol.currentText(),
            "recorded_nodes": self.recorded_nodes(),
            "skip_optional": self.skip_optional.isChecked(),
            "notes": self.notes.toPlainText(),
        }


class SensorMapDialog(QDialog):
    """Assign each detected node ID to a body site. Move one sensor at a time to confirm."""

    def __init__(self, nodes, current: dict[str, str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sensor map")
        v = QVBoxLayout(self)
        v.addWidget(
            QLabel("Move one sensor at a time and watch the live tiles to confirm the mapping.")
        )
        h = QHBoxLayout()
        for name in TEMPLATES:
            b = QPushButton(f"template: {name}")
            b.clicked.connect(lambda _=False, n=name: self._template(n))
            h.addWidget(b)
        v.addLayout(h)
        self.form = QFormLayout()
        self.combos: dict[int, QComboBox] = {}
        for n in sorted(nodes):
            c = QComboBox()
            c.setEditable(True)
            c.addItems(SITE_CHOICES)
            c.setCurrentText(current.get(str(n), f"node {n}"))
            self.combos[n] = c
            self.form.addRow(f"ID {n} (0x{n:02x})", c)
        v.addLayout(self.form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _template(self, name):
        m = default_map(name, sorted(self.combos))
        for n, c in self.combos.items():
            c.setCurrentText(m[str(n)])

    def mapping(self) -> dict[str, str]:
        return {str(n): c.currentText() for n, c in self.combos.items()}


class ConfigDialog(QDialog):
    """Rate, content mask, accel zeroing and magnetometer calibration. Writes are unverified
    on hardware; each is unlock -> write -> save and is checked by the observed rate."""

    def __init__(self, nodes, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configure sensors")
        f = QFormLayout(self)
        self.node = QComboBox()
        self.node.addItem("all (broadcast)", None)
        for n in sorted(nodes):
            self.node.addItem(f"ID {n}", n)
        self.addressing = QComboBox()
        self.addressing.addItems(["broadcast", "prefix"])
        self.rate = QComboBox()
        for r in (10, 20, 50, 100, 200):
            self.rate.addItem(f"{r} Hz", r)
        self.rate.setCurrentText("100 Hz")
        self.c_acc = QCheckBox("accel")
        self.c_gyro = QCheckBox("gyro")
        self.c_ang = QCheckBox("angle")
        self.c_mag = QCheckBox("mag")
        self.c_quat = QCheckBox("quaternion")
        for c in (self.c_acc, self.c_gyro, self.c_ang):
            c.setChecked(True)
        row = QHBoxLayout()
        for c in (self.c_acc, self.c_gyro, self.c_ang, self.c_mag, self.c_quat):
            row.addWidget(c)
        f.addRow("Target", self.node)
        f.addRow("Addressing (guess)", self.addressing)
        f.addRow("Output rate", self.rate)
        f.addRow("Content", row)
        self.action = None
        buttons = QHBoxLayout()
        for label, act in (
            ("Apply rate", "rate"),
            ("Apply content", "content"),
            ("Zero accel (flat, still)", "zero"),
            ("Start mag cal", "mag_start"),
            ("End mag cal", "mag_end"),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, a=act: self._go(a))
            buttons.addWidget(b)
        f.addRow(buttons)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        f.addRow(close)

    def _go(self, act):
        self.action = act
        self.accept()

    def mask(self) -> int:
        m = 0
        for c, bit in (
            (self.c_acc, P.RSW_ACC),
            (self.c_gyro, P.RSW_GYRO),
            (self.c_ang, P.RSW_ANGLE),
            (self.c_mag, P.RSW_MAG),
            (self.c_quat, P.RSW_QUAT),
        ):
            if c.isChecked():
                m |= bit
        return m


class ConditionDialog(QDialog):
    """Add a task to the protocol for this session (the YAML file is not changed)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add condition")
        f = QFormLayout(self)
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. posture_500g_load")
        self.prompt = QLineEdit()
        self.duration = QDoubleSpinBox()
        self.duration.setRange(2, 600)
        self.duration.setValue(30)
        self.duration.setSuffix(" s")
        self.analysis = QComboBox()
        self.analysis.addItems(ANALYSES)
        self.analysis.setCurrentText("tremor_postural")
        self.side = QComboBox()
        self.side.addItems(["", "left", "right"])
        f.addRow("Name", self.name)
        f.addRow("Instruction", self.prompt)
        f.addRow("Duration", self.duration)
        f.addRow("Analysis", self.analysis)
        f.addRow("Side", self.side)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _ok(self):
        if not self.name.text().strip():
            QMessageBox.warning(self, "Condition", "Give the condition a name.")
            return
        self.accept()

    def task(self) -> Task:
        name = "_".join(self.name.text().strip().lower().split())
        return Task(
            name,
            self.prompt.text(),
            self.duration.value(),
            self.analysis.currentText(),
            False,
            self.side.currentText(),
        )


class TrimDialog(QDialog):
    """Seconds to drop from the start and end of an epoch."""

    def __init__(self, length_s: float, current=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Trim epoch")
        f = QFormLayout(self)
        f.addRow(QLabel(f"Epoch length {length_s:.1f} s. At least 2.5 s must remain."))
        self.start = QDoubleSpinBox()
        self.end = QDoubleSpinBox()
        for w, v in (
            (self.start, current[0] if current else 0),
            (self.end, current[1] if current else 0),
        ):
            w.setRange(0, max(0.0, length_s - 2.5))
            w.setSingleStep(0.5)
            w.setSuffix(" s")
            w.setValue(v)
        f.addRow("Drop from start", self.start)
        f.addRow("Drop from end", self.end)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def values(self) -> tuple[float, float]:
        return self.start.value(), self.end.value()
