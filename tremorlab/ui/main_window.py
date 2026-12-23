"""Main window.

Layout: top bar (subject, mode, link status), connection row, then three columns:
conditions list | task header, epoch strip, channel traces, condition table | spectrum,
stat tiles, peak-frequency bars, epoch QC.

Acquisition runs in the reader thread (bytes + timestamps only). Everything else runs on
the GUI timer: drain -> parse/demux -> ring buffers -> recording writer; plots redraw on
a slower timer so rendering cost never backs up the link.
"""

from __future__ import annotations

import copy
import csv
import threading
import time
import webbrowser
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDockWidget,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..analysis import constants as C
from ..analysis.live import epoch_summary
from ..device import config as cfg
from ..device.demux import make_demux
from ..device.ports import demux_for_port, list_ports, reopen_after
from ..record import protocols
from ..record.intraop import IntraopRunner
from ..record.recorder import Recording
from ..record.runner import qc_event
from ..record.session import (
    SessionMeta,
    default_map,
    intraop_config,
    list_sessions,
    load_sensor_map,
    save_sensor_map,
)
from ..record.writer import append_events
from ..sim.scenarios import SCENARIOS
from ..stream.hub import StreamHub
from . import theme
from .channels import ChannelPanel, View
from .dialogs import FREE_RUN
from .intraop import IntraopDialog, IntraopPanel
from .tiles import (
    COLUMNS,
    ChannelTraces,
    ConditionCard,
    PeakBars,
    SpectrumPlot,
    StatTile,
    card,
    label,
    live_spectrum,
    set_chip,
)

DRAIN_INTERVAL_MS = 50
PLOT_INTERVAL_MS = 100
PSD_INTERVAL_MS = 1000
BAUD_CHOICES = (115200, 230400, 460800, 921600)
EXPECTED_NODES = 6
SNR_DB = C.TREMOR_MIN_PEAK_SNR_DB
TABLE_COLS = [
    "Condition",
    "Peak f (Hz)",
    "Δf vs rest",
    "ACC RMS (g)",
    "Gyro RMS (°/s)",
    "Angle (deg)",
    "Dominant axis",
]


def pretty(name: str) -> str:
    return name.replace("_", " ").capitalize()


def mmss(s: float) -> str:
    s = max(0, int(s))
    return f"{s // 60:02d}:{s % 60:02d}"


def button(text: str, slot=None, name: str = "", checkable: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setFocusPolicy(Qt.NoFocus)  # keep Space/M/N for the shortcuts
    if name:
        b.setObjectName(name)
    b.setCheckable(checkable)
    if slot:
        b.clicked.connect(slot)
    return b


class MainWindow(QMainWindow):
    def __init__(
        self,
        sessions="sessions",
        port=None,
        baud=115200,
        simulate=None,
        protocol_dir=None,
        demux=None,
    ):
        super().__init__()
        theme.apply()
        self.setWindowTitle("tremorlab")
        self.resize(1560, 960)
        self.sessions = sessions
        self.baud = baud
        self.protocol_dir = protocol_dir
        self.demux_name = demux
        self.source = None
        self.source_label = ""  # what is actually streaming; stored in the session meta
        self.paused = False
        self.view = View.load(sessions)
        self.hub: StreamHub | None = None
        self.rec: Recording | None = None
        self.sensor_map: dict[str, str] = default_map()
        self.patient = ""
        self.review = None
        self.last_session: Path | None = None

        av = protocols.timed(protocol_dir)
        first = "tremor_battery" if "tremor_battery" in av else av[0]
        self.protocol = protocols.get(first, protocol_dir)
        self.epochs: list[dict] = []  # one per task run, see _new_epoch
        self.buf: dict[int, tuple[list, list]] = {}  # samples of the running epoch
        self.sel_epoch: int | None = None  # index into self.epochs; None = live
        self.sel_node: int | None = None

        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(10, 8, 10, 4)
        v.setSpacing(8)
        v.addLayout(self._build_top(simulate))
        v.addLayout(self._build_connection(port, simulate))
        page = QWidget()
        body = QHBoxLayout(page)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        body.addWidget(self._build_left())
        body.addWidget(self._build_center(), 1)
        body.addWidget(self._build_right())
        self.intraop = IntraopPanel(self)
        self.pages = QStackedWidget()
        self.pages.addWidget(page)
        self.pages.addWidget(self.intraop)
        v.addWidget(self.pages, 1)
        self.setCentralWidget(root)
        self.channels = ChannelPanel(self.view)
        self.channels.changed.connect(self._view_changed)
        self.dock = QDockWidget("Channels", self)
        self.dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetClosable)
        self.dock.setWidget(self.channels)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.dock)
        self.dock.hide()
        self.dock.visibilityChanged.connect(self.b_channels.setChecked)
        self._spec_buttons()
        self.statusBar().showMessage("Idle")

        self.t_drain = QTimer(self, interval=DRAIN_INTERVAL_MS, timeout=self._drain)
        self.t_plot = QTimer(self, interval=PLOT_INTERVAL_MS, timeout=self._plot)
        self.t_psd = QTimer(self, interval=PSD_INTERVAL_MS, timeout=self._live_spectrum)
        QShortcut(QKeySequence("M"), self, activated=self.marker)
        QShortcut(QKeySequence("Space"), self, activated=self._space)
        QShortcut(QKeySequence("N"), self, activated=self.next_task)
        p = self.intraop
        self.intraop_keys = [
            QShortcut(QKeySequence(k), self, activated=lambda s=slot: p.key(s), enabled=False)
            for k, slot in (
                (Qt.Key_Up, lambda: p.step(1)),
                (Qt.Key_Down, lambda: p.step(-1)),
                (Qt.Key_B, p.baseline),
                (Qt.Key_W, p.washout),
                (Qt.Key_E, p.effect_menu),
                (Qt.Key_X, p.reject_trial),
            )
        ]

        self._rebuild_conditions()
        self._refresh_all()

    # ------------------------------------------------------------------ build
    def _build_top(self, simulate):
        h = QHBoxLayout()
        h.setSpacing(8)
        h.addWidget(label("tremorlab", "title"))
        self.chip_subject = label("Subject: -", "chip")
        self.chip_session = label("Session -", "chip")
        h.addWidget(self.chip_subject)
        h.addWidget(self.chip_session)
        h.addSpacing(12)
        self.mode_group = QButtonGroup(self)
        self.b_free = button("Free run", name="pill", checkable=True)
        self.b_task = button("Task protocol", name="pill", checkable=True)
        self.b_intraop = button("Intraop DBS", name="pill", checkable=True)
        self.b_review = button("Review", self.open_review, name="pill")
        self.b_task.setChecked(True)
        for b in (self.b_free, self.b_task, self.b_intraop):
            self.mode_group.addButton(b)
            b.clicked.connect(self._mode_changed)
        for b in (self.b_free, self.b_task, self.b_intraop, self.b_review):
            h.addWidget(b)
        h.addStretch(1)
        self.chip_imus = label(f"0 / {EXPECTED_NODES} IMUs", "chip")
        self.chip_acc = label("ACC - Hz", "chip")
        self.chip_gyro = label("Gyro - Hz", "chip")
        self.chip_sample = label("Sample data", "chipAmber")
        self.chip_sample.setVisible(bool(simulate))
        for w in (self.chip_imus, self.chip_acc, self.chip_gyro, self.chip_sample):
            h.addWidget(w)
        self.b_protocol = button("Start protocol", self.toggle_record, name="primary")
        h.addWidget(self.b_protocol)
        return h

    def _build_connection(self, port, simulate):
        h = QHBoxLayout()
        h.setSpacing(6)
        self.port_box = QComboBox()
        self.port_box.setMinimumWidth(240)
        self.refresh_ports(port)
        self.sim_box = QComboBox()
        self.sim_box.addItem("(hardware)", None)
        for s in sorted(SCENARIOS):
            self.sim_box.addItem(f"sim: {s}", s)
        if simulate:
            self.sim_box.setCurrentIndex(self.sim_box.findData(simulate))
        self.baud_box = QComboBox()
        for b in BAUD_CHOICES:
            self.baud_box.addItem(str(b), b)
        if self.baud_box.findData(self.baud) < 0:
            self.baud_box.addItem(str(self.baud), self.baud)
        self.baud_box.setCurrentIndex(self.baud_box.findData(self.baud))
        self.baud_box.setToolTip("Serial baud. Six nodes at 100 Hz do not fit in 115200.")
        self.b_stream = button("Start stream", self.toggle_stream)
        h.addWidget(label("Port", "muted"))
        h.addWidget(self.port_box)
        h.addWidget(button("↻", lambda: self.refresh_ports(None)))
        h.addWidget(self.sim_box)
        h.addWidget(label("Baud", "muted"))
        h.addWidget(self.baud_box)
        h.addWidget(self.b_stream)
        self.b_channels = button("Channels", lambda on: self.dock.setVisible(on), checkable=True)
        self.b_channels.setToolTip("Choose the sensors, signals, axes and time span to show")
        self.b_pause = button("Pause view", self._set_paused, checkable=True)
        self.b_pause.setToolTip("Freeze the plots. Streaming and recording continue.")
        h.addWidget(self.b_channels)
        h.addWidget(self.b_pause)
        h.addWidget(button("Sensor map…", self.edit_map))
        h.addWidget(button("Configure…", self.configure))
        h.addStretch(1)
        return h

    def _build_left(self):
        w = QWidget()
        w.setFixedWidth(240)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addWidget(label("PROTOCOL", "section"))
        grid = QGridLayout()
        grid.setSpacing(4)
        self.proto_group = QButtonGroup(self)
        names = [n for n in protocols.timed(self.protocol_dir) if n != FREE_RUN]
        for i, name in enumerate(names):
            b = button(pretty(name), name="pill", checkable=True)
            b.setChecked(name == self.protocol.name)
            b.clicked.connect(lambda _=False, n=name: self.select_protocol(n))
            self.proto_group.addButton(b)
            grid.addWidget(b, i // 2, i % 2)
        v.addLayout(grid)
        v.addSpacing(6)
        v.addWidget(label("CONDITIONS", "section"))
        self.cond_box = QWidget()
        self.cond_layout = QVBoxLayout(self.cond_box)
        self.cond_layout.setContentsMargins(0, 0, 0, 0)
        self.cond_layout.setSpacing(5)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.cond_box)
        v.addWidget(scroll, 1)
        self.b_add = button("+ Add condition", self.add_condition, name="ghost")
        v.addWidget(self.b_add)
        self.cond_cards: list[ConditionCard] = []
        return w

    def _build_center(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        head = card(active=True)
        hh = QHBoxLayout(head)
        hh.setContentsMargins(12, 8, 12, 8)
        left = QVBoxLayout()
        left.setSpacing(1)
        self.l_taskno = label("TASK", "section")
        self.l_taskno.setStyleSheet(f"color:{theme.ACCENT}")
        self.l_task = label("Not recording", "task")
        self.l_prompt = label("", "muted")
        self.l_prompt.setWordWrap(True)
        for x in (self.l_taskno, self.l_task, self.l_prompt):
            left.addWidget(x)
        hh.addLayout(left, 1)
        mid = QVBoxLayout()
        self.l_timer = label("00:00 / 00:00", "timer")
        self.l_timer.setAlignment(Qt.AlignRight)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(130)
        mid.addStretch(1)
        mid.addWidget(self.l_timer)
        mid.addWidget(self.progress)
        mid.addStretch(1)
        hh.addLayout(mid)
        self.b_repeat = button("Repeat", self.repeat_task)
        self.b_skip = button("Skip", self.next_task)
        self.b_reject = button("Reject epoch", self.reject_running)
        for b in (self.b_repeat, self.b_skip, self.b_reject):
            b.setToolTip(
                {
                    "Repeat": "Reject this run and restart the task",
                    "Skip": "End this task now and keep its data (N)",
                    "Reject epoch": "Reject this run and move to the next task",
                }[b.text()]
            )
            hh.addWidget(b)
        v.addWidget(head)

        self.epoch_strip = QHBoxLayout()
        self.epoch_strip.setSpacing(3)
        self.epoch_group = QButtonGroup(self)
        self.epoch_group.setExclusive(False)
        self.epoch_buttons: list[QPushButton] = []
        v.addLayout(self.epoch_strip)

        self.empty = label("", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        v.addWidget(self.empty)
        self.traces = ChannelTraces()
        v.addWidget(self.traces, 3)

        tcard = card()
        tv = QVBoxLayout(tcard)
        tv.setContentsMargins(10, 8, 10, 8)
        th = QHBoxLayout()
        self.l_table = label("Condition comparison")
        self.l_table.setStyleSheet("font-weight:600")
        th.addWidget(self.l_table)
        th.addStretch(1)
        th.addWidget(label("Channel", "muted"))
        self.node_box = QComboBox()
        self.node_box.setMinimumWidth(150)
        self.node_box.currentIndexChanged.connect(self._node_changed)
        th.addWidget(self.node_box)
        th.addWidget(button("Export CSV", self.export_csv_dialog))
        th.addWidget(button("Write report", self.write_report, name="primary"))
        tv.addLayout(th)
        self.table = QTableWidget(0, len(TABLE_COLS))
        self.table.setHorizontalHeaderLabels(TABLE_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft)
        self.table.setColumnWidth(0, 230)
        tv.addWidget(self.table)
        v.addWidget(tcard, 2)
        return w

    def _build_right(self):
        w = QWidget()
        w.setFixedWidth(300)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        self.l_selected = label("LIVE", "section")
        v.addWidget(self.l_selected)
        sc = card()
        sv = QVBoxLayout(sc)
        sv.setContentsMargins(8, 6, 8, 6)
        sh = QHBoxLayout()
        sh.addWidget(label("Power spectrum"))
        sh.addStretch(1)
        self.b_spec_acc = button("ACC", lambda: self._set_spec("acc"), "pill", True)
        self.b_spec_gyro = button("Gyro", lambda: self._set_spec("gyro"), "pill", True)
        self.b_spec_gyro.setChecked(True)
        g = QButtonGroup(self)
        g.addButton(self.b_spec_acc)
        g.addButton(self.b_spec_gyro)
        sh.addWidget(self.b_spec_acc)
        sh.addWidget(self.b_spec_gyro)
        sv.addLayout(sh)
        self.spectrum = SpectrumPlot()
        sv.addWidget(self.spectrum)
        v.addWidget(sc)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.t_peak = StatTile("Peak frequency", "Hz")
        self.t_shift = StatTile("Shift vs rest", "Hz")
        self.t_len = StatTile("Epoch length", "s")
        self.t_art = StatTile("Artifact", "%")
        for i, t in enumerate((self.t_peak, self.t_shift, self.t_len, self.t_art)):
            grid.addWidget(t, i // 2, i % 2)
        v.addLayout(grid)
        v.addWidget(label("PEAK FREQUENCY BY CONDITION", "section"))
        bc = card()
        bv = QVBoxLayout(bc)
        bv.setContentsMargins(6, 6, 6, 6)
        self.bars = PeakBars()
        bv.addWidget(self.bars)
        v.addWidget(bc)
        v.addWidget(label("EPOCH QC", "section"))
        qh = QHBoxLayout()
        self.b_accept = button("Accept", lambda: self.qc_selected("accept"), "primary")
        self.b_qreject = button("Reject", lambda: self.qc_selected("reject"))
        self.b_trim = button("Trim", self.trim_selected)
        for b in (self.b_accept, self.b_qreject, self.b_trim):
            qh.addWidget(b)
        qh.addStretch(1)
        v.addLayout(qh)
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("Epoch note…")
        self.note.setFixedHeight(64)
        v.addWidget(self.note)
        self.l_qc = label("", "muted")
        v.addWidget(self.l_qc)
        v.addStretch(1)
        return w

    # ------------------------------------------------------------- protocol
    def select_protocol(self, name: str):
        if self.rec or self.protocol.name == FREE_RUN:
            for b in self.proto_group.buttons():
                b.setChecked(b.text() == pretty(self.protocol.name))
            return
        self.protocol = protocols.get(name, self.protocol_dir)
        self.epochs = []
        self.sel_epoch = None
        self._rebuild_conditions()
        self._refresh_all()

    def _rebuild_conditions(self):
        while self.cond_layout.count():
            it = self.cond_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.cond_cards = []
        for i, t in enumerate(self.protocol.tasks):
            sub = "until stopped" if t.open_ended else f"{t.duration_s:.0f} s"
            sub += "  optional" if t.optional else ""
            c = ConditionCard(i + 1, pretty(t.name), sub)
            c.setToolTip(t.prompt)
            self.cond_layout.addWidget(c)
            self.cond_cards.append(c)
        self.cond_layout.addStretch(1)

    def add_condition(self):
        from .dialogs import ConditionDialog

        if self.rec:
            return
        d = ConditionDialog(self)
        if d.exec():
            self.protocol.tasks.append(d.task())
            self._rebuild_conditions()
            self._refresh_all()

    def _mode_changed(self):
        free = self.b_free.isChecked()
        if self.rec:  # the mode is fixed while a recording runs
            was_free = self.protocol.name == FREE_RUN
            was = self.b_free if was_free else self.b_task
            (self.b_intraop if self.pages.currentIndex() == 1 else was).setChecked(True)
            return
        intraop = self.b_intraop.isChecked()
        self.pages.setCurrentIndex(int(intraop))
        for k in self.intraop_keys:
            k.setEnabled(intraop)
        if intraop:
            self.dock.hide()
        self.b_channels.setEnabled(not intraop)
        self._update_header()
        if intraop:
            return
        if free == (self.protocol.name == FREE_RUN):
            return
        if free:
            self.task_protocol = self.protocol
            self.protocol = protocols.get(FREE_RUN, self.protocol_dir)
        else:
            self.protocol = self.task_protocol
        for b in self.proto_group.buttons():
            b.setEnabled(not free)
        self.epochs = []
        self.sel_epoch = None
        self._rebuild_conditions()
        self._refresh_all()

    # --------------------------------------------------------------- stream
    def refresh_ports(self, prefer):
        self.port_box.clear()
        for p in list_ports():
            self.port_box.addItem(
                f"{p.device}{f'  ({p.receiver})' if p.receiver else ''}", p.device
            )
        if prefer:
            if self.port_box.findData(prefer) < 0:
                self.port_box.addItem(prefer, prefer)
            self.port_box.setCurrentIndex(self.port_box.findData(prefer))

    def toggle_stream(self):
        if self.source is None:
            self.start_stream()
        else:
            self.stop_stream()

    def start_stream(self):
        sim = self.sim_box.currentData()
        try:
            if sim:
                from ..sim.simulator import SimSource

                self.source = SimSource(sim)
                self.source_label = f"sim:{sim}"
            else:
                from ..device.reader import SerialReader

                port = self.port_box.currentData()
                if not port:
                    QMessageBox.warning(
                        self, "Port", "No serial port selected. Pick one or choose a simulator."
                    )
                    return
                self.baud = self.baud_box.currentData()
                self.source = SerialReader(port, self.baud, reopen_after(port))
                self.source_label = port
            demux = self.demux_name or (None if sim else demux_for_port(self.source_label))
            self.hub = StreamHub(make_demux(demux))
            self.source.start()
        except Exception as e:  # serial errors surface here
            self.source = None
            QMessageBox.critical(self, "Stream", f"Could not start: {e}")
            return
        self.chip_sample.setVisible(bool(sim))
        self.b_stream.setText("Stop stream")
        self.t_drain.start()
        self.t_plot.start()
        self.t_psd.start()

    def stop_stream(self):
        if self.rec:
            self.stop_record()
        self.t_drain.stop()
        self.t_plot.stop()
        self.t_psd.stop()
        if self.source:
            self.source.stop()
        self.source = None
        self.b_stream.setText("Start stream")
        self.statusBar().showMessage("Stopped")

    def _drain(self):
        if not self.source or not self.hub:
            return
        samples = self.hub.feed_many(self.source.drain())
        if self.rec:
            events = self.rec.pump(samples)
            if self.rec.meta.intraop is not None:
                self.intraop.feed(events, samples)
            else:
                self._handle_events(events)
            if self.rec.done:
                self.stop_record()
            elif self._timed():  # a free run can be very long
                for s in samples:
                    ts, rows = self.buf.setdefault(s.node, ([], []))
                    ts.append(s.ts_ns)
                    rows.append((*s.acc, *s.gyro, *s.angle))
        if self.source and self.source.error:
            err = self.source.error
            self.stop_stream()
            QMessageBox.critical(self, "Stream", f"Serial error: {err}")

    def _sites(self) -> dict[int, str]:
        nodes = sorted(self.hub.nodes) if self.hub else []
        return {n: self.sensor_map.get(str(n), f"node {n}") for n in nodes}

    def _shown(self) -> list[int]:
        if not self.hub or not self.view.signals:
            return []
        return [n for n in sorted(self.hub.nodes) if self.channels.is_shown(n)]

    def _sync_nodes(self):
        sites = self._sites()
        nodes = list(sites)
        shown = self._shown()
        self.traces.set_layout(shown, {n: sites[n] for n in shown}, self.view, nodes)
        self.traces.setVisible(bool(shown))
        self.empty.setVisible(not shown)
        if not nodes:
            self.empty.setText("No sensors yet. Choose a port or simulator, then Start stream.")
        else:
            self.empty.setText("Nothing selected. Tick a sensor and a signal under Channels.")
        if [self.node_box.itemData(i) for i in range(self.node_box.count())] == nodes and all(
            self.node_box.itemText(k) == f"Ch{k + 1} {sites[n]}" for k, n in enumerate(nodes)
        ):
            return
        self.channels.set_sensors(sites)
        cur = self.sel_node
        self.node_box.blockSignals(True)
        self.node_box.clear()
        for k, n in enumerate(nodes):
            self.node_box.addItem(f"Ch{k + 1} {sites[n]}", n)
        if cur in nodes:
            self.node_box.setCurrentIndex(nodes.index(cur))
        self.node_box.blockSignals(False)
        self.sel_node = self.node_box.currentData()
        self._refresh_all()

    def _view_changed(self):
        self._spec_buttons()
        self._sync_nodes()
        self.view.save(self.sessions)
        self._plot()
        self._refresh_right()
        self._live_spectrum()

    def _spec_buttons(self):
        self.b_spec_acc.setChecked(self.view.psd_source == "acc")
        self.b_spec_gyro.setChecked(self.view.psd_source != "acc")

    def _set_paused(self, on: bool):
        self.paused = on

    def _plot(self):
        if not self.hub:
            return
        self._sync_nodes()
        now = time.monotonic_ns()
        status = self.hub.status(now)
        in_or = self._intraop()
        ranges = {}
        for n in () if in_or else self.traces.rows:
            st = self.hub.nodes.get(n)
            if st is None:
                continue
            if not self.paused:
                ranges[n] = self.traces.update_data(n, *st.ring.last(), now)
            s = status.get(n, {})
            self.traces.set_status(n, s.get("rate_hz", 0.0), s.get("warn", True), s.get("gaps", 0))
        if self.view.same_scale:
            shared = {}
            for r in ranges.values():
                for sig, (lo, hi) in r.items():
                    a, b = shared.get(sig, (lo, hi))
                    shared[sig] = (min(a, lo), max(b, hi))
            ranges = {n: shared for n in ranges}
        for n, r in ranges.items():
            self.traces.set_ranges(n, r)
        ok = sum(1 for s in status.values() if not s["warn"])
        if in_or:
            self.intraop.set_links(self.chip_imus, status)
            self.intraop.tick()
        else:
            set_chip(
                self.chip_imus,
                f"{ok} / {EXPECTED_NODES} IMUs",
                "chipGreen" if ok >= EXPECTED_NODES else "chipRed",
            )
        rates = [s["rate_hz"] for s in status.values()]
        med = f"{np.median(rates):.0f}" if rates else "-"
        self.chip_acc.setText(f"ACC {med} Hz")
        self.chip_gyro.setText(f"Gyro {med} Hz")
        if self.rec:
            self._update_header()
        ps = self.hub.parser.stats
        self.statusBar().showMessage(
            f"bytes {ps.bytes_in}  frames {ps.frames}  checksum fail {ps.checksum_fail}  "
            f"unparsed {ps.skipped}  dropped {self.hub.dropped_frames}"
            + (f"  reconnects {n}" if (n := getattr(self.source, "reopens", 0)) else "")
            + (f"  REC {self.rec.dir}" if self.rec else "")
        )

    # ---------------------------------------------------------------- epochs
    def _new_epoch(self, task_name: str, t0: float):
        idx = self.rec.runner.idx
        task = self.protocol_running.tasks[idx]
        self.buf = {}
        self.epochs.append(
            {
                "task_idx": idx,
                "task": task,
                "t0": t0,
                "t1": None,
                "status": "running",
                "summary": {},
                "data": {},
                "trim": None,
                "note": "",
            }
        )

    def _close_epoch(self, t1: float):
        ep = self.epochs[-1]
        ep["t1"] = t1
        if ep["status"] == "running":
            ep["status"] = "done"
        ep["data"] = {
            n: (np.asarray(ts, dtype=np.int64), np.asarray(rows, dtype=float))
            for n, (ts, rows) in self.buf.items()
        }
        self.buf = {}
        self._summarise(ep)

    def _summarise(self, ep):
        fs = self.hub.nominal_hz if self.hub else 100.0
        ep["summary"] = {}
        for n, (ts, val) in ep["data"].items():
            if ep["trim"] and len(ts):
                t = (ts - ts[0]) / 1e9
                keep = (t >= ep["trim"][0]) & (t <= t[-1] - ep["trim"][1])
                ts, val = ts[keep], val[keep]
            s = epoch_summary(ts, val, fs)
            if s:
                ep["summary"][n] = s

    def _handle_events(self, events):
        if not events:
            return
        for e in events:
            if e.kind == "epoch_qc" and self.epochs and e.data["status"] == "reject":
                self.epochs[-1]["status"] = "rejected"
            elif e.kind == "task_end" and self.epochs and self.epochs[-1]["t1"] is None:
                self._close_epoch(e.t_s)
            elif e.kind == "task_start":
                self._new_epoch(e.task, e.t_s)
        self._refresh_all()

    def _epoch_label(self, i: int) -> str:
        return f"E{i + 1}"

    def _rest_epoch(self, node) -> dict | None:
        """The reference: first accepted rest epoch with a tremor peak on this channel."""
        for ep in self.epochs:
            s = ep["summary"].get(node)
            rest = ep["status"] == "done" and ep["task"].analysis == "tremor_rest"
            if rest and s and np.isfinite(s["peak_hz"]):
                return ep
        return None

    def _rest_peak(self, node) -> float:
        ep = self._rest_epoch(node)
        return ep["summary"][node]["peak_hz"] if ep else float("nan")

    def select_epoch(self, i: int | None):
        self._save_note()
        if i is not None and (i >= len(self.epochs) or self.epochs[i]["status"] == "running"):
            i = None
        self.sel_epoch = i
        self._refresh_all()

    def _node_changed(self):
        self.sel_node = self.node_box.currentData()
        self._refresh_all()

    def _set_spec(self, kind: str):
        box = self.channels.psd_source  # the channel panel owns this setting
        box.setCurrentIndex(box.findData(kind))  # -> _view_changed
        self._spec_buttons()

    # --------------------------------------------------------------- refresh
    def _refresh_all(self):
        self._refresh_conditions()
        self._refresh_epoch_strip()
        self._refresh_table()
        self._refresh_right()
        self._update_header()

    def _refresh_conditions(self):
        status = ["queued"] * len(self.cond_cards)
        for ep in self.epochs:
            if ep["task_idx"] < len(status):
                status[ep["task_idx"]] = ep["status"]
        for c, s in zip(self.cond_cards, status, strict=True):
            c.set_status(s)
        self.b_add.setEnabled(self.rec is None and self.protocol.name != FREE_RUN)

    def _refresh_epoch_strip(self):
        want = len(self.epochs) if self.epochs else len(self.protocol.tasks)
        while len(self.epoch_buttons) > want:
            b = self.epoch_buttons.pop()
            self.epoch_strip.removeWidget(b)
            b.hide()
            b.deleteLater()
        while len(self.epoch_buttons) < want:
            i = len(self.epoch_buttons)
            b = button("", lambda _=False, k=i: self.select_epoch(k), "epoch", True)
            b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            b.setFixedHeight(36)
            self.epoch_strip.addWidget(b, 1)
            self.epoch_buttons.append(b)
        for i, b in enumerate(self.epoch_buttons):
            if self.epochs:
                ep = self.epochs[i]
                name, status = ep["task"].name, ep["status"]
            else:
                name, status = self.protocol.tasks[i].name, "queued"
            b.setText(f"{self._epoch_label(i)}\n{pretty(name)}")
            b.setToolTip(pretty(name))
            b.setChecked(i == self.sel_epoch)
            b.setEnabled(status in ("done", "rejected"))
            if b.property("status") != status:
                b.setProperty("status", status)
                b.style().unpolish(b)
                b.style().polish(b)

    def table_rows(self) -> list[list[str]]:
        n = self.sel_node
        rest = self._rest_peak(n)
        ref = self._rest_epoch(n)
        rows = []

        def f(v, fmt):
            return format(v, fmt) if v is not None and np.isfinite(v) else "-"

        for i, ep in enumerate(self.epochs):
            name = f"{self._epoch_label(i)} {pretty(ep['task'].name)}"
            s = ep["summary"].get(n)
            if ep["status"] == "running":
                rows.append([name + " (recording)"] + ["-"] * 6)
                continue
            if ep["status"] == "rejected":
                name += " (rejected)"
            if not s:
                rows.append([name] + ["-"] * 6)
                continue
            d = round(s["peak_hz"] - rest, 1) + 0.0  # + 0.0 turns -0.0 into 0.0
            shift = "ref" if ep is ref else (f"{d:+.1f}" if np.isfinite(d) else "-")
            rows.append(
                [
                    name,
                    f(s["peak_hz"], ".1f"),
                    shift,
                    f(s["acc_rms_g"], ".3f"),
                    f(s["gyro_rms_dps"], ".1f"),
                    f(s["angle_deg"], ".1f"),
                    s["axis"],
                ]
            )
        return rows

    def _refresh_table(self):
        site = self.node_box.currentText() or "-"
        self.l_table.setText(f"Condition comparison, {site}")
        rows = self.table_rows()
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                it = QTableWidgetItem(text)
                if "(rejected)" in row[0]:
                    it.setForeground(Qt.darkGray)
                self.table.setItem(r, c, it)

    def _refresh_right(self):
        n = self.sel_node
        ep = self.epochs[self.sel_epoch] if self.sel_epoch is not None else None
        labels, values = [], []
        for i, e in enumerate(self.epochs):
            if e["status"] == "running":
                continue
            s = e["summary"].get(n)
            labels.append(self._epoch_label(i))
            ok = s and e["status"] == "done"
            values.append(s["peak_hz"] if ok else float("nan"))
        sel = labels.index(self._epoch_label(self.sel_epoch)) if ep else None
        self.bars.set_data(labels, values, sel)
        for b in (self.b_accept, self.b_qreject, self.b_trim):
            b.setEnabled(ep is not None)
        self.note.setEnabled(ep is not None)
        if ep is None:
            self.l_selected.setText(f"LIVE, LAST {self.view.window_s} S")
            self.l_qc.setText("Select a finished epoch to review it.")
            self.t_shift.set("-")
            self.t_len.set("-")
            self.t_art.set("-")
            self.note.blockSignals(True)
            self.note.setPlainText("")
            self.note.blockSignals(False)
            return
        name = pretty(ep["task"].name).upper()
        self.l_selected.setText(f"SELECTED EPOCH: {self._epoch_label(self.sel_epoch)} {name}")
        trim = f", trimmed {ep['trim'][0]:g} s / {ep['trim'][1]:g} s" if ep["trim"] else ""
        self.l_qc.setText(f"Status: {ep['status']}{trim}")
        if self.note.toPlainText() != ep["note"]:
            self.note.setPlainText(ep["note"])
        s = ep["summary"].get(n)
        if not s:
            self.spectrum.set_psd(None, None)
            for t in (self.t_peak, self.t_shift, self.t_len, self.t_art):
                t.set("-")
            return
        self.spectrum.set_psd(*s["psd_acc" if self.view.psd_source == "acc" else "psd_gyro"])
        d = round(s["peak_hz"] - self._rest_peak(n), 1) + 0.0
        self.t_peak.set(f"{s['peak_hz']:.1f}" if np.isfinite(s["peak_hz"]) else "-")
        self.t_shift.set(f"{d:+.1f}" if np.isfinite(d) else "-")
        self.t_len.set(f"{s['length_s']:.1f}")
        self.t_art.set(f"{s['artifact_pct']:.0f}")

    def _live_spectrum(self):
        """Once a second: peak of the last seconds for every shown sensor (row labels), and
        the spectrum of the selected channel while no finished epoch is selected."""
        if self._intraop():
            self.intraop.tick_live()
            return
        if not self.hub or self.paused:
            return
        start = time.monotonic_ns() - int(self.view.window_s * 1e9)
        unit = "g" if self.view.psd_source == "acc" else "°/s"
        nodes = set(self._shown()) | ({self.sel_node} if self.sel_node in self.hub.nodes else set())
        for n in nodes:
            ts, val = self.hub.nodes[n].ring.last()
            m = ts >= start
            res = live_spectrum(ts[m], val[m][:, COLUMNS[self.view.psd_source]].astype(float))
            pk = res[2] if res else None
            there = bool(res) and np.isfinite(pk["freq"]) and pk["snr_db"] >= SNR_DB
            self.traces.set_live(n, f"{pk['freq']:.1f} Hz  {res[3]:.3g} {unit}" if there else "")
            if n == self.sel_node and self.sel_epoch is None:
                self.spectrum.set_psd(*(res[:2] if res else (None, None)))
                self.t_peak.set(f"{pk['freq']:.1f}" if there else "-")

    def _intraop(self) -> bool:
        return self.b_intraop.isChecked()

    def _update_header(self):
        recording = self.rec is not None
        if self._intraop():
            self.b_protocol.setText("Stop session" if recording else "Start intraop session")
            return
        free = self.b_free.isChecked()
        timed = self._timed()
        for b in (self.b_repeat, self.b_skip, self.b_reject):
            b.setEnabled(timed)
        start = "Record free run" if free else "Start protocol"
        stop = "Stop recording" if free else "Stop protocol"
        self.b_protocol.setText(stop if recording else start)
        self.progress.setVisible(not (recording and not timed))
        if not recording:
            saved = f"Saved: {self.last_session}" if self.last_session else ""
            self.l_taskno.setText("FREE RUN" if free else self.protocol.name.upper())
            if free:
                self.l_task.setText("Ready" if not self.epochs else "Free run finished")
                self.l_prompt.setText(saved or "Records without timed tasks until you stop it.")
            else:
                n, tot = len(self.protocol.tasks), self.protocol.total_s
                self.l_task.setText("Ready" if not self.epochs else "Protocol finished")
                self.l_prompt.setText(saved or f"{n} conditions, {mmss(tot)} in total.")
            self.l_timer.setText("00:00 / 00:00")
            self.progress.setValue(0)
            return
        r = self.rec.runner
        t = r.current
        if t is None:
            return
        if t.open_ended:
            markers = sum(e.kind == "marker" for e in r.events)
            self.l_taskno.setText("FREE RUN")
            self.l_task.setText("Recording")
            self.l_prompt.setText(f"{t.prompt}  Markers: {markers}")
            self.l_timer.setText(mmss(r.elapsed()))
            return
        side = f", {t.side} side" if t.side else ""
        self.l_taskno.setText(f"TASK {r.idx + 1} OF {len(r.protocol.tasks)}")
        self.l_task.setText(pretty(t.name) + side)
        self.l_prompt.setText(t.prompt)
        el = t.duration_s - r.remaining()
        self.l_timer.setText(f"{mmss(el)} / {mmss(t.duration_s)}")
        self.progress.setValue(int(100 * el / t.duration_s) if t.duration_s else 100)

    # --------------------------------------------------------------- dialogs
    def edit_map(self):
        from .dialogs import SensorMapDialog

        nodes = sorted(self.hub.nodes) if self.hub and self.hub.nodes else [1, 2, 3, 4, 5, 6]
        d = SensorMapDialog(nodes, self.sensor_map, self)
        if d.exec():
            self.sensor_map = d.mapping()
            if self.patient:
                save_sensor_map(Path(self.sessions), self.patient, self.sensor_map)
            self._sync_nodes()

    def configure(self):
        from .dialogs import ConfigDialog

        if not self.source:
            QMessageBox.information(self, "Configure", "Start the stream first.")
            return
        nodes = sorted(self.hub.nodes) if self.hub else []
        d = ConfigDialog(nodes, self)
        if not d.exec() or not d.action:
            return
        node = d.node.currentData()
        addr = d.addressing.currentText()
        w = self.source.write
        rate, mask, action = d.rate.currentData(), d.mask(), d.action
        jobs = {
            "rate": lambda: cfg.set_rate(w, rate, node, addr),
            "content": lambda: cfg.set_content(w, mask, node, addr),
            "zero": lambda: cfg.zero_accel(w, node, addr),
            "mag_start": lambda: cfg.mag_calibration_start(w, node, addr),
            "mag_end": lambda: cfg.mag_calibration_end(w, node, addr),
        }

        # The command sequences sleep between writes (3 s for accel zeroing). Run them off
        # the GUI thread so the drain timer keeps emptying the serial queue meanwhile.
        def work():
            try:
                jobs[action]()
            except Exception as e:
                self._cfg_error = str(e)

        self._cfg_error = None
        self._cfg_thread = threading.Thread(target=work, name="config", daemon=True)
        self._cfg_thread.start()
        self.statusBar().showMessage(f"Sending {action} command...")
        self._cfg_poll(action, node, rate)

    def _cfg_poll(self, action, node, rate):
        if self._cfg_thread.is_alive():
            QTimer.singleShot(100, lambda: self._cfg_poll(action, node, rate))
            return
        if self._cfg_error:
            QMessageBox.critical(self, "Configure", self._cfg_error)
            return
        self.statusBar().showMessage(f"{action} command sent", 3000)
        if action == "rate":
            QTimer.singleShot(3000, lambda: self._verify_rate(node, rate))
        elif action == "mag_start":
            QMessageBox.information(
                self,
                "Magnetometer",
                "Rotate the sensor slowly through all orientations, then choose 'End mag cal'.",
            )

    def _verify_rate(self, node, target):
        rates = self.hub.rates() if self.hub else {}
        check = {n: r for n, r in rates.items() if node is None or n == node}
        bad = {n: round(r, 1) for n, r in check.items() if not cfg.verify_rate(r, target)}
        shown = {n: round(r, 1) for n, r in check.items()}
        msg = f"Observed rates {shown}; target {target} Hz."
        if bad:
            QMessageBox.warning(self, "Rate not confirmed", msg + f"\nNot confirmed for: {bad}")
        else:
            self.statusBar().showMessage("Rate confirmed. " + msg, 5000)

    # ------------------------------------------------------------- recording
    def toggle_record(self):
        if self._intraop():
            self.toggle_intraop()
        elif self.rec:
            self.stop_record()
        else:
            self.start_record(free_run=self.b_free.isChecked())

    def toggle_intraop(self):
        if self.rec:
            ask = "Close this intraoperative session? It cannot be continued afterwards."
            if QMessageBox.question(self, "Intraop", ask) == QMessageBox.Yes:
                self.stop_record()
            return
        rates = {n: s["rate_hz"] for n, s in self.hub.status().items()} if self.hub else {}
        if not self.source or not rates:
            QMessageBox.information(self, "Intraop", "Start the stream first: no sensor data yet.")
            return
        d = IntraopDialog(rates, self, self.protocol_dir, self.patient)
        if d.exec():
            self.begin_intraop(d.values())

    def begin_intraop(self, v: dict):
        """v: the values of ``IntraopDialog``. The patient's saved sensor map is not touched."""
        battery = protocols.get(v["battery"], self.protocol_dir)
        runner = IntraopRunner(battery, v["side"], v["target"])
        meta = SessionMeta(
            v["patient"],
            battery.name,
            v.get("medication", "NA"),
            notes=v.get("notes", ""),
            sensor_map=v["sensor_map"],
            demux=self.hub.demux.name,
            port=self.source_label,
            intraop=intraop_config(battery, v["side"], v["target"]),
        )
        self._start_session(meta)
        self.rec = Recording(self.sessions, meta, runner.protocol, hub=self.hub, runner=runner)
        self.intraop.start(runner, v["sensor_map"])
        self._update_header()

    def _start_session(self, meta: SessionMeta):
        self.patient = meta.patient
        n_prev = sum(1 for p in list_sessions(self.sessions) if p.parent.name == self.patient)
        self.chip_subject.setText(f"Subject: {self.patient}")
        self.chip_session.setText(f"Session {n_prev + 1}")
        self.epochs = []
        self.sel_epoch = None
        self.last_session = None

    def start_free_run(self):
        self.b_free.setChecked(True)
        self._mode_changed()
        self.start_record(free_run=True)

    def start_record(self, free_run=False):
        from .dialogs import SessionWizard

        if not self.source:
            QMessageBox.information(self, "Record", "Start the stream first.")
            return
        sensors = {
            n: (self.sensor_map.get(str(n), f"node {n}"), self.channels.is_shown(n))
            for n in self.hub.nodes
        }
        if free_run and not sensors:
            QMessageBox.information(self, "Free run", "No sensor data yet.")
            return
        d = SessionWizard(self, self.protocol_dir, self.patient, free_run, sensors)
        if not free_run:
            d.protocol.clear()
            d.protocol.addItem(self.protocol.name)  # chosen in the PROTOCOL panel
            d.protocol.setEnabled(False)
        if not d.exec():
            return
        self.begin_recording(d.values())

    def begin_recording(self, v: dict):
        """v: patient, medication, dbs, dbs_settings, notes, skip_optional, recorded_nodes.

        Records ``self.protocol``: the one picked under PROTOCOL, or free run in that mode."""
        proto = copy.deepcopy(self.protocol)
        if v.get("skip_optional"):
            proto = proto.without_optional()
            self.protocol = copy.deepcopy(proto)
            self._rebuild_conditions()
        self.patient = v["patient"]
        saved = load_sensor_map(Path(self.sessions), self.patient)
        if saved:
            self.sensor_map = saved
        nodes = sorted(self.hub.nodes)
        smap = {str(n): self.sensor_map.get(str(n), f"node {n}") for n in nodes} or self.sensor_map
        save_sensor_map(Path(self.sessions), self.patient, smap)
        meta = SessionMeta(
            self.patient,
            proto.name,
            v.get("medication", "NA"),
            v.get("dbs", "NA"),
            v.get("dbs_settings", ""),
            v.get("notes", ""),
            smap,
            self.hub.demux.name,
            self.source_label,
            recorded_nodes=v.get("recorded_nodes"),
        )
        self._start_session(meta)
        self.protocol_running = proto
        self.rec = Recording(self.sessions, meta, proto, hub=self.hub)
        self._handle_events(self.rec.runner.events)

    def stop_record(self):
        if not self.rec:
            return
        self._save_note()
        stop_events = [e for e in self.rec.runner.events if e.kind == "task_end"]
        n_before = len(stop_events)
        rec = self.rec
        path = rec.close()
        ends = [e for e in rec.runner.events if e.kind == "task_end"]
        if len(ends) > n_before and self.epochs and self.epochs[-1]["t1"] is None:
            self._close_epoch(ends[-1].t_s)  # stopped mid-task: keep what was recorded
        self.rec = None
        self.last_session = path
        if rec.meta.intraop is not None:
            self.intraop.stopped()
        self._refresh_all()

    def _space(self):
        if self._intraop():
            self.intraop.key(self.intraop.toggle_trial)
        else:
            self.marker()

    def marker(self):
        if self.rec:
            self.rec.marker("key")
            self.statusBar().showMessage("Marker", 1000)

    def _timed(self) -> bool:
        """A timed task is running. N, Skip, Repeat and Reject must not end a free run."""
        current = self.rec.runner.current if self.rec else None  # None: intraop, between trials
        return current is not None and self.rec.meta.intraop is None and not current.open_ended

    def next_task(self):
        if self._timed():
            self._handle_events(self.rec.next_task())
            if self.rec.done:
                self.stop_record()

    def repeat_task(self):
        if self._timed():
            self._handle_events(self.rec.reject_task(repeat=True))

    def reject_running(self):
        if self._timed():
            self._handle_events(self.rec.reject_task(repeat=False))
            if self.rec.done:
                self.stop_record()

    # -------------------------------------------------------------------- QC
    def _write_qc(self, ep):
        t1 = ep["t1"] if ep["t1"] is not None else ep["t0"]
        trim = [ep["t0"] + ep["trim"][0], t1 - ep["trim"][1]] if ep["trim"] else None
        status = "reject" if ep["status"] == "rejected" else "accept"
        if self.rec:
            ev = qc_event(
                self.rec.runner.elapsed(), ep["task"].name, ep["t0"], status, trim, ep["note"]
            )
            self.rec.add_event(ev)
        elif self.last_session:
            ev = qc_event(t1, ep["task"].name, ep["t0"], status, trim, ep["note"])
            append_events(self.last_session, [ev])

    def _save_note(self):
        if self.sel_epoch is None or self.sel_epoch >= len(self.epochs):
            return
        ep = self.epochs[self.sel_epoch]
        text = self.note.toPlainText()
        if text != ep["note"]:
            ep["note"] = text
            self._write_qc(ep)

    def qc_selected(self, status: str):
        if self.sel_epoch is None:
            return
        ep = self.epochs[self.sel_epoch]
        ep["note"] = self.note.toPlainText()
        ep["status"] = "rejected" if status == "reject" else "done"
        self._write_qc(ep)
        self._refresh_all()

    def trim_selected(self):
        from .dialogs import TrimDialog

        if self.sel_epoch is None:
            return
        ep = self.epochs[self.sel_epoch]
        length = (ep["t1"] or ep["t0"]) - ep["t0"]
        d = TrimDialog(length, ep["trim"], self)
        if d.exec() == QDialog.Accepted:
            self.apply_trim(self.sel_epoch, *d.values())

    def apply_trim(self, i: int, start_s: float, end_s: float):
        ep = self.epochs[i]
        ep["trim"] = (start_s, end_s) if (start_s or end_s) else None
        ep["note"] = self.note.toPlainText() if i == self.sel_epoch else ep["note"]
        self._summarise(ep)
        self._write_qc(ep)
        self._refresh_all()

    # ---------------------------------------------------------------- output
    def export_csv(self, path: str | Path) -> Path:
        path = Path(path)
        with open(path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["channel"] + TABLE_COLS)
            site = self.node_box.currentText()
            for row in self.table_rows():
                w.writerow([site] + row)
        return path

    def export_csv_dialog(self):
        base = self.last_session or (self.rec.dir if self.rec else Path(self.sessions))
        name, _ = QFileDialog.getSaveFileName(
            self, "Export CSV", str(Path(base) / "condition_comparison.csv"), "CSV (*.csv)"
        )
        if name:
            self.export_csv(name)

    def write_report(self):
        if self.rec:
            QMessageBox.information(self, "Report", "Stop the recording first.")
            return
        if not self.last_session:
            QMessageBox.information(self, "Report", "Record a session first, or use Review.")
            return
        from ..analysis.pipeline import analyze_session, write_outputs

        self._save_note()
        paths = write_outputs(analyze_session(self.last_session))
        webbrowser.open(Path(paths["report"]).resolve().as_uri())

    def open_review(self):
        from .review import ReviewWindow

        self.review = ReviewWindow(self.sessions, self.last_session)
        self.review.show()

    def closeEvent(self, e):
        self.stop_stream()
        super().closeEvent(e)
