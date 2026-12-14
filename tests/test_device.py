import numpy as np
import pytest

from tremorlab.device import config as cfg
from tremorlab.device import protocol as P
from tremorlab.device.capture import analyze_bytes
from tremorlab.device.demux import (
    PrefixIdDemux,
    RoundRobinDemux,
    SampleAssembler,
    SingleNodeDemux,
    TypeOffsetDemux,
)
from tremorlab.device.parser import FrameParser
from tremorlab.sim.simulator import FrameEncoder
from tremorlab.stream.hub import StreamHub


def test_checksum_and_build():
    f = P.build_frame(P.T_ACC, (1, -2, 3, 0))
    assert len(f) == 11 and f[0] == 0x55 and f[1] == 0x51
    assert P.checksum(f) == f[10]


def test_scaling():
    assert P.scale_acc((16384, -16384, 0)) == pytest.approx((8.0, -8.0, 0.0))
    assert P.scale_gyro((16384, 0, 0))[0] == pytest.approx(1000.0)
    assert P.scale_angle((-32768, 0, 0))[0] == pytest.approx(-180.0)
    assert P.to_raw(1.0, P.ACC_RANGE_G) == 2048


def test_parser_resync_and_bad_checksum():
    good = P.build_frame(P.T_ACC, (100, 200, 300, 0))
    bad = bytearray(P.build_frame(P.T_GYRO, (1, 2, 3, 0)))
    bad[-1] ^= 0xFF
    stream = b"\x00\x13\x55\x99" + good + bytes(bad) + good
    p = FrameParser()
    frames = []
    for i in range(0, len(stream), 3):  # split across chunk boundaries
        frames += p.feed(stream[i : i + 3])
    assert [f.ftype for f in frames] == [P.T_ACC, P.T_ACC]
    assert p.stats.checksum_fail == 1
    assert P.unpack4(frames[0].data)[:3] == (100, 200, 300)


def test_parser_combined_frame():
    p = FrameParser()
    fr = p.feed(P.build_combined(tuple(range(9))))
    assert len(fr) == 1 and fr[0].ftype == P.T_COMBINED and len(fr[0].data) == 18


def test_prefix_bytes_not_counted_as_garbage():
    enc = FrameEncoder("quiet", scheme="prefix_id")
    hub = StreamHub(PrefixIdDemux())
    hub.feed(0, enc.encode(0, 50))
    assert hub.parser.stats.skipped == 0
    assert hub.parser.stats.prefix_bytes == 50 * 6 * 3


@pytest.mark.parametrize(
    "scheme,demux",
    [
        ("prefix_id", PrefixIdDemux()),
        ("type_offset", TypeOffsetDemux(stride=0x10, n_nodes=6)),
        ("round_robin", RoundRobinDemux(n_nodes=6)),
    ],
)
def test_demux_schemes_recover_six_nodes(scheme, demux):
    enc = FrameEncoder("pd_rest_tremor", scheme=scheme)
    hub = StreamHub(demux)
    hub.feed(0, enc.encode(0, 200))
    assert sorted(hub.nodes) == [1, 2, 3, 4, 5, 6]
    assert all(st.samples == 200 for st in hub.nodes.values())
    # node 2 carries the planted tremor on gyro x
    _, v = hub.nodes[2].ring.last()
    assert np.max(np.abs(v[:, 3])) > 50


def test_single_node_and_combined():
    enc = FrameEncoder("quiet", nodes=(1,), scheme="single", combined=True)
    hub = StreamHub(SingleNodeDemux())
    hub.feed(0, enc.encode(0, 30))
    assert hub.nodes[1].samples == 30
    _, v = hub.nodes[1].ring.last()
    assert np.allclose(v[:, 2], 1.0, atol=0.05)


def test_assembler_partial_group():
    asm = SampleAssembler()
    p = FrameParser()
    frames = p.feed(
        P.build_frame(P.T_ACC, (0, 0, 2048, 0)) + P.build_frame(P.T_ACC, (0, 0, 2048, 0))
    )
    assert asm.push(1, P.T_ACC, frames[0]) is None
    s = asm.push(1, P.T_ACC, frames[1])
    assert s is not None and np.isnan(s.gyro[0])


@pytest.mark.parametrize(
    "scheme,expected",
    [("prefix_id", "prefix_id"), ("type_offset", "type_offset"), ("single", "ambiguous")],
)
def test_capture_analysis_suggests_scheme(scheme, expected):
    nodes = (1,) if scheme == "single" else (1, 2, 3, 4, 5, 6)
    data = FrameEncoder("quiet", nodes=nodes, scheme=scheme).encode(0, 300)
    res = analyze_bytes(data, duration_s=3.0)
    assert res["suggested_demux"] == expected
    if scheme == "prefix_id":
        assert len(res["accel_rate_by_prefix_hz"]) == 6
        assert all(r == pytest.approx(100.0) for r in res["accel_rate_by_prefix_hz"].values())


def test_bad_checksum_scenario_counts():
    data = FrameEncoder("bad_checksums").encode(0, 300)
    hub = StreamHub()
    hub.feed(0, data)
    assert hub.parser.stats.checksum_fail > 0
    assert sorted(hub.nodes) == [1, 2, 3, 4, 5, 6]


def test_config_sequence_and_addressing():
    sent = []
    cfg.set_rate(sent.append, 100, node=3, addressing="prefix", sleep=lambda s: None)
    assert sent[0] == b"\x03\xff\xaa\x69\x88\xb5"
    assert sent[1] == b"\x03\xff\xaa\x03\x09\x00"
    assert sent[2] == b"\x03\xff\xaa\x00\x00\x00"
    sent.clear()
    cfg.set_content(sent.append, P.RSW_DEFAULT, sleep=lambda s: None)
    assert sent[1] == P.CMD_PREFIX + bytes([P.REG_RSW, P.RSW_DEFAULT, 0])
    with pytest.raises(ValueError):
        P.set_rate(33)
    assert cfg.verify_rate(97, 100) and not cfg.verify_rate(50, 100)
