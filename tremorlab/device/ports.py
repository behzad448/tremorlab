"""Serial port discovery. Known receivers (CH340, nRF52) are listed first."""

from __future__ import annotations

from dataclasses import dataclass

from . import protocol as P

RECEIVERS = {
    (P.CH340_VID, P.CH340_PID): "CH340",
    (P.NRF52_VID, P.NRF52_PID): "nRF52",
}

NRF52_REOPEN_S = 2.0


@dataclass
class PortInfo:
    device: str
    description: str
    vid: int | None
    pid: int | None
    receiver: str  # "CH340", "nRF52", or "" when not a known receiver


def list_ports() -> list[PortInfo]:
    try:
        from serial.tools import list_ports as lp
    except ImportError:  # pragma: no cover
        return []
    out = []
    for p in lp.comports():
        receiver = RECEIVERS.get((p.vid, p.pid), "")
        if not receiver and "wchusbserial" in p.device:
            receiver = "CH340"
        out.append(PortInfo(p.device, p.description or "", p.vid, p.pid, receiver))
    # macOS: prefer /dev/cu.* over /dev/tty.*
    out.sort(key=lambda x: (not x.receiver, not x.device.startswith("/dev/cu."), x.device))
    return out


def demux_for_port(port: str | None) -> str | None:
    """Demux strategy for the receiver on ``port``; None means the default."""
    for p in list_ports():
        if p.device == port and p.receiver == "nRF52":
            return "nrf52"
    return None


def reopen_after(port: str | None) -> float | None:
    """Seconds of silence before the port should be reopened; None for other receivers."""
    return NRF52_REOPEN_S if demux_for_port(port) == "nrf52" else None


def best_port() -> str | None:
    ports = list_ports()
    for p in ports:
        if p.receiver:
            return p.device
    for p in ports:
        if "usbserial" in p.device:
            return p.device
    return None
