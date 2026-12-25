"""Jobs read from companies' own hiring pages through Jobrona's public API."""
from datetime import datetime, timedelta, timezone

import httpx

from app.sources import jobrona as J

NOW = datetime.now(timezone.utc).isoformat()


def _d(**kw):
    base = {"id": "a", "title": "Finance Assistant", "company": "Folkehjelp", "countries": ["SY"], "posted_at": NOW,
            "url": "https://folkehjelp.wd103.myworkdayjobs.com/NPA_Career/job/x_JR1", "unconfirmed": False,
            "remote_type": "onsite", "locations": [{"raw": "Syria, Damascus"}], "description": "Accounting work"}
    return {**base, **kw}


def test_real_syrian_job_keeps_the_employers_own_link():
    j = J.to_job(_d(), "sy")
    assert j.employer.endswith("(NPA)") and j.sector == "ngo" and j.cities == ["دمشق"] and j.field == "business"
    assert j.apply_url == "https://folkehjelp.wd103.myworkdayjobs.com/NPA_Career/job/x_JR1"


def test_same_named_towns_and_work_abroad_are_left_out():
    dc = {"company": "Dcbuilders", "url": "https://dcbuilders.bamboohr.com/careers/151"}
    assert J.to_job(_d(**dc, locations=[{"raw": "Damascus, Oregon"}]), "sy") is None
    assert J.to_job(_d(**dc, locations=[{"raw": "SYR - Syracuse"}]), "sy") is None
    assert J.to_job(_d(title="Hairstylist (Luxury Salon – Qatar)", locations=[{"raw": "Aleppo, Syria"}]), "sy") is None
    assert J.to_job(_d(countries=["AE", "AF", "AL", "SY"]), "sy") is None
    assert J.to_job(_d(unconfirmed=True), "sy") is None
    assert J.to_job(_d(company="epgv.fa.em3/CX_1", url="https://epgv.fa.em3.oraclecloud.com/job/1"), "sy") is None
    # a hiring page known to work in Syria may write only the city
    assert J.to_job(_d(company="Toters", url="https://toters.bamboohr.com/careers/1", locations=[{"raw": "Damascus, Damascus"}]), "sy")


def test_turkey_only_when_arabic_or_the_arab_market_is_asked_for():
    tr = {"company": "Acme", "url": "https://jobs.lever.co/acme/1", "countries": ["TR"], "locations": [{"raw": "Istanbul, Türkiye"}]}
    assert J.to_job(_d(**tr), "tr") is None
    j = J.to_job(_d(**tr, description="Fluent Arabic is required"), "tr")
    assert j.country == "tr" and j.cities == ["إسطنبول"]
    assert J.to_job(_d(**tr, title="Engineer - Dhahran", description="Arabic"), "tr") is None


def test_closing_date():
    assert J.closing_date("Close Date: 2 January 2027\nJob Profile") == "2027-01-02"
    assert J.closing_date("Deadline for Applications\nJanuary 5, 2027") == "2027-01-05"
    assert J.closing_date("able to work to deadlines. Founded 1 May 2020") is None


def test_quick_pass_reads_only_new_ads_and_keeps_the_copy_with_a_date(monkeypatch):
    monkeypatch.setattr(J, "LIST_GAP", 0)
    old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
    close = (datetime.now(timezone.utc) + timedelta(days=9)).strftime("%d %B %Y")
    asked = []

    def handler(req):
        u = req.url
        if u.path.endswith("/jobs"):
            its = [{"id": i, "company": "x", "posted_at": p} for i, p in (("a", NOW), ("b", NOW), ("old", old))]
            return httpx.Response(200, json={"items": its if u.params["country"] == "SY" else []})
        i = u.path.rsplit("/", 1)[-1]
        asked.append(i)
        return httpx.Response(200, json=_d(id=i, description=f"Closing date: {close}" if i == "b" else "text"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = J.fetch_jobrona_jobs(c, quick=True)
    assert asked == ["a", "b"] and len(jobs) == 1 and jobs[0].deadline
