"""دارمسك (darmesek.com): a recruitment company in Damascus that hires for employers it doesn't name.

The jobs page links each vacancy, and every vacancy carries a schema.org JobPosting: title, text, day, place and pay.
People apply on that page with a CV, free of charge. robots.txt allows the pages (not /api/).
"""
from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime, timezone

import httpx

from .. import extract as ex, taxonomy as tx
from ..models import Job
from .sy_jobsintr import _day

log = logging.getLogger("darmesek")

BASE = "https://www.darmesek.com"
_LINK_RE = re.compile(r'href="(/ar/jobs/[a-z0-9-]+)"')
_LD_RE = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)
_REGIONS = {"damascus": "دمشق", "rif dimashq": "ريف دمشق", "aleppo": "حلب", "homs": "حمص", "hama": "حماة", "latakia": "اللاذقية",
            "tartus": "طرطوس", "tartous": "طرطوس", "idlib": "إدلب", "daraa": "درعا", "deir ez-zor": "دير الزور", "raqqa": "الرقة",
            "al-hasakah": "الحسكة", "hasakah": "الحسكة", "as-suwayda": "السويداء", "suwayda": "السويداء", "quneitra": "القنيطرة"}
# the page's own «how to apply» part: the site shows its own button
_HOW_RE = re.compile(r"\n\s*للتقديم\s*:.*", re.S)


def _posting(page: str) -> dict | None:
    for block in _LD_RE.findall(page):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for it in data if isinstance(data, list) else [data]:
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                return it
    return None


def _salary(ld: dict) -> str | None:
    pay = ld.get("baseSalary") or {}
    v = pay.get("value") or {}
    lo, hi = v.get("minValue"), v.get("maxValue")
    if pay.get("currency") != "USD" or not (lo or hi):
        return None
    return f"{lo} - {hi} دولار" if lo and hi else f"من {lo} دولار" if lo else f"لحد {hi} دولار"


def parse(url: str, page: str, today: str) -> Job | None:
    ld = _posting(page)
    if not ld:
        return None
    text = html.unescape(ld.get("description") or "")
    deadline = str(ld.get("validThrough") or "")[:10] or None
    if not deadline and (m := re.search(r"آخر موعد للتقديم[^\n]{0,40}", text)):
        deadline = _day(m.group(0))
    if deadline and deadline < today:
        return None
    region = (((ld.get("jobLocation") or {}).get("address") or {}).get("addressRegion") or "").strip()
    city = _REGIONS.get(region.lower())
    title = re.sub(r"\s+", " ", html.unescape(ld.get("title") or ""))
    title = re.sub(r"\s+في\s+(?:" + "|".join(sorted(set(_REGIONS.values()), key=len, reverse=True)) + r")$", "", title).strip()
    if not title or not ex._good_title(title):
        return None
    body = _HOW_RE.sub("", text).strip()
    job = Job(title=title, source="darmesek", post_url=url, posted_at=f"{str(ld.get('datePosted') or today)[:10]}T09:00:00+00:00",
              employer="دارمسك للتوظيف (لصالح جهة توظيف)", cities=[city] if city else tx.cities_from_text(text), deadline=deadline,
              apply_url=url, country="sy", seen_open=today, raw=f"{title}\n{body}"[:2500], kind="formal")
    ex._fill_details(job, body, title, True, None)
    job.salary = _salary(ld) or job.salary
    job.sector = "private"
    job.apply_types = tx.infer_apply_types(job.apply_url, job.phones, job.whatsapp, job.email)
    return job


def scrape_darmesek(client: httpx.Client) -> list[Job]:
    r = client.get(f"{BASE}/ar/jobs", timeout=30)
    if r.status_code != 200:
        return []
    today = datetime.now(timezone.utc).date().isoformat()
    jobs = []
    for path in list(dict.fromkeys(_LINK_RE.findall(r.text)))[:60]:
        try:
            page = client.get(BASE + path, timeout=25)
            if page.status_code == 200 and (job := parse(BASE + path, page.text, today)):
                jobs.append(job)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.debug("darmesek %s failed: %s", path, e)
    return jobs
