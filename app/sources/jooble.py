"""Jooble (jooble.org) job search API: jobs in Turkey that ask for Arabic, labelled «عبر Jooble».

Jooble is an aggregator, so these jobs are the one exception to «every ad links to its real source»: the link goes to
Jooble's own page for the job (their API terms), and the card says it came through Jooble. Off until JOOBLE_API_KEY is
set (a free key from jooble.org/api/about; it goes in the URL path, so it lives in the server's environment only).
"""
from __future__ import annotations

import html
import logging
import os
import re
from datetime import datetime, timedelta, timezone

import httpx

from .. import direct_apply as da, extract as ex, taxonomy as tx
from ..models import Job

log = logging.getLogger("jooble")

SOURCE = "jooble"
# Turkish ads that ask for Arabic speakers are the ones useful to Laqeet's readers
QUERIES = ("Arapça", "Arapça bilen", "Arabic speaking", "Arabic", "Suriyeli", "Arapça tercüman")
MAX_AGE_DAYS = 30
_TAG_RE = re.compile(r"<[^>]+>")


def _text(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", s or ""))).strip()


def _posted(updated: str | None) -> str | None:
    if not updated:
        return None
    try:
        dt = datetime.fromisoformat(updated.split(".")[0].replace("Z", "")).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if dt < datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS):
        return ""  # too old
    return dt.isoformat()


def job_from_item(it: dict) -> Job | None:
    """One Jooble API result → a Turkey job, or None (no link, too old, not in Turkey, no Arabic asked)."""
    link = (it.get("link") or "").strip()
    title = _text(it.get("title"))[:120]
    if not title or not re.match(da.JOOBLE_LINK_RE, link, re.I):
        return None
    posted = _posted(it.get("updated"))
    if posted == "":
        return None
    snippet = _text(it.get("snippet"))
    place = _text(it.get("location"))
    body = "\n".join(x for x in (title, snippet, place) if x)
    if not re.search(r"arap[çc]a|\barabic\b|عرب|suriyeli|\bsyria", body, re.I):
        return None  # the query matched something else («Arabacı» = driver)
    cities = tx.tr_cities_from_text(place) or tx.tr_cities_from_text(body) or ["عدة ولايات في تركيا"]
    if tx.cities_from_text(place):
        return None  # a Syrian place: not a Turkey job
    company = _text(it.get("company"))[:100] or None
    return Job(
        title=title,
        source=SOURCE,
        post_url=link,
        posted_at=posted,
        employer=company,
        cities=cities,
        education=tx.education_from_text(body),
        field=tx.field_from_text(title, snippet[:400]),
        salary=_text(it.get("salary")) or None,
        shift=tx.shift(body),
        kind="formal",
        apply_url=link,
        country="tr",
        sector=tx.infer_sector(False, tx.field_from_text(title, snippet[:400]), company, snippet),
        apply_types=["site"],
        tags=list(dict.fromkeys(["عبر Jooble", *tx.job_tags(body)])),
        confidence=0.85,
        raw=body[:2400],
    )


def fetch_jooble_jobs(client: httpx.Client, key: str | None = None, pages: int = 2) -> list[Job]:
    key = key or os.environ.get("JOOBLE_API_KEY", "").strip()
    if not key:
        return []
    host = os.environ.get("JOOBLE_HOST", "jooble.org").strip() or "jooble.org"
    url = f"https://{host}/api/{key}"
    seen: set[str] = set()
    jobs: list[Job] = []
    for q in QUERIES:
        for page in range(1, pages + 1):
            try:
                r = client.post(url, json={"keywords": q, "location": "Türkiye", "page": str(page)}, timeout=20)
                r.raise_for_status()
                items = (r.json() or {}).get("jobs") or []
            except (httpx.HTTPError, ValueError) as e:
                log.warning("jooble %r page %d failed: %s", q, page, type(e).__name__)  # never log the URL: it holds the key
                break
            for it in items:
                j = job_from_item(it)
                if j and j.post_url not in seen:
                    seen.add(j.post_url)
                    jobs.append(j)
            if len(items) < 20:
                break
    log.info("jooble yielded %d jobs", len(jobs))
    return jobs
