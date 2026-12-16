"""Company careers pages (Lever, Greenhouse, Ashby, SmartRecruiters): only Turkey/Syria jobs, linked to the company."""
from datetime import datetime, timedelta, timezone

import httpx

from app.sources import company_ats as ca

NOW = datetime.now(timezone.utc)
RECENT_MS = int((NOW - timedelta(days=3)).timestamp() * 1000)
OLD_MS = int((NOW - timedelta(days=90)).timestamp() * 1000)


def _client(routes):
    def handler(req: httpx.Request):
        for frag, body in routes.items():
            if frag in str(req.url):
                return httpx.Response(200, json=body)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lever_keeps_turkey_jobs_only():
    c = _client({"api.lever.co/v0/postings/acme": [
        {"text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/acme/1", "applyUrl": "https://jobs.lever.co/acme/1/apply",
         "createdAt": RECENT_MS, "categories": {"location": "Istanbul, Turkey"}, "descriptionPlain": "Build services in Go. Fluent Arabic is a must."},
        {"text": "Sales Lead", "hostedUrl": "https://jobs.lever.co/acme/2", "createdAt": RECENT_MS,
         "categories": {"location": "Berlin, Germany"}},
        {"text": "Old Role", "hostedUrl": "https://jobs.lever.co/acme/3", "createdAt": OLD_MS,
         "categories": {"location": "Istanbul"}},
    ]})
    jobs = ca.lever_jobs(c, "acme", "Acme")
    assert [j.title for j in jobs] == ["Backend Engineer"]
    j = jobs[0]
    assert j.country == "tr" and j.cities == ["إسطنبول"] and j.sector == "private"
    assert j.apply_url == "https://jobs.lever.co/acme/1/apply" and j.employer == "Acme" and "شركات" in j.tags


def test_greenhouse_and_ashby():
    c = _client({
        "boards-api.greenhouse.io/v1/boards/acme": {"jobs": [
            {"title": "Data Analyst", "absolute_url": "https://boards.greenhouse.io/acme/jobs/9",
             "location": {"name": "Ankara, Türkiye"}, "first_published": NOW.isoformat(), "content": "&lt;p&gt;SQL, MENA markets&lt;/p&gt;"},
            {"title": "PM", "absolute_url": "https://boards.greenhouse.io/acme/jobs/8", "location": {"name": "London"},
             "first_published": NOW.isoformat()}]},
        "api.ashbyhq.com/posting-api/job-board/acme": {"jobs": [
            {"title": "Growth Manager", "jobUrl": "https://jobs.ashbyhq.com/acme/5", "applyUrl": "https://jobs.ashbyhq.com/acme/5/application",
             "location": "Remote", "secondaryLocations": [{"location": "Istanbul"}], "isRemote": True,
             "publishedAt": NOW.isoformat(), "descriptionPlain": "Grow our GCC users."}]},
    })
    gh = ca.greenhouse_jobs(c, "acme", "Acme")
    assert [(j.title, j.cities) for j in gh] == [("Data Analyst", ["أنقرة"])]
    ab = ca.ashby_jobs(c, "acme", "Acme")
    assert len(ab) == 1 and "عن بعد" in ab[0].tags and ab[0].country == "tr"


def test_one_failing_company_does_not_stop_the_rest(monkeypatch):
    monkeypatch.setattr(ca, "COMPANIES", (("lever", "broken", "Broken"), ("lever", "acme", "Acme")))
    c = _client({"api.lever.co/v0/postings/acme": [
        {"text": "QA Engineer (Arabic Speaker)", "hostedUrl": "https://jobs.lever.co/acme/7", "createdAt": RECENT_MS,
         "categories": {"location": "İstanbul"}}]})
    assert [j.title for j in ca.fetch_company_ats_jobs(c)] == ["QA Engineer (Arabic Speaker)"]


def test_turkey_job_without_any_sign_it_takes_foreigners_is_dropped():
    c = _client({"api.lever.co/v0/postings/acme": [
        {"text": "Satış Uzmanı", "hostedUrl": "https://jobs.lever.co/acme/1", "createdAt": RECENT_MS,
         "categories": {"location": "Istanbul"}, "descriptionPlain": "Müşteri ilişkileri, iyi derecede İngilizce."},
        {"text": "Account Director - MENA", "hostedUrl": "https://jobs.lever.co/acme/2", "createdAt": RECENT_MS,
         "categories": {"location": "Istanbul"}, "descriptionPlain": "Grow our customers in Saudi Arabia and the UAE."},
    ]})
    assert [j.title for j in ca.lever_jobs(c, "acme", "Acme")] == ["Account Director - MENA"]
