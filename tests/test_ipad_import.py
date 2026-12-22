import json
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

from tremorlab.analysis.pipeline import analyze_session
from tremorlab.record.ipad import RECORD, SCALE, import_ipad
from tremorlab.record.writer import read_session
from tremorlab.sim import scenarios as S

ROOT = Path(__file__).resolve().parent.parent


def ipad_session(root: Path) -> Path:
    """12 s of rest tremor, run twice (the first one rejected), as the app writes it."""
    d = root / "P9" / "20261222_101500"
    d.mkdir(parents=True)
    t = np.arange(2600) / 100
    acc, gyro, ang = S.generate("pd_rest_tremor", 2, t)
    rec = np.zeros(len(t), RECORD)
    rec["ns"] = 7_000_000_000 + (t * 1e9).astype(np.int64)
    rec["node"] = 3
    rec["run"] = np.where(t < 12, 0, np.where(t < 24, 1, 0xFFFF))
    rec["raw"] = np.round(np.concatenate([acc, gyro, ang], axis=1) / SCALE)
    (d / "samples.bin").write_bytes(rec.tobytes() + b"cut")  # a crash cut the last record
    task = {"name": "rest", "prompt": "", "duration_s": 12, "analysis": "tremor_rest"}
    meta = {
        "format": "tremorlab-ipad-1", "patient": "P9", "protocol": "rest_only", "t0_ns": 7 * 10**9,
        "started": "2026-12-22T10:15:00", "ended": "", "medication": "NA", "dbs": "NA",
        "dbs_settings": "", "notes": "", "sensor_map": {"3": "R wrist"}, "tasks": [task],
    }  # fmt: skip
    ev = [("session_start", 0), ("task_start", 0), ("epoch_qc", 12), ("task_end", 12)]
    ev += [("task_start", 12), ("task_end", 24), ("session_end", 26)]
    events = [{"kind": k, "t_s": t, "task": "rest", "label": ""} for k, t in ev]
    events[2]["data"] = {"epoch_t0": 0, "status": "reject", "trim": None, "note": ""}
    (d / "meta.json").write_text(json.dumps(meta))
    (d / "events.json").write_text(json.dumps(events))
    return d


def test_import_and_analyse(tmp_path):
    src = ipad_session(tmp_path / "ipad")
    (out,) = import_ipad(src, tmp_path / "mac")
    assert out == tmp_path / "mac" / "P9" / "20261222_101500"
    df, _, _ = read_session(out)
    assert len(df) == 2600 and set(df["site"]) == {"R wrist"}
    assert (df["task"] == "").sum() == 200
    m = analyze_session(out).metrics.set_index("metric")["value"]
    assert m["gyro_peak_hz"] == pytest.approx(5, abs=0.05)
    assert m["gyro_band_rms_dps"] == pytest.approx(60 / np.sqrt(2), rel=0.03)
    assert import_ipad(src, tmp_path / "mac") == []  # never twice, never overwritten


@pytest.mark.parametrize("inside", ["20261222_101500/", ""])
def test_import_zip(tmp_path, inside):
    src = ipad_session(tmp_path / "ipad")
    z = tmp_path / "share.zip"
    with zipfile.ZipFile(z, "w") as f:
        for p in src.iterdir():
            f.write(p, inside + p.name)
    (out,) = import_ipad(z, tmp_path / "mac")
    assert out.name == "20261222_101500"
    assert (out / "raw.parquet").exists()


def test_refuses_other_files(tmp_path):
    src = ipad_session(tmp_path / "ipad")
    meta = json.loads((src / "meta.json").read_text())
    for bad in ({"format": "x"}, {"patient": "../../etc"}):
        (src / "meta.json").write_text(json.dumps({**meta, **bad}))
        with pytest.raises(ValueError):
            import_ipad(src, tmp_path / "mac")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="no iPad session"):
        import_ipad(empty, tmp_path)


def test_protocols_in_the_app_are_current():
    subprocess.run([sys.executable, ROOT / "tools" / "ipad_export.py", "--check"], check=True)
