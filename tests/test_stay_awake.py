"""The free server visits its own address so it doesn't stop between visitors."""
import threading

import httpx

from app import api


def test_visits_itself_and_survives_a_failed_visit(monkeypatch):
    stop, seen = threading.Event(), []

    def get(url, **k):
        seen.append(url)
        if len(seen) == 1:
            raise httpx.ConnectError("down")
        stop.set()
    monkeypatch.setattr(httpx, "get", get)
    api._stay_awake(stop, "https://laqeet.work/robots.txt", every=0.001)
    assert seen == ["https://laqeet.work/robots.txt"] * 2
