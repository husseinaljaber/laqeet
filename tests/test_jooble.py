from datetime import datetime, timezone

import httpx

from app import direct_apply as da
from app.sources import jooble


def _item(**kw):
    it = {"title": "Arapça Bilen Satış Temsilcisi", "location": "İstanbul", "snippet": "<b>Arapça</b> bilen satış temsilcisi aranıyor",
          "salary": "", "link": "https://tr.jooble.org/desc/-123456789?ckey=arap", "company": "ABC Ltd",
          "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0000000")}
    it.update(kw)
    return it


def test_item_becomes_turkey_job_marked_via_jooble():
    j = jooble.job_from_item(_item())
    assert j and j.country == "tr" and j.source == "jooble"
    assert j.cities == ["إسطنبول"] and j.apply_url.startswith("https://tr.jooble.org/desc/")
    assert "عبر Jooble" in j.tags and j.employer == "ABC Ltd"


def test_jooble_job_links_are_allowed_but_other_aggregator_pages_not():
    assert not da.is_disallowed_offline_url("https://tr.jooble.org/desc/-123456789?ckey=arap")
    assert da.is_disallowed_offline_url("https://jooble.org/")
    assert da.is_disallowed_offline_url("https://bayt.com/en/job/1")


def test_skips_old_unrelated_and_syrian_items():
    assert jooble.job_from_item(_item(updated="2020-01-01T00:00:00.0000000")) is None
    assert jooble.job_from_item(_item(title="Arabacı", snippet="tır şoförü")) is None  # «Arabacı» = driver
    assert jooble.job_from_item(_item(link="https://example.com/job/1")) is None
    assert jooble.job_from_item(_item(location="Damascus")) is None


def test_fetch_is_off_without_key_and_never_needs_network(monkeypatch):
    monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    assert jooble.fetch_jooble_jobs(httpx.Client()) == []

    def handler(req):
        assert req.url.path == "/api/k3y"
        return httpx.Response(200, json={"totalCount": 2, "jobs": [_item(), _item()]})  # same link twice → one job
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = jooble.fetch_jooble_jobs(c, key="k3y", pages=1)
    assert len(jobs) == 1


def test_key_pasted_with_quotes_and_report_without_it(monkeypatch):
    monkeypatch.delenv("JOOBLE_HOST", raising=False)
    key = "00000000-1111-2222-3333-444444444444"
    asked = []

    def handler(req):
        asked.append(str(req.url))
        if req.url.host == "tr.jooble.org":
            return httpx.Response(403)
        return httpx.Response(200, json={"jobs": [_item(), _item(title="Arabacı", snippet="şoför")]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = jooble.fetch_jooble_jobs(c, key=f' "{key}" ', pages=1)
    assert len(jobs) == 1 and all(u.endswith("/api/" + key) for u in asked)
    assert jooble.last_report["tr.jooble.org"]["error"] == "HTTP 403" and jooble.last_report["kept"] == 1
    assert key not in str(jooble.last_report) and jooble.last_report["jooble.org"]["no_arabic"]
    assert jooble.last_report["whole_key"] is True
