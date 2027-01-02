from datetime import datetime, timezone

import httpx

from app import db, direct_apply as da, polite
from app.sources import gulfsands as g

URL = "https://gulfsands.com/vacancies/field-operations-manager/"


def _page(place="Syria - Qameshli", button=True, closed=False):
    apply = '<a class="apply-button" href="/cdn-cgi/l/email-protection#a6">Apply Now</a>' if button else ""
    facts = {"Job title": "Field Operations Manager - Oil and Gas / Energy", "Job Code": "", "Country/City": place,
             "Education": "Bachelor’s degree in engineering", "Experience": "+10 years", "Type": "Full Time"}
    rows = "".join(f'<div class="detail-item"><div class="label">{k}:</div><div class="value">{v}</div></div>' for k, v in facts.items())
    return (f'<script>{{"datePublished":"2026-10-19T10:06:04+00:00"}}</script><section class="vacancy-single-output"><h2>Job Description</h2>'
            f'{"Applications closed" if closed else ""}{apply}{rows}<div class="qual-item"><h4>Duties:</h4><ul><li>Runs the field</li></ul></div></section>')


def test_opening_is_read_and_stored(tmp_path):
    j = g.parse(URL, _page(), "2027-01-02")
    assert (j.title, j.cities, j.education, j.deadline, j.email) == ("Field Operations Manager", ["الحسكة"], "bachelor", None, None)
    assert j.posted_at.startswith("2026-10-19") and "Runs the field" in j.raw
    assert da.resolve_job_apply(j, client=None, cache={}) and j.apply_url == URL
    con = db.connect(tmp_path / "t.db")
    db.upsert(con, j)
    assert con.execute("SELECT status FROM jobs").fetchone()[0] == "live"


def test_closed_or_abroad_is_left_out():
    assert g.parse(URL, _page(closed=True), "2027-01-02") is None
    assert g.parse(URL, _page(button=False), "2027-01-02") is None
    assert g.parse(URL, _page(place="London, UK"), "2027-01-02") is None
    assert g.parse(URL, _page(place="KHE Field"), "2027-01-02").cities == ["الحسكة"]


def test_quick_rounds_read_three_and_reach_them_all():
    urls, asked = [f"https://gulfsands.com/vacancies/job-{i}/" for i in range(12)], []

    def handler(req):
        if str(req.url) == g.LIST:
            return httpx.Response(200, text="".join(f'<a href="{u}">' for u in urls + [g.LIST + "feed/"]))
        asked.append(str(req.url))
        return httpx.Response(200, text=_page())

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        for h in range(4):
            assert len(g.scrape_gulfsands(c, quick=True, now=datetime(2027, 1, 2, h, tzinfo=timezone.utc))) == 3
    assert sorted(asked) == sorted(urls)


def test_the_site_gets_the_pause_it_asks_for():
    assert polite._gap("gulfsands.com") >= 10


def test_an_old_opening_still_offered_stays(monkeypatch):
    """The general age limit counts from the posting day; an opening its own page offers today isn't old."""
    from app.sources import web_portals as wp
    for name in [n for n in vars(wp) if n.startswith("scrape_")]:
        monkeypatch.setattr(wp, name, lambda *a, **k: [])
    old = g.parse(URL, _page(), datetime.now(timezone.utc).date().isoformat())
    unseen = g.parse(URL + "x/", _page(), "2027-01-02")
    unseen.seen_open = None
    monkeypatch.setattr(wp, "scrape_gulfsands", lambda c, quick=False: [old, unseen])
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<h1>Opening</h1>"))) as c:
        assert [j.post_url for j in wp.fetch_all_web_portal_jobs(c)] == [URL]
