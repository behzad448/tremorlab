import struct

import pytest

from tremorlab.device.capture import analyze_bytes
from tremorlab.device.demux import make_demux
from tremorlab.device.ports import demux_for_port
from tremorlab.stream.hub import StreamHub

# First complete record captured from the real receiver.
REAL = bytes.fromhex("01556193ff0b00fc070300fbfffcfffe7f0280007c4700b702b75e9901")


def record(node=1, acc_z=2048, yaw=-16384):
    v = (0, 0, acc_z, 0, 0, 0, 111, 222, 333, 8192, 0, yaw)
    return bytes((node, 0x55, 0x61)) + struct.pack("<12h", *v) + b"\x98\x01"


def feed(data, step=None):
    hub = StreamHub(make_demux("nrf52"))
    step = step or len(data)
    out = []
    for i in range(0, len(data), step):
        out += hub.feed(i, data[i : i + step])
    return hub, out


def test_real_record_skips_magnetometer():
    _, (s,) = feed(REAL)
    assert s.acc[2] == pytest.approx(0.998, abs=1e-3)
    assert s.angle == pytest.approx((0.39, 3.82, 133.2), abs=0.01)


def test_records_split_across_reads():
    _, out = feed(record() * 20, step=7)
    assert len(out) == 20
    assert out[0].angle == pytest.approx((45, 0, -90))


def test_interleaved_sensors_keep_their_own_data():
    yaw = {0: 0, 1: 4096, 2: 8192, 3: -4096, 4: -8192}
    hub, out = feed(b"".join(record(n, yaw=y) for _ in range(5) for n, y in yaw.items()), step=11)
    assert sorted(hub.nodes) == [0, 1, 2, 3, 4]
    assert all(s.angle[2] == pytest.approx(yaw[s.node] * 180 / 32768) for s in out)


def test_register_reply_between_records():
    reply = b"\x55\x71\x07\x00" + bytes(16)
    hub, out = feed(record(2) * 3 + reply + record(2) * 3)
    assert len(out) == 6 and list(hub.nodes) == [2]


def test_resync_after_lost_bytes():
    hub, out = feed(record() * 3 + record()[:15] + record() * 3)
    assert len(out) == 6
    assert list(hub.nodes) == [1]
    assert all(s.acc == (0, 0, 1) for s in out)


def test_capture_analysis_and_port_select_nrf52(monkeypatch):
    from types import SimpleNamespace

    from serial.tools import list_ports as lp

    assert analyze_bytes(record() * 20)["suggested_demux"] == "nrf52"
    p = SimpleNamespace(device="/dev/cu.usbmodemX", vid=0x1915, pid=0x521A, description="")
    monkeypatch.setattr(lp, "comports", lambda: [p])
    assert demux_for_port(p.device) == "nrf52"
    assert demux_for_port("/dev/ttys001") is None
