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


def test_simulated_recording_is_not_labelled_with_a_serial_port(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    from tremorlab.record.writer import read_session
    from tremorlab.ui import dialogs, main_window

    def fill_in(self):
        self.patient.setText("P001")
        return 1

    monkeypatch.setattr(dialogs.SessionWizard, "exec", fill_in)
    w = main_window.MainWindow(sessions=str(tmp_path), simulate="pd_rest_tremor")
    # macOS always lists a Bluetooth port, so a port is selected even when simulating.
    w.port_box.addItem("/dev/cu.fake", "/dev/cu.fake")
    w.port_box.setCurrentIndex(w.port_box.findData("/dev/cu.fake"))
    w.start_stream()
    time.sleep(0.5)
    w._drain()
    w.start_record()
    time.sleep(0.5)
    w._drain()
    w.close()
    _, meta, _ = read_session(w.last_session)
    assert meta["port"] == "sim:pd_rest_tremor"
