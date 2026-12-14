"""Smoke test: simulator -> headless recorder (real time) -> Parquet -> analysis.

Asserts six sensor IDs at >= 95 Hz, the planted 5 Hz peak within 0.25 Hz and the planted
amplitude within 10%.
"""

from __future__ import annotations

import argparse
import sys

import numpy as np

from tremorlab.analysis.pipeline import analyze_session, write_outputs
from tremorlab.record import protocols
from tremorlab.record.recorder import record_headless
from tremorlab.record.session import SessionMeta, default_map
from tremorlab.record.writer import per_sensor_rate, read_session
from tremorlab.sim import scenarios as SC
from tremorlab.sim.simulator import SimSource
from tremorlab.stream.hub import StreamHub


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--sessions", default="sessions")
    a = ap.parse_args()

    proto = protocols.get("rest_only")
    proto.tasks[0].duration_s = a.seconds
    meta = SessionMeta("SMOKE", proto.name, sensor_map=default_map(), port="sim:pd_rest_tremor")
    path = record_headless(SimSource("pd_rest_tremor"), StreamHub(), a.sessions, meta, proto)
    df, _, _ = read_session(path)
    rates = per_sensor_rate(df)
    res = analyze_session(path)
    out = write_outputs(res)
    m = res.metrics.set_index(["site", "metric"])["value"]
    pk = SC.PD_REST
    site = default_map()[str(pk.node)]
    f = m[(site, "gyro_peak_hz")]
    g = m[(site, "gyro_band_rms_dps")]
    acc = m[(site, "acc_band_rms_g")]
    g_exp = pk.gyro_peak_dps / np.sqrt(2)
    a_exp = pk.acc_peak_g / np.sqrt(2)
    checks = [
        (f"six sensor IDs: {sorted(rates)}", sorted(rates) == [1, 2, 3, 4, 5, 6]),
        (
            f"rates >= 95 Hz: { {k: round(v, 1) for k, v in rates.items()} }",
            all(v >= 95 for v in rates.values()),
        ),
        (f"peak {f:.3f} Hz vs {pk.freq_hz} (tol 0.25)", abs(f - pk.freq_hz) <= 0.25),
        (
            f"gyro band RMS {g:.1f} vs {g_exp:.1f} deg/s ({abs(g / g_exp - 1):.1%}, tol 10%)",
            abs(g / g_exp - 1) <= 0.10,
        ),
        (
            f"accel band RMS {acc:.4f} vs {a_exp:.4f} g ({abs(acc / a_exp - 1):.1%}, tol 10%)",
            abs(acc / a_exp - 1) <= 0.10,
        ),
    ]
    ok = True
    for msg, passed in checks:
        print(("PASS " if passed else "FAIL ") + msg)
        ok &= passed
    print(f"session: {path}\nreport:  {out['report']}\nmetrics: {out['metrics']}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
