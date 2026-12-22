import json

import numpy as np
import pytest

from tremorlab.analysis import intraop as IO
from tremorlab.analysis.pipeline import analyze_session, write_outputs
from tremorlab.record import protocols
from tremorlab.record.intraop import IntraopRunner
from tremorlab.record.recorder import Recording
from tremorlab.record.session import SessionMeta, default_map, intraop_config
from tremorlab.sim import scenarios as SC
from tremorlab.sim.simulator import FrameEncoder
from tremorlab.stream.hub import StreamHub


class Case:
    """A simulated operation on a fake clock. The planted tremor follows the settings."""

    def __init__(self, root, battery="intraop_et", **enc):
        self.now = 0.0
        self.k = 0
        b = protocols.get(battery)
        self.core = b.core_task.name
        self.run = IntraopRunner(b, "right", b.intraop["targets"][0], clock=lambda: self.now)
        meta = SessionMeta("SIM01", b.name, sensor_map=default_map("intraop"))
        meta.intraop = intraop_config(b, "right", b.intraop["targets"][0])
        self.hub = StreamHub()
        self.enc = FrameEncoder(battery, **enc)
        self.rec = Recording(root, meta, self.run.protocol, lambda: self.now, None, self.run)
        self.t0 = meta.t0_ns
        self.mute = False
        self.gain = None

    def wait(self, sec):
        end = self.now + sec
        while self.now < end - 1e-9:
            g = SC.intraop_gain(self.run.stage, self.run.stim.amplitude)
            self.enc.gain = g if self.gain is None else self.gain
            self.k += 10
            self.now = self.k / 100
            s = self.hub.feed(self.t0 + int(self.now * 1e9), self.enc.next_until(self.now))
            self.rec.pump([] if self.mute else s)

    def do(self, events):
        self.rec.log(events)
        return events

    def trial(self, name=None, sec=None):
        self.do(self.run.begin_trial(name or self.core))
        self.wait(sec or self.run.current.duration_s)
        self.do(self.run.end_trial())

    def amp(self, a):
        assert self.do(self.run.set_stim(amplitude=a))


def planted(amp):
    return 100 * (1 - SC.intraop_gain("stimulation", amp) / SC.intraop_gain("stimulation", 0))


@pytest.mark.parametrize("battery,hz", [("intraop_et", 6.5), ("intraop_pd", 4.8)])
def test_whole_case(tmp_path, battery, hz):
    c = Case(tmp_path, battery)
    c.trial()  # T1 before insertion
    c.do(c.run.set_stage("post_lead"))
    c.trial()  # T2 reference
    for a in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        c.amp(a)
        c.trial()
    c.do(c.run.side_effect("paresthesia"))  # transient at 3.0: not limiting
    c.amp(3.5)
    c.do(c.run.side_effect("dysarthria"))  # between trials
    c.do(c.run.washout())
    c.wait(125)
    c.trial()  # T9 second reference
    if battery == "intraop_pd":
        c.trial("finger_taps")
    d = c.rec.close()

    r = IO.analyze_intraop(d)
    assert r.site == "R hand"
    assert [t["stage"] for t in r.trials[:4]] == [
        "pre_insertion", "post_lead", "stimulation", "stimulation"]  # fmt: skip
    on = [t for t in r.trials if t["amplitude"] > 0]
    assert len(on) == 6
    for t in on:
        assert t["status"] == "ok" and t["ref"] == 2
        assert t["reduction_pct"] == pytest.approx(planted(t["amplitude"]), abs=5)
        assert t["log_ratio"] == pytest.approx(np.log10(1 - t["reduction_pct"] / 100), abs=1e-6)
    assert r.trials[1]["m"]["peak_hz"] == pytest.approx(hz, abs=0.2)
    assert not any("carry" in f for t in on for f in t["flags"])

    (dose,) = r.doses
    first = {q: next(a for a in (0.5, 1, 1.5, 2, 2.5, 3) if planted(a) >= q - 0.01) for q in (75,)}
    assert dose["amp_50"] in (1.5, 2.0)  # exactly 50 % is planted at 1.5
    assert dose["amp_75"] == first[75] and dose["held_75"]
    assert dose["side_effect_threshold"] == 3.5
    assert dose["window"] == pytest.approx(3.5 - dose["amp_50"])

    (ins,) = r.insertion
    assert ins["reduction_pct"] == pytest.approx(30, abs=5) and ins["pre_trial"] == 1

    # the untreated side did not change
    left = [t["sensors"]["L hand"]["gyro_rms_dps"] for t in r.trials[:8]]
    assert np.ptp(left) / np.mean(left) < 0.05

    paths = write_outputs(analyze_session(d))
    html = paths["report"].read_text()
    assert "Insertion effect" in html and "dysarthria" in html and "<svg" in html
    csv = paths["trials"].read_text()
    assert csv.count("\n") == len(r.trials) * 4 + 1


def test_repeated_trials_are_never_pooled(tmp_path):
    c = Case(tmp_path)
    c.do(c.run.set_stage("post_lead"))
    c.trial()
    c.amp(3.0)
    c.trial()
    m = analyze_session(c.rec.close()).metrics
    m = m[(m.site == "R hand") & (m.metric == "gyro_band_rms_dps")].set_index("task")["value"]
    assert list(m.index) == ["T001_arms_outstretched", "T002_arms_outstretched"]
    assert m.iloc[1] / m.iloc[0] == pytest.approx(1 - planted(3.0) / 100, abs=0.05)


def test_no_percentage_without_a_valid_reference(tmp_path):
    c = Case(tmp_path)
    c.do(c.run.set_stage("post_lead"))
    c.amp(1.0)
    c.trial()  # T1: nothing to compare with
    c.do(c.run.washout())
    c.wait(10)
    c.trial()  # T2: off, but only after 10 s
    c.amp(1.0)
    c.trial()  # T3
    c.do(c.run.set_stim(depth_mm=2.0))
    assert not c.run.stim.on  # moving the lead ends stimulation
    c.wait(125)
    c.gain = 0.0
    c.trial()  # T4: washed out, but no tremor
    c.gain = 1.0
    c.amp(1.0)
    c.trial()  # T5
    c.mute = True
    c.trial()  # T6: no data at all
    c.mute = False
    c.do(c.run.begin_trial(c.core))  # T7: sensors silent for the second half
    c.wait(7)
    c.mute = True
    c.wait(8)
    c.mute = False
    c.wait(1)
    c.trial(sec=3)  # T8: too short
    r = IO.analyze_intraop(c.rec.close())
    st = [t["status"] for t in r.trials]
    assert st == [
        "no stim-off reference here",
        "reference",
        "washout incomplete at reference",
        "reference",
        "no tremor at reference",
        "no sensor on the tested limb",
        "too many gaps",
        "trial too short",
    ]
    assert not np.isfinite([t["reduction_pct"] for t in r.trials]).any()
    assert "washout incomplete" in r.trials[1]["flags"]
    assert "carry-over possible" in r.trials[2]["flags"]
    assert all(not d["curve"] for d in r.doses)


def test_rejected_and_corrected_trials(tmp_path):
    c = Case(tmp_path)
    c.do(c.run.set_stage("post_lead"))
    c.trial()  # T1 good reference
    c.gain = 3.0
    c.trial()  # T2 bad reference
    c.do(c.run.toggle_reject())
    c.gain = None
    c.amp(1.0)
    c.trial()  # T3
    c.do(c.run.toggle_reject())
    c.do(c.run.toggle_reject())  # changed their mind
    c.do(c.run.side_effect("ataxia"))
    c.do(c.run.undo_side_effect())
    c.do(c.run.begin_trial(c.core))  # T4, rejected while running
    c.wait(6)
    c.do(c.run.toggle_reject())
    assert not c.run.running
    c.do(c.run.update_trial(3, stim={"amplitude": 2.0}))
    c.do(c.run.update_trial(3, score={"scale": "TETRAS", "item": "4a", "value": 1.5}))
    r = IO.analyze_intraop(c.rec.close())
    assert [t["accepted"] for t in r.trials] == [True, False, True, False]
    t = r.trials[2]
    assert t["ref"] == 1 and t["amplitude"] == 2.0 and t["corrected"]
    assert t["reduction_pct"] == pytest.approx(planted(1.0), abs=5)
    assert t["score"]["value"] == 1.5 and r.effects == []
    assert r.doses[0]["curve"][0][0] == 2.0


def test_settings_survive_a_crash(tmp_path):
    c = Case(tmp_path)
    c.do(c.run.set_stage("post_lead"))
    c.trial()
    c.amp(2.0)
    c.trial()
    c.do(c.run.begin_trial(c.core))
    c.wait(2)  # the process dies here: no close()
    d = c.rec.dir
    ev = json.loads((d / "events.json").read_text())
    assert ev[-1]["kind"] == "task_start" and ev[-1]["data"]["stim"]["amplitude"] == 2.0
    r = IO.analyze_intraop(d)
    assert [t["trial"] for t in r.trials] == [1, 2]
    assert r.trials[1]["reduction_pct"] == pytest.approx(planted(2.0), abs=5)


def test_runner_rules():
    now = [0.0]
    b = protocols.get("intraop_pd")
    r = IntraopRunner(b, "left", "STN", clock=lambda: now[0])
    r.start()
    assert r.set_stim(amplitude=1.0) == []  # no stimulation before insertion
    r.set_stage("post_mer")
    r.step_amplitude(1)
    assert r.stim.amplitude == 0.5 and r.stage == "stimulation"
    r.begin_trial("rest_counting")
    assert r.step_amplitude(1) == [] and r.begin_trial("posture") == []  # fixed during a trial
    now[0] = 5.0
    ev = r.washout()  # stimulation switched off mid-trial
    assert [e.kind for e in ev] == ["task_end", "stim", "stage"]
    assert r.stage == "washout" and r.washout_left() == pytest.approx(120)
    now[0] = 130.0
    assert r.washout_left() == 0
    r.set_stage("final")
    r.step_amplitude(3)
    assert r.stage == "final" and r.stim.amplitude == 1.5
    r.washout()
    assert r.stage == "final" and not r.stim.on
    r.set_stim(cathode="1", amplitude=2.0)
    assert r.stim.on
    r.set_stim(cathode="2")
    assert not r.stim.on


def test_batteries_are_kept_off_the_timed_list():
    assert protocols.intraop() == ["intraop_et", "intraop_pd"]
    assert not set(protocols.intraop()) & set(protocols.timed())
    for n in protocols.intraop():
        b = protocols.get(n)
        assert sum(t.core for t in b.tasks) == 1 and b.core_task.analysis != "tremor_kinetic"


@pytest.mark.parametrize("hz", [3.5, 4.8, 6.5])
def test_strong_tremor_is_not_flagged_as_movement(hz):
    t = np.arange(0, 20, 0.01)

    def rec(x):
        gyro = np.c_[x, 0 * t, 0 * t]
        return {"t": t, "gyro": gyro, "acc": gyro / 1000, "angle": gyro, "gap_mask": t < 0}

    tremor = 150 * np.sin(2 * np.pi * hz * t)
    assert not IO.trial_metrics(rec(tremor), "tremor_rest")["movement"]
    slow = 40 * np.sin(2 * np.pi * 1.0 * t)
    assert IO.trial_metrics(rec(tremor + slow), "tremor_rest")["movement"]
    assert IO.movement_rms(rec(slow)) == pytest.approx(40 / np.sqrt(2), rel=0.05)
    assert not IO.trial_metrics(rec(tremor + slow), "tremor_kinetic")["movement"]


def test_samples_with_one_timestamp_keep_their_order(tmp_path, monkeypatch):
    """Samples read in one chunk share a timestamp. Whether pandas' default sort keeps their
    order depends on the CPU; on Apple Silicon it did not and 6.5 Hz came out as 3.5 Hz."""
    import pandas as pd

    sort = pd.DataFrame.sort_values

    def worst_case(self, by, *a, kind="quicksort", **kw):
        df = self if kind == "stable" else self.iloc[::-1]
        return sort(df, by, *a, kind="stable", **kw)

    c = Case(tmp_path)
    c.do(c.run.set_stage("post_lead"))
    c.trial()
    d = c.rec.close()
    monkeypatch.setattr(pd.DataFrame, "sort_values", worst_case)
    r = IO.analyze_intraop(d)
    assert r.trials[0]["m"]["peak_hz"] == pytest.approx(6.5, abs=0.1)
    m = analyze_session(d).metrics
    m = m[(m.site == "R hand") & (m.metric == "gyro_peak_hz")]["value"]
    assert m.iloc[0] == pytest.approx(6.5, abs=0.1)
