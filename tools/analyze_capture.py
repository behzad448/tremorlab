"""Re-analyse a raw capture: python tools/analyze_capture.py captures/x.bin [--dump 40]"""

from __future__ import annotations

import argparse
from pathlib import Path

from tremorlab.device.capture import analyze_file, dump_frames, format_report

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--seconds", type=float)
    ap.add_argument("--dump", type=int, default=0)
    a = ap.parse_args()
    print(format_report(analyze_file(a.file, a.seconds)))
    if a.dump:
        print(dump_frames(Path(a.file).read_bytes(), a.dump))
