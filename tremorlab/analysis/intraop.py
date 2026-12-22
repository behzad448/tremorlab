"""Per-trial analysis of intraoperative DBS testing. No Qt; the live screen uses the same code.

Two separate references, because lead insertion alone reduces tremor:

* stimulation effect: against the latest usable stim-off trial of the same task, side, track
  and depth, recorded after insertion and before the trial;
* insertion effect: first stim-off trial after MER / after the lead, against the latest trial
  before insertion.

A percentage is given only when both trials can be judged; otherwise ``status`` says why not.
Nothing here recommends a contact or a position.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..record.writer import apply_qc, epoch_qc_state, read_session
from . import constants as C
from .brady import tapping_metrics
from .preprocess import prep_gyro, principal_axis, sensor_arrays, slice_arrays, valid_samples
from .spectral import welch
from .tremor import reemergent_latency, timecourse_metrics, tremor_metrics, tremor_timecourse

# preferred sensor on the tested limb; the first one present is used for the whole session
TREMOR_SITES = ("hand", "index", "wrist")
TAP_SITES = ("index", "hand", "wrist")
STIM_FIELDS = (
    "target",
    "track",
    "depth_mm",
    "cathode",
    "anode",
    "amplitude",
    "unit",
    "pulse_width_us",
    "frequency_hz",
)
CONFIG = ("side", "target", "track", "depth_mm", "cathode", "anode", "unit") + STIM_FIELDS[-2:]
OK = "ok"


def tested_site(sites, side: str, order=TREMOR_SITES) -> str | None:
    prefix = {"left": "L ", "right": "R "}[side]
    return next((prefix + k for k in order if prefix + k in sites), None)


# ---------------------------------------------------------------- events -> trials
def trials_from_events(events: list[dict]) -> list[dict]:
    """One dict per finished trial, in order, with corrections and QC applied."""
    ends = {e["task"]: e["t_s"] for e in events if e["kind"] == "task_end"}
    qc = epoch_qc_state(events)
    out = {}
    for e in events:
        d = e.get("data") or {}
        if e["kind"] == "task_start" and "trial" in d and e["task"] in ends:
            state = qc.get((e["task"], round(e["t_s"], 3))) or {}
            out[d["trial"]] = {
                "trial": d["trial"],
                "name": e["task"],
                "task": d["task"],
                "side": d["side"],
                "stage": d["stage"],
                "t0": e["t_s"],
                "t1": ends[e["task"]],
                "since_off_s": d["since_off_s"],
                "accepted": state.get("status", "accept") != "reject",
                "note": state.get("note", ""),
                "score": None,
                "corrected": False,
                **d["stim"],
            }
        elif e["kind"] == "trial_update" and d.get("trial") in out:
            t = out[d["trial"]]
            if "score" in d:
                t["score"] = d["score"]
            if d.get("stim"):
                t.update(d["stim"])
                t["corrected"] = True
    return [out[k] for k in sorted(out)]


def side_effects_from_events(events: list[dict]) -> list[dict]:
    """Logged side effects. A trial whose settings were corrected takes its effects along."""
    void = {e["data"]["id"] for e in events if e["kind"] == "side_effect_void"}
    fixes: dict[int, dict] = {}
    for e in events:
        if e["kind"] == "trial_update" and e["data"].get("stim"):
            fixes.setdefault(e["data"]["trial"], {}).update(e["data"]["stim"])
    out = []
    for e in events:
        if e["kind"] != "side_effect" or e["data"]["id"] in void:
            continue
        d = e["data"]
        row = {k: d[k] for k in ("id", "effect", "persistent", "note", "side", "trial")}
        row.update(d["stim"])
        row.update(fixes.get(d["trial"], {}))
        row["t_s"] = e["t_s"]
        # Transient contralateral paresthesia is not dose-limiting; every other effect is
        # (convention of doi:10.3390/brainsci9020044).
        row["limiting"] = bool(d["persistent"] or d["effect"] != "paresthesia")
        out.append(row)
    return out


# ---------------------------------------------------------------- one trial
def movement_rms(arr: dict, fs: float = C.FS) -> float:
    """Gyro RMS (deg/s) below the tremor band. From the spectrum: the skirts of a band-pass
    filter let a strong 4-5 Hz tremor through and would report it as movement."""
    ok = valid_samples(arr["gap_mask"], len(arr["t"]), fs)
    f, p = welch(arr["gyro"] - arr["gyro"].mean(axis=0), fs, valid=ok)
    if not len(f):
        return float("nan")
    m = (f >= C.INTRAOP_MOVE_BAND[0]) & (f <= C.INTRAOP_MOVE_BAND[1])
    return float(np.sqrt(p[m].sum() * (f[1] - f[0])))


def trial_metrics(arr: dict, kind: str, fs: float = C.FS, expect_s: float | None = None) -> dict:
    """Measures of one sensor in one trial. ``quality`` is "ok" or the reason it is not.

    ``expect_s``: length of the trial; a sensor that fell silent covers less than that."""
    dur = len(arr["t"]) / fs
    if dur < C.INTRAOP_MIN_TRIAL_S:
        return {"quality": "trial too short", "duration_s": dur}
    if not np.isfinite(arr["gyro"]).all() or not np.isfinite(arr["acc"]).all():
        return {"quality": "sensor data incomplete", "duration_s": dur}
    out = {"quality": OK, "duration_s": dur}
    if kind == "brady_tapping":
        out.update(tapping_metrics(arr["gyro"], fs))
        out["valid_data_pct"] = 100.0 * float(1 - np.mean(arr["gap_mask"]))
    else:
        cut = slice_arrays(arr, arr["t"][0] + C.INTRAOP_LEAD_IN_S, arr["t"][-1])
        m = tremor_metrics(cut, fs)
        tc = timecourse_metrics(tremor_timecourse(cut, fs))
        move = movement_rms(cut, fs)
        out.update(
            gyro_rms_dps=m["gyro_band_rms_dps"],
            acc_rms_g=m["acc_band_rms_g"],
            peak_hz=m["gyro_peak_hz"] if m["tremor_present"] else np.nan,
            tremor_present=bool(m["tremor_present"]),
            tremor_time_pct=tc["tremor_time_pct"],
            valid_data_pct=m["valid_data_pct"],
            movement=bool(kind != "tremor_kinetic" and move > C.INTRAOP_MOVE_RMS_DPS),
        )
        if not np.isfinite(out["gyro_rms_dps"]):
            out["quality"] = "sensor data incomplete"
    if expect_s:
        out["valid_data_pct"] *= min(1.0, dur / expect_s)
    if out["valid_data_pct"] < C.INTRAOP_MIN_VALID_PCT:
        out["quality"] = "too many gaps"
    return out


# ---------------------------------------------------------------- comparisons
def _washed(t: dict, washout_min_s: float) -> bool:
    return t["since_off_s"] is None or t["since_off_s"] >= washout_min_s


def _judge(t: dict, ref: dict | None, missing: str) -> tuple[str, float, float]:
    """(status, % reduction, log10 ratio) of a trial against its reference."""
    if ref is None:
        return missing, np.nan, np.nan
    if not ref["m"]["tremor_present"]:
        return "no tremor at reference", np.nan, np.nan
    r, r0 = t["m"]["gyro_rms_dps"], ref["m"]["gyro_rms_dps"]
    return OK, float(100 * (1 - r / r0)), float(np.log10(max(r, 1e-6) / r0))


def assess(trials: list[dict], kinds: dict[str, str], washout_min_s: float) -> None:
    """Fill status, ref, reduction_pct, log_ratio and flags of every trial, in place.

    ``trial["m"]``: output of ``trial_metrics`` for the main sensor of the tested limb."""
    for i, t in enumerate(trials):
        t.update(ref=None, reduction_pct=np.nan, log_ratio=np.nan, flags=[])
        m = t.get("m") or {"quality": "no sensor on the tested limb"}
        if m.get("movement"):
            t["flags"].append("movement")
        on = t["amplitude"] > 0
        if not _washed(t, washout_min_s):
            t["flags"].append("carry-over possible" if on else "washout incomplete")
        if not t["accepted"]:
            t["status"] = "rejected"
        elif m["quality"] != OK:
            t["status"] = m["quality"]
        elif kinds.get(t["task"]) == "brady_tapping":
            t["status"] = "see tapping measures"
        elif not on:
            t["status"] = "reference" if t["stage"] != "pre_insertion" else "before insertion"
        else:
            off = [
                r
                for r in trials[:i]
                if r["accepted"]
                and r["amplitude"] == 0
                and r["stage"] != "pre_insertion"
                and all(r[k] == t[k] for k in ("task", "side", "track", "depth_mm"))
                and (r.get("m") or {}).get("quality") == OK
            ]
            washed = [r for r in off if _washed(r, washout_min_s)]
            missing = "washout incomplete at reference" if off else "no stim-off reference here"
            ref = washed[-1] if washed else None
            t["status"], t["reduction_pct"], t["log_ratio"] = _judge(t, ref, missing)
            t["ref"] = ref["trial"] if ref else None
            if ref and ref["m"].get("movement"):
                t["flags"].append("movement at reference")


def usable_reference(trials, task, side, track, depth_mm, washout_min_s) -> dict | None:
    """The stim-off trial a new trial at this position would be compared with."""
    probe = {
        "trial": 0,
        "task": task,
        "side": side,
        "stage": "stimulation",
        "track": track,
        "depth_mm": depth_mm,
        "amplitude": 1.0,
        "since_off_s": None,
        "accepted": True,
        "m": {"quality": OK, "gyro_rms_dps": 1.0, "tremor_present": True},
    }
    assess([*trials, probe], {}, washout_min_s)
    if probe["status"] != OK:
        return None
    return next(t for t in trials if t["trial"] == probe["ref"])


def insertion_effect(trials: list[dict], kinds: dict[str, str], washout_min_s: float) -> list[dict]:
    good = [
        t
        for t in trials
        if t["accepted"]
        and (t.get("m") or {}).get("quality") == OK
        and kinds.get(t["task"], "").startswith("tremor")
        and t["amplitude"] == 0
        and _washed(t, washout_min_s)
    ]
    rows = []
    for stage in ("post_mer", "post_lead"):
        for task in dict.fromkeys(t["task"] for t in good):
            post = next((t for t in good if t["stage"] == stage and t["task"] == task), None)
            if post is None:
                continue
            pre = [t for t in good if t["stage"] == "pre_insertion" and t["task"] == task]
            pre = [t for t in pre if t["trial"] < post["trial"]]
            status, red, lr = _judge(post, pre[-1] if pre else None, "no trial before insertion")
            rows.append(
                {
                    "stage": stage,
                    "task": task,
                    "pre_trial": pre[-1]["trial"] if pre else None,
                    "post_trial": post["trial"],
                    "pre_rms_dps": pre[-1]["m"]["gyro_rms_dps"] if pre else np.nan,
                    "post_rms_dps": post["m"]["gyro_rms_dps"],
                    "reduction_pct": red,
                    "log_ratio": lr,
                    "status": status,
                }
            )
    return rows


def dose_response(trials: list[dict], effects: list[dict], core_task: str) -> list[dict]:
    """One entry per stimulated configuration: curve, reduction thresholds, side effects.

    Only the core task counts. Repeats at one amplitude are averaged. A threshold is the lowest
    tested amplitude that reaches the cut; ``held`` is False if a higher one falls below it."""

    def key(r):
        return tuple(r[k] for k in CONFIG)

    on = [t for t in trials if t["amplitude"] > 0 and t["accepted"]]
    se = [e for e in effects if e["amplitude"] > 0]
    out = []
    for k in dict.fromkeys([key(t) for t in on] + [key(e) for e in se]):
        mine = [t for t in on if key(t) == k and t["task"] == core_task and t["status"] == OK]
        by_amp: dict[float, list[float]] = {}
        for t in mine:
            by_amp.setdefault(t["amplitude"], []).append(t["reduction_pct"])
        curve = [(a, float(np.mean(v)), len(v)) for a, v in sorted(by_amp.items())]
        mine_se = [e for e in se if key(e) == k]
        limits = [e["amplitude"] for e in mine_se if e["limiting"]]
        tested = [t["amplitude"] for t in on if key(t) == k] + [e["amplitude"] for e in mine_se]
        row = dict(zip(CONFIG, k, strict=True))
        row.update(
            curve=curve,
            effects=mine_se,
            max_tested=max(tested),
            side_effect_threshold=min(limits) if limits else np.nan,
        )
        for cut in C.INTRAOP_REDUCTION_CUTS:
            hit = next((a for a, r, _ in curve if r >= cut), np.nan)
            row[f"amp_{cut:.0f}"] = hit
            row[f"held_{cut:.0f}"] = all(r >= cut for a, r, _ in curve if a >= hit)
        row["window"] = row["side_effect_threshold"] - row[f"amp_{C.INTRAOP_REDUCTION_CUTS[0]:.0f}"]
        out.append(row)
    return out


# ---------------------------------------------------------------- whole session
@dataclass
class IntraopResult:
    session_dir: Path
    meta: dict
    events: list[dict]
    trials: list[dict]
    insertion: list[dict]
    doses: list[dict]
    effects: list[dict]
    site: str | None
    site_tap: str | None
    kinds: dict[str, str] = field(default_factory=dict)

    def trials_csv(self) -> pd.DataFrame:
        """Tidy: one row per trial and sensor. The comparison columns belong to ``main`` rows."""
        by_trial: dict[int, list[str]] = {}
        for e in self.effects:
            if e["trial"]:
                name = f"{e['effect']} ({'persistent' if e['persistent'] else 'transient'})"
                by_trial.setdefault(e["trial"], []).append(name)
        rows = []
        for t in self.trials:
            head = {k: t[k] for k in ("trial", "task", "side", "stage", "t0", "t1")}
            head.update({k: t[k] for k in STIM_FIELDS})
            s = t["score"] or {}
            tail = {
                "since_off_s": t["since_off_s"],
                "settings_corrected": t["corrected"],
                "side_effects": "; ".join(by_trial.get(t["trial"], [])),
                "score_scale": s.get("scale", ""),
                "score_item": s.get("item", ""),
                "score_value": s.get("value", ""),
                "note": t["note"],
            }
            for site, m in sorted(t["sensors"].items()) or [("", {})]:
                main = site == t["main_site"]
                cmp_ = {
                    "status": t["status"] if main else "",
                    "reference_trial": t["ref"] if main else None,
                    "reduction_pct": t["reduction_pct"] if main else np.nan,
                    "log10_ratio": t["log_ratio"] if main else np.nan,
                    "flags": "; ".join(t["flags"]) if main else "",
                }
                rows.append({**head, "site": site, "main": main, **cmp_, **m, **tail})
        return pd.DataFrame(rows)


def analyze_intraop(session_dir: Path | str) -> IntraopResult:
    d = Path(session_dir)
    df, meta, events = read_session(d)
    cfg = meta["intraop"]
    kinds = {t["name"]: t["analysis"] for t in cfg["tasks"]}
    fs = C.FS
    trials = trials_from_events(events)
    # a rejected trial stays in the table with its numbers, but is never used
    keep = [e for e in events if not (e["kind"] == "epoch_qc" and e["data"]["status"] == "reject")]
    df, _ = apply_qc(df, keep)
    sites = {s for s in meta["sensor_map"].values() if s != "unused"}
    have = set(df["site"].unique()) & sites
    site, tap = tested_site(have, cfg["side"]), tested_site(have, cfg["side"], TAP_SITES)
    groups = dict(tuple(df[df["site"].isin(sites)].groupby("task")))
    last_rest: dict[tuple, np.ndarray] = {}
    for t in trials:
        kind = kinds.get(t["task"], "none")
        t["main_site"] = tap if kind == "brady_tapping" else site
        t["sensors"] = {}
        g = groups.get(t["name"])
        for s, rows in g.groupby("site") if g is not None else ():
            if len(rows) < 20:
                continue
            arr = sensor_arrays(rows.sort_values("host_ts_ns", kind="stable"), fs)
            m = trial_metrics(arr, kind, fs, t["t1"] - t["t0"])
            if s == t["main_site"] and m["quality"] == OK and t["accepted"]:
                cond = (t["track"], t["depth_mm"], t["cathode"], t["anode"], t["amplitude"])
                cond += (t["stage"] == "pre_insertion",)
                if kind == "tremor_rest":
                    last_rest[cond] = principal_axis(prep_gyro(arr["gyro"], fs))[0]
                elif kind == "tremor_postural" and cond in last_rest:
                    pa = principal_axis(prep_gyro(arr["gyro"], fs))[0]
                    m["reemergent_latency_s"] = reemergent_latency(pa, last_rest[cond], fs)
            t["sensors"][s] = m
        t["m"] = t["sensors"].get(t["main_site"])
    washout = float(cfg["washout_min_s"])
    assess(trials, kinds, washout)
    effects = side_effects_from_events(events)
    return IntraopResult(
        d,
        meta,
        events,
        trials,
        insertion_effect(trials, kinds, washout),
        dose_response(trials, effects, cfg["core_task"]),
        effects,
        site,
        tap,
        kinds,
    )
