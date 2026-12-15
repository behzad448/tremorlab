"""Entry point for the frozen macOS app (TremorLab.app).

Finder starts an app with the working directory set to "/", which is read-only, so the
relative "sessions" default of the CLI would fail. The app stores sessions in
~/Documents/TremorLab/sessions instead, unless --sessions is passed.
"""

from __future__ import annotations

import multiprocessing
import sys
from pathlib import Path


def main() -> None:
    multiprocessing.freeze_support()
    argv = [a for a in sys.argv[1:] if not a.startswith("-psn_")]
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")):
        argv = ["gui", *argv]
    if argv[0] == "gui" and "--sessions" not in argv:
        sessions = Path.home() / "Documents" / "TremorLab" / "sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        argv += ["--sessions", str(sessions)]

    from tremorlab.cli import main as cli_main

    cli_main(argv)


if __name__ == "__main__":
    main()
