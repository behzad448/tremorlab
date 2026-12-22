"""Write what the iPad app takes from the Mac version:

* the built-in protocols as JSON (the app has no YAML reader);
* reference signals with the numbers that the Python analysis gives for them, which the
  Swift tests must reproduce.

    python tools/ipad_export.py          # rewrite the files
    python tools/ipad_export.py --check  # fail if the protocols in the app are out of date
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from tremorlab.analysis import constants as C
from tremorlab.analysis import intraop as IO
from tremorlab.analysis.brady import tapping_metrics
from tremorlab.analysis.preprocess import sensor_arrays
from tremorlab.analysis.tremor import timecourse_metrics, tremor_metrics, tremor_timecourse
from tremorlab.record import protocols
from tremorlab.record.intraop import IntraopRunner
from tremorlab.sim import scenarios as S
from tremorlab.stream.buffers import COLS

CORE = Path(__file__).resolve().parent.parent / "ipad" / "TremorCore"
PROTOCOLS = CORE / "Sources" / "TremorCore" / "Resources" / "protocols.json"
FIXTURES = CORE / "Tests" / "TremorCoreTests" / "Fixtures"
SCALE = np.repeat([16.0, 2000.0, 180.0], 3) / 32768
RECORD = np.dtype(
    [("ns", "<i8"), ("node", "<u2"), ("task", "<u2"), ("raw", "<i2", 9), ("pad", "<u2")]
)


def protocol_json() -> str:
    order = ("tremor_battery", "tapping", "rest_only", "gait", "free_run", "intraop_et")
    names = [*order, *sorted(set(protocols.available()) - set(order))]
    return json.dumps([asdict(protocols.get(n)) for n in names], indent=1) + "\n"


def signal(scenario, node, seconds, gain=1.0, seed=0, gap=None, t0=0.0):
    """Records as the app stores them: bursts of 2-4 samples, optionally with a gap (s)."""
    rng = np.random.default_rng(seed)
    t = t0 + np.arange(int(seconds * 100)) / 100
    acc, gyro, ang = S.generate(scenario, node, t, seed, gain=gain)
    x = np.concatenate([acc, gyro, ang], axis=1)
    rec = np.zeros(len(t), RECORD)
    rec["raw"] = np.clip(np.round(x / SCALE), -32768, 32767)
    rec["node"] = node
    rec["task"] = 0xFFFF
    i = 0
    while i < len(t):
        k = int(rng.integers(2, 5))
        arrive = t[min(i + k, len(t)) - 1] + rng.uniform(0, 0.004)
        rec["ns"][i : i + k] = int(round((arrive + 10) * 1e6)) * 1000
        i += k
    if gap:
        s = rec["ns"] / 1e9 - 10
        rec = rec[(s < gap[0]) | (s >= gap[1])]
    return rec


def arrays(rec):
    df = pd.DataFrame(rec["raw"] * SCALE, columns=list(COLS))
    df.insert(0, "host_ts_ns", rec["ns"])
    df["t_s"] = (rec["ns"] - rec["ns"][0]) / 1e9
    return sensor_arrays(df)


def plain(d: dict) -> dict:
    def f(v):
        if isinstance(v, (float, np.floating)):
            return float(v) if np.isfinite(v) else None
        return v.item() if isinstance(v, np.generic) else v

    return {k: f(v) for k, v in d.items() if not k.startswith("_")}


CASES = {
    "pd_rest": dict(scenario="pd_rest_tremor", node=2, seconds=20),
    "et_gap": dict(scenario="et_postural", node=1, seconds=20, gap=(6.0, 7.3)),
    "quiet": dict(scenario="quiet", node=1, seconds=15),
    "weak": dict(scenario="intraop_pd", node=2, seconds=20, gain=0.06),
    "tapping": dict(scenario="finger_tapping", node=2, seconds=15),
    "gait": dict(scenario="gait", node=3, seconds=20),
}


def case(name: str) -> dict:
    rec = signal(seed=len(name), **CASES[name])
    (FIXTURES / f"{name}.bin").write_bytes(rec.tobytes())
    arr = arrays(rec)
    m = tremor_metrics(arr)
    f, p = m["_psd"]
    return {
        "rate_hz": arr["rate_hz"],
        "n_gaps": arr["n_gaps"],
        "n": len(arr["t"]),
        "tremor": plain({**m, **timecourse_metrics(tremor_timecourse(arr))}),
        "psd": [float(v) for v in p[(f >= 1) & (f <= 15)]],
        "tapping": plain(tapping_metrics(arr["gyro"])),
        "trial_rest": plain(IO.trial_metrics(arr, "tremor_rest", expect_s=len(arr["t"]) / 100)),
        "movement_rms_dps": IO.movement_rms(arr),
    }


def intraop_case() -> dict:
    """A short battery with two references, a correction, a rejected trial and side effects."""
    now = [0.0]
    battery = protocols.get("intraop_pd")
    battery.intraop["washout_min_s"] = 20
    r = IntraopRunner(battery, "right", "STN", clock=lambda: now[0])
    r.start()
    recs, metrics = [], {}

    def trial(task="rest_counting", seconds=6.0, wait=1.0):
        now[0] += wait
        t0 = now[0]
        r.begin_trial(task)
        n = len(r.protocol.tasks)
        gain = S.intraop_gain(r.stage, r.stim.amplitude)
        scen = "finger_tapping" if task == "finger_taps" else "intraop_pd"
        rec = signal(scen, 2, seconds, gain, seed=n, t0=t0)
        rec["task"] = n - 1
        recs.append(rec)
        now[0] += seconds
        r.end_trial()
        kind = next(t.analysis for t in battery.tasks if t.name == task)
        metrics[n] = IO.trial_metrics(arrays(rec), kind, expect_s=seconds)

    trial()
    trial("finger_taps")
    r.set_stage("post_lead")
    trial()
    for a in (1.0, 1.5, 2.5):
        r.set_stim(amplitude=a)
        trial()
    r.side_effect("paresthesia")
    r.set_stim(amplitude=3.0)
    trial(seconds=4)  # too short
    r.side_effect("dysarthria", persistent=True)
    r.side_effect("ataxia")
    r.undo_side_effect()
    r.washout()
    trial()  # washout incomplete
    trial(wait=20)
    r.set_stim(cathode="1")
    r.set_stim(amplitude=2.0)
    trial()
    r.toggle_reject()
    trial()
    r.update_trial(len(r.protocol.tasks), stim={"amplitude": 2.2})
    r.update_trial(4, score={"scale": "MDS-UPDRS", "item": "3.17", "value": 2.0})
    events = [e.as_dict() for e in r.events]
    kinds = {t.name: t.analysis for t in battery.tasks}
    trials = IO.trials_from_events(events)
    effects = IO.side_effects_from_events(events)
    for t in trials:
        t["m"] = metrics[t["trial"]]
    IO.assess(trials, kinds, 20)
    np.concatenate(recs).tofile(FIXTURES / "intraop.bin")
    keys = ("trial", "task", "stage", "amplitude", "accepted", "corrected", "status", "ref")
    keys += ("reduction_pct", "log_ratio", "flags")
    return {
        "events": events,
        "tasks": [asdict(t) for t in r.protocol.tasks],
        "trials": [
            plain({**{k: t[k] for k in keys}, "rms": t["m"].get("gyro_rms_dps")}) for t in trials
        ],
        "insertion": [plain(i) for i in IO.insertion_effect(trials, kinds, 20)],
        "doses": [
            {
                **plain({k: v for k, v in d.items() if k not in ("curve", "effects")}),
                "curve": [list(c) for c in d["curve"]],
                "n_effects": len(d["effects"]),
            }
            for d in IO.dose_response(trials, effects, battery.core_task.name)
        ],
    }


def constants() -> dict:
    out = {}
    for k in dir(C):
        if k.isupper():
            v = getattr(C, k)
            out[k] = [float(x) for x in v] if isinstance(v, tuple) else [float(v)]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    if ap.parse_args().check:
        if PROTOCOLS.read_text() != protocol_json():
            sys.exit("ipad protocols are out of date: run python tools/ipad_export.py")
        return
    PROTOCOLS.write_text(protocol_json())
    FIXTURES.mkdir(parents=True, exist_ok=True)
    out = {"constants": constants(), "cases": {n: case(n) for n in CASES}}
    out["intraop"] = intraop_case()
    (FIXTURES / "expected.json").write_text(json.dumps(out, indent=1, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
