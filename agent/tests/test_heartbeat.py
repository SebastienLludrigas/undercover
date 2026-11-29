import logging
import threading
import time

import httpx

from agent import heartbeat


def test_it_tells_each_interval_while_its_work_goes_and_never_after(monkeypatch):
    monkeypatch.setattr(heartbeat, "INTERVAL", 0.01)
    told = []
    with heartbeat.beating(lambda: told.append(time.monotonic())):
        time.sleep(0.1)
    count = len(told)
    assert count >= 3
    time.sleep(0.05)
    assert len(told) == count


def test_a_call_that_fails_is_a_warning_and_the_work_goes_on(monkeypatch, caplog):
    monkeypatch.setattr(heartbeat, "INTERVAL", 0.01)
    tried = threading.Event()

    def unreachable():
        tried.set()
        raise httpx.ConnectError("Connection refused")

    with caplog.at_level(logging.WARNING), heartbeat.beating(unreachable):
        assert tried.wait(1)
        time.sleep(0.03)
    assert "Connection refused" in caplog.text


def test_it_runs_on_a_daemon_thread(monkeypatch):
    monkeypatch.setattr(heartbeat, "INTERVAL", 10)
    before = set(threading.enumerate())
    with heartbeat.beating(lambda: None):
        [beat] = set(threading.enumerate()) - before
        assert beat.daemon
    beat.join(1)
    assert not beat.is_alive()
