import os
import threading
import time

import numpy as np
import pytest

from tremorlab.analysis.pipeline import analyze_session, write_outputs
from tremorlab.device.reader import SerialReader
from tremorlab.record import protocols
from tremorlab.record.recorder import Recording, record_headless
from tremorlab.record.runner import ProtocolRunner
from tremorlab.record.session import SessionMeta, default_map, list_sessions, validate_pseudonym
from tremorlab.record.writer import per_sensor_rate, read_session, task_windows
from tremorlab.sim import scenarios as SC
from tremorlab.sim.simulator import FrameEncoder, SimSource, serve_pty
from tremorlab.stream.hub import StreamHub


def test_protocols_load():
    av = protocols.available()
    assert {"tremor_battery", "rest_only", "tapping", "gait"} <= set(av)
    p = protocols.get("tremor_battery")
    assert p.total_s > 200 and any(t.optional for t in p.tasks)
    assert all(not t.optional for t in p.without_optional().tasks)


def test_runner_fake_clock():
    p = protocols.get("tremor_battery")
    now = [0.0]
    r = ProtocolRunner(p, clock=lambda: now[0])
    r.start()
    assert r.current.name == "rest_seated"
    now[0] = 31.0
    ev = r.tick()
    assert [e.kind for e in ev] == [
        "task_end",
        "task_start",
    ] and r.current.name == "rest_mental_load"
    r.marker("x")
    r.next_task()
    assert r.current.name == "postural_outstretched"
    now[0] = 10_000.0
    r.tick()
    assert r.done and r.events[-1].kind == "session_end"
    kinds = [e.kind for e in r.events]
    assert kinds.count("task_start") == len(p.tasks)


def test_pseudonym_validation():
    validate_pseudonym("P001")
    with pytest.raises(ValueError):
        validate_pseudonym("John Smith")


def _record_offline(root, scenario, proto, seconds_per_task=None):
    if seconds_per_task:
        for t in proto.tasks:
            t.duration_s = seconds_per_task
    enc = FrameEncoder(scenario)
    hub = StreamHub()
    now = [0.0]
    meta = SessionMeta(
        "P001", proto.name, "OFF", "NA", sensor_map=default_map(proto.sensor_template)
    )
    rec = Recording(root, meta, proto, clock=lambda: now[0])
    rec.writer.t0_ns = 0
    k = 0
    while not rec.done:
        now[0] = k / 100.0
        rec.pump(hub.feed(int(k * 1e7), enc.encode(k, k + 1)))
        k += 1
    return rec.close()


def test_writer_reader_roundtrip(tmp_path):
    d = _record_offline(tmp_path, "pd_rest_tremor", protocols.get("rest_only"), 5)
    df, meta, events = read_session(d)
    assert set(df["sensor_id"]) == {1, 2, 3, 4, 5, 6}
    assert list(df.columns[:5]) == ["sensor_id", "site", "host_ts_ns", "t_s", "task"]
    assert meta["patient"] == "P001" and meta["medication"] == "OFF"
    assert task_windows(events) == [("rest_seated", 0.0, 5.0)]
    assert all(r == pytest.approx(100.0, rel=0.01) for r in per_sensor_rate(df).values())
    assert list_sessions(tmp_path) == [d]
    # never overwrite: a second session goes in a new folder
    d2 = _record_offline(tmp_path, "quiet", protocols.get("rest_only"), 3)
    assert d2 != d and len(list_sessions(tmp_path)) == 2


def test_analysis_report_planted_tremor(tmp_path):
    d = _record_offline(tmp_path, "pd_rest_tremor", protocols.get("rest_only"), 20)
    res = analyze_session(d)
    m = res.metrics.set_index(["site", "metric"])["value"]
    assert m[("R wrist", "gyro_peak_hz")] == pytest.approx(5.0, abs=0.25)
    assert m[("R wrist", "gyro_band_rms_dps")] == pytest.approx(60 / np.sqrt(2), rel=0.1)
    assert m[("R wrist", "acc_band_rms_g")] == pytest.approx(
        SC.PD_REST.acc_peak_g / np.sqrt(2), rel=0.1
    )
    assert m[("L wrist", "tremor_present")] == 0.0
    paths = write_outputs(res)
    html = paths["report"].read_text()
    assert "<svg" in html and "rest_seated" in html
    assert paths["metrics"].exists()


def test_orthostatic_flag(tmp_path):
    proto = protocols.get("gait")
    proto.tasks = [t for t in proto.tasks if t.name == "standing"]
    d = _record_offline(tmp_path, "orthostatic", proto, 20)
    m = analyze_session(d).metrics
    flag = m[(m.metric == "orthostatic_flag")]["value"]
    assert len(flag) == 1 and flag.iloc[0] == 1.0


def test_simsource_realtime_rate():
    src = SimSource("quiet")
    hub = StreamHub()
    src.start()
    time.sleep(2.2)
    src.stop()
    hub.feed_many(src.drain())
    assert sorted(hub.nodes) == [1, 2, 3, 4, 5, 6]
    for st in hub.nodes.values():
        assert st.samples >= 190


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pty")
def test_pty_end_to_end(tmp_path):
    ready = threading.Event()
    stop = threading.Event()
    name = {}

    def on_ready(n):
        name["port"] = n
        ready.set()

    th = threading.Thread(
        target=serve_pty,
        args=("pd_rest_tremor",),
        kwargs={"on_ready": on_ready, "stop": stop},
        daemon=True,
    )
    th.start()
    assert ready.wait(5)
    proto = protocols.get("rest_only")
    proto.tasks[0].duration_s = 8
    meta = SessionMeta("PTY01", proto.name, sensor_map=default_map())
    hub = StreamHub()
    d = record_headless(SerialReader(name["port"]), hub, tmp_path, meta, proto, verbose=None)
    stop.set()
    for st in hub.nodes.values():
        assert st.rate.rate() > 90
    m = analyze_session(d).metrics.set_index(["site", "metric"])["value"]
    assert m[("R wrist", "gyro_peak_hz")] == pytest.approx(5.0, abs=0.25)


def test_interrupted_session_is_readable_and_recoverable(tmp_path):
    from tremorlab.record.writer import SessionWriter, recover_session

    proto = protocols.get("rest_only")
    meta = SessionMeta("CRASH", proto.name, sensor_map=default_map())
    d = tmp_path / "CRASH" / "x"
    d.mkdir(parents=True)
    w = SessionWriter(d, meta, t0_ns=0, flush_rows=600)
    hub = StreamHub()
    enc = FrameEncoder("quiet")
    for k in range(250):
        w.add(hub.feed(int(k * 1e7), enc.encode(k, k + 1)), "rest_seated")
    # no close(): the process "died". Two full parts (1200 rows) are on disk, 300 rows lost.
    assert not (d / "raw.parquet").exists()
    df, _, _ = read_session(d)
    assert len(df) == 1200
    assert recover_session(d) == d / "raw.parquet"
    assert len(read_session(d)[0]) == 1200 and not (d / "parts").exists()
    assert recover_session(d) is None


def test_redemux_from_raw_log(tmp_path):
    from tremorlab.device.demux import SingleNodeDemux
    from tremorlab.record.rawlog import read_raw, redemux_session

    # Stream is type-offset tagged, but the session is recorded with the wrong demux.
    proto = protocols.get("rest_only")
    proto.tasks[0].duration_s = 10
    enc = FrameEncoder("pd_rest_tremor", scheme="type_offset")
    hub = StreamHub(SingleNodeDemux())
    now = [0.0]
    meta = SessionMeta("RD01", proto.name, sensor_map=default_map(), demux="single")
    rec = Recording(tmp_path, meta, proto, clock=lambda: now[0], hub=hub)
    t0 = rec.meta.t0_ns
    k = 0
    while not rec.done:
        now[0] = k / 100.0
        rec.pump(hub.feed(t0 + int(k * 1e7), enc.encode(k, k + 1)))
        k += 1
    d = rec.close()
    assert set(read_session(d)[0]["sensor_id"]) == {1}  # wrong: everything lumped together
    assert sum(len(c) for _, c in read_raw(d)) == (d / "raw.bin").stat().st_size
    assert not hub.raw_sinks

    out = redemux_session(d, "type_offset")
    df, meta2, events = read_session(out)
    assert set(df["sensor_id"]) == {1, 2, 3, 4, 5, 6}
    assert meta2["demux"] == "type_offset" and d.name in meta2["notes"]
    assert set(df["task"]) - {""} == {"rest_seated"}
    assert (df["task"] == "rest_seated").mean() > 0.99
    m = analyze_session(out).metrics.set_index(["site", "metric"])["value"]
    assert m[("R wrist", "gyro_peak_hz")] == pytest.approx(5.0, abs=0.25)


def test_tapping_analyses_only_the_tested_side(tmp_path):
    proto = protocols.get("tapping")
    assert [t.side for t in proto.tasks] == ["right", "left"]
    d = _record_offline(tmp_path, "finger_tapping", proto, 15)
    m = analyze_session(d).metrics
    tap = m[m.metric == "tap_freq_hz"]
    assert sorted(zip(tap.task, tap.site, strict=True)) == [
        ("tapping_left", "L index"),
        ("tapping_right", "R index"),
    ]
