from types import SimpleNamespace

import pytest
from serial.tools import list_ports as lp

from tremorlab.device.ports import best_port, list_ports

BLUETOOTH = ("/dev/cu.Bluetooth-Incoming-Port", None, None)
NRF52 = ("/dev/cu.usbmodemFCC202", 0x1915, 0x521A)
CH340 = ("/dev/cu.usbserial-1410", 0x1A86, 0x7523)
OTHER_MODEM = ("/dev/cu.usbmodem101", 0x2341, 0x0043)


def fake(monkeypatch, *ports):
    found = [SimpleNamespace(device=d, vid=v, pid=p, description="") for d, v, p in ports]
    monkeypatch.setattr(lp, "comports", lambda: found)


@pytest.mark.parametrize(("port", "label"), [(NRF52, "nRF52"), (CH340, "CH340")])
def test_known_receiver_is_detected_and_listed_first(monkeypatch, port, label):
    fake(monkeypatch, BLUETOOTH, OTHER_MODEM, port)
    assert best_port() == port[0]
    assert (list_ports()[0].device, list_ports()[0].receiver) == (port[0], label)


def test_unknown_ports_are_not_auto_selected(monkeypatch):
    fake(monkeypatch, BLUETOOTH, OTHER_MODEM)
    assert best_port() is None
