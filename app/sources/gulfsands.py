"""Gulfsands (gulfsands.com/vacancies): the oil company's own openings in Damascus and the Qamishli fields.

A page that no longer takes people says «Applications closed». People apply from the page itself; its email is hidden from
programs, so it isn't read. robots.txt asks for ten seconds between requests (app/polite.py), hence a few pages a round."""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from .. import extract as ex, taxonomy as tx
from ..models import Job

log = logging.getLogger("gulfsands")

LIST = "https://gulfsands.com/vacancies/"
_LINK_RE = re.compile(r'href="(https://gulfsands\.com/vacancies/(?!feed/|page/)[a-z0-9-]+/)"')
_PLACES = (("khe field", "الحسكة"), ("qamishli", "الحسكة"), ("qameshli", "الحسكة"), ("field", "الحسكة"), ("damascus", "دمشق"))


def parse(url: str, page: str, today: str) -> Job | None:
    """One opening; None when it is closed or outside Syria."""
    box = BeautifulSoup(page, "html.parser").select_one("section.vacancy-single-output")
    if not box or not box.select_one("a.apply-button") or re.search(r"applications?\s+closed", box.get_text(" "), re.I):
        return None
    facts = {}
    for it in box.select(".detail-item"):
        label, value = it.select_one(".label"), it.select_one(".value")
        if label and value and (v := re.sub(r"\s+", " ", value.get_text(" ", strip=True))):
            facts[label.get_text(strip=True).rstrip(":")] = v
    title = re.split(r"\s+[-–]\s+Oil and Gas", facts.get("Job title", ""))[0].strip()
    place = facts.get("Country/City", "")
    if not title or not re.search(r"syria|\bkhe field", place, re.I):  # KHE: Khurbet East, their field near Qamishli
        return None
    city = next((c for word, c in _PLACES if word in place.lower()), None)
    parts = [f"{title} — Gulfsands"] + [f"{k}: {facts[k]}" for k in ("Country/City", "Department", "Education", "Experience", "Type", "Language") if k in facts]
    for q in box.select(".qual-item, .dynamic-blocks p"):
        head = q.select_one("h4")
        parts += ([head.get_text(" ", strip=True)] if head else []) + [li.get_text(" ", strip=True) for li in q.select("li")]
        if q.name == "p":
            parts.append(q.get_text(" ", strip=True))
    body = re.sub(r"[ \t]+", " ", html.unescape("\n".join(parts)))[:2500]
    day = re.search(r'"datePublished":"([^"]+)"', page)
    posted = datetime.fromisoformat(day.group(1)).astimezone(timezone.utc).isoformat() if day else f"{today}T09:00:00+00:00"
    job = Job(title=title[:120], source="gulfsands", post_url=url, posted_at=posted, employer="Gulfsands Petroleum Levant",
              cities=[city] if city else [], apply_url=url, country="sy", seen_open=today, raw=body, kind="formal")
    ex._fill_details(job, body, title, True, None)
    if job.field == "other":
        job.field = "engineering"
    if not job.education and re.search(r"bachelor|degree", facts.get("Education", ""), re.I):
        job.education, job.education_from = "bachelor", "stated"
    job.sector = "private"
    job.apply_types = tx.infer_apply_types(url, [], False, None)
    return job


def scrape_gulfsands(client: httpx.Client, quick: bool = False, now: datetime | None = None) -> list[Job]:
    """All the openings in a full round, and three in a quick one, other ones each hour."""
    now = now or datetime.now(timezone.utc)
    r = client.get(LIST, timeout=30)
    if r.status_code != 200:
        return []
    urls = list(dict.fromkeys(_LINK_RE.findall(r.text)))
    if quick and urls:
        at = int(now.timestamp() // 3600) * 3 % len(urls)
        urls = (urls[at:] + urls[:at])[:3]
    jobs = []
    for u in urls[:20]:
        try:
            page = client.get(u, timeout=30)
            if page.status_code == 200 and (job := parse(u, page.text, now.date().isoformat())):
                jobs.append(job)
        except (httpx.HTTPError, ValueError) as e:
            log.debug("gulfsands %s failed: %s", u, e)
    return jobs
