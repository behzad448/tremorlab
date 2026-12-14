"""Gait from ankle gyro swing peaks, trunk yaw rate and wrist arm swing."""

from __future__ import annotations

import numpy as np
from scipy import signal

from . import constants as C
from .preprocess import butter, filtfilt, principal_axis


def swing_peaks(gyro: np.ndarray, fs: float = C.FS) -> np.ndarray:
    x = filtfilt(butter("lowpass", 6.0, fs), np.nan_to_num(np.asarray(gyro, float)))
    pa, _ = principal_axis(x)
    if np.max(pa) < -np.min(pa):
        pa = -pa
    pk, _ = signal.find_peaks(pa, height=C.SWING_MIN_DPS, distance=int(C.SWING_MIN_DISTANCE_S * fs))
    return pk


def turns(yaw_rate: np.ndarray, fs: float = C.FS) -> int:
    x = np.abs(filtfilt(butter("lowpass", 2.0, fs), np.nan_to_num(np.asarray(yaw_rate, float))))
    above = x > C.TURN_RATE_DPS
    n = 0
    run = 0
    for a in above:
        run = run + 1 if a else 0
        if run == int(C.TURN_MIN_S * fs):
            n += 1
    return n


def gait_metrics(
    left_gyro, right_gyro, fs: float = C.FS, trunk_gyro=None, lwrist_gyro=None, rwrist_gyro=None
) -> dict:
    nan = np.nan
    out = {
        "steps": nan,
        "cadence_spm": nan,
        "stride_time_s": nan,
        "stride_time_cv": nan,
        "step_time_asymmetry": nan,
        "turns": nan,
        "arm_swing_asymmetry": nan,
    }
    if left_gyro is None or right_gyro is None:
        return out
    pl, pr = swing_peaks(left_gyro, fs), swing_peaks(right_gyro, fs)
    if len(pl) < 3 or len(pr) < 3:
        return {**out, "steps": float(len(pl) + len(pr))}
    dur = min(len(left_gyro), len(right_gyro)) / fs
    strides = np.concatenate([np.diff(pl), np.diff(pr)]) / fs
    allp = np.array(
        sorted(
            list(zip(pl, [0] * len(pl), strict=True)) + list(zip(pr, [1] * len(pr), strict=True))
        )
    )
    lr, rl = [], []
    for (t0, s0), (t1, s1) in zip(allp[:-1], allp[1:], strict=True):
        if s0 == 0 and s1 == 1:
            lr.append((t1 - t0) / fs)
        elif s0 == 1 and s1 == 0:
            rl.append((t1 - t0) / fs)
    asym = (abs(np.mean(lr) - np.mean(rl)) / np.mean(lr + rl)) if lr and rl else nan
    out.update(
        steps=float(len(pl) + len(pr)),
        cadence_spm=float((len(pl) + len(pr)) / dur * 60),
        stride_time_s=float(np.mean(strides)),
        stride_time_cv=float(np.std(strides) / np.mean(strides)),
        step_time_asymmetry=float(asym),
    )
    if trunk_gyro is not None:
        out["turns"] = float(turns(np.asarray(trunk_gyro)[:, 2], fs))
    if lwrist_gyro is not None and rwrist_gyro is not None:
        lw = np.sqrt(np.mean(principal_axis(np.nan_to_num(lwrist_gyro))[0] ** 2))
        rw = np.sqrt(np.mean(principal_axis(np.nan_to_num(rwrist_gyro))[0] ** 2))
        out["arm_swing_asymmetry"] = float(abs(lw - rw) / max(lw, rw)) if max(lw, rw) > 0 else nan
    return out
