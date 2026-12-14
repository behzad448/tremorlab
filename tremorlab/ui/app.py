"""Qt application entry."""

from __future__ import annotations

import sys


def run(args) -> int:
    import pyqtgraph as pg
    from PySide6.QtWidgets import QApplication

    pg.setConfigOptions(antialias=False, background="w", foreground="k")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("tremorlab")
    from .main_window import MainWindow

    w = MainWindow(
        sessions=args.sessions,
        port=args.port,
        baud=args.baud,
        simulate=args.simulate,
        protocol_dir=args.protocol_dir,
        demux=args.demux,
    )
    w.show()
    if args.simulate or args.port:
        w.start_stream()
    return app.exec()
