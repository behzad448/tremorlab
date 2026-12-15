"""Live sensor tile and spectrum panel."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..analysis import constants as C
from ..analysis.preprocess import despread_bursts, estimate_rate, resample_uniform, valid_samples
from ..analysis.report import SERIES
from ..analysis.spectral import band_rms, peak, welch
from ..analysis.tremor import is_tremor
from .channels import AXES, AXIS_COLORS, SIGNALS, View

pg.setConfigOptions(antialias=False, background="w", foreground="k")

PENS = [pg.mkPen(AXIS_COLORS[a], width=1) for a in ("x", "y", "z")]
COLUMNS = {"acc": slice(0, 3), "gyro": slice(3, 6), "angle": slice(6, 9)}
MIN_SPAN = {"acc": 0.05, "gyro": 5.0, "angle": 2.0}  # do not zoom into sensor noise


def _plot(title: str) -> pg.PlotWidget:
    w = pg.PlotWidget()
    w.setMenuEnabled(False)
    w.setMouseEnabled(x=False, y=False)
    w.hideButtons()
    w.setLabel("left", title)
    w.getAxis("left").setWidth(52)
    w.getAxis("left").enableAutoSIPrefix(False)
    w.showGrid(y=True, alpha=0.15)
    w.setDownsampling(auto=True, mode="peak")
    w.setClipToView(True)
    w.setMinimumHeight(60)
    return w


class SensorTile(QWidget):
    def __init__(self, node: int, site: str, view: View, parent=None):
        super().__init__(parent)
        self.node = node
        self.rate, self.warn, self.gaps = 0.0, False, 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(1)
        self.header = QLabel()
        lay.addWidget(self.header)
        self.plots: dict[str, pg.PlotWidget] = {}
        self.curves: dict[str, dict[str, pg.PlotDataItem]] = {}
        for s, title in SIGNALS.items():
            w = self.plots[s] = _plot(title)
            self.curves[s] = {a: w.plot(pen=pg.mkPen(AXIS_COLORS[a], width=1)) for a in AXES}
            lay.addWidget(w, 1)
        self.angles = QLabel("roll - pitch - yaw -")
        lay.addWidget(self.angles)
        self.set_site(site)
        self.apply_view(view)

    def apply_view(self, view: View):
        self.view = view
        for s, w in self.plots.items():
            w.setVisible(s in view.signals)
            w.setXRange(-view.window_s, 0, padding=0)
            for a, c in self.curves[s].items():
                # the size of an orientation triple has no meaning
                c.setVisible(a in view.axes and not (s == "angle" and a == "mag"))
        shown = [s for s in SIGNALS if s in view.signals]
        for s, w in self.plots.items():  # time labels once, under the last plot
            w.getAxis("bottom").setStyle(showValues=bool(shown) and s == shown[-1])

    def set_site(self, site: str):
        self.site = site
        self._hdr()

    def set_status(self, rate: float, warn: bool, gaps: int = 0):
        self.rate, self.warn, self.gaps = rate, warn, gaps
        self._hdr()

    def _hdr(self):
        # text stays in the normal ink; the symbol carries the state
        mark = "<span style='color:#d03b3b'>▲ low rate</span>" if self.warn else "✓"
        self.header.setText(
            f"<b>{self.node}: {self.site}</b> &nbsp; {self.rate:.1f} Hz &nbsp; "
            f"gaps {self.gaps} &nbsp; {mark}"
        )

    def update_data(self, ts_ns: np.ndarray, val: np.ndarray, now_ns: int) -> dict:
        """Redraw. Returns {signal: (min, max)} of what is visible, for a shared scale."""
        t = (ts_ns - now_ns) / 1e9
        m = t >= -self.view.window_s
        t, val = t[m], val[m]
        out = {}
        for s in self.view.signals:
            v = val[:, COLUMNS[s]]
            shown = []
            for i, a in enumerate(AXES):
                c = self.curves[s][a]
                if not c.isVisible():
                    continue
                y = np.linalg.norm(v, axis=1) if a == "mag" else v[:, i]
                c.setData(t, y)
                y = y[np.isfinite(y)]
                if len(y):
                    shown += [float(y.min()), float(y.max())]
            if shown:
                out[s] = (min(shown), max(shown))
        if len(val):
            r, p, y = val[-1, 6:9]
            self.angles.setText(f"roll {r:6.1f}°  pitch {p:6.1f}°  yaw {y:6.1f}°")
        return out

    def set_ranges(self, ranges: dict[str, tuple[float, float]]):
        for s, (lo, hi) in ranges.items():
            extra = max(0.0, MIN_SPAN[s] - (hi - lo)) / 2
            self.plots[s].setYRange(lo - extra, hi + extra, padding=0.05)


def live_spectrum(ts_ns: np.ndarray, xyz: np.ndarray, fs: float = C.FS):
    """(f, psd, peak, band RMS) of the last seconds, or None if there is too little data.

    Resamples from timestamps: receivers do not all deliver ``fs`` samples per second, and
    assuming they do shifts every frequency."""
    if len(ts_ns) < 20:
        return None
    rate = estimate_rate(ts_ns, fs)
    ts = despread_bursts(ts_ns, rate)
    _, x, mask, _ = resample_uniform((ts - ts[0]) / 1e9, xyz, fs, rate)
    if len(x) < 2 * C.WELCH_SEG_S * fs or not np.isfinite(x).all():
        return None
    ok = valid_samples(mask, len(x), fs)
    f, p = welch(x - x.mean(axis=0), fs, valid=ok)
    if not len(f):
        return None
    return f, p, peak(f, p), band_rms(x - x.mean(axis=0), C.TREMOR_BAND, fs, ok)


class PsdPanel(QWidget):
    UNITS = {"gyro": "°/s", "acc": "g"}

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        self.title = QLabel()
        self.plot = pg.PlotWidget()
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.setLogMode(y=True)
        self.plot.setXRange(0, 20, padding=0)
        self.plot.setLabel("bottom", "Hz")
        self.plot.showGrid(x=True, y=True, alpha=0.15)
        band = pg.LinearRegionItem(C.TREMOR_BAND, movable=False, brush=(0, 0, 0, 12), pen=None)
        band.setZValue(-10)
        self.plot.addItem(band)
        self.cursor = pg.InfiniteLine(angle=90, pen=pg.mkPen("#999"))
        self.cursor.hide()
        self.plot.addItem(self.cursor, ignoreBounds=True)
        self.plot.scene().sigMouseMoved.connect(self._hover)
        self.readout = QLabel("Move over the plot to read a frequency")
        self.table = QTableWidget(0, 5)  # doubles as the legend
        self.table.setHorizontalHeaderLabels(["Sensor", "Peak Hz", "RMS", "SNR dB", "Tremor"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.curves: dict[int, pg.PlotDataItem] = {}
        lay.addWidget(self.title)
        lay.addWidget(self.plot, 2)
        lay.addWidget(self.readout)
        lay.addWidget(self.table, 1)

    @staticmethod
    def color(node: int) -> str:
        return SERIES[(node - 1) % len(SERIES)]  # by sensor, so hiding one repaints nothing

    def _hover(self, pos):
        if not self.plot.sceneBoundingRect().contains(pos):
            self.cursor.hide()
            return
        x = self.plot.getPlotItem().vb.mapSceneToView(pos).x()
        self.cursor.setPos(x)
        self.cursor.show()
        self.readout.setText(f"{x:.1f} Hz")

    def update_psd(self, data: dict, source: str = "gyro", window_s: float = 10):
        """data: node -> (site, ts_ns, xyz)"""
        self.title.setText(f"{SIGNALS[source]} spectrum, last {window_s:.0f} s; 3-12 Hz shaded")
        for n in set(self.curves) - set(data):
            self.plot.removeItem(self.curves.pop(n))
        self.table.setRowCount(len(data))
        for row, (node, (site, ts, xyz)) in enumerate(sorted(data.items())):
            if node not in self.curves:
                self.curves[node] = self.plot.plot(pen=pg.mkPen(self.color(node), width=2))
            res = live_spectrum(ts, xyz)
            cells = ["-"] * 4
            if res is None:
                self.curves[node].setData([], [])
            else:
                f, p, pk, rms = res
                m = f <= 20
                self.curves[node].setData(f[m], p[m] + 1e-9)
                clear = pk["snr_db"] >= C.TREMOR_MIN_PEAK_SNR_DB  # else the number is noise
                cells = [f"{pk['freq']:.2f}" if clear else "-"]
                cells += [f"{rms:.3g} {self.UNITS[source]}"]
                cells += [f"{pk['snr_db']:.0f}"]
                # the strength threshold is defined for gyro only
                cells += [("yes" if is_tremor(rms, pk["snr_db"]) else "no")]
                if source != "gyro":
                    cells[3] = "-"
            name = QTableWidgetItem(f"{node}: {site}")
            name.setData(Qt.DecorationRole, QColor(self.color(node)))
            self.table.setItem(row, 0, name)
            for c, text in enumerate(cells, start=1):
                self.table.setItem(row, c, QTableWidgetItem(text))
