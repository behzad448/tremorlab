import os
import pty
import time

from tremorlab.device import reader
from tremorlab.device.reader import SerialReader


def run(reopen_after_s, silence=0.5):
    master, slave = pty.openpty()
    r = SerialReader(os.ttyname(slave), reopen_after_s=reopen_after_s)
    try:
        r.start()
        os.write(master, b"before")
        time.sleep(0.1)
        got = b"".join(d for _, d in r.drain())
        time.sleep(silence)
        reopens = r.reopens
        # Retry: bytes written during a reopen can be flushed.
        for _ in range(20):
            os.write(master, b"after")
            time.sleep(0.05)
        got += b"".join(d for _, d in r.drain())
        return reopens, got, r.error
    finally:
        r.stop()
        os.close(master)
        os.close(slave)


def test_port_is_reopened_after_silence_and_data_resumes():
    reopens, got, error = run(0.2)
    assert reopens >= 1
    assert got.startswith(b"before") and b"after" in got
    assert error is None


def test_other_receivers_are_never_reopened():
    reopens, got, _ = run(None)
    assert reopens == 0
    assert b"after" in got


def test_reader_survives_receiver_leaving_the_bus(monkeypatch):
    monkeypatch.setattr(reader, "RECONNECT_RETRY_S", 0.05)
    real_open = SerialReader.open
    calls = []

    def flaky_open(self):
        calls.append(1)
        if 2 <= len(calls) <= 4:  # first open works, then the port is missing for a while
            raise OSError(6, "Device not configured")
        real_open(self)

    monkeypatch.setattr(SerialReader, "open", flaky_open)
    reopens, got, error = run(0.2)
    assert len(calls) >= 5 and reopens >= 1
    assert b"after" in got
    assert error is None


def test_error_is_reported_when_the_receiver_never_returns(monkeypatch):
    monkeypatch.setattr(reader, "RECONNECT_RETRY_S", 0.02)
    monkeypatch.setattr(reader, "RECONNECT_TIMEOUT_S", 0.1)
    real_open = SerialReader.open
    calls = []

    def gone(self):
        calls.append(1)
        if len(calls) > 1:
            raise OSError(6, "Device not configured")
        real_open(self)

    monkeypatch.setattr(SerialReader, "open", gone)
    _, _, error = run(0.1)
    assert "Device not configured" in error
