"""Live sensor tile and PSD panel."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ..analysis import constants as C
from ..analysis.spectral import peak, welch

PENS = [
    pg.mkPen((200, 40, 40), width=1),
    pg.mkPen((40, 150, 40), width=1),
    pg.mkPen((40, 70, 200), width=1),
]
WINDOW_S = 10.0


def _plot(title: str, yunit: str) -> pg.PlotWidget:
    w = pg.PlotWidget()
    w.setMenuEnabled(False)
    w.setMouseEnabled(x=False, y=False)
    w.hideButtons()
    w.setLabel("left", title, units=None)
    w.getAxis("left").setWidth(42)
    w.getAxis("bottom").setStyle(showValues=False)
    w.setXRange(-WINDOW_S, 0, padding=0)
    w.setDownsampling(auto=True, mode="peak")
    w.setClipToView(True)
    return w


class SensorTile(QWidget):
    def __init__(self, node: int, site: str, parent=None):
        super().__init__(parent)
        self.node = node
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(1)
        self.header = QLabel()
        self.header.setStyleSheet("font-weight:bold")
        self.angles = QLabel("roll - pitch - yaw -")
        self.acc = _plot("acc g", "g")
        self.gyro = _plot("gyro °/s", "deg/s")
        self.acc_curves = [self.acc.plot(pen=p) for p in PENS]
        self.gyro_curves = [self.gyro.plot(pen=p) for p in PENS]
        for w in (self.header, self.acc, self.gyro, self.angles):
            lay.addWidget(w)
        self.set_site(site)
        self.set_status(0.0, False)

    def set_site(self, site: str):
        self.site = site
        self._hdr()

    def set_status(self, rate: float, warn: bool, gaps: int = 0):
        self.rate, self.warn, self.gaps = rate, warn, gaps
        self._hdr()

    def _hdr(self):
        color = "#b00" if getattr(self, "warn", False) else "#060"
        self.header.setText(
            f"{self.node}: {self.site}  <span style='color:{color}'>"
            f"{getattr(self, 'rate', 0):5.1f} Hz  gaps {getattr(self, 'gaps', 0)}</span>"
        )

    def update_data(self, ts_ns: np.ndarray, val: np.ndarray, now_ns: int):
        if len(ts_ns) == 0:
            return
        t = (ts_ns - now_ns) / 1e9
        for k, c in enumerate(self.acc_curves):
            c.setData(t, val[:, k])
        for k, c in enumerate(self.gyro_curves):
            c.setData(t, val[:, 3 + k])
        r, p, y = val[-1, 6:9]
        self.angles.setText(f"roll {r:6.1f}°  pitch {p:6.1f}°  yaw {y:6.1f}°")


class PsdPanel(QWidget):
    COLORS = [
        (200, 40, 40),
        (40, 150, 40),
        (40, 70, 200),
        (200, 130, 0),
        (130, 0, 160),
        (0, 150, 150),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        self.title = QLabel("Rolling gyro PSD (last 10 s)")
        self.plot = pg.PlotWidget()
        self.plot.setLogMode(y=True)
        self.plot.setXRange(0, 20, padding=0)
        self.plot.setLabel("bottom", "Hz")
        self.plot.addLegend(offset=(-5, 5), labelTextSize="7pt")
        self.peaks = QLabel()
        self.peaks.setWordWrap(True)
        self.curves: dict[int, pg.PlotDataItem] = {}
        lay.addWidget(self.title)
        lay.addWidget(self.plot, 1)
        lay.addWidget(self.peaks)

    def update_psd(self, data: dict[int, tuple[str, np.ndarray]], fs: float = C.FS):
        lines = []
        for i, (node, (site, gyro)) in enumerate(sorted(data.items())):
            if len(gyro) < fs * 2:
                continue
            g = np.nan_to_num(gyro - np.nanmean(gyro, axis=0))
            f, p = welch(g, fs)
            if node not in self.curves:
                self.curves[node] = self.plot.plot(
                    pen=pg.mkPen(self.COLORS[i % 6], width=1), name=f"{node} {site}"
                )
            m = f <= 20
            self.curves[node].setData(f[m], p[m] + 1e-9)
            pk = peak(f, p)
            if np.isfinite(pk["freq"]):
                lines.append(f"{site}: {pk['freq']:.2f} Hz")
        self.peaks.setText("Peak 3-12 Hz: " + ", ".join(lines))
