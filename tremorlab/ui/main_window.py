"""Main window: six live tiles, PSD panel, protocol panel, stream/record/marker controls.

Acquisition runs in the reader thread (bytes + timestamps only). Everything else runs on
the GUI timer: drain -> parse/demux -> ring buffers -> recording writer; plots redraw on
a slower timer so rendering cost never backs up the link.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..device import config as cfg
from ..device.demux import make_demux
from ..device.ports import demux_for_port, list_ports, reopen_after
from ..record import protocols
from ..record.recorder import Recording
from ..record.session import SessionMeta, default_map, load_sensor_map, save_sensor_map
from ..sim.scenarios import SCENARIOS
from ..stream.hub import StreamHub
from .tiles import WINDOW_S, PsdPanel, SensorTile

DRAIN_INTERVAL_MS = 50
PLOT_INTERVAL_MS = 100
PSD_INTERVAL_MS = 1000
BAUD_CHOICES = (115200, 230400, 460800, 921600)


class ProtocolPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        self.task = QLabel("Not recording")
        self.task.setStyleSheet("font-size:16px;font-weight:bold")
        self.prompt = QLabel()
        self.prompt.setWordWrap(True)
        self.prompt.setStyleSheet("font-size:15px")
        self.countdown = QLabel()
        self.countdown.setStyleSheet("font-size:28px")
        self.progress = QProgressBar()
        self.clock = QLabel()
        self.hint = QLabel("M / Space: marker    N: next task")
        self.hint.setStyleSheet("color:#666")
        for w in (self.task, self.prompt, self.countdown, self.progress, self.clock, self.hint):
            v.addWidget(w)
        v.addStretch(1)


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
        self.setWindowTitle("tremorlab")
        self.resize(1500, 950)
        self.sessions = sessions
        self.baud = baud
        self.protocol_dir = protocol_dir
        self.demux_name = demux
        self.source = None
        self.source_label = ""  # what is actually streaming; stored in the session meta
        self.hub: StreamHub | None = None
        self.rec: Recording | None = None
        self.sensor_map: dict[str, str] = default_map()
        self.patient = ""
        self.tiles: dict[int, SensorTile] = {}
        self.review = None

        self._build_toolbar(port, simulate)
        central = QSplitter()
        self.grid_w = QWidget()
        self.grid = QGridLayout(self.grid_w)
        self.grid.setSpacing(4)
        side = QSplitter(Qt.Vertical)
        self.psd = PsdPanel()
        self.proto = ProtocolPanel()
        side.addWidget(self.proto)
        side.addWidget(self.psd)
        central.addWidget(self.grid_w)
        central.addWidget(side)
        central.setStretchFactor(0, 3)
        central.setStretchFactor(1, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Idle")

        self.t_drain = QTimer(self, interval=DRAIN_INTERVAL_MS, timeout=self._drain)
        self.t_plot = QTimer(self, interval=PLOT_INTERVAL_MS, timeout=self._plot)
        self.t_psd = QTimer(self, interval=PSD_INTERVAL_MS, timeout=self._psd)
        for key in ("M", "Space"):
            QShortcut(QKeySequence(key), self, activated=self.marker)
        QShortcut(QKeySequence("N"), self, activated=self.next_task)

    # ---------------------------------------------------------------- toolbar
    def _build_toolbar(self, port, simulate):
        tb = QToolBar("main")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.port_box = QComboBox()
        self.port_box.setMinimumWidth(260)
        self.refresh_ports(port)
        self.sim_box = QComboBox()
        self.sim_box.addItem("(hardware)", None)
        for s in sorted(SCENARIOS):
            self.sim_box.addItem(f"sim: {s}", s)
        if simulate:
            self.sim_box.setCurrentIndex(self.sim_box.findData(simulate))
        tb.addWidget(QLabel(" Port "))
        tb.addWidget(self.port_box)
        a = QAction("↻", self, triggered=lambda: self.refresh_ports(None))
        tb.addAction(a)
        tb.addWidget(self.sim_box)
        self.baud_box = QComboBox()
        for b in BAUD_CHOICES:
            self.baud_box.addItem(str(b), b)
        if self.baud_box.findData(self.baud) < 0:
            self.baud_box.addItem(str(self.baud), self.baud)
        self.baud_box.setCurrentIndex(self.baud_box.findData(self.baud))
        self.baud_box.setToolTip("Serial baud. Six nodes at 100 Hz do not fit in 115200.")
        tb.addWidget(QLabel(" Baud "))
        tb.addWidget(self.baud_box)
        tb.addSeparator()
        self.a_stream = QAction("Start stream", self, triggered=self.toggle_stream)
        self.a_map = QAction("Sensor map…", self, triggered=self.edit_map)
        self.a_cfg = QAction("Configure…", self, triggered=self.configure)
        self.a_rec = QAction("Record…", self, triggered=self.toggle_record)
        self.a_marker = QAction("Marker", self, triggered=self.marker)
        self.a_next = QAction("Next task", self, triggered=self.next_task)
        self.a_review = QAction("Review…", self, triggered=self.open_review)
        for a in (
            self.a_stream,
            self.a_map,
            self.a_cfg,
            self.a_rec,
            self.a_marker,
            self.a_next,
            self.a_review,
        ):
            tb.addAction(a)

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

    # ---------------------------------------------------------------- stream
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
        self.a_stream.setText("Stop stream")
        self.t_drain.start()
        self.t_plot.start()
        self.t_psd.start()
        self.statusBar().showMessage(
            f"Streaming from {sim and 'simulator ' + sim or self.port_box.currentData()}"
        )

    def stop_stream(self):
        if self.rec:
            self.stop_record()
        self.t_drain.stop()
        self.t_plot.stop()
        self.t_psd.stop()
        if self.source:
            self.source.stop()
        self.source = None
        self.a_stream.setText("Start stream")
        self.statusBar().showMessage("Stopped")

    def _drain(self):
        if not self.source or not self.hub:
            return
        samples = self.hub.feed_many(self.source.drain())
        if self.rec:
            ev = self.rec.pump(samples)
            if self.rec.done:
                self.stop_record()
            elif ev:
                self._update_protocol()
        if self.source.error:
            err = self.source.error
            self.stop_stream()
            QMessageBox.critical(self, "Stream", f"Serial error: {err}")

    def _ensure_tiles(self):
        for n in sorted(self.hub.nodes):
            if n not in self.tiles:
                t = SensorTile(n, self.sensor_map.get(str(n), f"node {n}"))
                k = len(self.tiles)
                self.grid.addWidget(t, k // 2, k % 2)
                self.tiles[n] = t

    def _plot(self):
        if not self.hub:
            return
        self._ensure_tiles()
        now = time.monotonic_ns()
        status = self.hub.status(now)
        k = int(WINDOW_S * self.hub.nominal_hz)
        for n, tile in self.tiles.items():
            st = self.hub.nodes.get(n)
            if st is None:
                continue
            ts, val = st.ring.last(k)
            tile.update_data(ts, val, now)
            s = status.get(n, {})
            tile.set_status(s.get("rate_hz", 0.0), s.get("warn", True), s.get("gaps", 0))
        if self.rec:
            self._update_protocol()
        ps = self.hub.parser.stats
        self.statusBar().showMessage(
            f"bytes {ps.bytes_in}  frames {ps.frames}  checksum fail {ps.checksum_fail}  "
            f"unparsed {ps.skipped}  dropped {self.hub.dropped_frames}"
            + (f"  reconnects {n}" if (n := getattr(self.source, "reopens", 0)) else "")
            + (f"  REC {self.rec.dir}" if self.rec else "")
        )

    def _psd(self):
        if not self.hub:
            return
        k = int(WINDOW_S * self.hub.nominal_hz)
        data = {}
        for n, st in self.hub.nodes.items():
            _, val = st.ring.last(k)
            data[n] = (self.sensor_map.get(str(n), f"node {n}"), val[:, 3:6].astype(float))
        self.psd.update_psd(data)

    # ---------------------------------------------------------------- dialogs
    def edit_map(self):
        from .dialogs import SensorMapDialog

        nodes = sorted(self.hub.nodes) if self.hub and self.hub.nodes else [1, 2, 3, 4, 5, 6]
        d = SensorMapDialog(nodes, self.sensor_map, self)
        if d.exec():
            self.sensor_map = d.mapping()
            for n, t in self.tiles.items():
                t.set_site(self.sensor_map.get(str(n), f"node {n}"))
            if self.patient:
                save_sensor_map(Path(self.sessions), self.patient, self.sensor_map)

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
        msg = (
            f"Observed rates { ({n: round(r, 1) for n, r in check.items()}) }; target {target} Hz."
        )
        if bad:
            QMessageBox.warning(
                self, "Rate not confirmed", msg + "\nNot confirmed for: " + str(bad)
            )
        else:
            self.statusBar().showMessage("Rate confirmed. " + msg, 5000)

    # ---------------------------------------------------------------- recording
    def toggle_record(self):
        if self.rec:
            self.stop_record()
        else:
            self.start_record()

    def start_record(self):
        from .dialogs import SessionWizard

        if not self.source:
            QMessageBox.information(self, "Record", "Start the stream first.")
            return
        d = SessionWizard(self, self.protocol_dir, self.patient)
        if not d.exec():
            return
        v = d.values()
        proto = protocols.get(v["protocol"], self.protocol_dir)
        if v["skip_optional"]:
            proto = proto.without_optional()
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
            v["medication"],
            v["dbs"],
            v["dbs_settings"],
            v["notes"],
            smap,
            self.hub.demux.name,
            self.source_label,
        )
        self.rec = Recording(self.sessions, meta, proto, hub=self.hub)
        self.a_rec.setText("Stop record")
        self._update_protocol()

    def stop_record(self):
        if not self.rec:
            return
        path = self.rec.close()
        self.rec = None
        self.a_rec.setText("Record…")
        self.proto.task.setText("Not recording")
        self.proto.prompt.setText(f"Saved: {path}")
        self.proto.countdown.setText("")
        self.last_session = path

    def marker(self):
        if self.rec:
            self.rec.marker("key")
            self.statusBar().showMessage("Marker", 1000)

    def next_task(self):
        if self.rec:
            self.rec.next_task()
            if self.rec.done:
                self.stop_record()
            else:
                self._update_protocol()

    def _update_protocol(self):
        r = self.rec.runner
        t = r.current
        if t is None:
            return
        i = r.idx + 1
        self.proto.task.setText(f"Task {i}/{len(r.protocol.tasks)}: {t.name}")
        self.proto.prompt.setText(t.prompt)
        rem = r.remaining()
        self.proto.countdown.setText(f"{rem:4.0f} s")
        self.proto.progress.setValue(int(100 * (1 - rem / t.duration_s)) if t.duration_s else 100)
        self.proto.clock.setText(f"Session {r.elapsed():.0f} s of {r.protocol.total_s:.0f} s")

    def open_review(self):
        from .review import ReviewWindow

        self.review = ReviewWindow(self.sessions, getattr(self, "last_session", None))
        self.review.show()

    def closeEvent(self, e):
        self.stop_stream()
        super().closeEvent(e)
