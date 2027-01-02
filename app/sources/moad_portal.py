"""بوابة الوظائف الحكومية (moad.gov.sy): every open government vacancy, from the ministry's own pages.

The sitemap lists the vacancy pages, one for each governorate, and each page has everything the ministry says about it:
the code, the number wanted, the place, the degree, the tasks and the closing day. Applying is a form on the same site.
"""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from .. import taxonomy as tx
from ..models import Job

log = logging.getLogger("moad_portal")

BASE = "https://moad.gov.sy"
_PAGE_RE = re.compile(r"<loc>\s*(https://moad\.gov\.sy/recruitment/jobs/[0-9a-f-]{36})\s*</loc>")
_MONTHS = {m: i for i, m in enumerate((
    "كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران", "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول"), 1)}
_DEADLINE_RE = re.compile(r"ينتهي التقديم في\s+(\d{1,2})\s+(\D+?)\s+(\d{4})")
# from the lowest up: «ماجستير، دكتوراه، إجازة جامعية» asks for a degree, not for a doctorate
_LEVELS = (("القراءة والكتابة", "none"), ("التعليم الأساسي", "basic"), ("ثانوية", "secondary"), ("معهد", "institute"),
           ("إجازة", "bachelor"), ("ماجستير", "master"), ("دكتوراه", "phd"))
_COUNT_WORDS = {"شاغر واحد": 1, "شاغران": 2}
_YEARS_WORDS = {"بلا خبرة": 0, "سنة واحدة": 1, "سنتان": 2}


def _number(text: str | None, words: dict[str, int]) -> int | None:
    for w, n in words.items():
        if text and text.startswith(w):
            return n
    m = re.match(r"\d+", text or "")
    return int(m.group()) if m else None


def parse(page_url: str, page: str, today: str) -> Job | None:
    """One vacancy page, or None when it is closed or not a vacancy."""
    # the page is 330 KB, nearly all of it scripts: they go before the parser, which the small server feels
    soup = BeautifulSoup(re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S), "html.parser")
    lines = [re.sub(r"\s+", " ", x).strip() for x in soup.get_text("\n").splitlines()]
    lines = [x for x in lines if x and x not in (":", "-", "\u200b")]
    if "تفاصيل الوظيفة" not in lines:
        return None
    lines = lines[lines.index("تفاصيل الوظيفة") + 1:]
    end = next((i for i, x in enumerate(lines) if x in ("قدّم الآن", "العودة إلى جميع الوظائف", "وظائف ذات صلة")), len(lines))
    can_apply = "قدّم الآن" in lines
    lines = lines[:end]

    def after(label: str) -> str | None:
        i = lines.index(label) + 1 if label in lines else len(lines)
        return lines[i] if i < len(lines) else None

    def block(label: str, *stops: str) -> list[str]:
        if label not in lines:
            return []
        out = []
        for x in lines[lines.index(label) + 1:]:
            if x in stops:
                break
            out.append(x)
        return out

    code = after("الرمز الوظيفيّ") or ""
    due = _DEADLINE_RE.search("\n".join(lines))
    city = after("المحافظة")
    if not can_apply or not re.fullmatch(r"[A-Z]{1,4}\d{6,}", code) or not due or due.group(2) not in _MONTHS or city not in tx.CITIES:
        return None
    deadline = f"{due.group(3)}-{_MONTHS[due.group(2)]:02d}-{int(due.group(1)):02d}"
    if deadline < today:
        return None
    title = re.sub(r"\(\s*(.*?)\s*\)", r"(\1)", lines[0])
    who = lines[lines.index("الفئة الوظيفيّة") - 1] if "الفئة الوظيفيّة" in lines else ""
    ministry, _, part = who.partition("،")
    ministry, part = ministry.strip(), part.strip()
    # «وزارة الإدارة المحلية والبيئة، مديرية الخدمات الفنية في محافظة حمص»: the directorate is the one that hires
    employer = part if "محافظة" in part else ministry
    count = _number(after("عدد الشواغر"), _COUNT_WORDS)
    level = after("المستوى التعليمي") or ""
    edu = next((c for w, c in _LEVELS if w in level), None)
    ages = [int(x) for x in re.findall(r"\d+", after("العمر المفضّل") or "")]
    areas = after("المنطقة")
    fields = block("الاختصاصات الدقيقة", "المهام الوظيفيّة", "المهارات المطلوبة")[:12]
    tasks = block("المهام الوظيفيّة", "المهارات المطلوبة")
    skills = block("المهارات المطلوبة")
    apply_url = f"{BASE}/recruitment/jobs/{code}/apply"
    raw = [f"{title} — {employer}", f"اسم الإعلان: {after('اسم الإعلان') or ''}",
           f"رمز الشاغر: {code}." + (f" العدد المطلوب: {count}." if count else ""), f"الجهة: {ministry}" + (f" – {part}" if part else ""),
           f"مكان العمل: {city}" + (f" ({areas})" if areas else ""), f"المؤهل العلمي: {level}"]
    if fields:
        raw.append("الاختصاصات المقبولة: " + "، ".join(dict.fromkeys(fields)))
    raw += ["المهام:"] * bool(tasks) + tasks[:5] + ["المهارات:"] * bool(skills) + skills[:5]
    return Job(
        title=title[:120], source="moad_portal", post_url=page_url, posted_at=today + "T09:00:00+00:00", employer=employer, cities=[city],
        education=edu, education_from="stated" if edu else "unknown", field=tx.field_from_text(title, " ".join(fields)),
        specialty="، ".join(dict.fromkeys(fields))[:90] or None, experience=_number(after("سنوات الخبرة المفضّلة"), _YEARS_WORDS),
        age_min=ages[0] if len(ages) == 2 else None, age_max=ages[1] if len(ages) == 2 else None,
        kind="formal", official=True, country="sy", sector="gov", apply_url=apply_url, details_url=f"{BASE}/recruitment/jobs/{code}",
        deadline=deadline, apply_types=["site", "form"], confidence=1.0, seen_open=today, tasks=tasks[:6], skills=skills[:6], raw="\n".join(raw)[:2500],
    )


def scrape_moad_portal(client: httpx.Client, quick: bool = False, stored: frozenset[str] | set[str] = frozenset()) -> list[Job]:
    """The vacancy pages not stored yet first, then a part of the others, a different one each hour: closing days move.
    A vacancy we have from another board never counts as stored here, so the unstored pages past the first ones take turns
    too; otherwise each round would read the same ones and never reach the last."""
    r = client.get(f"{BASE}/sitemap.xml", timeout=40)
    if r.status_code != 200:
        return []
    urls = list(dict.fromkeys(html.unescape(u) for u in _PAGE_RE.findall(r.text)))
    new, old = [u for u in urls if u not in stored], [u for u in urls if u in stored]
    first, turn, again = (30, 100, 15) if quick else (60, 180, 60)
    hour = int(datetime.now(timezone.utc).timestamp() // 3600)
    at, rest = hour * again % max(1, len(old)), new[first:]
    start = hour * turn % max(1, len(rest))
    today = datetime.now(timezone.utc).date().isoformat()
    jobs = []
    for u in new[:first] + (rest[start:] + rest[:start])[:turn] + (old[at:] + old[:at])[:again]:
        try:
            page = client.get(u, timeout=40)
            job = parse(u, page.text, today) if page.status_code == 200 else None
        except httpx.HTTPError as e:
            log.debug("moad_portal %s failed: %s", u, e)
            continue
        if job:
            jobs.append(job)
    return jobs
