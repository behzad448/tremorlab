"""Tremor metrics per task and sensor."""

from __future__ import annotations

import numpy as np
from scipy import signal

from . import constants as C
from . import spectral as S
from .preprocess import prep_acc, prep_gyro, principal_axis


def tremor_metrics(arr: dict, fs: float = C.FS, band=C.TREMOR_BAND) -> dict:
    """arr: output of preprocess.sensor_arrays (acc in g, gyro in deg/s)."""
    gyro = prep_gyro(arr["gyro"], fs)
    acc = prep_acc(arr["acc"], fs)
    fg, pg = S.welch(gyro, fs)
    fa, pa = S.welch(acc, fs)
    pkg = S.peak(fg, pg, band)
    pka = S.peak(fa, pa, band)
    g_rms = S.band_rms(arr["gyro"] - np.nanmean(arr["gyro"], axis=0), band, fs)
    a_rms = S.band_rms(arr["acc"] - np.nanmean(arr["acc"], axis=0), band, fs)
    pa_g, _ = principal_axis(gyro)
    tsi = S.instantaneous_freq_sd(pa_g, pkg["freq"], fs)
    dysk = S.rolling_band_power(pa_g, C.DYSK_BAND, fs)
    dysk_frac = float(np.nanmean([d[0] for d in dysk])) if dysk else np.nan
    dysk_ent = float(np.nanmean([d[1] for d in dysk])) if dysk else np.nan
    present = bool(np.isfinite(g_rms) and g_rms >= C.TREMOR_MIN_GYRO_RMS_DPS)
    return {
        "gyro_peak_hz": pkg["freq"],
        "gyro_peak_half_width_hz": pkg["half_width"],
        "gyro_peak_power_ratio": pkg["ratio"],
        "gyro_band_rms_dps": g_rms,
        "log_gyro_band_rms": float(np.log10(g_rms)) if g_rms and g_rms > 0 else np.nan,
        "acc_peak_hz": pka["freq"],
        "acc_band_rms_g": a_rms,
        "log_acc_band_rms": float(np.log10(a_rms)) if a_rms and a_rms > 0 else np.nan,
        "tremor_stability_index_hz": tsi,
        "spectral_entropy": S.spectral_entropy(fg, pg),
        "dyskinesia_band_fraction": dysk_frac,
        "dyskinesia_entropy": dysk_ent,
        "tremor_present": float(present),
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
