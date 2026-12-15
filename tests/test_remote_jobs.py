from datetime import datetime, timedelta, timezone

from app import seo
from app.db import fingerprint
from app.sources.remote_jobs import himalayas_jobs, jobicy_jobs, readable

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
TS = int((NOW - timedelta(days=2)).timestamp())
EXP = int((NOW + timedelta(days=20)).timestamp())


def _him(title, places, excerpt="We are hiring a great person to join our team and work with the product."):
    slug = title.lower().replace(" ", "-")
    url = f"https://himalayas.app/companies/acme/jobs/{slug}"
    return {"title": title, "excerpt": excerpt, "companyName": "Acme", "employmentType": "Full Time",
            "locationRestrictions": places, "categories": ["Software-Engineer"], "pubDate": TS, "expiryDate": EXP,
            "applicationLink": url, "guid": url, "minSalary": 2000, "maxSalary": 3000, "currency": "USD",
            "salaryPeriod": "monthly"}


def test_worldwide_job_goes_to_both_countries_as_two_rows():
    jobs = himalayas_jobs([_him("Software Engineer", [])], now=NOW)
    assert sorted(j.country for j in jobs) == ["sy", "tr"]
    assert all(j.tags == ["عن بعد"] and not j.cities for j in jobs)
    assert jobs[0].salary == "2,000–3,000 USD بالشهر"
    assert fingerprint(jobs[0]) != fingerprint(jobs[1])


def test_turkey_only_and_foreign_only():
    assert [j.country for j in himalayas_jobs([_him("Sales Rep", ["Turkey"])], now=NOW)] == ["tr"]
    assert himalayas_jobs([_him("Sales Rep", ["United States"])], now=NOW) == []


def test_skips_other_languages_junk_and_us_only():
    de = _him("Sales Consultant (m/w/d)", ["Turkey"], "Wir suchen und bieten dir eine Stelle mit der Firma.")
    adult = _him("Fan Chat Specialist (18+)", [])
    us = _him("Therapist", [], "You must be licensed in Pennsylvania and we offer the best team.")
    assert himalayas_jobs([de, adult, us], now=NOW) == []
    assert readable("Data Analyst", "You will work with the team and our data")


def test_jobicy_geo():
    base = {"url": "https://jobicy.com/jobs/1-data-analyst", "jobTitle": "Data Analyst", "companyName": "Co",
            "jobExcerpt": "You will join our team and work with the data.", "jobType": ["Full-Time"],
            "pubDate": (NOW - timedelta(days=1)).isoformat(), "expiryDate": (NOW + timedelta(days=9)).isoformat()}
    assert sorted(j.country for j in jobicy_jobs([{**base, "jobGeo": "Anywhere"}], now=NOW)) == ["sy", "tr"]
    assert [j.country for j in jobicy_jobs([{**base, "jobGeo": "EMEA"}], now=NOW)] == ["tr"]
    assert jobicy_jobs([{**base, "jobGeo": "USA"}], now=NOW) == []


def test_kept_out_of_google():
    assert "himalayas" in seo.NOT_FOR_SEARCH_ENGINES and "jobicy" in seo.NOT_FOR_SEARCH_ENGINES
    j = {"source": "himalayas", "title": "x", "posted_at": "2026-12-13", "status": "live"}
    assert seo.job_posting(j, "u", "Acme", [], "") is None


def test_remote_tab_query_skips_the_turkey_copy(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    from app import db as dbm
    api = importlib.import_module("app.api")
    con = dbm.connect(str(tmp_path / "t.db"))
    for j in himalayas_jobs([_him("Data Analyst", []), _him("Sales Rep", ["Turkey"])], now=datetime.now(timezone.utc) - timedelta(days=1)):
        dbm.upsert(con, j)
    con.commit()
    monkeypatch.setattr(api, "con", con)
    rows = api._query(country="remote")
    assert sorted(r["title"] for r in rows) == ["Data Analyst", "Sales Rep"]
