"""Configuration writes (rate, content mask, calibration).

How the RF receiver routes a command to one node is UNVERIFIED.
``DEFAULT_ADDRESSING``:
  * "broadcast": send the bare command; every node (or the receiver) applies it.
  * "prefix": prepend the node-ID byte, mirroring the PrefixIdDemux guess.
Every write is unlock -> write -> save, and the caller verifies the effect by the
observed rate (see ``verify_rate``).
"""

from __future__ import annotations

import time
from collections.abc import Callable

from . import protocol as P

DEFAULT_ADDRESSING = "broadcast"  # GUESS
INTER_COMMAND_S = 0.1


def address(cmd: bytes, node: int | None, addressing: str = DEFAULT_ADDRESSING) -> bytes:
    if addressing == "prefix" and node is not None:
        return bytes([node & 0xFF]) + cmd
    return cmd


def sequence(
    cmd: bytes, node: int | None = None, addressing: str = DEFAULT_ADDRESSING
) -> list[bytes]:
    return [address(c, node, addressing) for c in (P.unlock(), cmd, P.save())]


def send(
    write: Callable[[bytes], None],
    cmd: bytes,
    node: int | None = None,
    addressing: str = DEFAULT_ADDRESSING,
    sleep=time.sleep,
) -> list[bytes]:
    seq = sequence(cmd, node, addressing)
    for c in seq:
        write(c)
        sleep(INTER_COMMAND_S)
    return seq


def set_rate(write, hz: float, node=None, addressing=DEFAULT_ADDRESSING, sleep=time.sleep):
    return send(write, P.set_rate(hz), node, addressing, sleep)


def set_content(write, mask: int, node=None, addressing=DEFAULT_ADDRESSING, sleep=time.sleep):
    return send(write, P.set_content(mask), node, addressing, sleep)


def zero_accel(write, node=None, addressing=DEFAULT_ADDRESSING, sleep=time.sleep):
    """Accelerometer calibration: sensor flat and still for ~3 s."""
    out = send(write, P.calibrate(P.CAL_ACCEL), node, addressing, sleep)
    sleep(3.0)
    out += send(write, P.calibrate(P.CAL_NORMAL), node, addressing, sleep)
    return out


def mag_calibration_start(write, node=None, addressing=DEFAULT_ADDRESSING, sleep=time.sleep):
    return send(write, P.calibrate(P.CAL_MAG_START), node, addressing, sleep)


def mag_calibration_end(write, node=None, addressing=DEFAULT_ADDRESSING, sleep=time.sleep):
    return send(write, P.calibrate(P.CAL_MAG_END), node, addressing, sleep)


def verify_rate(observed_hz: float, target_hz: float, tol: float = 0.1) -> bool:
    return abs(observed_hz - target_hz) <= tol * target_hz
