"""Building blocks of the main window: cards, chips, channel traces, spectrum, bars."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..analysis import constants as C
from ..analysis.preprocess import despread_bursts, estimate_rate, resample_uniform, valid_samples
from ..analysis.spectral import band_rms, peak, welch
from . import theme
from .channels import AXES, AXIS_COLORS, SIGNALS, View

# axis colours, shared with the channel panel's key and the review window (x, y, z)
PENS = [pg.mkPen(AXIS_COLORS[a], width=1) for a in ("x", "y", "z")]
COLUMNS = {"acc": slice(0, 3), "gyro": slice(3, 6), "angle": slice(6, 9)}
MIN_SPAN = {"acc": 0.05, "gyro": 5.0, "angle": 2.0}  # do not zoom into sensor noise
SIGNAL_TAGS = {"acc": "ACC", "gyro": "GYRO", "angle": "ANGLE"}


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
    p.setClipToView(True)
    p.setDownsampling(auto=True, mode="peak")
    p.disableAutoRange()
    return p


class ChannelTraces(pg.GraphicsLayoutWidget):
    """One row per shown sensor: a label, then one trace strip per ticked signal.

    Which sensors, signals, axes and time window are shown comes from the channel panel's
    ``View``. Accel and gyro axes are drawn with their mean removed, so tremor is not
    dwarfed by gravity or bias; angles are drawn as measured.
    """

    def __init__(self):
        super().__init__()
        self.setBackground(theme.BG)
        self.ci.layout.setSpacing(2)
        self.ci.layout.setContentsMargins(0, 0, 0, 0)
        self.rows: dict[int, dict] = {}
        self.sites: dict[int, str] = {}
        self.order: list[int] = []  # all known nodes, for stable ChN numbers
        self.live: dict[int, str] = {}  # node -> live peak text
        self._key = None
        self.view = View()

    def set_layout(self, nodes: list[int], sites: dict[int, str], view: View, order=None):
        """``nodes``: sensors to draw; ``order``: every known sensor (channel numbering)."""
        self.view = view
        signals = [s for s in SIGNALS if s in view.signals]
        key = (tuple(nodes), tuple(sorted(sites.items())), tuple(signals), tuple(view.axes))
        if key != self._key:
            self._key = key
            self._build(nodes, sites, signals, view.axes, order or nodes)
        for row in self.rows.values():
            for p in row["plots"].values():
                p.setXRange(-view.window_s, 0, padding=0)

    def _build(self, nodes, sites, signals, axes, order):
        self.clear()
        self.rows = {}
        self.sites = dict(sites)
        self.order = list(order)
        ns = max(1, len(signals))
        for k, n in enumerate(nodes):
            ch = self.order.index(n) if n in self.order else k
            color = theme.CHANNEL_COLORS[ch % len(theme.CHANNEL_COLORS)]
            lbl = self.addLabel("", row=ns * k, col=0, rowspan=ns, justify="left")
            row = {
                "label": lbl,
                "color": color,
                "plots": {},
                "curves": {},
                "status": (0.0, False, 0),
            }
            for j, s in enumerate(signals):
                p = _bare_plot(self, ns * k + j, 1)
                t = pg.TextItem(SIGNAL_TAGS[s], color=theme.MUTED, anchor=(0, 0))
                t.setParentItem(p.getViewBox())
                t.setPos(2, -2)
                t.setFont(_small_font(6))
                row["plots"][s] = p
                row["curves"][s] = {
                    a: p.plot(pen=pg.mkPen(AXIS_COLORS[a], width=1))
                    for a in AXES
                    if a in axes and not (s == "angle" and a == "mag")  # no size for angles
                }
            self.rows[n] = row
            self._label(n)
        self.ci.layout.setColumnFixedWidth(0, 150)
        self.ci.layout.setColumnStretchFactor(1, 1)

    def _label(self, node: int):
        row = self.rows[node]
        rate, warn, gaps = row["status"]
        k = (self.order.index(node) if node in self.order else 0) + 1
        rate_color = theme.RED if warn else theme.MUTED
        live = self.live.get(node, "")
        row["label"].setText(
            f"<span style='color:{row['color']}'>&#9679;</span> "
            f"<span style='color:{theme.TEXT};font-weight:600'>Ch{k} {self.sites.get(node, node)}"
            f"</span><br><span style='color:{rate_color};font-size:8pt'>"
            f"{rate:.0f} Hz{'  gaps ' + str(gaps) if gaps else ''}</span>"
            + (
                f"<br><span style='color:{theme.ACCENT};font-size:8pt'>{live}</span>"
                if live
                else ""
            )
        )

    def set_status(self, node: int, rate: float, warn: bool, gaps: int = 0):
        row = self.rows.get(node)
        if row is not None and row["status"] != (round(rate), warn, gaps):
            row["status"] = (round(rate), warn, gaps)
            self._label(node)

    def set_live(self, node: int, text: str):
        if self.live.get(node, "") != text:
            self.live[node] = text
            if node in self.rows:
                self._label(node)

    def update_data(self, node: int, ts_ns: np.ndarray, val: np.ndarray, now_ns: int) -> dict:
        """Redraw one row. Returns {signal: (min, max)} of what is drawn, for scaling."""
        row = self.rows.get(node)
        out = {}
        if row is None or len(ts_ns) < 2:
            return out
        t = (ts_ns - now_ns) / 1e9
        m = t >= -self.view.window_s
        t, val = t[m], val[m]
        if len(t) < 2:
            return out
        for s, curves in row["curves"].items():
            v = val[:, COLUMNS[s]].astype(float)
            lo_hi = []
            for a, c in curves.items():
                y = np.linalg.norm(v, axis=1) if a == "mag" else v[:, "xyz".index(a)]
                if s != "angle":
                    y = y - np.nanmean(y)
                c.setData(t, y)
                y = y[np.isfinite(y)]
                if len(y):
                    lo_hi += [float(y.min()), float(y.max())]
            if lo_hi:
                out[s] = (min(lo_hi), max(lo_hi))
        return out

    def set_ranges(self, node: int, ranges: dict[str, tuple[float, float]]):
        row = self.rows.get(node)
        if row is None:
            return
        for s, (lo, hi) in ranges.items():
            extra = max(0.0, MIN_SPAN[s] - (hi - lo)) / 2
            row["plots"][s].setYRange(lo - extra, hi + extra, padding=0.08)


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


def _small_font(size: int = 7):
    from PySide6.QtGui import QFont

    f = QFont()
    f.setPointSize(size)
    return f


def hline() -> QWidget:
    w = QFrame()
    w.setFixedHeight(1)
    w.setStyleSheet(f"background:{theme.BORDER}")
    return w
