"""Jobs read from companies' own hiring pages through Jobrona's public API."""
from datetime import datetime, timedelta, timezone

import httpx

from app import config, db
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


def _ago(n):
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()


def test_an_old_ad_counts_only_while_its_page_is_still_seen_open():
    assert J.to_job(_d(posted_at=_ago(60)), "sy") is None
    assert J.to_job(_d(posted_at=_ago(60), seen_live_at=_ago(10)), "sy") is None
    j = J.to_job(_d(posted_at=_ago(60), seen_live_at=_ago(1)), "sy")
    assert j.seen_open == _ago(1)[:10]
    assert db.expires_on(j) == _ago(1 - config.SEEN_OPEN_DAYS)[:10]
    j.deadline = _ago(-2)[:10]
    assert db.expires_on(j) == j.deadline   # a real closing date wins
    assert J.to_job(_d(url="https://philips.wd3.myworkdayjobs.com/internal-job-postings-list/job/1"), "sy") is None


def test_a_job_that_ran_out_by_age_comes_back_when_its_page_lists_it_but_not_after_its_deadline(tmp_path):
    con = db.connect(tmp_path / "t.db")
    status = lambda i: con.execute("SELECT status FROM jobs WHERE id=?", (i,)).fetchone()[0]
    i, _ = db.upsert(con, J.to_job(_d(posted_at=_ago(29)), "sy"))
    con.execute("UPDATE jobs SET posted_at=?, expires_on=?, status='expired' WHERE id=?", (_ago(40), _ago(10)[:10], i))
    again = lambda **kw: db.upsert(con, J.to_job(_d(posted_at=_ago(40), **kw), "sy"))
    assert again(seen_live_at=_ago(0)) == (i, False) and status(i) == "live"
    con.execute("UPDATE jobs SET status='expired', expires_on=? WHERE id=?", (_ago(0)[:10], i))
    again(seen_live_at=_ago(0))
    assert status(i) == "expired"           # we found its page closed today: yesterday's sighting doesn't reopen it
    con.execute("UPDATE jobs SET expires_on=?, deadline=? WHERE id=?", (_ago(10)[:10], _ago(10)[:10], i))
    again(seen_live_at=_ago(0))
    assert status(i) == "expired"


def test_an_ad_waiting_for_its_title_goes_live_once_the_title_names_a_job_unless_it_was_reported(tmp_path):
    con = db.connect(tmp_path / "t.db")
    status = lambda i: con.execute("SELECT status FROM jobs WHERE id=?", (i,)).fetchone()[0]
    ad = _d(seen_live_at=_ago(0))
    i, _ = db.upsert(con, J.to_job(ad, "sy"), status="review")
    con.execute("UPDATE jobs SET reports=1 WHERE id=?", (i,))
    db.upsert(con, J.to_job(ad, "sy"))
    assert status(i) == "review"            # a visitor reported it: a person decides
    con.execute("UPDATE jobs SET reports=0 WHERE id=?", (i,))
    db.upsert(con, J.to_job(ad, "sy"))
    assert status(i) == "live"
    k, _ = db.upsert(con, J.to_job(_d(title="GCC Python", seen_live_at=_ago(0)), "sy"), status="review")
    db.upsert(con, J.to_job(_d(title="GCC Python", seen_live_at=_ago(0)), "sy"))
    assert status(k) == "review"            # still names no job


def test_turkey_is_searched_for_arabic_and_no_ad_is_opened_twice(monkeypatch):
    monkeypatch.setattr(J, "LIST_GAP", 0)
    asked, opened = [], []

    def handler(req):
        p = dict(req.url.params)
        if req.url.path.endswith("/jobs"):
            asked.append(p)
            hit = p["country"] == "TR" and p.get("role") != "sales"
            return httpx.Response(200, json={"items": [{"id": "t", "posted_at": NOW}] if hit else []})
        opened.append(req.url.path)
        return httpx.Response(200, json=_d(countries=["TR"], description="Arabic", company="CNX", locations=[{"raw": "Istanbul"}],
                                           url="https://cnx.wd1.myworkdayjobs.com/external_global/job/x"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = J.fetch_jobrona_jobs(c)
    assert [j.employer for j in jobs] == ["Concentrix"] and len(opened) == 1
    assert {"arabic", "arapça"} <= {p.get("q") for p in asked} and "sales" in {p.get("role") for p in asked}


def test_titles_are_read_as_what_they_mean():
    f = lambda t: J.to_job(_d(title=t), "sy").field
    assert f("Programme Director") not in ("computer", "driving")
    assert f("Service and Solution Delivery Specialist") != "driving" and f("Delivery Driver") == "driving"
    assert J.to_job(_d(title="Research Manager (Internal Applicants)"), "sy") is None
    assert J.to_job(_d(title="Research Manager (External Applicants)"), "sy").title == "Research Manager"
    assert J.to_job(_d(title="Internal Auditor"), "sy")


def test_misfiled_russian_ads_are_not_opened_and_a_busy_api_is_asked_again(monkeypatch):
    monkeypatch.setattr(J, "LIST_GAP", 0)
    monkeypatch.setattr(J.time, "sleep", lambda s: None)
    asked, opened = [], []

    def handler(req):
        p = dict(req.url.params)
        if not req.url.path.endswith("/jobs"):
            opened.append(req.url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, json=_d())
        asked.append(p)
        if len(asked) == 1:
            return httpx.Response(503, headers={"retry-after": "5"})
        its = [{"id": "ru", "company": "МАГНИТ", "posted_at": NOW}, {"id": "ok", "company": "Folkehjelp", "posted_at": NOW}]
        return httpx.Response(200, json={"items": its if p["country"] == "SY" else []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = J.fetch_jobrona_jobs(c)
    assert asked[0] == asked[1] and asked[0]["direct"] == "1" and opened == ["ok"] and len(jobs) == 1
    assert J.to_job(_d(title="Customer Service - Arabic"), "sy").title.startswith("Customer Service Representative")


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
