"""Tremor metrics per task and sensor."""

from __future__ import annotations

import numpy as np
from scipy import signal

from . import constants as C
from . import spectral as S
from .preprocess import butter, filtfilt, prep_acc, prep_gyro, principal_axis, valid_samples


def is_tremor(rms_dps: float, snr_db: float) -> bool:
    """Enough movement in the band, and a real spectral peak rather than broadband motion."""
    return bool(rms_dps >= C.TREMOR_MIN_GYRO_RMS_DPS and snr_db >= C.TREMOR_MIN_PEAK_SNR_DB)


def tremor_timecourse(arr: dict, fs: float = C.FS, band=C.TREMOR_BAND) -> dict:
    """Frequency, RMS and presence in sliding windows. Windows with too many gaps are NaN."""
    gyro = prep_gyro(arr["gyro"], fs)
    ok = valid_samples(arr.get("gap_mask"), len(gyro), fs)
    y = filtfilt(butter("bandpass", band, fs), gyro)
    n, step = int(C.COURSE_WINDOW_S * fs), int(C.COURSE_STEP_S * fs)
    rows = []
    for s in range(0, len(gyro) - n + 1, step):
        v = ok[s : s + n]
        t = float(arr["t"][s] + C.COURSE_WINDOW_S / 2)
        if v.mean() < C.COURSE_MIN_VALID:
            rows.append((t, np.nan, np.nan, np.nan))
            continue
        pk = S.peak(*S.welch(gyro[s : s + n], fs), band)
        rms = float(np.sqrt(np.mean(np.sum(y[s : s + n][v] ** 2, axis=1))))
        there = is_tremor(rms, pk["snr_db"])
        rows.append((t, pk["freq"] if there else np.nan, rms, float(there)))
    a = np.array(rows, float).reshape(-1, 4)
    return {"t": a[:, 0], "freq": a[:, 1], "rms": a[:, 2], "present": a[:, 3]}


def timecourse_metrics(tc: dict) -> dict:
    used = np.isfinite(tc["present"])
    if not used.any():
        return {k: np.nan for k in ("tremor_time_pct", "tremor_rms_p90_dps", "tremor_freq_sd_hz")}
    f = tc["freq"][np.isfinite(tc["freq"])]
    return {
        "tremor_time_pct": float(100 * tc["present"][used].mean()),
        "tremor_rms_p90_dps": float(np.percentile(tc["rms"][used], 90)),
        "tremor_freq_sd_hz": float(f.std()) if len(f) > 1 else np.nan,
    }


def tremor_metrics(arr: dict, fs: float = C.FS, band=C.TREMOR_BAND) -> dict:
    """arr: output of preprocess.sensor_arrays (acc in g, gyro in deg/s)."""
    gyro = prep_gyro(arr["gyro"], fs)
    acc = prep_acc(arr["acc"], fs)
    ok = valid_samples(arr.get("gap_mask"), len(gyro), fs)
    fg, pg = S.welch(gyro, fs, valid=ok)
    fa, pa = S.welch(acc, fs, valid=ok)
    pkg = S.peak(fg, pg, band)
    pka = S.peak(fa, pa, band)
    g_rms = S.band_rms(arr["gyro"] - np.nanmean(arr["gyro"], axis=0), band, fs, ok)
    a_rms = S.band_rms(arr["acc"] - np.nanmean(arr["acc"], axis=0), band, fs, ok)
    pa_g, _ = principal_axis(gyro)
    tsi = S.instantaneous_freq_sd(pa_g, pkg["freq"], fs, valid=ok)
    dysk = S.rolling_band_power(pa_g, C.DYSK_BAND, fs)
    dysk_frac = float(np.nanmean([d[0] for d in dysk])) if dysk else np.nan
    dysk_ent = float(np.nanmean([d[1] for d in dysk])) if dysk else np.nan
    present = is_tremor(g_rms, pkg["snr_db"])
    # peak-to-peak rotation of a sinusoid with this RMS velocity at the peak frequency
    amp = 2 * np.sqrt(2) * g_rms / (2 * np.pi * pkg["freq"]) if present else np.nan
    return {
        "gyro_peak_hz": pkg["freq"],
        "gyro_peak_half_width_hz": pkg["half_width"],
        "gyro_peak_power_ratio": pkg["ratio"],
        "gyro_peak_snr_db": pkg["snr_db"],
        "gyro_band_rms_dps": g_rms,
        "tremor_amplitude_pp_deg": float(amp),
        "log_gyro_band_rms": float(np.log10(g_rms)) if g_rms and g_rms > 0 else np.nan,
        "acc_peak_hz": pka["freq"],
        "acc_band_rms_g": a_rms,
        "log_acc_band_rms": float(np.log10(a_rms)) if a_rms and a_rms > 0 else np.nan,
        "tremor_stability_index_hz": tsi,
        "spectral_entropy": S.spectral_entropy(fg, pg),
        "dyskinesia_band_fraction": dysk_frac,
        "dyskinesia_entropy": dysk_ent,
        "tremor_present": float(present),
        "valid_data_pct": float(100 * ok.mean()) if len(ok) else np.nan,
        "_psd": (fg, pg),
        "_pa": pa_g,
    }


def causal_envelope(x, fs: float = C.FS, band=C.TREMOR_BAND, smooth_hz: float = 1.0):
    """Causal band-pass, rectify, causal low-pass: usable for onset latency."""
    sos = signal.butter(2, band, btype="bandpass", fs=fs, output="sos")
    y = np.abs(signal.sosfilt(sos, np.asarray(x, float)))
    sos2 = signal.butter(2, smooth_hz, btype="lowpass", fs=fs, output="sos")
    return signal.sosfilt(sos2, y)


def reemergent_latency(post_pa, rest_pa, fs: float = C.FS) -> float:
    """Seconds from posture onset until tremor re-emerges above a rest-derived threshold.

    Requires a quiet phase (envelope below threshold) first; NaN otherwise.
    """
    if rest_pa is None or len(rest_pa) < fs or len(post_pa) < fs:
        return np.nan
    rest_env = causal_envelope(rest_pa, fs)
    thr = C.REEMERGENT_THRESHOLD_FRACTION * float(np.median(rest_env[int(fs) :]))
    if thr <= 0:
        return np.nan
    env = causal_envelope(post_pa, fs)
    lim = int(min(len(env), C.REEMERGENT_MAX_S * fs))
    quiet = np.where(env[:lim] < thr)[0]
    if len(quiet) == 0:
        return np.nan
    after = np.where(env[quiet[0] : lim] >= thr)[0]
    if len(after) == 0:
        return np.nan
    return float((quiet[0] + after[0]) / fs)
