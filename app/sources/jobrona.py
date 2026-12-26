"""Open jobs in Syria and Turkey read from companies' own hiring pages, through Jobrona's public jobs API.

Jobrona reads the hiring systems companies use (Workday, BambooHR, Workable, Oracle…) and gives the result as free JSON
without a key; its robots.txt and llms.txt open /api/v1/public/jobs to everyone (30 list calls a minute). Each job
carries the employer's own link, and that is the link we show. What needs care:
  * places are matched by name only, so Damascus in Maryland or Oregon, Berea and Syracuse come out as «Syria»;
  * in Turkey we keep what our users can really get: Arabic or the Arab market asked for (see company_ats).
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone

import httpx

from .. import config, polite
from .. import extract as ex
from .. import taxonomy as tx
from ..models import Job
from .company_ats import UA
from .ingo_ats import _infer_field_and_sub, _make_ats_job

log = logging.getLogger("jobrona")

API = "https://app.jobrona.com/api/v1/public/jobs"
LIST_GAP = 2.1          # the API allows 30 list calls a minute
SOURCE = "jobrona"

# hiring page → (name shown, sector): the API often gives only the page's code for the employer
EMPLOYERS: tuple[tuple[str, str, str], ...] = (
    ("folkehjelp.", "المساعدات الشعبية النرويجية (NPA)", "ngo"),
    ("unhcr.", "المفوضية السامية لشؤون اللاجئين (UNHCR)", "ngo"),
    ("theirc.", "لجنة الإنقاذ الدولية (IRC)", "ngo"),
    ("neareast.bamboohr", "مؤسسة الشرق الأدنى (NEF)", "ngo"),
    ("ri.bamboohr", "منظمة الإغاثة الدولية (Relief International)", "ngo"),
    ("ekum.fa.em2.oraclecloud", "المجلس النرويجي للاجئين (NRC)", "ngo"),
    ("fa-evlj-saasfaprod1.", "المنظمة الدولية للهجرة (IOM)", "ngo"),
    ("worldvision.", "منظمة الرؤية العالمية (World Vision)", "ngo"),
    ("impactinitiatives.", "IMPACT Initiatives", "ngo"),
    ("globalsurvivorsfund", "Global Survivors Fund", "ngo"),
    ("civilians.bamboohr", "Center for Civilians in Conflict (CIVIC)", "ngo"),
    ("war-child-alliance.", "منظمة وور تشايلد (War Child)", "ngo"),
    ("goalglobal.org", "منظمة غول الدولية (GOAL Syria)", "ngo"),
    ("workable.com/hi-jobs", "Handicap International", "ngo"),
    ("workable.com/mag-international", "المجموعة الاستشارية للألغام (MAG)", "ngo"),
    ("karamfoundation.", "Karam Foundation", "ngo"),
    ("toters.bamboohr", "Toters", "private"),
    ("ingotbrokers.", "INGOT Brokers", "private"),
    ("maalthahb.", "Maison de MAA", "private"),
    ("acuityinternational.", "Acuity International", "private"),
    ("cnx.wd1.", "Concentrix", "private"),
    ("gehc.wd5.", "GE HealthCare", "private"),
    ("rippling.com/yaqeencareers", "Yaqeen Institute", "ngo"),
)
# Turkey has thousands of open jobs there and few suit our users, so besides the newest ones we ask for the words
# that matter and read the kinds of work where Arabic is asked for
TR_WORDS = ("arabic", "arapça", "mena", "gcc", "middle east")
TR_ROLES = ("sales", "customer_support", "customer_success", "marketing", "operations", "content_writing", "hospitality_food",
            "admin_office", "education", "healthcare_clinical", "project_management", "hr_recruiting", "logistics_warehouse",
            "retail_store", "personal_services", "community")
SEEN_WITHIN = 3         # days: an ad older than FORMAL_DAYS counts only if its page was seen open this recently
# Hiring pages known to work in Syria: a bare «Aleppo, Aleppo» there is the Syrian city
_IN_SYRIA = ("ri.bamboohr", "neareast.bamboohr", "toters.bamboohr", "karamfoundation.")

_SYRIA_RE = re.compile(r"\bsyrian?\b|سوري[اةّ]", re.I)
_ELSEWHERE_RE = re.compile(r"\b(?:qatar|dubai|uae|saudi|riyadh|jeddah|dhahran|kuwait|oman|bahrain|cairo|egypt|lebanon|jordan)\b|"
                           r"قطر|السعودي[ةه]|الإمارات|دبي|الكويت", re.I)
_STAFF_ONLY_RE = re.compile(r"\binternal\s+(?:applicants?|candidates?)\b", re.I)
_TITLE_NOISE_RE = re.compile(r"\s*\(external\s+(?:applicants?|candidates?)\)|^\W*we\s+are\s+hiring\W+", re.I)
# In these titles «programme» is not software and «delivery» is not a courier
_NOT_CODE_RE = re.compile(r"\bprogram(?:me)?s?\s+(?:director|manager|officer|coordinator|assistant|lead|head)\b", re.I)
_NOT_COURIER_RE = re.compile(r"\bdelivery\b(?!.*\b(?:driver|rider|courier)\b)", re.I)
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_BARE_SERVICE_RE = re.compile(r"^customer\s+service(?=\s*[-–(])", re.I)   # «Customer Service - Arabic» names no job
_CODE_NAME_RE = re.compile(r"[/_]|\.fa\.|^company$|oraclecloud", re.I)
_ARAB_WORK_RE = re.compile(r"\barabic\b|arapça|\bmena\b|\bgcc\b", re.I)
_CLOSE_RE = re.compile(r"(?:clos(?:e|ing)\s+date|deadline\b(?:\s+for\s+applications?)?|apply\s+(?:by|before)|آخر\s+موعد)[^\d.]{0,45}?"
                       r"(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+20\d\d|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d\d|20\d\d-\d\d-\d\d)", re.I)


def closing_date(text: str) -> str | None:
    """The date the ad itself says it closes («Close Date: 2 January 2027», «January 5, 2027»)."""
    m = _CLOSE_RE.search(text or "")
    if not m:
        return None
    s = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|[.,]", "", m.group(1))
    for f in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(" ".join(s.split()), f).date().isoformat()
        except ValueError:
            continue
    return None


def _employer(d: dict) -> tuple[str | None, str]:
    url = d.get("url") or ""
    for part, name, sector in EMPLOYERS:
        if part in url:
            return name, sector
    name = " ".join(str(d.get("company") or "").split())
    return (None if not name or _CODE_NAME_RE.search(name) else name), "private"


def to_job(d: dict, country: str) -> Job | None:
    """One job of the API as ours, or None when it is not really in the country, closed, or nameless."""
    url, title, body = d.get("url") or "", _BARE_SERVICE_RE.sub("Customer Service Representative", _TITLE_NOISE_RE.sub("", d.get("title") or "")), d.get("description") or ""
    countries = d.get("countries") or []
    if not url.startswith("https://") or "jobrona.com" in url or "internal-job-postings" in url or d.get("unconfirmed") or _STAFF_ONLY_RE.search(title) or country.upper() not in countries or len(countries) > 3:
        return None
    seen = (d.get("seen_live_at") or "")[:10]
    today = datetime.now(timezone.utc).date()
    if (d.get("posted_at") or "9999")[:10] < (today - timedelta(days=config.FORMAL_DAYS)).isoformat() and \
            seen < (today - timedelta(days=SEEN_WITHIN)).isoformat():
        return None  # an old ad nobody has seen open lately
    raw = " / ".join(str(x.get("raw") or "") for x in d.get("locations") or [])
    text = f"{title}\n{body}"
    if country == "sy":
        if not (_SYRIA_RE.search(raw) or any(p in url for p in _IN_SYRIA) or _SYRIA_RE.search(title) or (not raw and _SYRIA_RE.search(text))):
            return None
        if _ELSEWHERE_RE.search(title):
            return None  # «Hairstylist (Luxury Salon – Qatar)»: recruited in Aleppo, the work is abroad
        places = tx.cities_from_text(raw) or tx.cities_from_text(
            " ".join(str(x.get(k) or "") for x in d.get("locations") or [] for k in ("city", "region_name"))) or tx.cities_from_text(title)
        cities = places or ["عدة محافظات"]
    else:
        if not _ARAB_WORK_RE.search(text) or _ELSEWHERE_RE.search(title) or countries[0] != "TR" and "TR" not in countries[:2]:
            return None
        cities = tx.tr_cities_from_text(raw) or ["عدة ولايات في تركيا"]
    employer, sector = _employer(d)
    if not employer:
        return None
    remote = d.get("remote_type") == "remote"
    job = _make_ats_job(
        title=title, source=SOURCE, employer=employer, country=country, cities=cities, apply_url=url, details_url=url,
        posted_at=(d.get("posted_at") or "")[:19] + "+00:00" if d.get("posted_at") else None,
        deadline=closing_date(body) or None,
        body_text=f"{title}\n{raw}\n{body}"[:9000], default_field="ngo" if sector == "ngo" else "other",
        tags=(["منظمات دولية"] if sector == "ngo" else ["شركات"]) + (["عن بعد"] if remote else []), confidence=0.95,
    )
    if job:
        job.sector = sector
        job.seen_open = seen or None
        # by the title alone: these long English ads say «delivery» and «systems» in every second line
        by_title, sub = _infer_field_and_sub(_NOT_COURIER_RE.sub("", job.title), "", default_field="other")
        if by_title == "computer" and _NOT_CODE_RE.search(job.title):
            by_title = "other"
        job.field, job.subfield = (by_title, sub) if by_title != "other" else ("ngo" if sector == "ngo" else "business", None)
    return job


def _searches(country: str, quick: bool) -> list[tuple[dict, int, int]]:
    """(what to ask for, pages, how many days back) for one country."""
    if country == "sy":
        # The API gives 500 ads at most per question, and thousands of Russian ads are filed under Syria by mistake:
        # ask first for what comes straight from employers' own hiring systems
        days = 3 if quick else config.HISTORY_DAYS
        return [({"direct": 1}, 2 if quick else 25, days), ({"q": "syria"}, 1 if quick else 5, days), ({}, 2 if quick else 10, days)]
    words = [({"q": w}, 1 if quick else 3, 3 if quick else config.HISTORY_DAYS) for w in TR_WORDS]
    if quick:
        return words + [({}, 2, 3)]
    return words + [({"role": x}, 15, config.FORMAL_DAYS) for x in TR_ROLES] + [({}, 25, config.FORMAL_DAYS)]


def _get(c: httpx.Client, url: str, **kw) -> httpx.Response:
    """The API now and then answers «temporarily unavailable»: wait as it asks and try once more."""
    r = c.get(url, **kw)
    if r.status_code in (429, 503):
        wait = r.headers.get("retry-after") or ""
        time.sleep(min(int(wait) if wait.isdigit() else 5, 20))
        r = c.get(url, **kw)
    return r


def fetch_jobrona_jobs(client: httpx.Client | None = None, quick: bool = False, budget: float | None = None) -> list[Job]:
    """Everything still open in Syria, and in Turkey the ads that ask for Arabic or the Arab market. The quick pass
    reads only what was posted in the last three days."""
    own = client is None
    c = client or polite.Client(headers={"User-Agent": UA}, timeout=25, follow_redirects=True)
    stop = time.monotonic() + (budget or (75 if quick else 1200))
    today = datetime.now(timezone.utc).date()
    seen: dict[str, Job] = {}
    read: set[str] = set()
    try:
        for country in ("sy", "tr"):
            for ask, pages, days in _searches(country, quick):
                since = (today - timedelta(days=days)).isoformat()
                items: list[dict] = []
                for page in range(1, pages + 1):
                    if time.monotonic() > stop:
                        break
                    if page > 1 or country == "tr":
                        time.sleep(LIST_GAP)
                    try:
                        r = _get(c, API, params={"country": country.upper(), "page": page, **ask}, timeout=25)
                        got = r.json().get("items") or [] if r.status_code == 200 else None
                    except (httpx.HTTPError, ValueError) as e:
                        r, got = None, None
                        log.debug("jobrona %s %s: %s", country, ask, e)
                    if got is None:
                        log.warning("jobrona %s %s page %d: HTTP %s", country, ask, page, r.status_code if r is not None else "-")
                        break
                    fresh = [i for i in got if (i.get("posted_at") or "")[:10] >= since]
                    items += fresh
                    if len(got) < 20 or not fresh:
                        break
                for it in items:
                    if time.monotonic() > stop:
                        log.info("jobrona: out of time in %s", country)
                        break
                    if it["id"] in read or _CYRILLIC_RE.search(f"{it.get('company')} {it.get('title')}") or \
                            country == "sy" and re.search(r"canonical", it.get("company") or "", re.I):
                        continue
                    read.add(it["id"])
                    try:
                        r = _get(c, f"{API}/{it['id']}", timeout=20)
                        job = to_job(r.json(), country) if r.status_code == 200 else None
                    except (httpx.HTTPError, ValueError, KeyError) as e:
                        log.debug("jobrona %s: %s", it.get("id"), e)
                        continue
                    # one job is often listed twice: «Damascus» and «Remote», or once per hiring-page language
                    key = f"{job.title}|{job.employer}|{','.join(job.cities)}".lower() if job else ""
                    if job and (key not in seen or job.deadline and not seen[key].deadline):
                        seen[key] = job
    finally:
        if own:
            c.close()
    log.info("jobrona: %d jobs from %d ads", len(seen), len(read))
    return list(seen.values())
