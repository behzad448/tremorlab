"""Review window: browse sessions, traces and PSD per task x sensor, run analysis, write report."""

from __future__ import annotations

import webbrowser
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..analysis.preprocess import sensor_arrays, slice_arrays
from ..analysis.report import SERIES
from ..analysis.tremor import timecourse_metrics, tremor_metrics, tremor_timecourse
from ..record.session import list_sessions
from ..record.writer import read_session, sensor_frame
from .tiles import PENS

MIN_REGION_S = 2.0


class ReviewWindow(QMainWindow):
    def __init__(self, sessions_root: str, open_dir: Path | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("tremorlab review")
        self.resize(1200, 800)
        self.root = sessions_root
        self.df = None
        self.meta = {}
        self.dir: Path | None = None
        self.result = None

        left = QWidget()
        lv = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(
            lambda it, _prev: self._open(it.data(Qt.UserRole) if it else "")
        )
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        lv.addWidget(QLabel("Sessions"))
        lv.addWidget(self.list, 1)
        lv.addWidget(refresh)

        right = QWidget()
        rv = QVBoxLayout(right)
        top = QHBoxLayout()
        self.info = QLabel()
        self.task = QComboBox()
        self.sensor = QComboBox()
        self.task.currentTextChanged.connect(self._draw)
        self.sensor.currentIndexChanged.connect(self._draw)
        self.btn_analyze = QPushButton("Run analysis")
        self.btn_analyze.clicked.connect(self.run_analysis)
        self.btn_report = QPushButton("Write report + open")
        self.btn_report.clicked.connect(self.write_report)
        self.btn_whole = QPushButton("Whole task")
        self.btn_whole.setToolTip("Reset the selected time range to the whole task")
        self.btn_whole.clicked.connect(self.select_all)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        for w in (
            QLabel("Task"),
            self.task,
            QLabel("Sensor"),
            self.sensor,
            self.btn_whole,
            self.btn_analyze,
            self.btn_report,
        ):
            top.addWidget(w)
        top.addStretch(1)
        rv.addWidget(self.info)
        rv.addLayout(top)
        rv.addWidget(self.summary)
        self.trace_acc = pg.PlotWidget()
        self.trace_acc.setLabel("left", "acc g")
        self.trace_gyro = pg.PlotWidget()
        self.trace_gyro.setLabel("left", "gyro °/s")
        self.trace_gyro.setXLink(self.trace_acc)
        self.trace_rms = pg.PlotWidget()
        self.trace_rms.setLabel("left", "tremor °/s")
        self.trace_rms.setLabel("bottom", "session time (s); drag the shaded edges to select")
        self.trace_rms.setXLink(self.trace_acc)
        for w in (self.trace_acc, self.trace_gyro, self.trace_rms):
            w.getAxis("left").setWidth(52)
            w.getAxis("left").enableAutoSIPrefix(False)
            w.setDownsampling(auto=True, mode="peak")
            w.setClipToView(True)
        self.region = pg.LinearRegionItem(brush=(37, 125, 224, 35))
        self.region.sigRegionChangeFinished.connect(self._summarise)
        self.arr = None
        self.psd = pg.PlotWidget()
        self.psd.setLogMode(y=True)
        self.psd.setLabel("bottom", "Hz")
        self.psd.setXRange(0, 20)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["task", "site", "metric", "value", "unit", "analysis"]
        )
        split = QSplitter(Qt.Vertical)
        for w in (self.trace_acc, self.trace_gyro, self.trace_rms, self.psd, self.table):
            split.addWidget(w)
        rv.addWidget(split, 1)

        s = QSplitter()
        s.addWidget(left)
        s.addWidget(right)
        s.setStretchFactor(1, 4)
        self.setCentralWidget(s)
        self.refresh()
        # Select in the list instead of opening directly: an unselected list picks its first
        # row when it gets focus, which would reopen a session and reset the view.
        rows = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        if rows:
            self.list.setCurrentRow(rows.index(str(open_dir)) if str(open_dir) in rows else 0)

    def refresh(self):
        self.list.clear()
        for p in reversed(list_sessions(self.root)):
            it = QListWidgetItem(f"{p.parent.name}  {p.name}")
            it.setData(Qt.UserRole, str(p))
            it.setToolTip(str(p))
            self.list.addItem(it)

    def _open(self, path: str):
        if not path:
            return
        self.dir = Path(path)
        try:
            self.df, self.meta, self.events = read_session(self.dir)
        except Exception as e:  # one damaged session must not block the others
            self.df = self.arr = self.result = None
            self.info.setText(f"Could not open {self.dir}: {e}")
            return
        self.result = None
        self.info.setText(
            f"{self.meta.get('patient')}  {self.meta.get('protocol')}"
            f"  med {self.meta.get('medication')}"
            f"  DBS {self.meta.get('dbs')}  {self.meta.get('started')}  rows {len(self.df)}"
        )
        self.task.blockSignals(True)
        self.sensor.blockSignals(True)
        self.task.clear()
        self.task.addItems([t for t in self.df["task"].unique() if t])
        self.sensor.clear()
        for sid, g in self.df.groupby("sensor_id"):
            self.sensor.addItem(f"{sid}: {g['site'].iloc[0]}", int(sid))
        self.task.blockSignals(False)
        self.sensor.blockSignals(False)
        self.table.setRowCount(0)
        self._draw()

    def _draw(self, *_):
        if self.df is None or self.sensor.currentData() is None:
            return
        g = sensor_frame(self.df, self.sensor.currentData(), self.task.currentText() or None)
        for w in (self.trace_acc, self.trace_gyro, self.trace_rms, self.psd):
            w.clear()
        self.arr = None
        self.summary.setText("Too little data for this task and sensor.")
        if len(g) < 10:
            return
        arr = self.arr = sensor_arrays(g, self._fs())
        t = arr["t"]
        for k in range(3):
            self.trace_acc.plot(t, arr["acc"][:, k], pen=PENS[k])
            self.trace_gyro.plot(t, arr["gyro"][:, k], pen=PENS[k])
        for e in self.events:
            if e["kind"] == "marker" and t[0] <= e["t_s"] <= t[-1]:
                self.trace_gyro.addItem(pg.InfiniteLine(e["t_s"], pen=pg.mkPen("r")))
        tc = tremor_timecourse(arr, self._fs())
        self.trace_rms.plot(tc["t"], tc["rms"], pen=pg.mkPen(SERIES[0], width=2), connect="finite")
        if np.isfinite(tc["rms"]).any():  # from zero, so a steady tremor looks steady
            self.trace_rms.setYRange(0, max(1.0, 1.1 * float(np.nanmax(tc["rms"]))))
        self.trace_gyro.addItem(self.region)
        self.select_all()

    def _fs(self) -> float:
        return float(self.meta.get("nominal_hz", 100.0))

    def select_all(self):
        if self.arr is None:
            return
        self.region.blockSignals(True)
        self.region.setBounds((self.arr["t"][0], self.arr["t"][-1]))
        self.region.setRegion((self.arr["t"][0], self.arr["t"][-1]))
        self.region.blockSignals(False)
        self._summarise()

    def _summarise(self, *_):
        """Spectrum and tremor numbers of the selected time range."""
        if self.arr is None:
            return
        t0, t1 = self.region.getRegion()
        a = slice_arrays(self.arr, t0, t1)
        self.psd.clear()
        if t1 - t0 < MIN_REGION_S or len(a["t"]) < MIN_REGION_S * self._fs() * 0.9:
            self.summary.setText(f"Select at least {MIN_REGION_S:.0f} s.")
            return
        m = tremor_metrics(a, self._fs())
        f, p = m["_psd"]
        keep = f <= 20
        self.psd.plot(f[keep], p[keep] + 1e-9, pen=pg.mkPen(SERIES[0], width=2))
        text = (
            f"<b>{max(t0, 0.0):.1f}-{t1:.1f} s</b>: RMS 3-12 Hz {m['gyro_band_rms_dps']:.3g} °/s; "
        )
        if m["tremor_present"]:
            text += (
                f"tremor at <b>{m['gyro_peak_hz']:.2f} Hz</b> "
                f"(SNR {m['gyro_peak_snr_db']:.0f} dB), about "
                f"{m['tremor_amplitude_pp_deg']:.2g}° peak to peak"
            )
        else:
            text += "no clear tremor peak"
        pct = timecourse_metrics(tremor_timecourse(a, self._fs()))["tremor_time_pct"]
        if np.isfinite(pct):
            text += f"; present {pct:.0f}% of the time"
        if m["valid_data_pct"] < 99.5:
            text += f"; {100 - m['valid_data_pct']:.0f}% excluded (gaps)"
        self.summary.setText(text)

    def run_analysis(self):
        if self.dir is None:
            return
        from ..analysis.pipeline import analyze_session

        self.result = analyze_session(self.dir)
        m = self.result.metrics
        self.table.setRowCount(len(m))
        for i, r in enumerate(m.itertuples()):
            vals = [
                r.task,
                str(r.site),
                r.metric,
                f"{r.value:.4g}" if np.isfinite(r.value) else "-",
                r.unit,
                r.analysis,
            ]
            for j, v in enumerate(vals):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()

    def write_report(self):
        if self.dir is None:
            return
        if self.result is None:
            self.run_analysis()
        from ..analysis.pipeline import write_outputs

        paths = write_outputs(self.result)
        webbrowser.open(Path(paths["report"]).resolve().as_uri())
