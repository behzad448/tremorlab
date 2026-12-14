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
    QMainWindow,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..analysis.preprocess import sensor_arrays
from ..analysis.spectral import welch
from ..record.session import list_sessions
from ..record.writer import read_session, sensor_frame
from .tiles import PENS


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
        self.list.currentTextChanged.connect(self._open)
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
        for w in (
            QLabel("Task"),
            self.task,
            QLabel("Sensor"),
            self.sensor,
            self.btn_analyze,
            self.btn_report,
        ):
            top.addWidget(w)
        top.addStretch(1)
        rv.addWidget(self.info)
        rv.addLayout(top)
        self.trace_acc = pg.PlotWidget()
        self.trace_acc.setLabel("left", "acc g")
        self.trace_gyro = pg.PlotWidget()
        self.trace_gyro.setLabel("left", "gyro °/s")
        self.trace_gyro.setXLink(self.trace_acc)
        self.psd = pg.PlotWidget()
        self.psd.setLogMode(y=True)
        self.psd.setLabel("bottom", "Hz")
        self.psd.setXRange(0, 20)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["task", "site", "metric", "value", "unit", "analysis"]
        )
        split = QSplitter(Qt.Vertical)
        for w in (self.trace_acc, self.trace_gyro, self.psd, self.table):
            split.addWidget(w)
        rv.addWidget(split, 1)

        s = QSplitter()
        s.addWidget(left)
        s.addWidget(right)
        s.setStretchFactor(1, 4)
        self.setCentralWidget(s)
        self.refresh()
        if open_dir is not None:
            self._open(str(open_dir))

    def refresh(self):
        self.list.clear()
        for p in reversed(list_sessions(self.root)):
            self.list.addItem(str(p))

    def _open(self, path: str):
        if not path:
            return
        self.dir = Path(path)
        self.df, self.meta, self.events = read_session(self.dir)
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
        for w in (self.trace_acc, self.trace_gyro, self.psd):
            w.clear()
        if len(g) < 10:
            return
        arr = sensor_arrays(g)
        t = arr["t"]
        for k in range(3):
            self.trace_acc.plot(t, arr["acc"][:, k], pen=PENS[k])
            self.trace_gyro.plot(t, arr["gyro"][:, k], pen=PENS[k])
        for e in self.events:
            if e["kind"] == "marker" and t[0] <= e["t_s"] <= t[-1]:
                self.trace_gyro.addItem(pg.InfiniteLine(e["t_s"], pen=pg.mkPen("r")))
        gy = np.nan_to_num(arr["gyro"] - np.nanmean(arr["gyro"], axis=0))
        f, p = welch(gy)
        m = f <= 20
        self.psd.plot(f[m], p[m] + 1e-9, pen=pg.mkPen("b"))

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
