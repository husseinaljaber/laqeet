"""The city and trade pages people reach from a search engine (/jobs/aleppo, /jobs/aleppo/accountant)."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import api, city_pages, db
from app import taxonomy as tx
from app.models import Job

client = TestClient(api.app)
NOW = datetime.now(timezone.utc)


def _job(n, title, city, **kw):
    return Job(title=title, source="wazafne", post_url=f"https://t.me/x/88{n:04d}", phones=[f"09331{n:05d}"],
               posted_at=(NOW - timedelta(hours=n)).isoformat(timespec="seconds"), cities=[city], **kw)


@pytest.fixture
def quneitra():
    """Quneitra has nobody else's test ads in it."""
    names = ["النور", "الأمل", "السلام", "الفجر", "الشروق", "الندى"]
    ids = [db.upsert(api.con, _job(i, f"محاسب مستودعات {n}", "القنيطرة", employer=f"شركة {n} التجارية"))[0]
           for i, n in enumerate(names)]
    ids.append(db.upsert(api.con, _job(40, "سائق شاحنة <b>كبيرة</b>", "القنيطرة", salary="200$"))[0])
    api.con.execute("UPDATE jobs SET status='live' WHERE id IN (%s)" % ",".join(map(str, ids)))
    api.con.commit()
    yield ids
    db.delete_jobs(api.con, ids)
    api.con.commit()


def test_every_city_and_trade_has_an_address():
    assert {n for c, n in city_pages.CITY.values() if c == "sy"} == set(tx.CITIES)
    assert {n for c, n in city_pages.CITY.values() if c == "tr"} == set(tx.TR_CITIES)
    assert set(city_pages.ROLE_SLUG) == {lbl for lbl, _, _ in api.POPULAR_ROLES}


def test_city_page_lists_its_open_jobs(quneitra):
    r = client.get("/jobs/quneitra")
    assert r.status_code == 200 and "<h1>وظائف في القنيطرة</h1>" in r.text
    assert all(f"/j/{i}" in r.text for i in quneitra)
    assert '<link rel="canonical"' in r.text and "/jobs/quneitra" in r.text and "noindex" not in r.text
    assert "<b>كبيرة" not in r.text  # an ad's own text never becomes markup
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', r.text):
        json.loads(block)


def test_trade_page_keeps_to_the_trade(quneitra):
    t = client.get("/jobs/quneitra/accountant").text
    assert "وظائف محاسب في القنيطرة" in t and f"/j/{quneitra[0]}" in t and f"/j/{quneitra[-1]}" not in t
    assert "noindex" not in t


def test_near_empty_pages_open_but_stay_out_of_search(quneitra):
    r = client.get("/jobs/quneitra/driver")  # one job
    assert r.status_code == 200 and "noindex" in r.text and f"/j/{quneitra[-1]}" in r.text
    site = client.get("/sitemap.xml").text
    assert "/jobs/quneitra</loc>" in site and "/jobs/quneitra/accountant</loc>" in site
    assert "/jobs/quneitra/driver" not in site and "/jobs</loc>" in site


def test_closed_jobs_leave_the_page(quneitra):
    api.con.execute("UPDATE jobs SET status='expired' WHERE id=?", (quneitra[0],))
    api.con.commit()
    assert f"/j/{quneitra[0]}" not in client.get("/jobs/quneitra").text


@pytest.mark.parametrize("path", ["/jobs/nowhere", "/jobs/aleppo/astronaut", "/jobs/nowhere/accountant"])
def test_unknown_address_is_404(path):
    assert client.get(path).status_code == 404


def test_hub_and_empty_city_open(quneitra):
    hub = client.get("/jobs")
    assert hub.status_code == 200 and "/jobs/quneitra" in hub.text
    assert client.head("/jobs").status_code == 200
    assert client.get("/jobs/kilis").status_code == 200


def test_job_page_links_to_its_city(quneitra):
    t = client.get(f"/j/{quneitra[0]}").text
    assert 'href="/jobs/quneitra"' in t and 'href="/jobs/quneitra/accountant"' in t
