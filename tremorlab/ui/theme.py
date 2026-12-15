"""Dark theme: colours and the application stylesheet."""

from __future__ import annotations

BG = "#0b1220"
PANEL = "#111a2b"
PANEL_2 = "#16213a"
BORDER = "#22304a"
TEXT = "#e6edf7"
MUTED = "#7f8ea8"
ACCENT = "#38a8f5"
GREEN = "#4ade80"
GREEN_BG = "#123b2a"
AMBER = "#f5b942"
AMBER_BG = "#3d2f10"
RED = "#f87171"
RED_BG = "#40181b"
GREY_BG = "#1c2740"

# one colour per channel (sensor), in node order
CHANNEL_COLORS = ["#38a8f5", "#4ade80", "#f5b942", "#c084fc", "#f87171", "#2dd4bf"]

STYLESHEET = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 12px; }}
QMainWindow, QDialog {{ background: {BG}; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#card QLabel, QFrame#card QWidget {{ background: transparent; }}
QFrame#cardActive {{ background: {PANEL}; border: 1px solid {ACCENT}; border-radius: 8px; }}
QFrame#cardActive QLabel {{ background: transparent; }}
QLabel#section {{ color: {MUTED}; font-size: 10px; font-weight: 600; }}
QLabel#muted {{ color: {MUTED}; font-size: 10px; }}
QLabel#title {{ font-size: 14px; font-weight: 700; }}
QLabel#task {{ font-size: 17px; font-weight: 600; }}
QLabel#timer {{ font-size: 15px; font-weight: 600; }}
QLabel#tileValue {{ font-size: 18px; font-weight: 600; }}
QLabel#chip {{ background: {GREY_BG}; color: {MUTED}; border-radius: 9px; padding: 2px 9px;
    font-size: 10px; }}
QLabel#chipGreen {{ background: {GREEN_BG}; color: {GREEN}; border-radius: 9px;
    padding: 2px 9px; font-size: 10px; }}
QLabel#chipAmber {{ background: {AMBER_BG}; color: {AMBER}; border-radius: 9px;
    padding: 2px 9px; font-size: 10px; }}
QLabel#chipRed {{ background: {RED_BG}; color: {RED}; border-radius: 9px; padding: 2px 9px;
    font-size: 10px; }}
QLabel#chipBlue {{ background: #12324f; color: {ACCENT}; border-radius: 9px; padding: 2px 9px;
    font-size: 10px; }}
QPushButton {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px;
    padding: 5px 12px; font-weight: 600; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #4b5870; }}
QPushButton:checked {{ background: {ACCENT}; color: #06121f; border-color: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; color: #06121f; border-color: {ACCENT}; }}
QPushButton#primary:disabled {{ background: {PANEL_2}; color: #4b5870;
    border-color: {BORDER}; }}
QPushButton#ghost {{ background: transparent; color: {ACCENT}; }}
QPushButton#pill {{ border-radius: 10px; padding: 3px 10px; font-size: 10px;
    font-weight: 500; color: {MUTED}; }}
QPushButton#pill:checked {{ background: {ACCENT}; color: #06121f; }}
QPushButton#epoch {{ text-align: left; padding: 4px 8px; font-size: 10px; border-radius: 4px;
    color: {MUTED}; }}
QPushButton#epoch[status="done"] {{ background: {GREEN_BG}; color: {TEXT}; }}
QPushButton#epoch[status="running"] {{ background: #12324f; color: {TEXT}; }}
QPushButton#epoch[status="rejected"] {{ background: {RED_BG}; color: {TEXT}; }}
QPushButton#epoch:checked {{ border: 1px solid {ACCENT}; }}
QComboBox, QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {{ background: {PANEL_2};
    border: 1px solid {BORDER}; border-radius: 6px; padding: 3px 6px; }}
QComboBox QAbstractItemView {{ background: {PANEL_2}; selection-background-color: {ACCENT}; }}
QProgressBar {{ background: {PANEL_2}; border: none; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QTableWidget {{ background: transparent; border: none; gridline-color: {BORDER}; }}
QTableWidget::item {{ border-bottom: 1px solid {BORDER}; padding: 3px; }}
QHeaderView::section {{ background: transparent; color: {MUTED}; border: none;
    border-bottom: 1px solid {BORDER}; padding: 4px; font-size: 10px; }}
QTableCornerButton::section {{ background: transparent; }}
QScrollArea {{ border: none; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px;
    padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {MUTED}; font-size: 10px; }}
QCheckBox::indicator, QListWidget::indicator {{ width: 12px; height: 12px;
    border: 1px solid {MUTED}; border-radius: 3px; background: {PANEL_2}; }}
QCheckBox::indicator:checked, QListWidget::indicator:checked {{ background: {ACCENT};
    border-color: {ACCENT}; }}
QListWidget {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}
QDockWidget {{ color: {MUTED}; }}
QDockWidget::title {{ background: {PANEL}; padding: 5px; }}
QStatusBar {{ color: {MUTED}; font-size: 10px; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""


def apply(app=None) -> None:
    import pyqtgraph as pg
    from PySide6.QtWidgets import QApplication

    pg.setConfigOptions(antialias=True, background=PANEL, foreground=MUTED)
    app = app or QApplication.instance()
    if app is not None:
        app.setStyleSheet(STYLESHEET)
