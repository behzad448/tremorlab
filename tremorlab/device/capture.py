"""Raw capture and frame-structure analysis (first hardware milestone).

Writes ``<name>.bin`` (raw bytes), ``<name>.hex`` (timestamped hex per read chunk) and
``<name>.analysis.json``. The analysis looks at what sits between frames and suggests a
demux strategy, or says "ambiguous" instead of guessing.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path

from . import protocol as P
from .parser import FrameParser


def capture_raw(
    source,
    seconds: float,
    out_dir: Path | str = "captures",
    name: str = "capture",
    clock=time.monotonic,
) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    bin_path = out_dir / f"{name}.bin"
    hex_path = out_dir / f"{name}.hex"
    source.start()
    t_end = clock() + seconds
    t0 = None
    with open(bin_path, "wb") as fb, open(hex_path, "w") as fh:
        try:
            while clock() < t_end:
                for ts, data in source.drain():
                    t0 = t0 if t0 is not None else ts
                    fb.write(data)
                    fh.write(f"{(ts - t0) / 1e9:10.6f} {data.hex(' ')}\n")
                time.sleep(0.02)
        finally:
            source.stop()
            for ts, data in source.drain():
                fb.write(data)
                fh.write(f"{(ts - (t0 or ts)) / 1e9:10.6f} {data.hex(' ')}\n")
    return bin_path


def analyze_bytes(data: bytes, duration_s: float | None = None, max_ids: int = 32) -> dict:
    """Analyse a raw byte stream. Uses a permissive parser that accepts any type byte."""
    std = FrameParser(known_types=P.STANDARD_TYPES)
    std_frames = std.feed(data)
    # permissive: any type byte with valid checksum
    loose = FrameParser(known_types=range(256), accept_combined=False)
    loose_frames = loose.feed(data)

    gap_hist = Counter(len(f.gap) for f in std_frames[1:])
    prefix = Counter(f.gap[-1] for f in std_frames[1:] if f.gap)
    type_hist = Counter(f.ftype for f in loose_frames)
    nonstd = sum(c for t, c in type_hist.items() if t not in P.STANDARD_TYPES)
    n_std = len(std_frames)
    n_acc = sum(1 for f in std_frames if f.ftype == P.T_ACC)
    n_comb = sum(1 for f in std_frames if f.ftype == P.T_COMBINED)

    dur = duration_s
    rates = {}
    if dur and dur > 0:
        acc_by_prefix = Counter(f.gap[-1] for f in std_frames if f.ftype == P.T_ACC and f.gap)
        rates = {f"0x{k:02x}": round(v / dur, 2) for k, v in sorted(acc_by_prefix.items())}

    one_byte = gap_hist.get(1, 0)
    zero_byte = gap_hist.get(0, 0)
    total_gaps = max(1, sum(gap_hist.values()))
    suggestion = "ambiguous"
    reason = ""
    n_loose = max(1, len(loose_frames))
    if n_comb and gap_hist.get(P.NRF52_RECORD_LEN - P.COMBINED_LEN, 0) / total_gaps > 0.8:
        suggestion = "nrf52"
        reason = "29-byte 0x61 records from the nRF52 USB receiver"
    elif nonstd / n_loose > 0.3:
        suggestion = "type_offset"
        reason = f"{nonstd} of {len(loose_frames)} checksum-valid frames use non-standard types"
    elif one_byte / total_gaps > 0.8 and 2 <= len(prefix) <= max_ids:
        suggestion = "prefix_id"
        reason = (
            f"{one_byte / total_gaps:.0%} of gaps are one byte with {len(prefix)} distinct values"
        )
    elif one_byte / total_gaps > 0.8 and len(prefix) == 1:
        suggestion = "prefix_id"
        reason = "one-byte gaps with a single value: one node powered, or a constant marker"
    elif zero_byte / total_gaps > 0.8:
        suggestion = "ambiguous"
        reason = (
            "back-to-back standard frames with no ID: single node, or untagged round-robin. "
            "Repeat with one node powered, then two, and compare rates."
        )
    else:
        reason = "no dominant gap structure; inspect the .hex log by hand"

    return {
        "bytes": len(data),
        "duration_s": dur,
        "frames_standard": n_std,
        "frames_accel": n_acc,
        "frames_combined": n_comb,
        "checksum_fail": std.stats.checksum_fail,
        "unparsed_bytes": std.stats.skipped,
        "gap_hist": {str(k): v for k, v in sorted(gap_hist.items())},
        "prefix_hist": {f"0x{k:02x}": v for k, v in sorted(prefix.items())},
        "type_hist": {f"0x{k:02x}": v for k, v in sorted(type_hist.items())},
        "accel_rate_by_prefix_hz": rates,
        "bytes_per_s": round(len(data) / dur, 1) if dur else None,
        "suggested_demux": suggestion,
        "reason": reason,
    }


def analyze_file(path: Path | str, duration_s: float | None = None) -> dict:
    path = Path(path)
    data = path.read_bytes()
    if duration_s is None:
        hexp = path.with_suffix(".hex")
        if hexp.exists():
            lines = hexp.read_text().splitlines()
            if lines:
                duration_s = float(lines[-1].split()[0]) or None
    res = analyze_bytes(data, duration_s)
    path.with_suffix(".analysis.json").write_text(json.dumps(res, indent=2))
    return res


def format_report(res: dict) -> str:
    lines = [
        f"bytes {res['bytes']}  duration {res['duration_s']} s  bytes/s {res['bytes_per_s']}",
        f"standard frames {res['frames_standard']} (accel {res['frames_accel']}, "
        f"combined {res['frames_combined']})  checksum failures {res['checksum_fail']}  "
        f"unparsed bytes {res['unparsed_bytes']}",
        f"gap histogram (bytes between frames): {res['gap_hist']}",
        f"byte before 0x55: {res['prefix_hist']}",
        f"type bytes (checksum-valid, any type): {res['type_hist']}",
        f"accel frames per s by prefix: {res['accel_rate_by_prefix_hz']}",
        f"suggested demux: {res['suggested_demux']}  ({res['reason']})",
    ]
    if res.get("bytes_per_s") and res["bytes_per_s"] > 0.9 * P.DEFAULT_BAUD / 10:
        lines.append("WARNING: byte rate near the 115200-baud ceiling; try a higher --baud")
    return "\n".join(lines)


def dump_frames(data: bytes, n: int = 40) -> str:
    p = FrameParser(known_types=range(256), accept_combined=False)
    out = []
    for f in p.feed(data)[:n]:
        out.append(
            f"@{f.offset:8d} gap[{len(f.gap):2d}]={f.gap.hex(' '):12s} type=0x{f.ftype:02x} "
            f"data={f.data.hex(' ')}"
        )
    return "\n".join(out)
