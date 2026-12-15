"""Resampling and filtering."""

from __future__ import annotations

import numpy as np
from scipy import signal

from . import constants as C

AXES_ACC = ("ax", "ay", "az")
AXES_GYRO = ("gx", "gy", "gz")


def estimate_rate(ts_ns: np.ndarray, nominal_hz: float = C.FS) -> float:
    """Sample rate measured from host timestamps, ignoring gaps.

    Samples delivered together share a timestamp, so each read contributes
    (time since the previous read) / (samples in it). Falls back to nominal when short.
    """
    t, count = np.unique(np.asarray(ts_ns, dtype=np.int64), return_counts=True)
    if len(t) < 5:
        return float(nominal_hz)
    dt, n = np.diff(t), count[1:]
    per = dt / n
    ok = per < C.GAP_FACTOR * np.median(per)
    return float(n[ok].sum() * 1e9 / dt[ok].sum())


def despread_bursts(ts_ns: np.ndarray, nominal_hz: float = C.FS) -> np.ndarray:
    """Samples that arrived in one serial chunk share a host timestamp; spread them back
    at the nominal period so the last sample keeps the chunk's timestamp."""
    ts = np.asarray(ts_ns, dtype=np.int64).copy()
    if len(ts) < 2:
        return ts
    period = int(1e9 / nominal_hz)
    out = ts.copy()
    i = 0
    n = len(ts)
    while i < n:
        j = i
        while j + 1 < n and ts[j + 1] == ts[i]:
            j += 1
        k = j - i + 1
        if k > 1:
            out[i : j + 1] = ts[j] - (np.arange(k)[::-1] * period)
        i = j + 1
    # keep monotonic
    return np.maximum.accumulate(out)


def resample_uniform(
    t_s: np.ndarray, x: np.ndarray, fs: float = C.FS, rate_hz: float | None = None
):
    """Linear interpolation onto a uniform grid. Returns (t_grid, x_grid, gap_mask, n_gaps).

    A gap is more than GAP_FACTOR sample periods at ``rate_hz`` (the sensor's own rate,
    default ``fs``)."""
    t_s = np.asarray(t_s, float)
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    if len(t_s) < 2:
        return t_s, x, np.zeros(len(t_s), bool), 0
    grid = np.arange(t_s[0], t_s[-1], 1.0 / fs)
    out = np.empty((len(grid), x.shape[1]))
    for k in range(x.shape[1]):
        col = x[:, k]
        ok = np.isfinite(col)
        out[:, k] = np.interp(grid, t_s[ok], col[ok]) if ok.sum() >= 2 else np.nan
    dt = np.diff(t_s)
    big = np.where(dt > C.GAP_FACTOR / (rate_hz or fs))[0]
    mask = np.zeros(len(grid), bool)
    for b in big:
        mask |= (grid > t_s[b]) & (grid < t_s[b + 1])
    return grid, out, mask, len(big)


def butter(kind: str, cut, fs: float = C.FS, order: int = C.FILTER_ORDER):
    return signal.butter(order, cut, btype=kind, fs=fs, output="sos")


def filtfilt(sos, x):
    x = np.asarray(x, float)
    padlen = min(3 * (2 * len(sos) + 1), x.shape[0] - 1)
    if x.shape[0] < 4:
        return x
    return signal.sosfiltfilt(sos, x, axis=0, padlen=padlen)


def prep_acc(x, fs: float = C.FS):
    """High-pass 0.5 Hz (zero phase), then 1-20 Hz band-pass."""
    y = filtfilt(butter("highpass", C.ACC_HP_HZ, fs), x)
    return filtfilt(butter("bandpass", (C.BAND_LO_HZ, min(C.BAND_HI_HZ, fs / 2 - 1)), fs), y)


def prep_gyro(x, fs: float = C.FS):
    y = signal.detrend(np.asarray(x, float), axis=0)
    return filtfilt(butter("bandpass", (C.BAND_LO_HZ, min(C.BAND_HI_HZ, fs / 2 - 1)), fs), y)


def principal_axis(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Project (n,3) onto its first principal direction. Returns (projection, direction)."""
    x = np.asarray(x, float)
    xc = x - np.nanmean(x, axis=0)
    xc = np.nan_to_num(xc)
    _, _, vt = np.linalg.svd(xc, full_matrices=False)
    v = vt[0]
    return xc @ v, v


def sensor_arrays(g, fs: float = C.FS):
    """From one sensor's rows (DataFrame sorted by host_ts_ns) to uniform arrays at ``fs``.

    Spreading and gap detection use the measured rate, which need not equal ``fs``."""
    rate = estimate_rate(g["host_ts_ns"].to_numpy(), fs)
    ts = despread_bursts(g["host_ts_ns"].to_numpy(), rate)
    t = (ts - ts[0]) / 1e9 + float(g["t_s"].iloc[0])
    t_grid, acc, mask, n_gaps = resample_uniform(t, g[list(AXES_ACC)].to_numpy(), fs, rate)
    _, gyro, _, _ = resample_uniform(t, g[list(AXES_GYRO)].to_numpy(), fs)
    _, ang, _, _ = resample_uniform(t, g[["roll", "pitch", "yaw"]].to_numpy(), fs)
    return {
        "t": t_grid,
        "acc": acc,
        "gyro": gyro,
        "angle": ang,
        "gap_mask": mask,
        "n_gaps": n_gaps,
        "rate_hz": rate,
    }


def slice_arrays(arr: dict, t0: float, t1: float) -> dict:
    """The part of ``sensor_arrays`` output between two session times (s)."""
    m = (arr["t"] >= t0) & (arr["t"] <= t1)
    return {k: v[m] if isinstance(v, np.ndarray) else v for k, v in arr.items()}


def valid_samples(gap_mask, n: int, fs: float = C.FS) -> np.ndarray:
    """True where data were measured; interpolated gaps and a short guard are False."""
    if gap_mask is None or not np.any(gap_mask):
        return np.ones(n, bool)
    k = 2 * int(C.GAP_GUARD_S * fs) + 1
    return ~np.convolve(gap_mask, np.ones(k), "same").astype(bool)
