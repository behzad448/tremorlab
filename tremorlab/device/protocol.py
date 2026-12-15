"""WitMotion WT901-family serial protocol constants and helpers.

Everything the code assumes about the wire format lives here. Confirm against the
WT9011DCL-RF datasheet before trusting hardware data.

Output frame (11 bytes): 0x55, type, 8 data bytes (4 x int16 little endian), checksum.
Checksum is the low byte of the sum of the first 10 bytes.
Some firmware emits a 20-byte combined frame of type 0x61 (no checksum):
0x55 0x61 ax ay az gx gy gz roll pitch yaw (9 x int16 LE).
The nRF52 USB receiver emits 29-byte records instead (layout inferred from captures, no
vendor document): sensor ID, 0x55 0x61, acc gyro mag angle (12 x int16 LE), one unidentified
byte that drifts slowly (signal strength?), 0x01. Each USB packet is one such record, which is
how we know the ID comes before the header. Replies to register reads (0x55 0x71, 20 bytes)
have no ID byte.
"""

from __future__ import annotations

import struct

HEADER = 0x55
FRAME_LEN = 11
COMBINED_LEN = 20
NRF52_RECORD_LEN = 29  # with the ID byte before the header
T_REPLY = 0x71
MAX_NODE_ID = 32  # the vendor lists up to 32 sensors per receiver

T_TIME = 0x50
T_ACC = 0x51
T_GYRO = 0x52
T_ANGLE = 0x53
T_MAG = 0x54
T_QUAT = 0x59
T_COMBINED = 0x61

STANDARD_TYPES = frozenset({T_TIME, T_ACC, T_GYRO, T_ANGLE, T_MAG, 0x55, 0x56, 0x57, 0x58, T_QUAT})

ACC_RANGE_G = 16.0
GYRO_RANGE_DPS = 2000.0
ANGLE_RANGE_DEG = 180.0
INT16_FULL = 32768.0

DEFAULT_BAUD = 115200
CH340_VID = 0x1A86
CH340_PID = 0x7523
# Nordic nRF52 native-USB receiver ("nRF52 USB CDC BLE Demo"), seen on hardware 2026-12-13.
NRF52_VID = 0x1915
NRF52_PID = 0x521A

# Commands: FF AA reg valL valH
CMD_PREFIX = b"\xff\xaa"
REG_SAVE = 0x00
REG_CALSW = 0x01
REG_RSW = 0x02  # output content mask
REG_RRATE = 0x03
REG_UNLOCK = 0x69
UNLOCK_VALUE = 0xB588  # sent as 88 B5

RATE_CODES = {
    0.2: 0x01,
    0.5: 0x02,
    1: 0x03,
    2: 0x04,
    5: 0x05,
    10: 0x06,
    20: 0x07,
    50: 0x08,
    100: 0x09,
    200: 0x0B,
}

CAL_NORMAL = 0x00
CAL_ACCEL = 0x01
CAL_MAG_START = 0x07
CAL_MAG_END = 0x00

# Content mask bits for REG_RSW
RSW_TIME = 1 << 0
RSW_ACC = 1 << 1
RSW_GYRO = 1 << 2
RSW_ANGLE = 1 << 3
RSW_MAG = 1 << 4
RSW_QUAT = 1 << 9
RSW_DEFAULT = RSW_ACC | RSW_GYRO | RSW_ANGLE


def checksum(data: bytes | bytearray | memoryview) -> int:
    return sum(data[:10]) & 0xFF


def unpack4(payload: bytes) -> tuple[int, int, int, int]:
    return struct.unpack("<hhhh", payload)


def scale_acc(raw: tuple[int, ...]) -> tuple[float, float, float]:
    k = ACC_RANGE_G / INT16_FULL
    return raw[0] * k, raw[1] * k, raw[2] * k


def scale_gyro(raw: tuple[int, ...]) -> tuple[float, float, float]:
    k = GYRO_RANGE_DPS / INT16_FULL
    return raw[0] * k, raw[1] * k, raw[2] * k


def scale_angle(raw: tuple[int, ...]) -> tuple[float, float, float]:
    k = ANGLE_RANGE_DEG / INT16_FULL
    return raw[0] * k, raw[1] * k, raw[2] * k


def to_raw(value: float, full_scale: float) -> int:
    r = int(round(value / full_scale * INT16_FULL))
    return max(-32768, min(32767, r))


def build_frame(ftype: int, values: tuple[int, int, int, int]) -> bytes:
    body = bytes([HEADER, ftype]) + struct.pack("<hhhh", *values)
    return body + bytes([checksum(body)])


def build_combined(values: tuple[int, ...]) -> bytes:
    assert len(values) == 9
    return bytes([HEADER, T_COMBINED]) + struct.pack("<9h", *values)


def command(reg: int, value: int) -> bytes:
    return CMD_PREFIX + bytes([reg & 0xFF, value & 0xFF, (value >> 8) & 0xFF])


def unlock() -> bytes:
    return command(REG_UNLOCK, UNLOCK_VALUE)


def save() -> bytes:
    return command(REG_SAVE, 0)


def set_rate(hz: float) -> bytes:
    if hz not in RATE_CODES:
        raise ValueError(f"unsupported rate {hz}; choose from {sorted(RATE_CODES)}")
    return command(REG_RRATE, RATE_CODES[hz])


def set_content(mask: int) -> bytes:
    return command(REG_RSW, mask)


def calibrate(mode: int) -> bytes:
    return command(REG_CALSW, mode)
