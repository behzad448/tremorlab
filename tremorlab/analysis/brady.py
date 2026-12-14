"""Bradykinesia from finger tapping (gyro on the index finger)."""

from __future__ import annotations

import numpy as np
from scipy import signal

from . import constants as C
from .preprocess import butter, filtfilt, principal_axis


def tapping_metrics(gyro: np.ndarray, fs: float = C.FS) -> dict:
    x = np.asarray(gyro, float)
    x = x - np.nanmean(x, axis=0)
    x = filtfilt(butter("lowpass", C.TAP_LOWPASS_HZ, fs), np.nan_to_num(x))
    pa, _ = principal_axis(x)
    if np.max(pa) < -np.min(pa):
        pa = -pa
    scale = np.percentile(np.abs(pa), 95) if len(pa) else 0
    nan = {
        k: np.nan
        for k in (
            "tap_count",
            "tap_freq_hz",
            "amp_mean_deg",
            "decrement_slope_pct",
            "amp_last_first_ratio",
            "interval_cv",
            "halts",
            "peak_vel_dps",
        )
    }
    if scale <= 0 or len(pa) < fs:
        return nan
    peaks, _ = signal.find_peaks(
        pa,
        distance=max(1, int(C.TAP_MIN_DISTANCE_S * fs)),
        prominence=C.TAP_PROMINENCE_FRACTION * scale,
    )
    if len(peaks) < 3:
        return {**nan, "tap_count": float(len(peaks))}
    # angular excursion per cycle: integral of |omega| between successive peaks / 2
    amps = np.array(
        [np.sum(np.abs(pa[a:b])) / fs / 2 for a, b in zip(peaks[:-1], peaks[1:], strict=True)]
    )
    intervals = np.diff(peaks) / fs
    idx = np.arange(len(amps))
    slope = np.polyfit(idx, amps, 1)[0] if len(amps) > 1 else np.nan
    third = max(1, len(amps) // 3)
    first, last = amps[:third].mean(), amps[-third:].mean()
    med = np.median(intervals)
    dur = (peaks[-1] - peaks[0]) / fs
    return {
        "tap_count": float(len(peaks)),
        "tap_freq_hz": float((len(peaks) - 1) / dur) if dur > 0 else np.nan,
        "amp_mean_deg": float(amps.mean()),
        "decrement_slope_pct": float(100 * slope / amps.mean()) if amps.mean() > 0 else np.nan,
        "amp_last_first_ratio": float(last / first) if first > 0 else np.nan,
        "interval_cv": float(np.std(intervals) / np.mean(intervals)),
        "halts": float(np.sum(intervals > C.HALT_FACTOR * med)),
        "peak_vel_dps": float(np.mean(pa[peaks])),
    }
