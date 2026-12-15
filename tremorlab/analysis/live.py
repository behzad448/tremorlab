"""Per-epoch summary for the live view (one task run, one sensor)."""

from __future__ import annotations

import numpy as np

from . import constants as C
from . import spectral as S
from .preprocess import (
    despread_bursts,
    estimate_rate,
    prep_acc,
    prep_gyro,
    resample_uniform,
    valid_samples,
)
from .tremor import tremor_metrics

AXES = ("X", "Y", "Z")
ACC_SATURATION_G = 15.9
GYRO_SATURATION_DPS = 1990.0


def epoch_summary(ts_ns: np.ndarray, val: np.ndarray, fs: float = C.FS) -> dict | None:
    """ts_ns: host timestamps; val: (n, 9) ax..yaw. None if the epoch is under 2 s."""
    if len(ts_ns) < 20 or ts_ns[-1] - ts_ns[0] < 2e9:
        return None
    rate = estimate_rate(np.asarray(ts_ns), fs)  # receivers do not all deliver fs
    ts = despread_bursts(np.asarray(ts_ns), rate)
    t = (ts - ts[0]) / 1e9
    val = np.asarray(val, float)
    _, acc, mask, n_gaps = resample_uniform(t, val[:, 0:3], fs, rate)
    _, gyro, _, _ = resample_uniform(t, val[:, 3:6], fs, rate)
    _, ang, _, _ = resample_uniform(t, val[:, 6:9], fs, rate)
    if len(acc) < 2 * fs or not np.isfinite(acc).all() or not np.isfinite(gyro).all():
        return None
    m = tremor_metrics({"acc": acc, "gyro": gyro, "angle": ang, "gap_mask": mask}, fs)
    present = bool(m["tremor_present"])
    g = prep_gyro(gyro, fs)
    ok = valid_samples(mask, len(acc), fs)
    fa, pa = S.welch(prep_acc(acc, fs), fs, valid=ok)
    sat = (np.abs(acc) > ACC_SATURATION_G).any(axis=1) | (np.abs(gyro) > GYRO_SATURATION_DPS).any(
        axis=1
    )
    tilt = ang[:, :2]  # roll, pitch; yaw drifts without a magnetometer
    return {
        "peak_hz": m["gyro_peak_hz"] if present else np.nan,
        "acc_rms_g": m["acc_band_rms_g"],
        "gyro_rms_dps": m["gyro_band_rms_dps"],
        "angle_deg": float(
            np.max(np.percentile(tilt, 97.5, axis=0) - np.percentile(tilt, 2.5, axis=0))
        ),
        "axis": AXES[int(np.argmax(g.var(axis=0)))],
        "tremor_present": present,
        "length_s": float(t[-1]),
        "artifact_pct": float(100.0 * (~ok | sat).mean()),
        "rate_hz": rate,
        "gaps": int(n_gaps),
        "psd_gyro": m["_psd"],
        "psd_acc": (fa, pa),
    }
