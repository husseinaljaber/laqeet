"""Jobs.sy (jobs.sy): a free board where Syrian shops and companies post their own vacancies.

The sitemap lists the ads, and an open one carries a schema.org JobPosting. People send a CV there with a free account,
or write to the phone or email in the ad. Nobody checks the ads there, so this reader does: no people offering
themselves, no network marketing, no ads without a real text. robots.txt allows the ads."""
from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone

import httpx

from .. import extract as ex, taxonomy as tx
from ..models import Job

log = logging.getLogger("jobs_sy")

SITEMAP = "https://www.jobs.sy/sitemap-offers-1.xml"
_PAGE_RE = re.compile(r"<loc>\s*(https://www\.jobs\.sy/offer/(\d+)-[^<\s]+)\s*</loc>")
_LD_RE = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)
_COMPANY_RE = re.compile(r'href="https://www\.jobs\.sy/employer/[^"]+"[^>]*>\s*([^<]{2,90}?)\s*<')
KEEP_DAYS = 60  # an older ad stays on the site only because nobody closed it
MIN_TEXT = 55

# «اعمل سائق وعندي خبرة», «بدي أشتغل», «أنا طالبة»: the person wants a job, and isn't giving one
_SEEKER_RE = re.compile(
    r"^\W*(?:السلام عليكم\W*)?(?:[اأ]نا|[اأ]عمل|بشتغل|بدي|[اأ]بحث عن (?:عمل|وظيفة|فرصة|شغل)|[اأ]ما)(?![ء-ي])|"
    r"(?<![ء-ي])(?:بدي\s+[اأ]شتغل|عندي\s+خبرة|لدي\s+خبرة|[اأ]رغب\s+(?:في|ب)العمل|من\s+خبرتي|خبرتي\s+)")
# a teacher's own ad: «مدرس لغة فرنسية خبرة ١٠ سنوات … تقوية الطلاب الضعفاء»
_TUTOR_RE = re.compile(r"تقوية\s+الطلاب|متابعة\s+دائمة|[اأ]سلوب\s+(?:شرح|شيق)")
_NETWORK_RE = re.compile(
    r"\bDXN\b|\bFOREVER\b|\bQ\s?NET\b|دي\s*اكس\s*ان|تسويق\s+شبكي|التسويق\s+الذكي|رائد\s+[اأ]عمال|مشروعهم\s+الخاص|مشروعك\s+الخاص|"
    r"(?:بدون|بلا)\s+(?:خبرات|رأ?س\s*مال|راس\s+مال)|TEMU|WM\s*Store|جوالك\s+|دخل\s+[اإ]ضافي", re.I)
_HEADLINE_RE = re.compile(r"^(?:مطلوب(?:\s+(?:موظف(?:ين|ات|ة)?|وموظف(?:ين|ات)))*(?:\s+ل(?:شركة|مؤسسة)\S*\s*\S*)?|فرص(?:ة)?\s+عمل.*|[اإ]دارة\s+[اأ]عمال|شركة\s.*|\W*)$")


def _posting(page: str) -> dict | None:
    for block in _LD_RE.findall(page):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for it in data.get("@graph", [data]) if isinstance(data, dict) else []:
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                return it
    return None


def parse(url: str, page: str, now: datetime) -> Job | None:
    """One ad; None when it is closed, old, empty, or not an employer's."""
    ld = _posting(page)
    if not ld:
        return None
    title = re.sub(r"\s+", " ", html.unescape(ld.get("title") or "")).strip()
    text = html.unescape(ld.get("description") or "").strip()
    asks = html.unescape(ld.get("qualifications") or "").strip()
    whole = f"{title}\n{text}\n{asks}"
    try:
        posted = datetime.fromisoformat(ld.get("datePosted") or "")
        until = datetime.fromisoformat(ld.get("validThrough") or "")
    except ValueError:
        return None
    if until < now or posted < now - timedelta(days=KEEP_DAYS) or len(text) + len(asks) < MIN_TEXT:
        return None
    if _SEEKER_RE.search(text) or _SEEKER_RE.search(title) or _TUTOR_RE.search(text) or _NETWORK_RE.search(whole):
        return None
    title = ex._clean_title(title.split(" | ")[0]) or ""
    title = re.sub(r"^مطلوب(?:ة)?\s+", "", title)
    if not title or _HEADLINE_RE.match(title) or not ex._good_title(title):
        return None
    address = ((ld.get("jobLocation") or {}).get("address") or {})
    region = (address.get("addressRegion") or "").strip()
    city = region if region in tx.CITIES else None
    area = (address.get("addressLocality") or "").strip()
    company = _COMPANY_RE.search(page)
    employer = html.unescape(company.group(1)).strip() if company else ex._employer(whole)
    employer = re.sub(r"\s+(?:المتخصصة|الرائدة|العاملة)\s.*$", "", employer) if employer else None
    # the site stamps «posted + 30 days» on an ad whose owner chose no closing day
    chosen = abs((until - posted) - timedelta(days=30)) > timedelta(hours=2)
    body = "\n".join(x for x in (f"{title} — {employer}" if employer else title, f"مكان العمل: {city or ''} {'' if 'كل المناطق' in area else area}".strip(),
                                 text, asks and f"المتطلبات: {asks}") if x)[:2500]
    numbers, mails = tx.phones(whole), tx.emails(whole)
    job = Job(title=title[:120], source="jobs_sy", post_url=url, posted_at=posted.astimezone(timezone.utc).isoformat(), employer=employer,
              cities=[city] if city else tx.cities_from_text(area), deadline=until.date().isoformat() if chosen else None, apply_url=url,
              phones=numbers, whatsapp=bool(numbers and re.search(r"وات\s*س|whats", whole, re.I)), email=mails[0] if mails else None,
              country="sy", seen_open=now.date().isoformat(), raw=body, kind="formal")
    ex._fill_details(job, body, title, True, None)
    job.sector = "private"
    job.apply_types = tx.infer_apply_types(job.apply_url, job.phones, job.whatsapp, job.email)
    return job


def scrape_jobs_sy(client: httpx.Client, quick: bool = False, now: datetime | None = None) -> list[Job]:
    """The newest ads: the board gets two or three a day."""
    now = now or datetime.now(timezone.utc)
    r = client.get(SITEMAP, timeout=30)
    if r.status_code != 200:
        return []
    urls = sorted({(int(n), html.unescape(u)) for u, n in _PAGE_RE.findall(r.text)}, reverse=True)
    jobs = []
    for _, url in urls[:30 if quick else 110]:
        try:
            page = client.get(url, timeout=25)
            if page.status_code == 200 and (job := parse(url, page.text, now)):
                jobs.append(job)
        except (httpx.HTTPError, ValueError, TypeError) as e:
            log.debug("jobs.sy %s failed: %s", url, e)
    return jobs
