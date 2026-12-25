"""Company careers pages on public job-board APIs (Lever, Greenhouse, Ashby, SmartRecruiters).

These APIs are published by the hiring platforms so that a company's open jobs can be shown on other sites. We keep
only jobs located in Turkey or Syria, and in Turkey only those that ask for Arabic or the Arab markets or say they
take foreigners (see _OPEN_TO_ARABS_RE); the apply link is the company's own posting, and a job leaves the site when
the company takes it down. Add a company by adding one line to COMPANIES (check first that it has Turkey/Syria jobs).
"""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone

import httpx

from .. import config, polite
from ..models import Job
from .ingo_ats import _clean_html_text, _detect_sy_or_tr, _is_recent_iso, _make_ats_job

log = logging.getLogger("company_ats")

UA = "Mozilla/5.0 (compatible; LaqeetBot/1.0; +https://laqeet.onrender.com)"

# (platform, board id, employer name shown on the site)
COMPANIES: tuple[tuple[str, str, str], ...] = (
    ("lever", "trendyol", "Trendyol"),
    ("lever", "insiderone", "Insider"),
    ("lever", "dreamgames", "Dream Games"),
    ("greenhouse", "dreamgames", "Dream Games"),
    ("lever", "getmidas", "Midas"),
    ("lever", "commencis", "Commencis"),
    ("lever", "grand", "Grand Games"),
    ("lever", "spyke-games", "Spyke Games"),
    ("lever", "picus", "Picus Security"),
    ("lever", "dataroid", "Dataroid"),
    ("lever", "cypher-games", "Cypher Games"),
    ("lever", "mobile-action", "MobileAction"),
    ("lever", "iyzico", "iyzico"),
    ("lever", "codeway", "Codeway"),
    ("ashby", "codeway", "Codeway"),
    ("smartrecruiters", "BoschGroup", "Bosch"),
    ("smartrecruiters", "DeliveryHero", "Delivery Hero (Yemeksepeti)"),
)

_REMOTE_RE = re.compile(r"\bremote\b|uzaktan", re.I)
# Turkish companies seldom write «Turkish citizens only», yet they rarely invite a foreigner to an interview. So a Turkey
# job is kept only when the posting itself shows it wants someone like our users: Arabic, the Arab markets, or an open
# door for foreigners (visa / work permit support).
_OPEN_TO_ARABS_RE = re.compile(
    r"\barabic\b|arapça|arap\s+dili|عرب[يى]|\bmena\b|middle[\s-]+east|\bgcc\b|\bsaudi\b|\buae\b|\bksa\b|\bgulf\b|"
    r"\begypt\b|\biraq\b|\bjordan\b|visa\s+sponsor|work\s+permit\s+(?:support|sponsor|will\s+be\s+provided)|"
    r"çalışma\s+izni\s+(?:desteği|sağlan)|foreign(?:er)?s?\s+(?:are\s+)?(?:welcome|eligible)|all\s+nationalities", re.I)


def _iso_from_ms(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _iso(s) -> str | None:
    s = str(s or "").strip()
    if len(s) < 10:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return None


def _job(*, source: str, employer: str, title: str, url: str, apply_url: str, loc: str, posted: str | None,
         body: str, remote: bool = False) -> Job | None:
    where = _detect_sy_or_tr(loc)
    if not where or not url.startswith("https://"):
        return None
    if posted and not _is_recent_iso(posted, config.HISTORY_DAYS):
        return None
    country, cities = where
    if country == "tr" and not _OPEN_TO_ARABS_RE.search(f"{title}\n{body}"):
        return None
    tags = ["شركات"] + (["عن بعد"] if remote or _REMOTE_RE.search(loc) else [])
    job = _make_ats_job(
        title=html.unescape(title), source=source, employer=employer, country=country, cities=cities,
        apply_url=apply_url or url, details_url=url, posted_at=posted,
        body_text=f"{title}\n{loc}\n{body}", default_field="other", tags=tags, confidence=0.95,
    )
    if job:
        job.sector = "private"
        job.seen_open = datetime.now(timezone.utc).date().isoformat()  # the board lists only what is open now
    return job


def lever_jobs(c: httpx.Client, slug: str, employer: str) -> list[Job]:
    r = c.get(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=25)
    if r.status_code != 200:
        return []
    out = []
    for it in r.json():
        cat = it.get("categories") or {}
        loc = " / ".join(filter(None, [cat.get("location") or "", *(cat.get("allLocations") or [])]))
        lists = "\n".join(f"{x.get('text', '')}\n{_clean_html_text(x.get('content') or '')}" for x in it.get("lists") or [])
        body = "\n".join(filter(None, [it.get("descriptionPlain") or "", lists, it.get("additionalPlain") or ""]))
        j = _job(source=f"co_{slug}", employer=employer, title=it.get("text") or "", url=it.get("hostedUrl") or "",
                 apply_url=it.get("applyUrl") or "", loc=loc, posted=_iso_from_ms(it.get("createdAt")), body=body,
                 remote=(it.get("workplaceType") == "remote"))
        if j:
            out.append(j)
    return out


def greenhouse_jobs(c: httpx.Client, slug: str, employer: str) -> list[Job]:
    r = c.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", timeout=25)
    if r.status_code != 200:
        return []
    out = []
    for it in r.json().get("jobs") or []:
        body = _clean_html_text(html.unescape(it.get("content") or ""))
        j = _job(source=f"co_{slug}", employer=employer, title=it.get("title") or "",
                 url=it.get("absolute_url") or "", apply_url="", loc=(it.get("location") or {}).get("name") or "",
                 posted=_iso(it.get("first_published") or it.get("updated_at")), body=body)
        if j:
            out.append(j)
    return out


def ashby_jobs(c: httpx.Client, slug: str, employer: str) -> list[Job]:
    r = c.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=25)
    if r.status_code != 200:
        return []
    out = []
    for it in r.json().get("jobs") or []:
        if it.get("isListed") is False:
            continue
        loc = " / ".join(filter(None, [it.get("location") or "",
                                       *((x.get("location") or "") for x in it.get("secondaryLocations") or [])]))
        j = _job(source=f"co_{slug}", employer=employer, title=it.get("title") or "", url=it.get("jobUrl") or "",
                 apply_url=it.get("applyUrl") or "", loc=loc, posted=_iso(it.get("publishedAt")),
                 body=it.get("descriptionPlain") or "", remote=bool(it.get("isRemote")))
        if j:
            out.append(j)
    return out


def smartrecruiters_jobs(c: httpx.Client, company: str, employer: str) -> list[Job]:
    out = []
    for country in ("tr", "sy"):
        r = c.get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings?country={country}&limit=100", timeout=25)
        if r.status_code != 200:
            continue
        for it in r.json().get("content") or []:
            lo = it.get("location") or {}
            loc = " ".join(filter(None, [lo.get("city"), lo.get("region"), {"tr": "Turkey", "sy": "Syria"}[country]]))
            posted = _iso(it.get("releasedDate"))
            if posted and not _is_recent_iso(posted, config.HISTORY_DAYS):
                continue
            body = ""
            try:  # the list has no description: read the one posting
                d = c.get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{it.get('id')}", timeout=20)
                if d.status_code == 200:
                    secs = ((d.json().get("jobAd") or {}).get("sections") or {})
                    body = "\n".join(_clean_html_text((secs.get(k) or {}).get("text") or "")
                                     for k in ("jobDescription", "qualifications", "additionalInformation"))
            except httpx.HTTPError:
                pass
            url = f"https://jobs.smartrecruiters.com/{company}/{it.get('id')}"
            j = _job(source=f"co_{company.lower()}", employer=employer, title=it.get("name") or "", url=url,
                     apply_url=url, loc=loc, posted=posted, body=body, remote=bool(lo.get("remote")))
            if j:
                out.append(j)
    return out


_READERS = {"lever": lever_jobs, "greenhouse": greenhouse_jobs, "ashby": ashby_jobs,
            "smartrecruiters": smartrecruiters_jobs}


def fetch_company_ats_jobs(client: httpx.Client | None = None) -> list[Job]:
    own = client is None
    c = client or polite.Client(headers={"User-Agent": UA}, timeout=25, follow_redirects=True)
    jobs: list[Job] = []
    try:
        for platform, slug, employer in COMPANIES:
            try:
                got = _READERS[platform](c, slug, employer)
            except Exception as e:  # noqa: BLE001 — one company's page failing must not stop the others
                log.warning("company_ats %s:%s failed: %s", platform, slug, e)
                continue
            log.info("company_ats %s:%s → %d Turkey/Syria jobs", platform, slug, len(got))
            jobs.extend(got)
    finally:
        if own:
            c.close()
    return jobs
