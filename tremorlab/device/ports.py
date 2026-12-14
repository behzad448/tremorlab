"""Serial port discovery. CH340 receivers are listed first."""

from __future__ import annotations

from dataclasses import dataclass

from . import protocol as P


@dataclass
class PortInfo:
    device: str
    description: str
    vid: int | None
    pid: int | None
    is_ch340: bool


def list_ports() -> list[PortInfo]:
    try:
        from serial.tools import list_ports as lp
    except ImportError:  # pragma: no cover
        return []
    out = []
    for p in lp.comports():
        is_ch = (p.vid == P.CH340_VID and p.pid == P.CH340_PID) or "wchusbserial" in p.device
        out.append(PortInfo(p.device, p.description or "", p.vid, p.pid, is_ch))
    # macOS: prefer /dev/cu.* over /dev/tty.*
    out.sort(key=lambda x: (not x.is_ch340, not x.device.startswith("/dev/cu."), x.device))
    return out


def best_port() -> str | None:
    ports = list_ports()
    for p in ports:
        if p.is_ch340:
            return p.device
    for p in ports:
        if "usbserial" in p.device:
            return p.device
    return None
