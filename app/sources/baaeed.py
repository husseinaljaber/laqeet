"""بعيد (baaeed.com): remote jobs in Arabic, from Hsoub. Companies post there, the site approves each ad, and the person
applies with a free account.

Read from its public RSS feed (the newest 25 ads, full text) and the public job list, which adds the pay, the hours and
«مصر فقط». A full round also opens the pages of the older ads on the list's second page. Ads that only take people
living somewhere else are skipped: the rest are for anyone who reads Arabic, in Syria and in Turkey."""
from __future__ import annotations

import html
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import httpx

from .. import direct_apply as da, taxonomy as tx
from ..models import Job
from .remote_jobs import UA, _make, _rfc822, _text, _when

log = logging.getLogger("baaeed")
FEED = "https://baaeed.com/feeds/jobs"
LIST = "https://baaeed.com/remote-jobs"
KEEP_DAYS = 30  # the site leaves ads up for two months; after one most are filled
MAX_PAGES_READ = 25

_ELSEWHERE = r"(?:مصر|السعودية|المملكة|الأردن|المغرب|الجزائر|تونس|العراق|لبنان|الإمارات|الامارات|الكويت|قطر|عمان|عُمان|البحرين|اليمن|ليبيا|السودان|فلسطين|الرياض|جدة|القاهرة)"
# «للعمل عن بُعد من مصر»، «مصري الجنسية أو مقيم في مصر»، «للمقيمين في السعودية»: the person has to be there.
_MUST_LIVE_ELSEWHERE_RE = re.compile(
    rf"عن\s+بُ?عد\s+(?:بالكامل\s+)?(?:من|داخل|في)\s+(?:داخل\s+)?{_ELSEWHERE}|"
    rf"(?:مقيم(?:ًا|ا|ة|ين)?|المقيم(?:ين|ون)?|متواجد(?:ًا|ا|ة|ين)?|يقيم|الإقامة)\s+(?:في|ب|داخل)\s*{_ELSEWHERE}|"
    r"(?:سعودي|مصري|أردني|مغربي|إماراتي|كويتي|قطري|عماني|عُماني)(?:ة|ين)?\s+الجنسية|للسعوديين|للمصريين")
_OURS_RE = re.compile(r"سوريا|سورية|السوري|تركيا|كل\s+الدول|جميع\s+الدول|أي\s+دولة")
# The site's own categories say more than a word in the title: «مهندس تسويق», «أخصائية متاجر» are marketing.
_FIELDS = {"programming": "computer", "marketing": "sales", "translation": "translation", "design": "media"}
_HOURS = {"دوام كامل": "full", "دوام جزئي": "part"}


def _lines(s: str) -> str:
    s = re.sub(r"</(?:h\d|p|li|ul|ol|div)>|<br\s*/?>", "\n", s or "", flags=re.I)
    return re.sub(r"\n\s*\n+", "\n", "\n".join(_text(x) for x in s.split("\n"))).strip()


def open_here(countries: str, text: str) -> bool:
    """Someone in Syria or Turkey can take it. `countries`: the list's own note («مصر فقط»), empty when there is none."""
    if countries:
        return bool(_OURS_RE.search(countries))
    return not _MUST_LIVE_ELSEWHERE_RE.search(text) or bool(_OURS_RE.search(text))


def read_list(page: str) -> dict[str, dict]:
    """The job list: url → title, company, category, day, pay, hours, countries."""
    out: dict[str, dict] = {}
    for card in re.split(r'<article class="list-card"', page or "")[1:]:
        m = re.search(r'class="list-card-title">.*?<a href="([^"]+)"[^>]*>(.*?)</a>', card, re.S)
        when = re.search(r'<time datetime="([^"]+)"', card)
        if not m or not when:
            continue
        facts = [(c or "", _text(v)) for c, v in re.findall(r'<li(?: class="([^"]*)")?>\s*<svg.*?</svg>(.*?)</li>', card, re.S)]
        get = lambda name: next((v for c, v in facts if name in c), "")  # noqa: E731
        company = re.search(r'href="[^"]*/companies/[^"]+">(.*?)</a>', card, re.S)
        category = re.search(r'href="[^"]*/categories/([^"]+)"', card)
        out[html.unescape(m.group(1))] = {
            "title": _text(m.group(2)), "company": _text(company.group(1)) if company else "",
            "category": category.group(1).replace("-", " ") if category else "", "posted": _when(when.group(1)),
            "countries": get("is-countries"), "languages": get("is-languages"),
            "salary": next((v for _, v in facts if "دولار" in v), ""),
            "hours": next((h for _, v in facts for h in _HOURS if h in v), ""),
            "experience": next((v for _, v in facts if re.search(r"سن(?:ة|وات)", v)), ""),
        }
    return out


def read_feed(xml: str) -> dict[str, dict]:
    """The RSS feed: url → title, company, text, day. Its titles are «الشركة : الوظيفة»."""
    out: dict[str, dict] = {}
    for item in re.findall(r"<item>(.*?)</item>", xml or "", re.S):
        def tag(name: str) -> str:
            m = re.search(rf"<{name}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{name}>", item, re.S)
            return m.group(1).strip() if m else ""
        company, sep, title = _text(tag("title")).partition(" : ")
        if sep:
            out[html.unescape(tag("link"))] = {"title": title, "company": company, "text": _lines(tag("description")),
                                               "posted": _rfc822(tag("pubDate"))}
    return out


def read_page(page: str) -> str:
    """One job's own page: the text of the ad, from its schema.org record."""
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page or "", re.S):
        try:
            ld = json.loads(block)
        except ValueError:
            continue
        if isinstance(ld, dict) and ld.get("@type") == "JobPosting":
            return _lines(ld.get("description") or "")
    return ""


def make_jobs(url: str, it: dict, now: datetime) -> list[Job]:
    posted, title, text = it.get("posted"), (it.get("title") or "")[:140], it.get("text") or ""
    if not title or not text or not re.fullmatch(da.BAAEED_JOB_RE, url, re.I) or not posted or posted < now - timedelta(days=KEEP_DAYS):
        return []
    if not open_here(it.get("countries") or "", f"{title}\n{text}"):
        return []
    notes = [f"الخبرة: {it['experience']}" if it.get("experience") else "", f"اللغات: {it['languages']}" if it.get("languages") else ""]
    body = "\n".join(x for x in (*notes, text) if x)
    field = tx.field_from_text(title, "")
    if field not in ("media", "translation", "education"):
        field = next((f for k, f in _FIELDS.items() if k in (it.get("category") or "")), field)
    if field in ("other", "ngo"):
        field = "business"
    jobs = []
    for country in ("sy", "tr"):
        j = _make(source="baaeed", title=title, url=url, apply_url=url, posted=posted, expires=posted + timedelta(days=KEEP_DAYS),
                  company=(it.get("company") or "")[:100] or None, excerpt=body, where="كل الدول",
                  kind=_HOURS.get(it.get("hours") or "", ""), salary=f"{it['salary']} بالشهر" if it.get("salary") else None,
                  categories=it.get("category") or "", country=country)
        j.field = field
        j.raw = "\n".join(x for x in (f"{title} (عن بعد)", it.get("company") and f"الشركة: {it['company']}", body) if x)[:2400]
        jobs.append(j)
    return jobs


def fetch_baaeed(client: httpx.Client, quick: bool = False, now: datetime | None = None) -> list[Job]:
    now = now or datetime.now(timezone.utc)

    def get(url: str, **params) -> str:
        r = client.get(url, params=params or None, headers=UA, timeout=25, follow_redirects=True)
        r.raise_for_status()
        return r.text
    try:
        feed, cards = read_feed(get(FEED)), read_list(get(LIST))
        if not quick:
            cards.update(read_list(get(LIST, page=2)))
    except httpx.HTTPError as e:
        log.warning("baaeed failed: %s", type(e).__name__)
        return []
    jobs: list[Job] = []
    opened = 0
    for url in dict.fromkeys([*feed, *cards]):
        card = cards.get(url)
        if not card:  # without its card we can't tell who may apply
            continue
        it = {**card, "text": feed.get(url, {}).get("text", "")}
        if not it["text"] and not quick and opened < MAX_PAGES_READ and it["posted"] and it["posted"] >= now - timedelta(days=KEEP_DAYS):
            opened += 1
            try:
                it["text"] = read_page(get(url))
                time.sleep(0.5)
            except httpx.HTTPError:
                continue
        jobs.extend(make_jobs(url, it, now))
    log.info("baaeed: %d ads → %d jobs", len(cards), len(jobs))
    return jobs
