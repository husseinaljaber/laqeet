"""The collection runs in processes of its own: visitors don't wait behind it and it can't take the site down."""
import sys
import threading
import time

import pytest

from app import api, collect, mem

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


def _soon():
    return time.monotonic() + 30


def test_step_runs_and_reports_failure(tmp_path):
    out = tmp_path / "ran"
    api._run_apart(threading.Event(), [sys.executable, "-c", f"open({str(out)!r}, 'w').write('ok')"], _soon())
    assert out.read_text() == "ok"
    with pytest.raises(RuntimeError):
        api._run_apart(threading.Event(), [sys.executable, "-c", "raise SystemExit(3)"], _soon())


def test_step_stops_with_the_server_when_too_long_and_when_too_big(monkeypatch):
    t = time.monotonic()
    stop = threading.Event()
    stop.set()
    api._run_apart(stop, SLEEP, _soon())
    with pytest.raises(TimeoutError):
        api._run_apart(threading.Event(), SLEEP, 0)
    monkeypatch.setattr(mem, "LIMIT_MB", 1)
    with pytest.raises(MemoryError):
        api._run_apart(threading.Event(), SLEEP, _soon())
    assert time.monotonic() - t < 15


def test_every_step_runs_even_after_one_fails(monkeypatch):
    seen = []

    def run(stop, cmd, until):
        seen.append(cmd[cmd.index("--part") + 1])
        if len(seen) == 3:
            raise MemoryError("too big")
    monkeypatch.setattr(api, "_run_apart", run)
    api._collect_apart(threading.Event(), True)
    assert tuple(seen) == collect.PARTS


def test_unknown_step_is_refused():
    with pytest.raises(ValueError):
        collect.collect(part="nothing")
