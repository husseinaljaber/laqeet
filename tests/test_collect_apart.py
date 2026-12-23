"""The collection runs in its own process, so visitors don't wait behind it."""
import sys
import threading
import time

import pytest

from app import api


def test_collection_runs_apart_and_reports_failure(tmp_path):
    out = tmp_path / "ran"
    api._collect_apart(threading.Event(), True, [sys.executable, "-c", f"open({str(out)!r}, 'w').write('ok')"])
    assert out.read_text() == "ok"
    with pytest.raises(RuntimeError):
        api._collect_apart(threading.Event(), True, [sys.executable, "-c", "raise SystemExit(3)"])


def test_collection_stops_with_the_server_and_when_too_long(monkeypatch):
    stop = threading.Event()
    stop.set()
    t = time.monotonic()
    api._collect_apart(stop, True, [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(api, "COLLECT_MAX_SECONDS", 0)
    with pytest.raises(TimeoutError):
        api._collect_apart(threading.Event(), True, [sys.executable, "-c", "import time; time.sleep(60)"])
    assert time.monotonic() - t < 15
