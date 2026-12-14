"""Building blocks of the main window: cards, chips, channel traces, spectrum, bars."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import theme

# axis colours for the review window (x, y, z)
PENS = [pg.mkPen(c, width=1) for c in ("#f87171", "#4ade80", "#38a8f5")]
WINDOW_S = 10.0


def card(active: bool = False) -> QFrame:
    f = QFrame()
    f.setObjectName("cardActive" if active else "card")
    return f


def label(text: str = "", name: str = "") -> QLabel:
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    return w


def set_chip(lbl: QLabel, text: str, kind: str = "chip") -> None:
    lbl.setText(text)
    if lbl.objectName() != kind:
        lbl.setObjectName(kind)
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)


class StatTile(QFrame):
    def __init__(self, title: str, unit: str = ""):
        super().__init__()
        self.setObjectName("card")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(2)
        v.addWidget(label(title, "muted"))
        h = QHBoxLayout()
        h.setSpacing(4)
        self.value = label("-", "tileValue")
        h.addWidget(self.value)
        h.addWidget(label(unit, "muted"))
        h.addStretch(1)
        v.addLayout(h)

    def set(self, text: str):
        self.value.setText(text)


class ConditionCard(QFrame):
    """One task in the conditions list."""

    KIND = {"done": "chipGreen", "running": "chipBlue", "queued": "chip", "rejected": "chipRed"}

    def __init__(self, number: int, name: str, sub: str):
        super().__init__()
        self.setObjectName("card")
        g = QGridLayout(self)
        g.setContentsMargins(8, 6, 8, 6)
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(0)
        g.addWidget(label(str(number), "muted"), 0, 0, 2, 1)
        self.name = label(name)
        self.name.setStyleSheet("font-weight:600")
        g.addWidget(self.name, 0, 1)
        g.addWidget(label(sub, "muted"), 1, 1)
        self.chip = label("Queued", "chip")
        g.addWidget(self.chip, 0, 2, 2, 1)
        g.setColumnStretch(1, 1)

    def set_status(self, status: str):
        name = "cardActive" if status == "running" else "card"
        if self.objectName() != name:
            self.setObjectName(name)
            self.style().unpolish(self)
            self.style().polish(self)
        set_chip(self.chip, status.capitalize(), self.KIND.get(status, "chip"))


def _bare_plot(layout, row, col) -> pg.PlotItem:
    p = layout.addPlot(row=row, col=col)
    p.hideAxis("left")
    p.hideAxis("bottom")
    p.setMenuEnabled(False)
    p.setMouseEnabled(x=False, y=False)
    p.hideButtons()
    p.setXRange(-WINDOW_S, 0, padding=0)
    p.setClipToView(True)
    p.setDownsampling(auto=True, mode="peak")
    p.getViewBox().setDefaultPadding(0.08)
    return p


class ChannelTraces(pg.GraphicsLayoutWidget):
    """One row per sensor: a label, then ACC and GYRO traces (3 axes each, mean removed)."""

    def __init__(self):
        super().__init__()
        self.setBackground(theme.BG)
        self.ci.layout.setSpacing(2)
        self.ci.layout.setContentsMargins(0, 0, 0, 0)
        self.rows: dict[int, dict] = {}
        self.sites: dict[int, str] = {}

    def set_nodes(self, nodes: list[int], sites: dict[int, str]):
        if list(self.rows) == nodes and sites == self.sites:
            return
        self.clear()
        self.rows = {}
        self.sites = dict(sites)
        for k, n in enumerate(nodes):
            color = theme.CHANNEL_COLORS[k % len(theme.CHANNEL_COLORS)]
            lbl = self.addLabel("", row=2 * k, col=0, rowspan=2, justify="left")
            acc = _bare_plot(self, 2 * k, 1)
            gyro = _bare_plot(self, 2 * k + 1, 1)
            for p, name in ((acc, "ACC"), (gyro, "GYRO")):
                t = pg.TextItem(name, color=theme.MUTED, anchor=(0, 0))
                t.setParentItem(p.getViewBox())
                t.setPos(2, -2)
                f = t.textItem.font()
                f.setPointSize(6)
                t.setFont(f)
            alphas = (255, 150, 90)
            row = {
                "label": lbl,
                "color": color,
                "acc": [acc.plot(pen=pg.mkPen(_rgba(color, a), width=1)) for a in alphas],
                "gyro": [gyro.plot(pen=pg.mkPen(_rgba(color, a), width=1)) for a in alphas],
            }
            self.rows[n] = row
            self.set_status(n, 0.0, False)
        self.ci.layout.setColumnFixedWidth(0, 150)
        self.ci.layout.setColumnStretchFactor(1, 1)

    def set_status(self, node: int, rate: float, warn: bool, gaps: int = 0):
        row = self.rows.get(node)
        if row is None:
            return
        k = list(self.rows).index(node) + 1
        rate_color = theme.RED if warn else theme.MUTED
        row["label"].setText(
            f"<span style='color:{row['color']}'>&#9679;</span> "
            f"<span style='color:{theme.TEXT};font-weight:600'>Ch{k} {self.sites.get(node, node)}"
            f"</span><br><span style='color:{rate_color};font-size:8pt'>"
            f"{rate:.0f} Hz{'  gaps ' + str(gaps) if gaps else ''}</span>"
        )

    def update_data(self, node: int, ts_ns: np.ndarray, val: np.ndarray, now_ns: int):
        row = self.rows.get(node)
        if row is None or len(ts_ns) < 2:
            return
        t = (ts_ns - now_ns) / 1e9
        v = val[:, :6] - np.nanmean(val[:, :6], axis=0)
        for k in range(3):
            row["acc"][k].setData(t, v[:, k])
            row["gyro"][k].setData(t, v[:, 3 + k])


def _rgba(hex_color: str, alpha: int) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


class SpectrumPlot(pg.PlotWidget):
    def __init__(self):
        super().__init__()
        self.setMenuEnabled(False)
        self.setMouseEnabled(x=False, y=False)
        self.hideButtons()
        self.hideAxis("left")
        self.setXRange(0, 20, padding=0)
        self.getAxis("bottom").setTicks(
            [[(0, "0"), (5, "5"), (10, "10"), (15, "15"), (20, "20 Hz")]]
        )
        self.getAxis("bottom").setStyle(tickFont=_small_font())
        self.curve = self.plot(pen=pg.mkPen(theme.ACCENT, width=1.5))
        self.setMinimumHeight(120)

    def set_psd(self, f, p):
        if f is None or len(f) == 0:
            self.curve.setData([], [])
            return
        m = f <= 20
        self.curve.setData(f[m], p[m])


class PeakBars(pg.PlotWidget):
    """Peak frequency per condition; the selected epoch is highlighted."""

    def __init__(self):
        super().__init__()
        self.setMenuEnabled(False)
        self.setMouseEnabled(x=False, y=False)
        self.hideButtons()
        self.hideAxis("left")
        self.getAxis("bottom").setStyle(tickFont=_small_font())
        self.setMinimumHeight(110)
        self.items = []

    def set_data(self, labels: list[str], values: list[float], selected: int | None):
        for it in self.items:
            self.removeItem(it)
        self.items = []
        ticks = []
        for i, (lab, v) in enumerate(zip(labels, values, strict=True)):
            ticks.append((i, lab))
            if not np.isfinite(v):
                continue
            brush = theme.ACCENT if i == selected else "#4b5870"
            bar = pg.BarGraphItem(x=[i], height=[v], width=0.45, brush=brush, pen=None)
            txt = pg.TextItem(f"{v:.1f}", color=theme.TEXT, anchor=(0.5, 1))
            txt.setFont(_small_font())
            txt.setPos(i, v)
            self.addItem(bar)
            self.addItem(txt)
            self.items += [bar, txt]
        self.getAxis("bottom").setTicks([ticks])
        self.setXRange(-0.6, max(len(labels) - 0.4, 3.6), padding=0)
        finite = [v for v in values if np.isfinite(v)]
        self.setYRange(0, (max(finite) if finite else 10) * 1.35, padding=0)


def _small_font():
    from PySide6.QtGui import QFont

    f = QFont()
    f.setPointSize(7)
    return f


def hline() -> QWidget:
    w = QFrame()
    w.setFixedHeight(1)
    w.setStyleSheet(f"background:{theme.BORDER}")
    return w
