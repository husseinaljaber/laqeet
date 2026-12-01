"""Polite fetching: one request per site at a time with a gap, pauses on 429, and a 24h memory of resolved links."""
import httpx

from app import db, polite


class FakeClock:
    def __init__(self):
        self.t = 100.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(round(s, 2))
        self.t += s


def test_same_site_waits_other_sites_dont(monkeypatch):
    monkeypatch.setattr(polite, "_hosts", {})
    clk = FakeClock()
    polite.wait_turn("a.com", sleep=clk.sleep, clock=clk)
    polite.wait_turn("b.com", sleep=clk.sleep, clock=clk)   # another site: no wait
    assert clk.slept == []
    polite.wait_turn("a.com", sleep=clk.sleep, clock=clk)   # same site right away: waits the gap
    assert clk.slept == [polite.GAP]
    polite.wait_turn("docs.google.com", sleep=clk.sleep, clock=clk)
    polite.wait_turn("docs.google.com", sleep=clk.sleep, clock=clk)
    assert clk.slept[-1] == polite.FAST_HOSTS["docs.google.com"]


def test_a_site_asking_to_slow_down_is_left_alone(monkeypatch):
    monkeypatch.setattr(polite, "_hosts", {})
    clk = FakeClock()
    polite.wait_turn("a.com", sleep=clk.sleep, clock=clk)
    polite.pause("a.com", 12, clock=clk)
    polite.wait_turn("a.com", sleep=clk.sleep, clock=clk)
    assert clk.slept == [12]


def test_retry_after_429(monkeypatch):
    monkeypatch.setattr(polite, "_hosts", {})
    monkeypatch.setattr(polite, "GAP", 0.0)
    monkeypatch.setattr(polite, "_retry_after", lambda resp, attempt: 0.01)
    answers = [429, 429, 200]
    seen = []

    def fake(self, request):
        seen.append(str(request.url))
        return httpx.Response(answers.pop(0), request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake)
    with polite.Client() as c:
        assert c.get("https://busy.example/job/1").status_code == 200
    assert len(seen) == 3

    answers[:] = [429, 429, 429, 429]
    seen.clear()
    with polite.Client() as c:
        assert c.get("https://busy.example/job/2").status_code == 429  # gives up after MAX_RETRIES
    assert len(seen) == 1 + polite.MAX_RETRIES


def test_resolve_cache_keeps_answers_not_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(db.config, "DB_PATH", tmp_path / "t.db")
    con = db.connect()
    cache = {
        ("https://x.sy/job/1", "sy"): {"status": 200, "apply_url": "https://forms.gle/a"},
        ("https://x.sy/job/2", "sy"): {"status": 429},                 # busy: must be tried again
        ("https://x.sy/job/3", "tr"): {"status": 404, "dead": True},
        ("https://x.sy/job/4", "sy"): {"status": 0},                  # timeout
    }
    assert db.save_resolve_cache(con, cache) == 2
    back = db.load_resolve_cache(con)
    assert set(back) == {("https://x.sy/job/1", "sy"), ("https://x.sy/job/3", "tr")}
    assert back[("https://x.sy/job/1", "sy")]["apply_url"] == "https://forms.gle/a"
    # what was loaded isn't written again
    assert db.save_resolve_cache(con, back, set(back)) == 0
    con.close()


def test_resolve_cache_travels_in_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(db.config, "DB_PATH", tmp_path / "a.db")
    con = db.connect()
    db.save_resolve_cache(con, {("https://x.sy/job/1", "sy"): {"status": 200, "apply_url": "https://forms.gle/a"}})
    f = tmp_path / "links.json.gz"
    assert db.export_resolve_cache(con, f) == 1
    con.close()
    monkeypatch.setattr(db.config, "DB_PATH", tmp_path / "b.db")   # tomorrow's run: a fresh database
    con = db.connect()
    assert db.import_resolve_cache(con, f) == 1
    assert ("https://x.sy/job/1", "sy") in db.load_resolve_cache(con)
    assert db.import_resolve_cache(con, tmp_path / "missing.gz") == 0
    con.close()
