"""Synthetic signal scenarios for the simulator and tests.

Nodes 1..6 map to the default template: L wrist, R wrist, L ankle, R ankle, sternum, head.
Each scenario returns accel (g), gyro (deg/s) and angle (deg) arrays of shape (n, 3).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SITES = {1: "L wrist", 2: "R wrist", 3: "L ankle", 4: "R ankle", 5: "sternum", 6: "head"}
TAP_SITES = {1: "L index", 2: "R index", 3: "L ankle", 4: "R ankle", 5: "sternum", 6: "head"}


@dataclass
class Planted:
    """Ground truth used by the smoke test and tests."""

    node: int
    freq_hz: float
    gyro_peak_dps: float
    acc_peak_g: float


def _noise(rng, n, scale):
    return rng.normal(0.0, scale, (n, 3))


def _base(t, rng, node):
    n = len(t)
    acc = _noise(rng, n, 0.003)
    acc[:, 2] += 1.0  # gravity on z
    gyro = _noise(rng, n, 0.3)
    angle = np.zeros((n, 3))
    angle[:, 2] = 10.0 * node  # constant heading per node
    return acc, gyro, angle


def _tone(t, f, amp, phase=0.0):
    return amp * np.sin(2 * np.pi * f * t + phase)


def quiet(t, node, rng):
    return _base(t, rng, node)


PD_REST = Planted(node=2, freq_hz=5.0, gyro_peak_dps=60.0, acc_peak_g=0.10)


def pd_rest_tremor(t, node, rng):
    acc, gyro, angle = _base(t, rng, node)
    if node == PD_REST.node:
        gyro[:, 0] += _tone(t, PD_REST.freq_hz, PD_REST.gyro_peak_dps)
        acc[:, 1] += _tone(t, PD_REST.freq_hz, PD_REST.acc_peak_g, np.pi / 2)
        angle[:, 0] += np.cumsum(gyro[:, 0]) * (t[1] - t[0] if len(t) > 1 else 0.01)
    return acc, gyro, angle


def et_postural(t, node, rng):
    acc, gyro, angle = _base(t, rng, node)
    if node in (1, 2):
        ph = 0.0 if node == 1 else 0.7
        gyro[:, 1] += _tone(t, 7.0, 40.0, ph)
        acc[:, 0] += _tone(t, 7.0, 0.08, ph)
    return acc, gyro, angle


def orthostatic(t, node, rng):
    acc, gyro, angle = _base(t, rng, node)
    if node in (3, 4, 5):
        amp = 0.05 if node != 5 else 0.02
        common = _tone(t, 15.0, 1.0)
        acc[:, 0] += amp * common
        gyro[:, 2] += 8.0 * common
    return acc, gyro, angle


def finger_tapping(t, node, rng):
    """3 Hz tapping on both index fingers; right hand amplitude decrements to 50%."""
    acc, gyro, angle = _base(t, rng, node)
    if node in (1, 2):
        tt = np.mod(t, 20.0)
        env = 1.0 - 0.5 * (tt / 20.0) if node == 2 else np.ones_like(t)
        gyro[:, 0] += 300.0 * env * np.sin(2 * np.pi * 3.0 * t)
        acc[:, 2] += 0.5 * env * np.sin(2 * np.pi * 3.0 * t)
    return acc, gyro, angle


def gait(t, node, rng):
    """Walking: 0.9 Hz stride per leg (L/R in antiphase), trunk turns every 20 s."""
    acc, gyro, angle = _base(t, rng, node)
    f = 0.9
    if node in (3, 4):
        ph = 0.0 if node == 3 else np.pi
        s = np.sin(2 * np.pi * f * t + ph)
        swing = np.where(s > 0.3, s, 0.0) ** 2
        gyro[:, 1] += 250.0 * swing
        acc[:, 0] += 0.6 * swing
    if node in (1, 2):
        ph = np.pi if node == 1 else 0.0
        amp = 60.0 if node == 1 else 40.0
        gyro[:, 1] += amp * np.sin(2 * np.pi * f * t + ph)
    if node == 5:
        acc[:, 2] += 0.15 * np.sin(2 * np.pi * 2 * f * t)
        turn = (np.mod(t, 20.0) > 18.0).astype(float)
        gyro[:, 2] += 90.0 * turn
    return acc, gyro, angle


INTRAOP_SITES = {1: "L hand", 2: "R hand", 3: "L index", 4: "R index"}
INTRAOP_INSERTION_GAIN = 0.7  # planted insertion effect: 30 % less tremor
INTRAOP_A50 = 1.5  # planted: half the tremor is left at this amplitude


def intraop_gain(stage: str, amplitude: float) -> float:
    """Planted tremor amplitude, as a fraction of the pre-insertion one (tested right side)."""
    g = 1.0 if stage == "pre_insertion" else INTRAOP_INSERTION_GAIN
    return g / (1.0 + (amplitude / INTRAOP_A50) ** 3)


def _intraop(freq, dps):
    def f(t, node, rng, gain=1.0):
        acc, gyro, angle = _base(t, rng, node)
        if node in (1, 2, 3, 4):
            # the right side is treated; the left keeps a weaker tremor as a control
            a = gain if node in (2, 4) else 0.4
            a *= 1.3 if node in (3, 4) else 1.0
            gyro[:, 0] += _tone(t, freq, dps * a)
            acc[:, 1] += _tone(t, freq, dps * a / 600.0, np.pi / 2)
        return acc, gyro, angle

    return f


SCENARIOS = {
    "quiet": quiet,
    "pd_rest_tremor": pd_rest_tremor,
    "et_postural": et_postural,
    "orthostatic": orthostatic,
    "finger_tapping": finger_tapping,
    "gait": gait,
    "dropped_frames": pd_rest_tremor,
    "bad_checksums": pd_rest_tremor,
    "intraop_et": _intraop(6.5, 60.0),
    "intraop_pd": _intraop(4.8, 80.0),
}

FAULTS = {"dropped_frames": ("drop", 0.05), "bad_checksums": ("corrupt", 0.02)}


def generate(name: str, node: int, t: np.ndarray, seed: int = 0, rng=None, gain: float = 1.0):
    """``gain``: tremor on the treated side, intraop scenarios only.

    ``rng``: pass a persistent generator when producing a stream in small chunks, so the
    noise does not restart with every chunk."""
    if rng is None:
        rng = np.random.default_rng(seed * 100 + node)
    kw = {"gain": gain} if name.startswith("intraop") else {}
    return SCENARIOS[name](np.asarray(t, float), node, rng, **kw)
