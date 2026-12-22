import time

import numpy as np
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tremorlab.analysis.intraop import analyze_intraop
from tremorlab.record import protocols


def _spin(sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        QApplication.processEvents()
        time.sleep(0.01)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    from tremorlab.ui.main_window import MainWindow

    get = protocols.get

    def short(name, extra_dir=None):  # 6 s trials and a 2 s washout keep the test short
        p = get(name, extra_dir)
        if p.intraop:
            p.intraop["washout_min_s"] = 2
            for t in p.tasks:
                t.duration_s = 6
        return p

    monkeypatch.setattr(protocols, "get", short)
    w = MainWindow(sessions=str(tmp_path), simulate="intraop_et")
    w.show()
    w.activateWindow()
    w.start_stream()
    w.b_intraop.click()
    _spin(1.0)
    yield w
    w.stop_stream()
    w.close()


START = {
    "patient": "OR01",
    "battery": "intraop_et",
    "side": "right",
    "target": "VIM",
    "sensor_map": {
        "1": "L hand", "2": "R hand", "3": "L index", "4": "R index", "5": "unused", "6": "unused",
    },
}  # fmt: skip


def test_case_by_keyboard(win, monkeypatch):
    p = win.intraop

    def key(k):
        QTest.keyClick(win, k)
        QApplication.processEvents()

    key(Qt.Key_Space)  # nothing is running yet: ignored
    win.begin_intraop(START)
    win._plot()
    assert win.chip_imus.text() == "4 / 4 IMUs"  # the sensors in use, not six
    key(Qt.Key_Up)
    assert not p.runner.stim.on and "after insertion" in p.l_msg.text()

    p.set_stage("post_lead")
    _spin(1.5)
    key(Qt.Key_B)
    assert p.runner.running and p.l_state.text().startswith("RECORDING TRIAL 1")
    key(Qt.Key_Up)
    assert not p.runner.stim.on and "fixed during a trial" in p.l_msg.text()
    _spin(6.4)
    assert not p.runner.running and p.trials[0]["status"] == "reference"

    key(Qt.Key_Up)
    key(Qt.Key_Up)
    key(Qt.Key_Up)
    key(Qt.Key_Up)
    assert p.l_amp.text() == "2 mA" and p.runner.stage == "stimulation"
    key(Qt.Key_B)
    assert not p.runner.running  # no "baseline" with stimulation on
    p.effect("dysarthria")
    key(Qt.Key_Space)
    _spin(6.4)
    assert p.trials[1]["reduction_pct"] == pytest.approx(70.3, abs=8)
    win._live_spectrum()
    assert "% of T001" in p.l_live.text()
    assert p.table.item(0, 6).text().endswith("%")

    # a typed value waits for Return; a trial never starts on an unseen change
    p.depth.setFocus()
    p.depth.lineEdit().setText("2.0 mm")
    key(Qt.Key_Space)
    p.b_go.click()
    assert not p.runner.running and p.runner.stim.depth_mm == 2.0 and not p.runner.stim.on
    assert p.runner.stage == "stimulation"

    key(Qt.Key_Space)
    _spin(0.3)
    key(Qt.Key_X)
    assert not p.trials[2]["accepted"] and p.b_reject.text().startswith("Restore")
    monkeypatch.setattr("tremorlab.ui.intraop.TrialDialog.exec", lambda self: True)
    monkeypatch.setattr(
        "tremorlab.ui.intraop.TrialDialog.changes",
        lambda self: {"score": {"scale": "TETRAS", "item": "4a", "value": 1.0}},
    )
    p.table.selectRow(1)
    p.edit_trial()

    live = [t["reduction_pct"] for t in p.trials]
    win.stop_record()
    assert not p.active and p.b_report.isEnabled()
    r = analyze_intraop(win.last_session)
    np.testing.assert_allclose([t["reduction_pct"] for t in r.trials], live, atol=1.0)
    assert r.trials[1]["score"]["item"] == "4a"
    assert r.effects[0]["effect"] == "dysarthria"
    assert not (win.last_session.parent / "sensor_map.json").exists()

    # the other modes still work afterwards
    win.b_task.click()
    assert win.pages.currentIndex() == 0
    win.begin_recording({"patient": "OR01"})
    assert not p.active
    _spin(0.3)
    win.stop_record()


def test_start_dialog_refuses_bad_entries(win):
    from tremorlab.ui.intraop import IntraopDialog, TrialDialog, problems

    d = IntraopDialog({1: 100.0, 2: 300.0}, win)
    v = d.values()
    assert v["sensor_map"] == {"1": "L hand", "2": "R hand"}
    assert problems("P1", v["side"], {1: "R hand"}) == "Choose the tested arm."
    assert "No sensor" in problems("P1", "left", {1: "R hand", 2: "sternum"})
    assert "Two sensors" in problems("P1", "right", {1: "R hand", 2: "R hand"})
    assert "pseudonym" in problems("Jane Doe", "right", {1: "R hand"})
    assert problems("P1", "right", {1: "R hand", 2: "unused", 3: "unused"}) == ""

    t = {"trial": 1, "task": "rest", "score": None, "track": "central", "depth_mm": 0.0,
         "cathode": "0", "anode": "case", "amplitude": 1.0, "unit": "mA"}  # fmt: skip
    d = TrialDialog(t)
    assert d.changes() == {}
    d.amp.setValue(1.5)
    d.has_score.setChecked(True)
    d.value.setValue(2)
    ch = d.changes()
    assert ch["stim"] == {"amplitude": 1.5} and ch["score"]["value"] == 2
