"""Session analysis: raw.parquet -> tidy metrics table + figure data."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..record.writer import apply_qc, read_session
from . import constants as C
from . import spectral as S
from .brady import tapping_metrics
from .gait import gait_metrics
from .preprocess import prep_gyro, principal_axis, sensor_arrays
from .tremor import reemergent_latency, timecourse_metrics, tremor_metrics, tremor_timecourse

UNITS = {
    "gyro_peak_hz": "Hz",
    "gyro_peak_half_width_hz": "Hz",
    "gyro_peak_power_ratio": "",
    "gyro_peak_snr_db": "dB",
    "gyro_band_rms_dps": "deg/s",
    "tremor_amplitude_pp_deg": "deg",
    "valid_data_pct": "%",
    "tremor_time_pct": "% of time",
    "tremor_rms_p90_dps": "deg/s",
    "tremor_freq_sd_hz": "Hz",
    "coherence_95_level": "",
    "log_gyro_band_rms": "log10 deg/s",
    "acc_peak_hz": "Hz",
    "acc_band_rms_g": "g",
    "log_acc_band_rms": "log10 g",
    "tremor_stability_index_hz": "Hz",
    "spectral_entropy": "",
    "dyskinesia_band_fraction": "",
    "dyskinesia_entropy": "",
    "tremor_present": "flag",
    "reemergent_latency_s": "s",
    "coherence": "",
    "phase_deg": "deg",
    "coherence_freq_hz": "Hz",
    "ortho_peak_hz": "Hz",
    "orthostatic_flag": "flag",
    "tap_count": "n",
    "tap_freq_hz": "Hz",
    "amp_mean_deg": "deg",
    "decrement_slope_pct": "%/cycle",
    "amp_last_first_ratio": "",
    "interval_cv": "",
    "halts": "n",
    "peak_vel_dps": "deg/s",
    "steps": "n",
    "cadence_spm": "steps/min",
    "stride_time_s": "s",
    "stride_time_cv": "",
    "step_time_asymmetry": "",
    "turns": "n",
    "arm_swing_asymmetry": "",
}

MIN_TASK_S = 2.0


@dataclass
class AnalysisResult:
    session_dir: Path
    meta: dict
    events: list[dict]
    metrics: pd.DataFrame
    quality: pd.DataFrame
    psd: dict = field(default_factory=dict)  # task -> {site: (f, p)}
    coh: dict = field(default_factory=dict)  # task -> {pair: (f, c)}
    windows: list = field(default_factory=list)
    course: dict = field(default_factory=dict)  # task -> {site: tremor_timecourse}


def _homologous_pairs(sites: dict[int, str]) -> list[tuple[int, int, str]]:
    out = []
    by_site = {v: k for k, v in sites.items()}
    for sid, site in sites.items():
        if site.startswith("L "):
            other = "R " + site[2:]
            if other in by_site:
                out.append((sid, by_site[other], site[2:]))
    return out


def analyze_session(session_dir: Path | str) -> AnalysisResult:
    d = Path(session_dir)
    df, meta, events = read_session(d)
    df, windows = apply_qc(df, events)  # rejected epochs and trimmed margins are excluded
    fs = float(meta.get("nominal_hz", C.FS))
    task_kind = {t["name"]: t.get("analysis", "none") for t in meta.get("tasks", [])}
    task_side = {t["name"]: t.get("side", "") for t in meta.get("tasks", [])}
    sites = {int(s): str(g["site"].iloc[0]) for s, g in df.groupby("sensor_id")}
    rows: list[dict] = []
    psd: dict = {}
    coh: dict = {}
    course: dict = {}

    def add(task, kind, sid, metric, value):
        rows.append(
            {
                "task": task,
                "analysis": kind,
                "sensor_id": sid,
                "site": sites.get(sid, sid) if isinstance(sid, int) else sid,
                "metric": metric,
                "value": float(value) if value is not None else np.nan,
                "unit": UNITS.get(metric, ""),
            }
        )

    # arrays per task x sensor
    arrays: dict[tuple[str, int], dict] = {}
    for (task, sid), g in df.groupby(["task", "sensor_id"]):
        if not task:
            continue
        g = g.sort_values("host_ts_ns", kind="stable")
        if g["t_s"].iloc[-1] - g["t_s"].iloc[0] < MIN_TASK_S:
            continue
        arrays[(task, int(sid))] = sensor_arrays(g, fs)

    rest_pa: dict[int, np.ndarray] = {}
    for (task, sid), arr in arrays.items():
        if task_kind.get(task) == "tremor_rest" and sid not in rest_pa:
            rest_pa[sid] = principal_axis(prep_gyro(arr["gyro"], fs))[0]

    seen: set[str] = set()
    for task, _t0, _t1 in windows:
        if task in seen:
            continue
        seen.add(task)
        kind = task_kind.get(task, "none")
        sids = sorted(s for (t, s) in arrays if t == task)
        if not sids:
            continue
        if kind.startswith("tremor"):
            psd[task] = {}
            course[task] = {}
            pa_by: dict[int, np.ndarray] = {}
            rms_by: dict[int, float] = {}
            peak_by: dict[int, float] = {}
            for sid in sids:
                m = tremor_metrics(arrays[(task, sid)], fs)
                psd[task][sites[sid]] = m.pop("_psd")
                pa_by[sid] = m.pop("_pa")
                rms_by[sid] = m["gyro_band_rms_dps"]
                peak_by[sid] = m["gyro_peak_hz"]
                tc = course[task][sites[sid]] = tremor_timecourse(arrays[(task, sid)], fs)
                m.update(timecourse_metrics(tc))
                for k, v in m.items():
                    add(task, kind, sid, k, v)
                # intraop: the first rest trial is another condition; see analysis.intraop
                if kind == "tremor_postural" and not meta.get("intraop"):
                    add(
                        task,
                        kind,
                        sid,
                        "reemergent_latency_s",
                        reemergent_latency(pa_by[sid], rest_pa.get(sid), fs),
                    )
                if kind == "tremor_orthostatic":
                    f, p = S.welch(prep_gyro(arrays[(task, sid)]["acc"], fs), fs)
                    add(task, kind, sid, "ortho_peak_hz", S.peak(f, p, C.ORTHO_BAND)["freq"])
            coh[task] = {}
            for a, b, name in _homologous_pairs({s: sites[s] for s in sids}):
                if kind == "tremor_orthostatic":
                    fa, pa_ = S.welch(prep_gyro(arrays[(task, a)]["acc"], fs), fs)
                    f0 = S.peak(fa, pa_, C.ORTHO_BAND)["freq"]
                    xa = principal_axis(prep_gyro(arrays[(task, a)]["acc"], fs))[0]
                    xb = principal_axis(prep_gyro(arrays[(task, b)]["acc"], fs))[0]
                else:
                    f0 = peak_by[a] if rms_by[a] >= rms_by[b] else peak_by[b]
                    xa, xb = pa_by[a], pa_by[b]
                c, ph, f, cc = S.coherence_at(xa, xb, f0, fs)
                pair = f"{sites[a]} | {sites[b]}"
                coh[task][name] = (f, cc)
                add(task, kind, pair, "coherence_freq_hz", f0)
                add(task, kind, pair, "coherence", c)
                level = S.coherence_threshold(min(len(xa), len(xb)), fs)
                add(task, kind, pair, "coherence_95_level", level)
                add(task, kind, pair, "phase_deg", ph)
                if kind == "tremor_orthostatic" and "ankle" in name:
                    flag = (
                        np.isfinite(f0)
                        and C.ORTHO_BAND[0] <= f0 <= C.ORTHO_BAND[1]
                        and np.isfinite(c)
                        and c >= C.ORTHO_MIN_COHERENCE
                    )
                    add(task, kind, pair, "orthostatic_flag", float(flag))
        elif kind == "brady_tapping":
            prefix = {"left": "L ", "right": "R "}.get(task_side.get(task, ""), "")
            for sid in sids:
                hand = any(k in sites[sid] for k in ("index", "hand", "wrist"))
                if hand and sites[sid].startswith(prefix):  # only the limb under test
                    for k, v in tapping_metrics(arrays[(task, sid)]["gyro"], fs).items():
                        add(task, kind, sid, k, v)
        elif kind == "gait":
            by = {sites[s]: arrays[(task, s)]["gyro"] for s in sids}
            gm = gait_metrics(
                by.get("L ankle"),
                by.get("R ankle"),
                fs,
                trunk_gyro=by.get("sternum"),
                lwrist_gyro=by.get("L wrist"),
                rwrist_gyro=by.get("R wrist"),
            )
            for k, v in gm.items():
                add(task, kind, "gait", k, v)

    # data quality over the whole session
    q = []
    for sid, g in df.groupby("sensor_id"):
        g = g.sort_values("host_ts_ns", kind="stable")
        t = g["host_ts_ns"].to_numpy() / 1e9
        dur = t[-1] - t[0] if len(t) > 1 else 0.0
        arr = sensor_arrays(g, fs) if len(g) > 2 else {"n_gaps": 0}
        nan_rows = int(g[["ax", "gx", "roll"]].isna().any(axis=1).sum())
        q.append(
            {
                "sensor_id": int(sid),
                "site": sites[int(sid)],
                "samples": len(g),
                "duration_s": round(dur, 2),
                "rate_hz": round((len(g) - 1) / dur, 2) if dur > 0 else 0.0,
                "gaps": int(arr["n_gaps"]),
                "partial_samples": nan_rows,
            }
        )
    metrics = pd.DataFrame(
        rows, columns=["task", "analysis", "sensor_id", "site", "metric", "value", "unit"]
    )
    return AnalysisResult(d, meta, events, metrics, pd.DataFrame(q), psd, coh, windows, course)


def write_outputs(
    res: AnalysisResult, out_dir: Path | str | None = None, pdf: bool = False
) -> dict:
    from .report import render_report

    out = Path(out_dir) if out_dir else res.session_dir
    out.mkdir(parents=True, exist_ok=True)
    csv = out / "metrics.csv"
    res.metrics.to_csv(csv, index=False)
    html = out / "report.html"
    paths = {"metrics": csv, "report": html}
    if res.meta.get("intraop"):
        from .intraop import analyze_intraop
        from .intraop_report import render_intraop

        io_res = analyze_intraop(res.session_dir)
        paths["trials"] = out / "trials.csv"
        io_res.trials_csv().to_csv(paths["trials"], index=False)
        html.write_text(render_intraop(io_res, res), encoding="utf-8")
    else:
        html.write_text(render_report(res), encoding="utf-8")
    if pdf:
        try:
            import weasyprint  # type: ignore

            weasyprint.HTML(filename=str(html)).write_pdf(str(out / "report.pdf"))
            paths["pdf"] = out / "report.pdf"
        except ImportError:
            paths["pdf_error"] = "weasyprint not installed; use the browser's print dialog"
    return paths
