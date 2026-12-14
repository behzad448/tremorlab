import json
import time

import pytest

pytest.importorskip("PySide6")


def _spin(app, sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        app.processEvents()
        time.sleep(0.01)


def test_main_window_protocol_flow(tmp_path):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from tremorlab.analysis.pipeline import analyze_session
    from tremorlab.ui.main_window import MainWindow

    w = MainWindow(sessions=str(tmp_path), simulate="pd_rest_tremor")
    w.select_protocol("tremor_battery")
    for t in w.protocol.tasks:
        t.duration_s = 4
    w.start_stream()
    _spin(app, 2.5)
    w._plot()
    w._live_spectrum()
    assert len(w.traces.rows) == 6
    assert all(st.samples > 150 for st in w.hub.nodes.values())
    assert w.chip_imus.text() == "6 / 6 IMUs"

    w.begin_recording({"patient": "GUI01"})
    w.node_box.setCurrentIndex(1)  # R wrist carries the planted tremor
    assert w.cond_cards[0].chip.text() == "Running"
    _spin(app, 5.0)  # E1 done, E2 running
    w.repeat_task()  # E2 rejected, E3 = second run of the same task
    _spin(app, 4.5)
    assert [e["status"] for e in w.epochs[:3]] == ["done", "rejected", "done"]
    assert w.epochs[1]["task"].name == w.epochs[2]["task"].name

    rows = w.table_rows()
    assert rows[0][1] == "5.0" and rows[0][2] == "ref" and rows[0][6] == "X"
    assert "(rejected)" in rows[1][0]

    w.select_epoch(0)
    assert w.t_peak.value.text() == "5.0"
    w.note.setPlainText("note one")
    w.apply_trim(0, 0.5, 0.5)
    assert float(w.t_len.value.text()) == pytest.approx(3.0, abs=0.3)
    csv_path = w.export_csv(tmp_path / "table.csv")
    assert "E1 Rest seated" in csv_path.read_text()

    w.stop_record()
    session = w.last_session
    w.select_epoch(2)
    w.qc_selected("reject")  # QC after the recording is closed goes to events.json
    w.stop_stream()
    w.close()

    events = json.loads((session / "events.json").read_text())
    qc = [e for e in events if e["kind"] == "epoch_qc"]
    assert any(e["data"]["note"] == "note one" and e["data"]["trim"] for e in qc)
    res = analyze_session(session)
    first = res.windows[0]
    assert first[0] == "rest_seated" and first[2] - first[1] == pytest.approx(3.0, abs=0.05)
    assert "rest_mental_load" not in set(res.metrics["task"])  # both runs were rejected
