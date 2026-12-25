"""Jooble (jooble.org) job search API: jobs in Turkey that ask for Arabic, labelled «عبر Jooble».

Jooble is an aggregator, so these jobs are the one exception to «every ad links to its real source»: the link goes to
Jooble's own page for the job (their API terms), and the card says it came through Jooble. Off until JOOBLE_API_KEY is
set (a free key from jooble.org/api/about; it goes in the URL path, so it lives in the server's environment only).
"""
from __future__ import annotations

import hashlib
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


# A key made on jooble.org may answer for one country's site only: the Turkish one first, then the general one
HOSTS = (("tr.jooble.org", ""), ("jooble.org", "Turkey"))
_KEY_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
# What the last call brought, in numbers only (shown in /api/health, so never the key or a URL)
last_report: dict = {}


def clean_key(value: str | None) -> str:
    """The key as pasted from Jooble's mail: without the quotes, spaces or words around it."""
    value = (value or "").strip()
    m = _KEY_RE.search(value)
    return m.group(0) if m else value.strip("\"'“”«» ")


def _why_not(it: dict) -> str:
    """The reason job_from_item left a result out, for the report."""
    if not re.match(da.JOOBLE_LINK_RE, (it.get("link") or "").strip(), re.I):
        return "link"
    if _posted(it.get("updated")) == "":
        return "old"
    return "no_arabic"


def fetch_jooble_jobs(client: httpx.Client, key: str | None = None, pages: int = 2) -> list[Job]:
    key = clean_key(key or os.environ.get("JOOBLE_API_KEY"))
    last_report.clear()
    last_report.update(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), key=bool(key),
                       whole_key=bool(_KEY_RE.fullmatch(key)),
                       mark=hashlib.sha256(key[:8].encode()).hexdigest()[:2])  # 1 of 256: only tells a new key from the old
    if not key:
        return []
    own = os.environ.get("JOOBLE_HOST", "").strip()
    jobs: dict[str, Job] = {}
    for host, place in ((own, "Türkiye"),) if own else HOSTS:
        rep = last_report[host] = {"received": 0}
        for q in QUERIES:
            for page in range(1, pages + 1):
                try:
                    r = client.post(f"https://{host}/api/{key}", json={"keywords": q, "location": place, "page": str(page)}, timeout=20)
                    if r.status_code != 200:
                        rep["error"] = f"HTTP {r.status_code}"
                        # a wall in front of the site, or the API itself saying no to the key?
                        rep["by"] = " ".join(filter(None, (r.headers.get("server"), r.headers.get("cf-mitigated"),
                                                           r.headers.get("content-type"), f"{len(r.content)}b")))[:90]
                        break
                    found = r.json() or {}
                    items = found.get("jobs") or []
                    rep.setdefault("total", {})[q] = found.get("totalCount")
                    rep["places"] = sorted({*rep.get("places", []), *(_text(i.get("location"))[:30] for i in items)})[:12]
                except (httpx.HTTPError, ValueError) as e:
                    rep["error"] = type(e).__name__  # never the message: it holds the URL, and the URL holds the key
                    break
                rep["received"] += len(items)
                for it in items:
                    j = job_from_item(it)
                    if j:
                        jobs.setdefault(j.post_url, j)
                    else:
                        why = _why_not(it)
                        rep[why] = rep.get(why, 0) + 1
                if len(items) < 20:
                    break
            if rep.get("error") == "HTTP 403":
                break  # the key is refused here: the other words would be too
        if jobs:
            break
    last_report["kept"] = len(jobs)
    log.info("jooble: %s", last_report)
    return list(jobs.values())
