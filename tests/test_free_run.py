import json
import time

import numpy as np
import pandas as pd
import pytest

from tremorlab.analysis import spectral as S
from tremorlab.analysis.pipeline import analyze_session, write_outputs
from tremorlab.analysis.preprocess import estimate_rate, sensor_arrays
from tremorlab.analysis.tremor import timecourse_metrics, tremor_metrics, tremor_timecourse
from tremorlab.record import protocols
from tremorlab.record.recorder import Recording
from tremorlab.record.runner import ProtocolRunner
from tremorlab.record.session import SessionMeta, default_map
from tremorlab.record.writer import read_session
from tremorlab.sim.simulator import FrameEncoder
from tremorlab.stream.hub import StreamHub


def frame(gyro_x, rate, batch=1):
    """Rows as a sensor at ``rate`` Hz delivers them, ``batch`` samples per read."""
    n = len(gyro_x) // batch * batch
    host = ((np.arange(n) // batch + 1) * batch / rate * 1e9).astype(np.int64)
    d = {c: np.zeros(n) for c in ("ax", "ay", "az", "gy", "gz", "roll", "pitch", "yaw")}
    return pd.DataFrame({"host_ts_ns": host, "t_s": host / 1e9, "gx": gyro_x[:n], **d})


def tone(f, rate, sec, amp=40.0):
    return amp * np.sin(2 * np.pi * f * np.arange(int(sec * rate)) / rate)


@pytest.mark.parametrize("batch", [1, 3, 6])
def test_rate_is_measured_and_batches_are_not_gaps(batch):
    g = frame(tone(5, 58.5, 30), 58.5, batch)
    assert estimate_rate(g["host_ts_ns"].to_numpy()) == pytest.approx(58.5, rel=0.01)
    arr = sensor_arrays(g)
    assert arr["n_gaps"] == 0
    assert tremor_metrics(arr)["gyro_peak_hz"] == pytest.approx(5.0, abs=0.1)


@pytest.mark.parametrize("rate", [58.5, 100.0])
def test_live_spectrum_uses_real_rate(rate):
    pytest.importorskip("PySide6")
    from tremorlab.ui.tiles import live_spectrum

    g = frame(tone(5, rate, 10), rate)
    xyz = g[["gx", "gy", "gz"]].to_numpy()
    _, _, pk, rms = live_spectrum(g["host_ts_ns"].to_numpy(), xyz)
    assert pk["freq"] == pytest.approx(5.0, abs=0.1)
    assert rms == pytest.approx(40 / np.sqrt(2), rel=0.05)


def test_gaps_do_not_dilute_rms():
    g = frame(tone(5, 100, 40), 100)
    cut = g[(g.t_s < 10) | (g.t_s > 25)]  # 15 s of 40 s lost
    m = tremor_metrics(sensor_arrays(cut))
    assert m["gyro_band_rms_dps"] == pytest.approx(40 / np.sqrt(2), rel=0.05)
    assert m["gyro_peak_hz"] == pytest.approx(5.0, abs=0.1)
    assert m["valid_data_pct"] == pytest.approx(62, abs=2)


def test_amplitude_and_slow_movement_is_not_tremor():
    m = tremor_metrics(sensor_arrays(frame(tone(5, 100, 30), 100)))
    assert m["tremor_amplitude_pp_deg"] == pytest.approx(2 * 40 / (2 * np.pi * 5), rel=0.05)
    slow = np.random.default_rng(0).normal(size=3000)
    slow = np.convolve(slow, np.ones(20) / 20, "same") * 60
    m = tremor_metrics(sensor_arrays(frame(slow, 100)))
    assert m["gyro_band_rms_dps"] > 2  # strong enough, but broadband
    assert m["tremor_present"] == 0


def test_timecourse_finds_intermittent_tremor():
    x = tone(5, 100, 40)
    x[2000:] = 0
    x += np.random.default_rng(0).normal(size=len(x)) * 0.3
    tc = tremor_timecourse(sensor_arrays(frame(x, 100)))
    assert timecourse_metrics(tc)["tremor_time_pct"] == pytest.approx(50, abs=6)
    assert np.nanmedian(tc["freq"]) == pytest.approx(5.0, abs=0.1)


def test_coherence_level():
    assert S.coherence_threshold(3000) == pytest.approx(1 - 0.05 ** (1 / 14))
    assert np.isnan(S.coherence_threshold(100))


def test_free_run_is_open_ended():
    now = [0.0]
    r = ProtocolRunner(protocols.get("free_run"), clock=lambda: now[0])
    r.start()
    now[0] = 1e5
    assert r.tick() == [] and not r.done
    assert [e.kind for e in r.stop()] == ["task_end", "session_end"]


def test_free_run_saves_chosen_sensors_and_keeps_raw(tmp_path):
    now = [0.0]
    hub, enc = StreamHub(), FrameEncoder("pd_rest_tremor")
    meta = SessionMeta("P001", "free_run", sensor_map=default_map(), recorded_nodes=[2])
    rec = Recording(tmp_path, meta, protocols.get("free_run"), clock=lambda: now[0], hub=hub)
    rec.writer.t0_ns = 0
    for k in range(1000):
        now[0] = k / 100
        rec.pump(hub.feed(int(k * 1e7), enc.encode(k, k + 1)))
    d = rec.close()
    df, saved, _ = read_session(d)
    assert set(df.sensor_id) == {2} and saved["recorded_nodes"] == [2]
    again = StreamHub()
    again.feed(0, (d / "raw.bin").read_bytes())
    assert sorted(again.nodes) == [1, 2, 3, 4, 5, 6]
    json.loads((d / "meta.json").read_text(), parse_constant=pytest.fail)  # strict JSON
    res = analyze_session(d)
    m = res.metrics.set_index(["site", "metric"])["value"]
    assert m[("R wrist", "tremor_time_pct")] == 100
    assert "tremor Hz" in write_outputs(res)["report"].read_text()


def test_gui_channels_free_run_and_review(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from tremorlab.ui import dialogs
    from tremorlab.ui.main_window import MainWindow

    def spin(s):
        end = time.time() + s
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def fill_in(self):
        self.patient.setText("P001")
        return 1

    monkeypatch.setattr(dialogs.SessionWizard, "exec", fill_in)
    w = MainWindow(sessions=str(tmp_path), simulate="pd_rest_tremor")
    w.show()
    w.start_stream()
    spin(5)
    assert len(w._shown()) == 6
    w.channels.solo(2)
    w.channels.signal_boxes["acc"].setChecked(False)
    assert w._shown() == [2]
    assert list(w.traces.rows) == [2]
    assert list(w.traces.rows[2]["plots"]) == ["gyro"]
    w._live_spectrum()
    assert w.traces.live[2].startswith("5.0 Hz")  # live peak on the row label
    assert w.t_peak.value.text() == "-"  # channel 1 is selected and has no tremor
    w.node_box.setCurrentIndex(1)
    w._live_spectrum()
    assert float(w.t_peak.value.text()) == pytest.approx(5.0, abs=0.2)
    w.channels.set_all(False)
    assert w.empty.isVisible() and not w.traces.isVisible()
    w.channels.solo(2)

    w.start_free_run()
    spin(1)
    w.next_task()  # must not end a free run
    w.reject_running()
    assert w.rec is not None and not w.b_skip.isEnabled()
    assert w.b_protocol.text() == "Stop recording"
    spin(3)
    w.close()
    df, meta, _ = read_session(w.last_session)
    assert meta["protocol"] == "free_run" and set(df.sensor_id) == {2}

    again = MainWindow(sessions=str(tmp_path))  # the view is remembered
    assert again.view.signals == ["gyro"] and not again.channels.is_shown(1)
    again.last_session = w.last_session
    again.open_review()
    r = again.review
    assert "5.0" in r.summary.text()
    t0 = r.arr["t"][0]
    r.region.setRegion((t0, t0 + 1))
    assert "at least" in r.summary.text()
    r.select_all()
    r.run_analysis()
    assert r.table.rowCount() > 10
    r.close()
    again.close()
