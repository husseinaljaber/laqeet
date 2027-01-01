"""دوشيش (doushesh.com/job-vacancies): a Syrian classifieds site; shops, offices and companies post their jobs there.

Each ad page carries the title, the text, the place, the day and the poster's phone as structured data (schema.org).
About half of the section is not jobs: selling for a network from home, people offering their own work, partnerships.
Those are left out here, by what the ad says, because they name no employer and pay no wage.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

import httpx

from .. import extract as ex, taxonomy as tx
from ..models import Job
from ..taxonomy import fold

log = logging.getLogger("doushesh")

LIST = "https://doushesh.com/job-vacancies"
_AD_RE = re.compile(r'href="(https://doushesh\.com/listing/[^"#?]+)"')
_LD_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)

_ONLINE = re.compile(fold(r"عن بعد|عند بعد|اونلاين|أون لاين|من المنزل|من البيت|عبر الانترنت|عبر الإنترنت|عبر النت|online|دخل إضافي|مشروعك|مشروعكم"), re.I)
_SELLING = re.compile(fold(r"تسويق|مبيعات|بيع مباشر|البيع المباشر|فريق|شركة عالمية|عالمي|رأس مال|العمل معي|دخل|مضيفات|عمولات"), re.I)
_NETWORK = re.compile(fold(r"تسويق شبكي|التسويق الشبكي|البيع المباشر|بيع مباشر|العمل الذكي|عمل ذكي|مشروع ذكي|التسويق المستقل|فارمسي|farmasi|تحقق دخل|تطوير النفس|فرصة شراكة|شراكات"), re.I)
# someone selling their own work: «نقدم خدمات…», «تركيب سيراميك، سعر المتر…»
_OFFERS = re.compile(fold(r"^(?:خدمات|معلم تركيب|تركيب|إقامة شراكات)|(?:^|\s)(?:نقدم خدمات|سعر المتر|أبحث عن عمل\b|باب التسجيل المجاني)"), re.I)
_WANTED = re.compile(fold(r"مطلوب|وظيف|توظيف|نبحث عن|حاجت|بحاجة|شاغر|فرصة عمل|تعيين"), re.I)
_LEAD_RE = re.compile(r"^(?:مطلوب\s+)?(?:فرصة عمل|وظيفة|وظائف|مطلوب(?:ة|ين)?)\s*(?:حر|مميزة|شاغرة)?\s*[:\-–|]?\s*")
_TAIL_RE = re.compile(r"\s*(?:\||[-–]\s|\s(?:براتب|بخبرة|خبرة)\s|\s(?:بدوام|دوام)\s).*$", re.S)
_BARE_TITLE = re.compile(fold(r"^(?:موظف(?:ة|ين|ات)?|انسة|أنسة|شاب|عامل)?\s*(?:للعمل|العمل)?$"))


def is_real_job(title: str, text: str) -> bool:
    head, whole = fold(title), fold(f"{title}\n{text}")
    if _NETWORK.search(whole) or _OFFERS.search(head) or _OFFERS.search(fold(text)):
        return False
    if _ONLINE.search(whole) and _SELLING.search(whole):
        return False
    return bool(_WANTED.search(whole))


def parse(page_url: str, page: str, today: str) -> Job | None:
    ad = None
    for block in _LD_RE.findall(page):
        try:
            d = json.loads(block)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") in ("Product", "JobPosting"):
            ad = d
            break
    if not ad:
        return None
    offer = ad.get("offers") or {}
    heading = re.sub(r"\s+", " ", str(ad.get("name") or "")).strip()
    text = str(ad.get("description") or "").strip()
    if not is_real_job(heading, text) or (str(offer.get("priceValidUntil") or "9999")[:10] < today):
        return None
    seller = offer.get("seller") or {}
    phones = tx.phones(str(seller.get("telephone") or "")) or tx.phones(text)
    if not phones:
        return None
    place = str((offer.get("availableAtOrFrom") or {}).get("name") or "")
    head = _TAIL_RE.sub("", heading)
    title = ex._clean_title(_LEAD_RE.sub("", head).strip()) or ""
    if title and not ex._good_title(title) and re.match(r"وظيفة|فرصة عمل", head):
        title = f"موظف {title}"   # «وظيفة متابعة عملاء» names the work, not the worker
    if not title or _BARE_TITLE.search(fold(title)) or not ex._good_title(title):
        return None
    posted = datetime.fromisoformat(str(offer.get("validFrom") or today + "T09:00:00+00:00")).astimezone(timezone.utc).isoformat()
    name = str(seller.get("name") or "").strip()
    employer = name if re.search(r"شركة|مجموعة|مؤسسة|متجر|مطعم|ماركت|بوتيك|جروب|غروب|كافيه|cafe|مكتب|صالون|مشفى|مركز|عيادة", name, re.I) and len(name.split()) > 1 else None
    if employer and re.fullmatch(r"شركة (?:تجارية|عقارية|خاصة)", employer):
        employer = None
    job = Job(title=title, source="doushesh", post_url=page_url, posted_at=posted, employer=employer, cities=tx.cities_from_text(place), phones=phones,
              whatsapp="واتس" in text, country="sy", seen_open=today, raw=f"{heading}\nالموقع: {place}\n{text}"[:2500], kind="quick")
    ex._fill_details(job, text, heading, True, None)
    if job.salary:
        job.salary = re.split(r"\.\s", job.salary)[0].strip()
        if (m := re.search(r"([\d,]+)\s*(?:ل\.?س|ليرة)", job.salary)) and int(m.group(1).replace(",", "") or 0) < 5000:
            job.salary = None  # the form asks for a price, so some write a token one: «500 ل.س جديدة»
    job.sector = tx.infer_sector(False, job.field, employer, text, country="sy", source=job.source)
    job.apply_types = tx.infer_apply_types(job.apply_url, job.phones, job.whatsapp, job.email)
    return job


def scrape_doushesh(client: httpx.Client, quick: bool = False) -> list[Job]:
    urls: list[str] = []
    for n in range(1, 3 if quick else 13):
        r = client.get(LIST, params={"page": n} if n > 1 else None, timeout=25)
        new = [u for u in dict.fromkeys(_AD_RE.findall(r.text)) if u not in urls] if r.status_code == 200 else []
        if not new:
            break
        urls += new
    today = datetime.now(timezone.utc).date().isoformat()
    jobs = []
    for u in urls:
        try:
            page = client.get(u, timeout=25)
            if page.status_code == 200 and (job := parse(u, page.text, today)):
                jobs.append(job)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.debug("doushesh %s failed: %s", u, e)
    return jobs
