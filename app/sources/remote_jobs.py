"""Remote jobs («عن بعد») open to people living in Syria or Turkey, from remote-only job boards' free public feeds:
Himalayas and Jobicy (JSON APIs), We Work Remotely and Real Work From Anywhere (RSS), Working Nomads and Remotive (JSON
APIs).

These feeds let other sites show their jobs on these terms, which Laqeet follows:
- the apply button opens the job's own link from the feed, unchanged;
- the job's page on the board is linked as its source (the details sheet shows it);
- the jobs are never passed on (no JobPosting structured data, no sitemap entry: see app/seo.py);
- expired jobs go (each one carries its expiry date).

Only jobs a person in Syria/Turkey can take: worldwide ones (shown in both countries) and ones open to Turkey (shown
in Turkey). Jobs restricted to other countries, and ones written in languages our readers don't read, are skipped.
"""
from __future__ import annotations

import html
import logging
import os
import re
from datetime import datetime, timedelta, timezone

import httpx

from .. import direct_apply as da, taxonomy as tx
from ..models import Job

log = logging.getLogger("remote_jobs")

REMOTE_TAG = "عن بعد"
MAX_AGE_DAYS = 21
HIMALAYAS_SEARCH = "https://himalayas.app/jobs/api/search"
JOBICY_API = "https://jobicy.com/api/v2/remote-jobs"
WWR_RSS = "https://weworkremotely.com/remote-jobs.rss"
WORKINGNOMADS_API = "https://www.workingnomads.com/api/exposed_jobs/"
REMOTIVE_API = "https://remotive.com/api/remote-jobs"  # their terms: a few calls a day at most (we read it once a run)
RWFA_RSS = "https://www.realworkfromanywhere.com/rss.xml"
UA = {"User-Agent": "LaqeetJobs/1.0 (+https://laqeet.onrender.com/sources.html)"}

HIMALAYAS_JOB_RE = da.HIMALAYAS_JOB_RE
JOBICY_JOB_RE = da.JOBICY_JOB_RE
WWR_JOB_RE = da.WWR_JOB_RE
WORKINGNOMADS_JOB_RE = da.WORKINGNOMADS_JOB_RE
REMOTIVE_JOB_RE = da.REMOTIVE_JOB_RE
RWFA_JOB_RE = da.RWFA_JOB_RE
SOURCES = ("himalayas", "jobicy", "weworkremotely", "workingnomads", "remotive", "rwfa")
FEED_DAYS = 30  # feeds without an expiry date: a job stays 30 days after it was posted

_TAG_RE = re.compile(r"<[^>]+>")
# Ads our readers can't use: adult chat work, internal referral programs, unpaid «volunteer» posts.
_JUNK_RE = re.compile(r"\b18\+|onlyfans|fan\s*chat|adult|internal\s+referral|referral\s+only|unpaid|volunteer\b", re.I)
# Pay-to-trade «prop firm» listings and titles locked to one country or a US clearance: nobody in Syria or Turkey can take them
_JUNK_TITLE_RE = re.compile(
    r"\btrader\b.*(?:firm|funded|coaching|profit\s+share)|\bprofit[\s-]+share\b|monthly\s+allowance|\byour\s+own\b|"
    r"^(?:start|launch|build)\s+your\b|(?:firm|funded)[\s-]+(?:capital|account).*coaching|"
    r"\(\s*[A-Z][a-z]+\s+only\s*\)|\bTS/SCI\b|\|\s*(?:UK|US|USA|Canada)\s*\||"
    # one country at the end of the title is where the person must be: «Account Executive - Germany», «… (US-REMOTE)»
    r"[-–,|(]\s*(?:Germany|Ireland|Spain|Netherlands|France|Italy|Poland|Portugal|Sweden|Norway|Denmark|Finland|Belgium|Austria|"
    r"Switzerland|Greece|Romania|Ukraine|Hungary|UKI?|United Kingdom|USA?|United States|US[\s-]remote|Canada|Mexico|Brazil|"
    r"Argentina|Colombia|India|Pakistan|Philippines|Indonesia|Vietnam|Singapore|Japan|Korea|Australia|New Zealand|Nigeria|"
    r"Kenya|South Africa|Israel)\s*\)?\s*$|"
    r"\bnative\s+(?:Australian|British|American|Canadian|Irish)\b", re.I)
_TITLE_NOISE_RE = re.compile(
    r"\s*[\(\[]\s*(?:(?:full|part)[\s-]?time\s*,\s*)?(?:remote|worldwide|anywhere|global|remote\s*/\s*global|"
    r"(?:full|part)[\s-]?time\s*,?\s*remote)\s*[\)\]]|"
    r"\s*[-–|,]\s*(?:remote|worldwide|anywhere|full[\s-]?time|part[\s-]?time)\b(?=\s*(?:[-–|,]|$))|"
    r"^\s*remote\s+(?=\S)|"
    r"\s*[-–]\s*\$[\d.,]+\s*[kK]?.*$", re.I)


_MODE_WORD_RE = re.compile(r"^(?:remote|worldwide|anywhere|global|(?:full|part|flex)[\s-]?time|contract|async)$", re.I)


def _strip_mode_parens(t: str) -> str:
    """«(Remote, Worldwide)» goes, «(EMEA, Remote)» → «(EMEA)»: keep only what says something about the job."""
    def fix(m: re.Match) -> str:
        parts = [p.strip() for p in re.split(r"[,/|]", m.group(1)) if p.strip()]
        keep = [p for p in parts if not _MODE_WORD_RE.match(p)]
        if len(keep) == len(parts):
            return m.group(0)
        return f" ({', '.join(keep)})" if keep else ""
    return re.sub(r"\s*\(([^()]*)\)", fix, t)


def clean_title(title: str) -> str:
    """«Video Editor (Full Time, Remote)» → «Video Editor»: the tab already says it is remote; pay goes in its own field."""
    prev = None
    t = _strip_mode_parens(title)
    while prev != t:
        prev, t = t, _TITLE_NOISE_RE.sub("", t).strip(" -–|,")
    return t or title
# «Anywhere» jobs that still need a US base or a US state licence
_US_ONLY_RE = re.compile(
    r"\b(?:US|U\.S\.|USA)[- ](?:based|only|residents?|citizens?)\b|must (?:be (?:based|located)|reside|live) in the "
    r"(?:US|U\.S\.|USA|United States)|\b(?:LPC|LCSW|LCDC|LMFT|RN license)\b|\blicen[sc]ed in [A-Z][a-z]+\b|"
    r"\bsecurity clearance\b|\bW-2\b", re.I)
_EN_WORDS = {"the", "and", "to", "of", "you", "we", "with", "for", "our", "a", "in", "is", "are", "will", "your"}
_TR_WORDS = {"ve", "ile", "için", "bir", "olarak", "deneyim", "aranıyor", "arıyoruz", "çalışma"}
_OTHER_WORDS = {  # German, Spanish, Portuguese, French, Italian, Polish…
    "und", "der", "die", "das", "mit", "für", "wir", "sie", "ist", "bei", "auf", "zu",
    "el", "los", "las", "con", "para", "una", "por", "del", "como", "y", "que", "en",
    "com", "uma", "não", "você", "os", "da", "do", "das", "dos", "na", "no", "em", "e",
    "les", "des", "et", "vous", "nous", "est", "pour", "une", "dans", "sur", "au",
    "il", "di", "che", "per", "della", "siamo", "w", "i", "na", "się", "jest",
}
_OTHER_TITLE_RE = re.compile(r"\(m/[wf]/d\)|\(w/m/d\)|\(h/f\)|\(f/h\)|[ãõñßäöü]|\bvagas?\b|\bempleo\b|\bstelle\b", re.I)


def _text(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", s or ""))).strip()


def readable(title: str, text: str) -> bool:
    """English (or Turkish) ads only: a German or Portuguese ad is no use to our readers."""
    if _OTHER_TITLE_RE.search(title):
        return False
    words = re.findall(r"[a-zçğıöşüâêîôûàéèíóúãõñäß]+", (title + " " + text[:600]).lower())
    en = sum(w in _EN_WORDS for w in words)
    trk = sum(w in _TR_WORDS for w in words)
    other = sum(w in _OTHER_WORDS for w in words)
    return max(en, trk) >= 2 and max(en, trk) >= other


def _when(v) -> datetime | None:
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v, tz=timezone.utc)
        if isinstance(v, str) and v:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _salary(lo, hi, cur: str | None, period: str | None) -> str | None:
    if not lo and not hi:
        return None
    per = {"annual": "بالسنة", "year": "بالسنة", "yearly": "بالسنة", "monthly": "بالشهر", "month": "بالشهر",
           "hourly": "بالساعة", "hour": "بالساعة", "weekly": "بالأسبوع"}.get((period or "").lower(), "")
    amt = f"{int(lo):,}–{int(hi):,}" if lo and hi and lo != hi else f"{int(lo or hi):,}"
    return " ".join(x for x in (amt, cur or "", per) if x)


def _shift(kind: str) -> str | None:
    k = (kind or "").lower()
    if "part" in k:
        return "دوام جزئي"
    if "full" in k:
        return "دوام كامل"
    if "contract" in k or "freelance" in k:
        return "عقد / عمل حر"
    if "intern" in k:
        return "تدريب"
    return None


def _make(*, source: str, title: str, url: str, apply_url: str, posted: datetime, expires: datetime | None,
          company: str | None, excerpt: str, where: str, kind: str, salary: str | None, categories: str,
          country: str) -> Job:
    title = clean_title(title)
    body = "\n".join(x for x in (
        f"{title} (Remote)", company and f"Company: {company}", f"Open to: {where}", excerpt) if x)
    field = tx.field_from_text(title, excerpt[:400])
    if field == "other":
        field = category_field(categories) or tx.field_from_text(f"{title} {categories}", excerpt[:400])
    deadline = expires.date().isoformat() if expires else None
    return Job(
        title=title,
        source=source,
        post_url=url,
        posted_at=posted.isoformat(),
        employer=company,
        cities=[],
        education=tx.education_from_text(body),
        field=field,
        salary=salary,
        shift=_shift(kind),
        deadline=deadline,
        kind="formal",
        apply_url=apply_url,
        details_url=url,
        country=country,
        sector="private",
        apply_types=["site"],
        tags=[REMOTE_TAG],
        confidence=0.9,
        raw=body[:2400],
    )


# The boards' own categories → our fields, for titles that don't say it themselves («Product Owner», «Associate»)
_CATEGORY_FIELDS = (
    ("computer", r"program|develop|software|devops|sysadmin|engineer|\bit\b|information technology|data|qa\b|product"),
    ("media", r"design|writ|copy|content|video|editor"),
    ("sales", r"sales|marketing|customer|support|success|business development"),
    ("business", r"management|finance|account|admin|operations|human resources|\bhr\b|recruit|legal"),
    ("education", r"educat|teach|tutor"),
    ("translation", r"translat|interpret|languag"),
    ("health", r"medical|health"),
)


def category_field(categories: str) -> str | None:
    low = (categories or "").lower()
    for code, rx in _CATEGORY_FIELDS:
        if re.search(rx, low):
            return code
    return None


def _countries(open_to: list[str]) -> list[str]:
    """Which of our two countries a job open to these places belongs in ([] when neither)."""
    low = [p.lower() for p in open_to]
    if not low or any(p in ("worldwide", "anywhere", "global", "anywhere in the world") or "middle east" in p
                      or re.search(r"\b(?:cet|eet|utc|gmt)\b.*\+/-\s*[3-9]", p) for p in low):
        return ["sy", "tr"]
    out = []
    if any("syria" in p for p in low):
        out.append("sy")
    if any(p in ("turkey", "türkiye", "turkiye") for p in low):
        out.append("tr")
    return out


def himalayas_jobs(items: list[dict], now: datetime | None = None) -> list[Job]:
    now = now or datetime.now(timezone.utc)
    out: list[Job] = []
    for it in items:
        title = _text(it.get("title"))[:140]
        link = (it.get("applicationLink") or "").strip()
        url = (it.get("guid") or link).strip()
        if not title or not re.fullmatch(HIMALAYAS_JOB_RE, url, re.I) or not link.startswith("https://"):
            continue
        posted, expires = _when(it.get("pubDate")), _when(it.get("expiryDate"))
        if not posted or posted < now - timedelta(days=MAX_AGE_DAYS) or (expires and expires < now):
            continue
        excerpt = _text(it.get("excerpt"))[:700]
        if _JUNK_TITLE_RE.search(title) or _JUNK_RE.search(f"{title} {excerpt}") or _US_ONLY_RE.search(f"{title} {excerpt}") or not readable(title, excerpt):
            continue
        places = [p for p in (it.get("locationRestrictions") or []) if isinstance(p, str)]
        where = "Worldwide" if not places else ", ".join(places[:6])
        for country in _countries(places):
            out.append(_make(
                source="himalayas", title=title, url=url, apply_url=link, posted=posted, expires=expires,
                company=_text(it.get("companyName"))[:100] or None, excerpt=excerpt, where=where,
                kind=it.get("employmentType") or "",
                salary=_salary(it.get("minSalary"), it.get("maxSalary"), it.get("currency"), it.get("salaryPeriod")),
                categories=" ".join(c.replace("-", " ") for c in (it.get("categories") or [])[:4]),
                country=country))
    return out


def jobicy_jobs(items: list[dict], now: datetime | None = None) -> list[Job]:
    now = now or datetime.now(timezone.utc)
    out: list[Job] = []
    for it in items:
        title = _text(it.get("jobTitle"))[:140]
        url = (it.get("url") or "").strip()
        if not title or not re.fullmatch(JOBICY_JOB_RE, url, re.I):
            continue
        posted, expires = _when(it.get("pubDate")), _when(it.get("expiryDate"))
        if not posted or posted < now - timedelta(days=MAX_AGE_DAYS) or (expires and expires < now):
            continue
        excerpt = _text(it.get("jobExcerpt"))[:700]
        if _JUNK_TITLE_RE.search(title) or _JUNK_RE.search(f"{title} {excerpt}") or _US_ONLY_RE.search(f"{title} {excerpt}") or not readable(title, excerpt):
            continue
        geo = _text(it.get("jobGeo"))
        places = [p.strip() for p in re.split(r"[,;]", geo) if p.strip()]
        countries = _countries(places)
        if not countries and any(p.lower() in ("emea", "europe & middle east", "middle east", "mena") for p in places):
            countries = ["tr"]  # «EMEA» hires usually need a European-time-zone base: Turkey yes, Syria rarely
        kind = " ".join(it.get("jobType") or [])
        for country in countries:
            out.append(_make(
                source="jobicy", title=title, url=url, apply_url=url, posted=posted, expires=expires,
                company=_text(it.get("companyName"))[:100] or None, excerpt=excerpt, where=geo or "Anywhere",
                kind=kind,
                salary=_salary(it.get("salaryMin") or it.get("annualSalaryMin"), it.get("salaryMax") or it.get("annualSalaryMax"),
                               it.get("salaryCurrency"), it.get("salaryPeriod") or ("annual" if it.get("annualSalaryMin") else None)),
                categories=" ".join(it.get("jobIndustry") or []),
                country=country))
    return out


def fetch_remote_jobs(client: httpx.Client, quick: bool = False) -> list[Job]:
    """A few polite requests per run: the newest jobs open to Turkey/worldwide from each board.

    Himalayas allows about two pages per few hours without a key; a free key (HIMALAYAS_API_KEY in the server's
    environment, from himalayas.app/api) lifts that, and then more pages are read."""
    jobs: list[Job] = []
    key = os.environ.get("HIMALAYAS_API_KEY", "").strip()
    pages = (3 if quick else 12) if key else 2
    headers = {**UA, **({"Authorization": f"Bearer {key}"} if key else {})}
    items: list[dict] = []
    for page in range(1, pages + 1):
        try:
            r = client.get(HIMALAYAS_SEARCH, params={"country": "Turkey", "page": page}, headers=headers, timeout=25)
            if r.status_code == 429:
                log.info("himalayas: rate limit after %d pages", page - 1)
                break
            r.raise_for_status()
            batch = (r.json() or {}).get("jobs") or []
        except (httpx.HTTPError, ValueError) as e:
            log.warning("himalayas page %d failed: %s", page, type(e).__name__)
            break
        items.extend(batch)
        if len(batch) < 20:
            break
    him = himalayas_jobs(items)
    log.info("himalayas: %d items → %d jobs", len(items), len(him))
    jobs.extend(him)
    jitems: list[dict] = []
    for geo in ("anywhere", "turkiye", "emea"):
        try:
            r = client.get(JOBICY_API, params={"count": 50, "geo": geo}, headers=UA, timeout=25)
            r.raise_for_status()
            jitems.extend((r.json() or {}).get("jobs") or [])
        except (httpx.HTTPError, ValueError) as e:
            log.warning("jobicy %s failed: %s", geo, type(e).__name__)
    seen: set[str] = set()
    uniq = [it for it in jitems if it.get("url") and not (it["url"] in seen or seen.add(it["url"]))]
    jb = jobicy_jobs(uniq)
    log.info("jobicy: %d items → %d jobs", len(uniq), len(jb))
    jobs.extend(jb)
    jobs.extend(fetch_feed_boards(client))
    return jobs


def _rss_items(xml: str) -> list[dict]:
    out = []
    for m in re.finditer(r"<item>(.*?)</item>", xml, re.S):
        it = {}
        for tag in ("title", "region", "category", "type", "pubDate", "expires_at", "guid", "link", "description"):
            t = re.search(rf"<{tag}>(.*?)</{tag}>", m.group(1), re.S)
            it[tag] = re.sub(r"^<!\[CDATA\[|\]\]>$", "", t.group(1).strip()) if t else ""
        out.append(it)
    return out


def _rfc822(v: str) -> datetime | None:
    from email.utils import parsedate_to_datetime
    try:
        dt = parsedate_to_datetime(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def wwr_jobs(xml: str, now: datetime | None = None) -> list[Job]:
    """We Work Remotely RSS: «Company: Title», region «Anywhere in the World» / «USA Only»…"""
    now = now or datetime.now(timezone.utc)
    out: list[Job] = []
    for it in _rss_items(xml):
        url = (it["guid"] or it["link"]).split("?", 1)[0].strip()
        raw_title = _text(it["title"])
        company, _, title = raw_title.partition(": ")
        if not title:
            company, title = "", raw_title
        title = title[:140]
        if not title or not re.fullmatch(WWR_JOB_RE, url, re.I):
            continue
        posted, expires = _rfc822(it["pubDate"]), _rfc822(it["expires_at"])
        if not posted or posted < now - timedelta(days=MAX_AGE_DAYS) or (expires and expires < now):
            continue
        desc = _text(html.unescape(it["description"]))
        desc = re.sub(r"^.*?(?:URL:\s*\S+\s*)", "", desc, count=1)[:700]  # drop the «Headquarters/URL» header
        if _JUNK_TITLE_RE.search(title) or _JUNK_RE.search(f"{title} {desc}") or _US_ONLY_RE.search(f"{title} {desc}") or not readable(title, desc):
            continue
        region = _text(it["region"]) or "Anywhere in the World"
        for country in _countries([region]):
            out.append(_make(
                source="weworkremotely", title=title, url=url, apply_url=url, posted=posted, expires=expires,
                company=company[:100] or None, excerpt=desc, where=region, kind=_text(it["type"]), salary=None,
                categories=_text(it["category"]), country=country))
    return out


def workingnomads_jobs(items: list[dict], now: datetime | None = None) -> list[Job]:
    now = now or datetime.now(timezone.utc)
    out: list[Job] = []
    for it in items:
        title = _text(it.get("title"))[:140]
        url = (it.get("url") or "").strip()
        if not title or not re.fullmatch(WORKINGNOMADS_JOB_RE, url, re.I):
            continue
        posted = _when(it.get("pub_date"))
        if not posted or posted < now - timedelta(days=MAX_AGE_DAYS):
            continue
        desc = _text(it.get("description"))[:700]
        if _JUNK_TITLE_RE.search(title) or _JUNK_RE.search(f"{title} {desc}") or _US_ONLY_RE.search(f"{title} {desc}") or not readable(title, desc):
            continue
        where = _text(it.get("location")) or "Global"
        places = [p.strip() for p in re.split(r",|\band\b", where) if p.strip()]
        countries = _countries([where]) or _countries(places)
        for country in countries:
            out.append(_make(
                source="workingnomads", title=title, url=url, apply_url=url, posted=posted,
                expires=posted + timedelta(days=FEED_DAYS), company=_text(it.get("company_name"))[:100] or None,
                excerpt=desc, where=where, kind="", salary=None,
                categories=f"{it.get('category_name') or ''} {it.get('tags') or ''}", country=country))
    return out


def remotive_jobs(items: list[dict], now: datetime | None = None) -> list[Job]:
    now = now or datetime.now(timezone.utc)
    out: list[Job] = []
    for it in items:
        title = _text(it.get("title"))[:140]
        url = (it.get("url") or "").strip()
        if not title or not re.fullmatch(REMOTIVE_JOB_RE, url, re.I):
            continue
        posted = _when(it.get("publication_date"))
        if not posted or posted < now - timedelta(days=MAX_AGE_DAYS):
            continue
        desc = _text(it.get("description"))[:700]
        if _JUNK_TITLE_RE.search(title) or _JUNK_RE.search(f"{title} {desc}") or _US_ONLY_RE.search(f"{title} {desc}") or not readable(title, desc):
            continue
        where = _text(it.get("candidate_required_location")) or "Worldwide"
        places = [p.strip() for p in re.split(r"[,;]", where) if p.strip()]
        for country in _countries(places):
            out.append(_make(
                source="remotive", title=title, url=url, apply_url=url, posted=posted,
                expires=posted + timedelta(days=FEED_DAYS), company=_text(it.get("company_name"))[:100] or None,
                excerpt=desc, where=where, kind=(it.get("job_type") or "").replace("_", " "),
                salary=_text(it.get("salary")) or None, categories=it.get("category") or "", country=country))
    return out


# «Anywhere» jobs whose title still names the one region they serve: «Sales - US», «Account Executive, Southeast Asia»
_ONE_REGION_RE = re.compile(
    r"\b(?:US|USA|U\.S\.|UK|Canada|Americas|LATAM|Latin America|North America|APAC|ANZ|Southeast Asia|India|Brazil|Japan|"
    r"Australia|Germany|France|DACH|Nordics|Benelux|[A-Z][a-z]+, [A-Z]{2})\b|\b[Tt]rader\b")


def rwfa_jobs(xml: str, now: datetime | None = None) -> list[Job]:
    """Real Work From Anywhere's RSS: only jobs open to the whole world. «Title at Company»."""
    now = now or datetime.now(timezone.utc)
    out: list[Job] = []
    for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def tag(name: str) -> str:
            m = re.search(rf"<{name}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{name}>", item, re.S)
            return m.group(1) if m else ""
        url, company = tag("link").strip(), _text(tag("author"))
        title = _text(tag("title"))
        if company and title.lower().endswith(f" at {company}".lower()):
            title = title[:-len(f" at {company}")].strip()
        title = title[:140]
        posted = _rfc822(tag("pubDate"))
        if not title or not re.fullmatch(RWFA_JOB_RE, url, re.I) or not posted or posted < now - timedelta(days=MAX_AGE_DAYS):
            continue
        desc = _text(html.unescape(tag("description")))[:700]
        if (_ONE_REGION_RE.search(title) or _JUNK_TITLE_RE.search(title) or _JUNK_RE.search(f"{title} {desc}")
                or _US_ONLY_RE.search(f"{title} {desc}") or not readable(title, desc)):
            continue
        for country in ("sy", "tr"):
            out.append(_make(source="rwfa", title=title, url=url, apply_url=url, posted=posted,
                             expires=posted + timedelta(days=FEED_DAYS), company=company[:100] or None, excerpt=desc,
                             where="Worldwide", kind="", salary=None, categories="", country=country))
    return out


def fetch_feed_boards(client: httpx.Client) -> list[Job]:
    """We Work Remotely, Working Nomads, Remotive and Real Work From Anywhere: one request each per run."""
    jobs: list[Job] = []
    for name, url, parse in (
        ("weworkremotely", WWR_RSS, lambda r: wwr_jobs(r.text)),
        ("workingnomads", WORKINGNOMADS_API, lambda r: workingnomads_jobs(r.json() or [])),
        ("remotive", REMOTIVE_API, lambda r: remotive_jobs((r.json() or {}).get("jobs") or [])),
        ("rwfa", RWFA_RSS, lambda r: rwfa_jobs(r.text)),
    ):
        try:
            r = client.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            got = parse(r)
        except (httpx.HTTPError, ValueError) as e:
            log.warning("%s failed: %s", name, type(e).__name__)
            continue
        log.info("%s: %d jobs", name, len(got))
        jobs.extend(got)
    return jobs
