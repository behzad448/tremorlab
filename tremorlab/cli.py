"""Command line: capture | analyze-capture | record | analyze | redemux | recover |
import-ipad | simulate | gui | ports."""

from __future__ import annotations

import argparse
import contextlib
import sys
import time
import webbrowser
from pathlib import Path

from . import __version__
from .device import protocol as P


def _source(args):
    if getattr(args, "simulate", None):
        from .sim.simulator import SimSource

        return SimSource(args.simulate, scheme=getattr(args, "sim_scheme", "prefix_id"))
    from .device.ports import best_port, reopen_after
    from .device.reader import SerialReader

    port = args.port or best_port()
    if not port:
        sys.exit("no serial port found; pass --port or use --simulate <scenario>")
    return SerialReader(port, args.baud, reopen_after(port))


def cmd_ports(args):
    from .device.ports import list_ports

    ports = list_ports()
    if not ports:
        print("no serial ports found")
    for p in ports:
        vid = f"{p.vid:04x}:{p.pid:04x}" if p.vid is not None else "-"
        print(f"{p.device:40s} {vid:10s} {p.receiver:6s} {p.description}")


def cmd_capture(args):
    from .device.capture import analyze_file, capture_raw, format_report

    if not args.raw:
        sys.exit("only --raw capture is implemented")
    src = _source(args)
    name = args.name or time.strftime("capture_%Y%m%d_%H%M%S")
    print(f"capturing {args.seconds} s from {getattr(src, 'port', 'simulator')} ...")
    path = capture_raw(src, args.seconds, args.out, name)
    res = analyze_file(path, args.seconds)
    print(f"wrote {path}, {path.with_suffix('.hex')}, {path.with_suffix('.analysis.json')}")
    print(format_report(res))


def cmd_analyze_capture(args):
    from .device.capture import analyze_file, dump_frames, format_report

    res = analyze_file(args.file, args.seconds)
    print(format_report(res))
    if args.dump:
        print(dump_frames(Path(args.file).read_bytes(), args.dump))


def cmd_record(args):
    from .device.demux import make_demux
    from .device.ports import demux_for_port
    from .record import protocols
    from .record.recorder import record_headless
    from .record.session import SessionMeta, default_map, load_sensor_map, validate_pseudonym
    from .stream.hub import StreamHub

    validate_pseudonym(args.patient)
    proto = protocols.get(args.protocol, args.protocol_dir)
    if proto.intraop is not None:
        sys.exit(f"{proto.name} is operator-paced; run it from the Intraop screen of the GUI")
    if args.skip_optional:
        proto = proto.without_optional()
    src = _source(args)
    demux = make_demux(args.demux or demux_for_port(getattr(src, "port", None)))
    smap = load_sensor_map(Path(args.sessions), args.patient) or default_map(proto.sensor_template)
    meta = SessionMeta(
        args.patient,
        proto.name,
        args.med,
        args.dbs,
        args.dbs_settings,
        args.notes,
        smap,
        demux.name,
        f"sim:{args.simulate}" if args.simulate else src.port,
    )
    hub = StreamHub(demux)
    print(
        f"protocol {proto.name}: {len(proto.tasks)} tasks, {proto.total_s:.0f} s"
        + (" + open-ended (Ctrl-C to stop)" if any(t.open_ended for t in proto.tasks) else "")
    )
    path = record_headless(src, hub, args.sessions, meta, proto, max_seconds=args.max_seconds)
    print(f"session written: {path}")
    for n, st in hub.status().items():
        print(f"  node {n}: {st['rate_hz']:.1f} Hz, {st['samples']} samples, gaps {st['gaps']}")
    if args.analyze:
        _analyze(path, False, False)


def _analyze(path, pdf, open_browser):
    from .analysis.pipeline import analyze_session, write_outputs

    res = analyze_session(path)
    paths = write_outputs(res, pdf=pdf)
    for k, v in paths.items():
        print(f"{k}: {v}")
    if open_browser:
        webbrowser.open(Path(paths["report"]).resolve().as_uri())
    return res


def cmd_analyze(args):
    _analyze(args.session, args.pdf, args.open)


def cmd_redemux(args):
    from .record.rawlog import redemux_session

    out = redemux_session(args.session, args.demux)
    print(f"re-demuxed session written: {out}")
    if args.analyze:
        _analyze(out, False, False)


def cmd_recover(args):
    from .record.writer import recover_session

    out = recover_session(args.session)
    print(f"recovered: {out}" if out else "nothing to recover (raw.parquet exists or no parts)")


def cmd_import_ipad(args):
    import zipfile

    from .record.ipad import import_ipad

    try:
        new = import_ipad(args.source, args.sessions)
    except (ValueError, OSError, zipfile.BadZipFile) as e:
        sys.exit(str(e))
    for out in new:
        print(f"imported: {out}")
        if args.analyze:
            _analyze(out, False, False)
    if not new:
        print("nothing new: these sessions are already imported")


def cmd_simulate(args):
    from .sim.simulator import serve_pty

    def ready(name):
        print(f"simulator '{args.scenario}' serving on {name}")
        print(f"connect with: tremorlab gui --port {name}   (Ctrl-C to stop)", flush=True)

    with contextlib.suppress(KeyboardInterrupt):
        serve_pty(args.scenario, args.seconds, ready, scheme=args.scheme)


def cmd_gui(args):
    from .ui.app import run

    sys.exit(run(args))


def build_parser() -> argparse.ArgumentParser:
    from .device.demux import DEMUXES
    from .sim.scenarios import SCENARIOS

    ap = argparse.ArgumentParser(prog="tremorlab", description=__doc__)
    ap.add_argument("--version", action="version", version=f"tremorlab {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def port_args(p):
        p.add_argument("--port", help="serial device, e.g. /dev/cu.wchusbserial1410")
        p.add_argument("--baud", type=int, default=P.DEFAULT_BAUD)
        p.add_argument(
            "--simulate",
            metavar="SCENARIO",
            choices=sorted(SCENARIOS),
            help="use the built-in simulator instead of a port",
        )

    p = sub.add_parser("ports", help="list serial ports, known receivers first")
    p.set_defaults(func=cmd_ports)

    p = sub.add_parser("capture", help="raw capture + frame-structure analysis")
    port_args(p)
    p.add_argument("--raw", action="store_true", default=True)
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--out", default="captures")
    p.add_argument("--name")
    p.add_argument(
        "--sim-scheme",
        default="prefix_id",
        choices=["prefix_id", "type_offset", "round_robin", "single"],
    )
    p.set_defaults(func=cmd_capture)

    p = sub.add_parser("analyze-capture", help="re-analyse an existing .bin capture")
    p.add_argument("file")
    p.add_argument("--seconds", type=float)
    p.add_argument("--dump", type=int, default=0, help="print the first N frames")
    p.set_defaults(func=cmd_analyze_capture)

    p = sub.add_parser("record", help="headless protocol recording")
    port_args(p)
    p.add_argument("--patient", required=True, help="pseudonym, no PHI")
    p.add_argument("--protocol", default="tremor_battery")
    p.add_argument("--protocol-dir")
    p.add_argument("--sessions", default="sessions")
    p.add_argument("--med", default="NA", choices=["ON", "OFF", "NA"])
    p.add_argument("--dbs", default="NA", choices=["on", "off", "NA"])
    p.add_argument("--dbs-settings", default="")
    p.add_argument("--notes", default="")
    p.add_argument("--skip-optional", action="store_true")
    p.add_argument("--demux", choices=sorted(DEMUXES), help="default: chosen from the receiver")
    p.add_argument("--max-seconds", type=float)
    p.add_argument("--analyze", action="store_true", help="run the analysis when done")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("analyze", help="analyse a session -> report.html + metrics.csv")
    p.add_argument("session")
    p.add_argument("--pdf", action="store_true", help="also write report.pdf (needs weasyprint)")
    p.add_argument("--open", action="store_true", help="open the report in the browser")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("redemux", help="rebuild a session from raw.bin with another demux")
    p.add_argument("session")
    p.add_argument("--demux", required=True, choices=sorted(DEMUXES))
    p.add_argument("--analyze", action="store_true")
    p.set_defaults(func=cmd_redemux)

    p = sub.add_parser("recover", help="finish a session interrupted by a crash")
    p.add_argument("session")
    p.set_defaults(func=cmd_recover)

    p = sub.add_parser("import-ipad", help="import sessions of the iPad app (folder or zip)")
    p.add_argument("source")
    p.add_argument("--sessions", default="sessions")
    p.add_argument("--analyze", action="store_true", help="also write the reports")
    p.set_defaults(func=cmd_import_ipad)

    p = sub.add_parser("simulate", help="serve a simulated receiver on a pty")
    p.add_argument("--scenario", default="pd_rest_tremor", choices=sorted(SCENARIOS))
    p.add_argument(
        "--scheme",
        default="prefix_id",
        choices=["prefix_id", "type_offset", "round_robin", "single"],
    )
    p.add_argument("--seconds", type=float)
    p.set_defaults(func=cmd_simulate)

    p = sub.add_parser("gui", help="live view, recording and review")
    port_args(p)
    p.add_argument("--sessions", default="sessions")
    p.add_argument("--protocol-dir")
    p.add_argument("--demux", choices=sorted(DEMUXES), help="default: chosen from the receiver")
    p.set_defaults(func=cmd_gui)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
