import struct

import pytest

from tremorlab.device.capture import analyze_bytes
from tremorlab.device.demux import make_demux
from tremorlab.device.ports import demux_for_port
from tremorlab.stream.hub import StreamHub

# First complete record captured from the real receiver.
REAL = bytes.fromhex("556193ff0b00fc070300fbfffcfffe7f0280007c4700b702b75e990101")


def record(lo=1, hi=1, acc_z=2048):
    v = (0, 0, acc_z, 0, 0, 0, 111, 222, 333, 8192, 0, -16384)
    return b"\x55\x61" + struct.pack("<12h", *v) + bytes((0x98, lo, hi))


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


def test_any_tag_difference_gives_a_separate_node():
    hub, _ = feed(record() + record(lo=2) + record(hi=2))
    assert len(hub.nodes) == 3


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
