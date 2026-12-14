import numpy as np
import pytest

from tremorlab.analysis import spectral as S
from tremorlab.analysis.brady import tapping_metrics
from tremorlab.analysis.gait import gait_metrics
from tremorlab.analysis.preprocess import despread_bursts, prep_gyro, resample_uniform
from tremorlab.analysis.tremor import reemergent_latency, tremor_metrics
from tremorlab.sim import scenarios as SC

FS = 100.0


def _t(sec):
    return np.arange(int(sec * FS)) / FS


def test_despread_bursts():
    ts = np.array([0, 0, 0, 30_000_000, 30_000_000], dtype=np.int64)
    out = despread_bursts(ts, 100.0)
    assert list(out) == [-20_000_000, -10_000_000, 0, 20_000_000, 30_000_000]


def test_resample_and_gap_flag():
    t = np.r_[np.arange(0, 1, 0.01), np.arange(1.2, 2, 0.01)]
    x = np.sin(t)
    g, y, mask, n_gaps = resample_uniform(t, x)
    assert n_gaps == 1 and mask.any()
    assert np.allclose(np.diff(g), 0.01)
    assert np.allclose(y[~mask, 0], np.sin(g[~mask]), atol=1e-3)


@pytest.mark.parametrize("f0", [4.0, 5.0, 6.3, 8.7, 11.0])
def test_welch_peak_frequency(f0):
    t = _t(30)
    x = np.sin(2 * np.pi * f0 * t) + 0.05 * np.random.default_rng(0).normal(size=len(t))
    f, p = S.welch(x)
    assert S.peak(f, p)["freq"] == pytest.approx(f0, abs=0.1)


def test_band_rms_amplitude():
    t = _t(30)
    x = np.c_[60 * np.sin(2 * np.pi * 5 * t), np.zeros_like(t), np.zeros_like(t)]
    assert S.band_rms(x, (3, 12)) == pytest.approx(60 / np.sqrt(2), rel=0.02)


def test_tremor_metrics_planted():
    t = _t(30)
    acc, gyro, ang = SC.generate("pd_rest_tremor", 2, t)
    m = tremor_metrics({"acc": acc, "gyro": gyro, "angle": ang})
    assert m["gyro_peak_hz"] == pytest.approx(5.0, abs=0.25)
    assert m["gyro_band_rms_dps"] == pytest.approx(42.43, rel=0.1)
    assert m["acc_band_rms_g"] == pytest.approx(0.0707, rel=0.1)
    assert m["tremor_present"] == 1.0
    assert m["tremor_stability_index_hz"] < 0.3
    q = tremor_metrics(
        {"acc": SC.generate("quiet", 1, t)[0], "gyro": SC.generate("quiet", 1, t)[1], "angle": ang}
    )
    assert q["tremor_present"] == 0.0


def test_coherence_homologous():
    t = _t(30)
    rng = np.random.default_rng(1)
    a = np.sin(2 * np.pi * 15 * t) + 0.2 * rng.normal(size=len(t))
    b = np.sin(2 * np.pi * 15 * t + np.pi / 4) + 0.2 * rng.normal(size=len(t))
    c, ph, _, _ = S.coherence_at(a, b, 15.0)
    assert c > 0.9
    assert abs(ph) == pytest.approx(45, abs=10)
    n1, n2 = rng.normal(size=len(t)), rng.normal(size=len(t))
    assert S.coherence_at(n1, n2, 15.0)[0] < 0.5


def test_tapping_decrement():
    t = _t(20)
    acc, gyro, _ = SC.generate("finger_tapping", 2, t)
    m = tapping_metrics(gyro)
    assert m["tap_freq_hz"] == pytest.approx(3.0, abs=0.15)
    assert m["amp_last_first_ratio"] < 0.75
    assert m["decrement_slope_pct"] < 0
    assert m["interval_cv"] < 0.1
    m_left = tapping_metrics(SC.generate("finger_tapping", 1, t)[1])
    assert m_left["amp_last_first_ratio"] == pytest.approx(1.0, abs=0.1)


def test_gait_cadence_and_turns():
    t = _t(60)
    g = {n: SC.generate("gait", n, t)[1] for n in (1, 2, 3, 4, 5)}
    m = gait_metrics(g[3], g[4], trunk_gyro=g[5], lwrist_gyro=g[1], rwrist_gyro=g[2])
    assert m["cadence_spm"] == pytest.approx(108, rel=0.05)  # 0.9 Hz x 2 legs x 60
    assert m["stride_time_s"] == pytest.approx(1 / 0.9, rel=0.03)
    assert m["step_time_asymmetry"] < 0.05
    assert m["turns"] == 3
    assert m["arm_swing_asymmetry"] == pytest.approx(1 / 3, abs=0.05)


def test_reemergent_latency():
    t = _t(20)
    rest = 40 * np.sin(2 * np.pi * 5 * t)
    env = np.where(t < 4, 0.0, 1.0)
    post = 40 * env * np.sin(2 * np.pi * 5 * t)
    lat = reemergent_latency(prep_gyro(post[:, None])[:, 0], prep_gyro(rest[:, None])[:, 0])
    assert lat == pytest.approx(4.0, abs=0.6)
