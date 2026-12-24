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
        if len(seen) == 5:
            raise TimeoutError("too slow")
    monkeypatch.setattr(api, "_run_apart", run)
    api._collect_apart(threading.Event(), True)
    assert tuple(seen) == collect.PARTS


def test_unknown_step_is_refused():
    with pytest.raises(ValueError):
        collect.collect(part="nothing")


def test_quick_round_reads_only_the_newest_worklink_pages(monkeypatch):
    from datetime import date, timedelta

    import httpx

    from app.sources import web_portals as wp
    day = lambda n: (date.today() - timedelta(days=n)).isoformat()  # noqa: E731
    sitemap = "<urlset>" + "".join(
        f"<url><loc>https://worklink.sy/jobs/{n}</loc><lastmod>{day(n)}</lastmod></url>" for n in (9, 1, 5, 0)) + "</urlset>"
    asked = []

    class Fake:
        def __init__(self, *a, **k): pass
        def close(self): pass
        def get(self, u, **k):
            asked.append(u.rsplit("/", 1)[1])
            return httpx.Response(200, text=sitemap if u.endswith(".xml") else "x")
    monkeypatch.setattr(wp.polite, "Client", Fake)
    monkeypatch.setattr(wp, "_parse_worklink_detail", lambda u, *a: u)
    assert len(wp.scrape_worklink(Fake(), newest=2)) == 2
    assert sorted(asked) == ["0", "1", "sitemap.xml"]


def test_quick_round_opens_a_limited_number_of_new_links():
    from app.sources.web_portals import _newest_links_first
    from app.models import Job
    ads = [Job(title="x", source="s", post_url="", posted_at=f"2026-12-0{n}", apply_url=f"https://example.org/jobs/{n}")
           for n in (1, 3, 2, 4)]
    left = _newest_links_first(ads, {("https://example.org/jobs/1", "sy"): {}}, limit=2)
    assert [j.apply_url[-1] for j in left] == ["1", "3", "4"]  # 1 is remembered, 2 waits for the next round


def test_the_last_step_cleans_before_it_checks_links(tmp_path, monkeypatch):
    """The link checks wait for other sites and may be stopped: the cleaning must be done by then."""
    from app import collect, config, db, polish
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    done = []
    monkeypatch.setattr(polish, "run", lambda con, since=None: done.append("polish") or {})
    monkeypatch.setattr(db, "merge_same_job_pages", lambda con: done.append("merge") or 0)
    monkeypatch.setattr(collect, "verify_live_jobs", lambda *a, **k: done.append("links") or {})
    monkeypatch.setattr(collect, "check_board_links", lambda *a, **k: done.append("boards") or {})
    collect.collect(quick=True, part="finish")
    assert done[-4:] == ["polish", "merge", "links", "boards"]
