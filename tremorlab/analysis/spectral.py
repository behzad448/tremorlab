"""Spectral estimates: Welch PSD, peak refinement, band RMS, entropy, coherence."""

from __future__ import annotations

import numpy as np
from scipy import signal

from . import constants as C
from .preprocess import butter, filtfilt


def welch(x, fs: float = C.FS, seg_s: float = C.WELCH_SEG_S):
    """PSD summed over columns (axes) if x is 2-D."""
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    nper = int(min(seg_s * fs, x.shape[0]))
    if nper < 8:
        return np.array([]), np.array([])
    f, p = signal.welch(
        x,
        fs=fs,
        window="hann",
        nperseg=nper,
        noverlap=int(nper * C.WELCH_OVERLAP),
        axis=0,
        detrend="constant",
    )
    return f, p.sum(axis=1)


def peak(f, p, band=C.TREMOR_BAND):
    """Dominant peak in band with parabolic refinement. Returns dict (NaN if none)."""
    out = {"freq": np.nan, "power": np.nan, "half_width": np.nan, "ratio": np.nan}
    if len(f) == 0:
        return out
    m = (f >= band[0]) & (f <= band[1])
    if not m.any():
        return out
    idx = np.where(m)[0]
    k = idx[np.argmax(p[idx])]
    fk = f[k]
    if 0 < k < len(p) - 1:
        a, b, c = np.log(p[k - 1] + 1e-30), np.log(p[k] + 1e-30), np.log(p[k + 1] + 1e-30)
        den = a - 2 * b + c
        d = 0.5 * (a - c) / den if den != 0 else 0.0
        d = float(np.clip(d, -0.5, 0.5))
        fk = f[k] + d * (f[1] - f[0])
    # half width: full width at half maximum, in Hz
    half = p[k] / 2
    lo = k
    while lo > 0 and p[lo] > half:
        lo -= 1
    hi = k
    while hi < len(p) - 1 and p[hi] > half:
        hi += 1
    df = f[1] - f[0]
    near = (f >= fk - C.PEAK_RATIO_HALFWIDTH_HZ) & (f <= fk + C.PEAK_RATIO_HALFWIDTH_HZ)
    total = p[(f >= C.BAND_LO_HZ) & (f <= C.BAND_HI_HZ)].sum()
    out.update(
        freq=float(fk),
        power=float(p[k]),
        half_width=float((hi - lo) * df),
        ratio=float(p[near].sum() / total) if total > 0 else np.nan,
    )
    return out


def band_rms(x, band, fs: float = C.FS) -> float:
    """RMS of the vector magnitude after zero-phase band-pass."""
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    if x.shape[0] < 30:
        return np.nan
    y = filtfilt(butter("bandpass", band, fs), x)
    return float(np.sqrt(np.mean(np.sum(y**2, axis=1))))


def spectral_entropy(f, p, band=(C.BAND_LO_HZ, C.BAND_HI_HZ)) -> float:
    m = (f >= band[0]) & (f <= band[1])
    q = p[m]
    s = q.sum()
    if s <= 0 or len(q) < 2:
        return np.nan
    q = q / s
    q = q[q > 0]
    return float(-(q * np.log(q)).sum() / np.log(m.sum()))


def instantaneous_freq_sd(x, f0: float, fs: float = C.FS, bw: float = 1.5) -> float:
    """Tremor stability index: SD of Hilbert instantaneous frequency around the peak."""
    if not np.isfinite(f0) or len(x) < fs:
        return np.nan
    lo = max(0.5, f0 - bw)
    y = filtfilt(butter("bandpass", (lo, f0 + bw), fs), np.asarray(x, float))
    ph = np.unwrap(np.angle(signal.hilbert(y)))
    inst = np.diff(ph) * fs / (2 * np.pi)
    trim = int(fs * 0.5)
    inst = inst[trim:-trim] if len(inst) > 2 * trim + 2 else inst
    return float(np.std(inst))


def coherence_at(x, y, f0: float, fs: float = C.FS, seg_s: float = C.WELCH_SEG_S):
    """Magnitude-squared coherence and phase (deg) at f0. Also returns the full curve."""
    n = int(min(seg_s * fs, len(x), len(y)))
    if n < 16:
        return np.nan, np.nan, np.array([]), np.array([])
    m = min(len(x), len(y))
    x, y = np.asarray(x[:m], float), np.asarray(y[:m], float)
    f, coh = signal.coherence(x, y, fs=fs, nperseg=n)
    _, pxy = signal.csd(x, y, fs=fs, nperseg=n)
    if not np.isfinite(f0):
        return np.nan, np.nan, f, coh
    k = int(np.argmin(np.abs(f - f0)))
    return float(coh[k]), float(np.degrees(np.angle(pxy[k]))), f, coh


def rolling_band_power(x, band, fs: float = C.FS, win_s: float = C.DYSK_WINDOW_S):
    """Per-window (band power fraction, spectral entropy) for the dyskinesia indicator."""
    x = np.asarray(x, float)
    n = int(win_s * fs)
    out = []
    for s in range(0, max(0, len(x) - n + 1), n):
        f, p = welch(x[s : s + n], fs)
        if len(f) == 0:
            continue
        tot = p[(f >= C.BAND_LO_HZ) & (f <= C.BAND_HI_HZ)].sum()
        bp = p[(f >= band[0]) & (f <= band[1])].sum()
        out.append((bp / tot if tot > 0 else np.nan, spectral_entropy(f, p)))
    return out
