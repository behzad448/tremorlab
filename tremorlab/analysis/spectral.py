"""Spectral estimates: Welch PSD, peak refinement, band RMS, entropy, coherence."""

from __future__ import annotations

import numpy as np
from scipy import signal

from . import constants as C
from .preprocess import butter, filtfilt


def welch(x, fs: float = C.FS, seg_s: float = C.WELCH_SEG_S, valid=None):
    """PSD summed over columns (axes) if x is 2-D.

    ``valid``: boolean per sample; segments that contain an invalid sample are left out, so
    interpolated gaps do not shape the spectrum. Empty arrays if no clean segment is left."""
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    nper = int(min(seg_s * fs, x.shape[0]))
    if nper < 8:
        return np.array([]), np.array([])
    if valid is not None and not np.all(valid):
        step = nper - int(nper * C.WELCH_OVERLAP)
        starts = [s for s in range(0, len(x) - nper + 1, step) if np.all(valid[s : s + nper])]
        if not starts:
            return np.array([]), np.array([])
        psds = [welch(x[s : s + nper], fs, seg_s)[1] for s in starts]
        return np.fft.rfftfreq(nper, 1 / fs), np.mean(psds, axis=0)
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
    out = {"freq": np.nan, "power": np.nan, "half_width": np.nan, "ratio": np.nan, "snr_db": np.nan}
    if len(f) == 0:
        return out
    m = (f >= band[0]) & (f <= band[1])
    if not m.any():
        return out
    idx = np.where(m)[0]
    # Strongest local maximum. The plain maximum can be the band edge, where slow movement
    # below the band slopes into it; then there is no peak (snr 0 dB).
    tops = [i for i in idx if 0 < i < len(p) - 1 and p[i] >= p[i - 1] and p[i] > p[i + 1]]
    k = max(tops, key=lambda i: p[i]) if tops else idx[np.argmax(p[idx])]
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
    # peak height over the median of the rest of the band: near 0 dB when there is no peak
    rest = p[m & ~near]
    floor = np.median(rest) if len(rest) else 0.0
    snr = 0.0
    if tops and floor > 0 and p[k] > 0:
        snr = float(10 * np.log10(p[k] / floor))
    total = p[(f >= C.BAND_LO_HZ) & (f <= C.BAND_HI_HZ)].sum()
    out.update(
        freq=float(fk),
        power=float(p[k]),
        half_width=float((hi - lo) * df),
        ratio=float(p[near].sum() / total) if total > 0 else np.nan,
        snr_db=snr,
    )
    return out


def band_rms(x, band, fs: float = C.FS, valid=None) -> float:
    """RMS of the vector magnitude after zero-phase band-pass."""
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    if x.shape[0] < 30:
        return np.nan
    y = filtfilt(butter("bandpass", band, fs), x)
    if valid is not None:
        y = y[valid]
        if len(y) < 30:
            return np.nan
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


def instantaneous_freq_sd(x, f0: float, fs: float = C.FS, bw: float = 1.5, valid=None) -> float:
    """Tremor stability index: SD of Hilbert instantaneous frequency around the peak."""
    if not np.isfinite(f0) or len(x) < fs:
        return np.nan
    lo = max(0.5, f0 - bw)
    y = filtfilt(butter("bandpass", (lo, f0 + bw), fs), np.asarray(x, float))
    ph = np.unwrap(np.angle(signal.hilbert(y)))
    inst = np.diff(ph) * fs / (2 * np.pi)
    keep = np.ones(len(inst), bool) if valid is None else np.asarray(valid[1:]).copy()
    trim = int(fs * 0.5)
    if len(inst) > 2 * trim + 2:
        keep[:trim] = keep[-trim:] = False
    return float(np.std(inst[keep])) if keep.sum() > 2 else np.nan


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


def coherence_threshold(n: int, fs: float = C.FS, seg_s: float = C.WELCH_SEG_S) -> float:
    """95% level for zero coherence, 1 - 0.05^(1/(L-1)), L = non-overlapping segments in n.

    Counting only non-overlapping segments makes it conservative. NaN below 2 segments."""
    seg = int(n // (seg_s * fs))
    return float(1 - 0.05 ** (1 / (seg - 1))) if seg >= 2 else np.nan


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
