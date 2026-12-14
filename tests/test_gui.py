import time

import pytest

pytest.importorskip("PySide6")


def test_main_window_streams_simulator(tmp_path):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from tremorlab.ui.main_window import MainWindow

    w = MainWindow(sessions=str(tmp_path), simulate="pd_rest_tremor")
    w.start_stream()
    t0 = time.time()
    while time.time() - t0 < 2.5:
        app.processEvents()
        time.sleep(0.02)
    w._plot()
    w._psd()
    assert len(w.tiles) == 6
    assert all(st.samples > 150 for st in w.hub.nodes.values())
    w.stop_stream()
    w.close()
