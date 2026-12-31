"""فرص عمل في سوريا (syria.jobsintr.net): job ads from every Syrian governorate, one page for each ad.

The sitemap lists only the ads still open. A page gives the place, the closing day, the conditions and the ways to apply;
an ad for several jobs names them under «المسميات الوظيفية», and each becomes a job of its own.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from .. import extract as ex, taxonomy as tx
from ..models import Job

log = logging.getLogger("sy_jobsintr")

BASE = "https://syria.jobsintr.net"
_PAGE_RE = re.compile(r"<loc>\s*(https://syria\.jobsintr\.net/\d+)\s*</loc>")
_MONTHS = {m: i for i, m in enumerate((
    "كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران", "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول"), 1)}
_NO_NAME = "جهة لم يذكر الإعلان اسمها"
_STOCK = "المهام والشروط الكاملة في صفحة التقديم"   # the site's own sentence when it has no details
_GENERIC_TITLE = re.compile(r"^(?:فرص(?:ة)? عمل|وظائف|شواغر|مطلوب (?:موظفين|كادر|عدة))\b")
_TAIL_RE = re.compile(r"\s*\((.*)\)\s*$", re.S)


def _day(text: str | None) -> str | None:
    m = re.search(r"(\d{1,2})\s+(\D+?)\s+(\d{4})", text or "")
    return f"{m.group(3)}-{_MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}" if m and m.group(2) in _MONTHS else None


def _role(item: str) -> tuple[str, str]:
    """«ممرضة (العدد المطلوب: 1، الجنس: أنثى)» → the job and what is said about it; «(MERL)» belongs to the name."""
    item = re.sub(r"\s*\((?:ال)?عدد\s*:?\s*\d+\)", "", item)
    head, _, rest = item.partition(":")
    if len(rest) > 25 and len(head) > 3 and "(" not in head:
        return head.strip(), rest.strip()
    m = _TAIL_RE.search(item)
    if m and (len(m.group(1)) > 25 or re.search(r"[:،]|خبرة|العمر|العدد", m.group(1))):
        return item[:m.start()].strip(), m.group(1).strip()
    return item.strip(), ""


def parse(page_url: str, page: str, today: str) -> list[Job]:
    """The jobs of one ad; none when it is closed, names no job, or sends people to a government portal (read from there)."""
    soup = BeautifulSoup(re.sub(r"<(script|style|svg)\b.*?</\1>", "", page, flags=re.S), "html.parser")
    main = soup.select_one("main") or soup
    h1, ways = main.select_one("h1"), main.select_one("aside.apply .ways")
    if not h1 or not ways:
        return []
    facts = {dt.get_text(" ", strip=True): dt.find_next_sibling("dd") for dt in main.select("dl.facts dt")}
    facts = {k: re.sub(r"\s+", " ", v.get_text(" ", strip=True)) for k, v in facts.items() if v}
    deadline = _day(facts.get("آخر موعد للتقديم"))
    if deadline and deadline < today:
        return []

    links = [(a["href"].strip(), (a.small.get_text(" ", strip=True) if a.small else "")) for a in ways.select("a[href]")]
    if any(re.search(r"//(?:recruitment\.ssf|(?:[\w.]+\.)?moad)\.gov\.sy", u) for u, _ in links):
        return []
    phones = tx.phones(ways.get_text(" ", strip=True) + " " + " ".join(u for u, _ in links if u.startswith(("tel:", "https://wa.me/"))))
    whatsapp = any("wa.me/" in u for u, _ in links)
    mails = tx.emails(" ".join(u for u, _ in links if u.startswith("mailto:")) + " " + ways.get_text(" ", strip=True))
    sites = [(u, name) for u, name in links if u.startswith("http") and "wa.me/" not in u and not re.search(r"//(?:www\.|m\.)?facebook\.com", u)]
    wa = next((u.split("?")[0] for u, _ in links if "wa.me/" in u), None)

    if not (phones or mails or sites):
        return []  # only a Facebook post, or an address the site keeps from programs

    who = main.select_one("p.lead")
    employer = who.get_text(" ", strip=True) if who else ""
    employer = None if employer == _NO_NAME else employer or None
    when = main.select_one("p.when time")
    posted = when["datetime"] if when and when.get("datetime") else today + "T09:00:00+00:00"
    posted = datetime.fromisoformat(posted).astimezone(timezone.utc).isoformat()
    place = facts.get("الموقع", "")
    crumbs = " ".join(a["href"] for a in main.select("nav.crumbs a[href]"))

    parts: dict[str, list[str]] = {}
    for sec in main.select("article section"):
        h2 = sec.select_one("h2")
        rows = [re.sub(r"\s+", " ", x.get_text(" ", strip=True)) for x in sec.select("li, p") if not x.find_parent("li")]
        if h2 and (rows := [x for x in rows if x and _STOCK not in x]):
            parts[h2.get_text(" ", strip=True)] = rows

    heading = h1.get_text(" ", strip=True)
    roles = parts.pop("المسميات الوظيفية", [])
    if not roles:
        if _GENERIC_TITLE.search(heading):
            return []
        roles = [heading]
    by_name = {name: u for u, name in sites if name}
    jobs = []
    for role in roles[:25]:
        name, about = _role(role)
        name, own_cities = ex._split_item_city(name, "sy")
        title = ex._clean_title(name)
        if not title or not ex._good_title(title):
            continue
        single = len(roles) == 1
        raw = [f"{title} — {employer}" if employer else title]
        raw += [about] * bool(about) + [f"{k}: {v}" for k, v in facts.items() if k in ("الموقع", "الدوام", "الراتب") or (k == "عدد الشواغر" and single)]
        for label, rows in parts.items():
            raw += [f"{label}:"] + rows[:12]
        body = "\n".join(raw)[:2500]
        url = by_name.get(role) or by_name.get(name) or by_name.get(title) or (sites[0][0] if sites else wa)
        job = Job(
            title=title, source="sy_jobsintr", post_url=page_url, posted_at=posted, employer=employer,
            cities=own_cities or tx.cities_from_text(place) or tx.cities_from_text(heading), deadline=deadline, apply_url=url, phones=list(phones), whatsapp=whatsapp,
            email=mails[0] if mails else None, country="sy", seen_open=today, raw=body,
            tasks=parts.get("المهام الرئيسية", [])[:6] if single else [],
        )
        # what the ad asks of everyone also holds for each of its jobs; what it asks of another job does not
        own = "\n".join([title, about, facts.get("الدوام", ""), facts.get("الراتب", "")] + parts.get("الشروط والمتطلبات", []) + parts.get("تفاصيل الوظيفة", []))
        ex._fill_details(job, own, f"{heading if single else ''} {role}", True, None)
        if sex := re.search(r"الجنس\s*:\s*(ذكر|أنثى)(?!\s*[/،]?\s*(?:أو\s*)?(?:ذكر|أنثى))", about):
            job.gender = "male" if sex.group(1) == "ذكر" else "female"
        job.salary = job.salary or ((facts.get("الراتب") or None) if re.search(r"\d", facts.get("الراتب", "")) else None)
        job.kind = "quick" if not deadline and not sites and phones else "formal"
        job.sector = tx.infer_sector(False, job.field, employer, body, hint="ngo" if crumbs.endswith("/ngo") else None, country="sy", source=job.source)
        job.apply_types = tx.infer_apply_types(job.apply_url, job.phones, job.whatsapp, job.email)
        jobs.append(job)
    return jobs


def scrape_sy_jobsintr(client: httpx.Client, quick: bool = False, stored: frozenset[str] | set[str] = frozenset()) -> list[Job]:
    """The newest ads first, then a part of the rest, a different one each hour."""
    r = client.get(f"{BASE}/sitemap.xml", timeout=30)
    if r.status_code != 200:
        return []
    urls = sorted(dict.fromkeys(_PAGE_RE.findall(r.text)), key=lambda u: -int(u.rsplit("/", 1)[1]))
    fresh, again = (20, 40) if quick else (60, 240)
    new = [u for u in urls if u not in stored]
    rest = new[fresh:] or [u for u in urls if u in stored]
    at = int(datetime.now(timezone.utc).timestamp() // 3600) * again % max(1, len(rest))
    today = datetime.now(timezone.utc).date().isoformat()
    jobs = []
    for u in new[:fresh] + (rest[at:] + rest[:at])[:again]:
        try:
            page = client.get(u, timeout=25)
            if page.status_code == 200:
                jobs.extend(parse(u, page.text, today))
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.debug("sy_jobsintr %s failed: %s", u, e)
    return jobs
