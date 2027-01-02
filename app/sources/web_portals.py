"""Scrapers for verified Syrian organization & platform web portals: SEMA, Ataa Relief, ReliefWeb, IDA."""
from __future__ import annotations

import html
import json
import logging
import re
import threading
import time
import warnings
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
import httpx
from .. import polite

from .. import config
from .. import direct_apply as da
from .. import extract as ex
from .. import spam
from .. import taxonomy as tx
from ..classify import classify as computer_subfield
from ..models import Job
from .darmesek import scrape_darmesek
from .gulfsands import scrape_gulfsands
from .jobs_sy import scrape_jobs_sy
from .moad_portal import scrape_moad_portal
from .sy_jobsintr import scrape_sy_jobsintr

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
log = logging.getLogger("web_portals")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def scrape_sema(client: httpx.Client) -> list[Job]:
    """Scrape SEMA medical and humanitarian vacancies."""
    url = "https://sema-sy.org/ar/vacancies/"
    jobs: list[Job] = []
    try:
        r = client.get(url, timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        rows = soup.find_all("tr")[1:]
        for row in rows:
            tds = [td.get_text(strip=True) for td in row.find_all(["td", "th"])]
            if len(tds) < 8:
                continue
            title = tds[0]
            code = tds[1] if len(tds) > 1 else ""
            center = tds[2] if len(tds) > 2 else ""
            gender_txt = tds[5] if len(tds) > 5 else ""
            start_date = tds[7] if len(tds) > 7 else ""
            deadline = tds[8] if len(tds) > 8 else ""

            # Filter out older than 6 months or expired
            if start_date and start_date < "2026-05-01":
                continue
            today_str = datetime.now(timezone.utc).date().isoformat()
            if deadline and deadline < today_str:
                continue

            a_tag = row.select_one("a.link-as-btn[href]") or next(
                (a for a in row.find_all("a", href=True)
                 if not a["href"].strip().lower().startswith(("javascript:", "#"))),
                None,
            )
            if not a_tag:
                continue
            apply_url = urljoin(url, a_tag["href"].strip())

            cities = tx.cities_from_text(center) or ["إدلب"]
            gender = "female" if "أنثى" in gender_txt else "male" if "ذكر" in gender_txt else None
            edu = tx.education_from_text(title) or tx.education_from_title(title) or "institute"

            fld = tx.field_from_text(title, center)
            if fld == "other":
                fld = "health"

            job = Job(
                title=title[:120],
                source="sema",
                post_url=apply_url,
                posted_at=(start_date + "T09:00:00+00:00") if start_date else None,
                employer="الرابطة الطبية للمغتربين السوريين (SEMA)",
                cities=cities,
                education=edu,
                education_from="stated",
                field=fld,
                kind="formal",
                official=False,
                country="sy",
                sector="ngo",
                apply_url=apply_url,
                details_url=apply_url,
                apply_types=["site", "form"],
                deadline=deadline or None,
                gender=gender,
                confidence=0.95,
                tags=["قطاع صحي", "منظمات إنسانية"],
                raw=f"{title} - كود الشاغر: {code} - المركز: {center}",
            )
            jobs.append(job)
    except Exception as e:
        log.warning("SEMA scrape failed: %s", e)
    return jobs


def _is_recent_iso(iso_str: str | None, max_days: int | None = None) -> bool:
    if not iso_str:
        return True
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_days or config.FORMAL_DAYS)).date().isoformat()
    return iso_str[:10] >= cutoff


def _extract_clean_html_text(content_html: str) -> str:
    """Extract clean visible body text from HTML, stripping CSS, JS, and header/footer/nav chrome."""
    if not content_html:
        return ""
    low = content_html.lower()
    if any(tag in low for tag in ("<style", "<script", "<html", "<body")):
        soup = BeautifulSoup(content_html, "html.parser")
        for t in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
            t.decompose()
        main_el = soup.find("article") or soup.find("main")
        if main_el is not None:
            main_txt = main_el.get_text("\n", strip=True)
            raw_txt = main_txt if len(main_txt) >= 80 else soup.get_text("\n", strip=True)
        else:
            raw_txt = soup.get_text("\n", strip=True)
        txt = html.unescape(raw_txt)
    else:
        txt = html.unescape(re.sub(r"<[^>]+>", " ", content_html))
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in txt.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _make_wp_job(
    *,
    title: str,
    source: str,
    link: str,
    posted_iso: str | None,
    employer: str,
    content_html: str,
    default_cities: list[str],
    default_field: str = "ngo",
    tags: list[str] | None = None,
    deadline: str | None = None,
    sector: str = "ngo",
) -> Job | None:
    """Build a normalized Job from a WordPress post or custom listing payload."""
    clean_t = ex.normalize_title_display(html.unescape(re.sub(r"<[^>]+>", " ", title or "")), keep_matlob=True)
    if len(clean_t) < 3 or not ex._good_title(clean_t):
        return None
    body_txt = _extract_clean_html_text(content_html)
    combined = f"{clean_t} {body_txt[:4000]}"
    title_cities = tx.cities_from_text(clean_t.split("—", 1)[-1] if "—" in clean_t else clean_t)
    cities = title_cities or tx.cities_from_text(combined)
    if re.search(r"في تركيا|غازي عنتاب|إسطنبول|اسطنبول|مرسين|هاتاي|أضنة|أورفا|gaziantep|istanbul|hatay|mersin", combined, re.I) and not cities:
        return None
    if not cities:
        cities = list(default_cities)
    info = da.extract_apply_from_html(content_html, link) if content_html else {}
    email = info.get("email")
    phones = info.get("phones") or []
    apply_u = info.get("apply_url") or (None if (content_html and (email or phones)) else link)
    if not phones and re.search(r"(?:\+?90|0090|wa\.me/90)[\s-]?5\d{2}", combined) and not (apply_u and da.is_direct_form_or_ats(apply_u)) and not email:
        return None
    edu, edu_from = tx.guess_education(clean_t, body_txt[:4000], default="bachelor" if sector == "ngo" else None)
    fld = tx.field_from_text(clean_t, body_txt[:300])
    if fld == "other":
        fld = default_field
    return Job(
        title=clean_t[:120],
        source=source,
        post_url=link,
        posted_at=posted_iso or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        employer=employer,
        cities=cities,
        education=edu,
        education_from=edu_from,
        field=fld,
        subfield=computer_subfield(clean_t) if fld == "computer" else None,
        kind="formal",
        official=False,
        country="sy",
        sector=sector,
        apply_url=apply_u,
        details_url=link,
        email=email,
        phones=phones,
        deadline=deadline,
        apply_types=tx.infer_apply_types(apply_u, phones, False, email),
        confidence=0.92,
        tags=tags or ["منظمات إنسانية"],
        raw=f"{clean_t}\n{body_txt[:800]}" if body_txt else clean_t,
    )


def scrape_ataa(client: httpx.Client) -> list[Job]:
    """Scrape Ataa Relief vacancies via WP REST API with HTML category fallback."""
    api_url = "https://ataarelief.org/wp-json/wp/v2/posts?per_page=100"
    jobs: list[Job] = []
    seen: set[str] = set()
    try:
        r = client.get(api_url, timeout=20)
        if r.status_code == 200 and r.text.lstrip().startswith("["):
            for it in r.json():
                raw_t = (it.get("title") or {}).get("rendered") or ""
                clean_t = html.unescape(re.sub(r"<[^>]+>", " ", raw_t)).strip()
                if not re.search(r"إعلان توظيف|اعلان توظيف|شاغر|توظيف|فرصة عمل", clean_t):
                    continue
                posted = (it.get("date_gmt") or it.get("date") or "")[:19]
                posted_iso = (posted + "+00:00") if posted else None
                if not _is_recent_iso(posted_iso):
                    continue
                clean_t = re.sub(r"^(?:إعلان|اعلان)\s+توظيف\s*[–\-:]\s*", "", clean_t).strip()
                link = (it.get("link") or "").strip()
                if not link or link in seen:
                    continue
                seen.add(link)
                content_html = (it.get("content") or {}).get("rendered") or ""
                job = _make_wp_job(
                    title=clean_t,
                    source="ataa",
                    link=link,
                    posted_iso=posted_iso,
                    employer="جمعية عطاء للإغاثة الإنسانية",
                    content_html=content_html,
                    default_cities=["عدة محافظات"],
                    default_field="ngo",
                    tags=["عمل إنساني", "إغاثة"],
                )
                if job:
                    jobs.append(job)
    except Exception as e:
        log.debug("Ataa WP API failed, trying HTML fallback: %s", e)

    if jobs:
        return jobs

    url = "https://ataarelief.org/category/jobs/"
    try:
        r = client.get(url, timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            t = a.get_text().strip()
            if "إعلان توظيف" not in t:
                continue
            clean_title = re.sub(r"^إعلان توظيف\s*[–\-:]\s*", "", t).strip()
            if len(clean_title) < 4 or "في تركيا" in clean_title:
                continue
            link = a["href"]
            job = _make_wp_job(
                title=clean_title,
                source="ataa",
                link=link,
                posted_iso=None,
                employer="جمعية عطاء للإغاثة الإنسانية",
                content_html="",
                default_cities=["عدة محافظات"],
                default_field="ngo",
                tags=["عمل إنساني", "إغاثة"],
            )
            if job:
                jobs.append(job)
    except Exception as e:
        log.warning("Ataa scrape failed: %s", e)
    return jobs


def _ida_ar_title(raw_title: str, link: str) -> str:
    ar_map = {
        "Data Entry": "مدخل بيانات (Data Entry)",
        "Mhpss": "أخصائي دعم نفسي (MHPSS)",
        "Internist": "طبيب أخصائي داخلية",
        "Community Health Worker": "عامل صحة مجتمعية",
        "Procurement Logistics Assistant": "مساعد مشتريات ولوجستيات",
        "Midwife": "قابلة قانونية",
        "Nurse": "ممرض / ممرضة",
        "Nurse Assistant": "مساعد ممرض",
        "X Ray Technician": "فني أشعة",
        "Pediatrcian": "طبيب أطفال",
        "Lab Technician": "فني مخبر وتحاليل",
        "Gp Doctor": "طبيب عام (GP)",
        "Sterilization Technician": "فني تعقيم",
        "Pharmacy Technician": "فني صيدلي",
    }
    clean = html.unescape(raw_title or "").strip()
    if clean:
        return ar_map.get(clean.title(), clean)
    slug = link.rstrip("/").split("/")[-1]
    slug_words = re.sub(r"-\d+$", "", slug).replace("-", " ").title()
    return ar_map.get(slug_words, slug_words)


def scrape_ida(client: httpx.Client) -> list[Job]:
    """Scrape Independent Doctors Association (IDA) vacancies via WP REST API with HTML fallback."""
    api_url = "https://ida-org.com/wp-json/wp/v2/jobs?per_page=100"
    board_url = "https://ida-org.com/jobs-board/"
    jobs: list[Job] = []
    seen_links: set[str] = set()
    entries: list[tuple[str, str, str | None, str]] = []
    try:
        r = client.get(api_url, timeout=20)
        if r.status_code == 200 and r.text.lstrip().startswith("["):
            for it in r.json():
                link = (it.get("link") or "").strip()
                if not link or link in seen_links:
                    continue
                seen_links.add(link)
                raw_t = (it.get("title") or {}).get("rendered") or ""
                content_html = (it.get("content") or {}).get("rendered") or ""
                posted = (it.get("date_gmt") or it.get("date") or "")[:19]
                posted_iso = (posted + "+00:00") if posted else None
                entries.append((_ida_ar_title(raw_t, link), link, posted_iso, content_html))
    except Exception as e:
        log.debug("IDA WP API failed, trying HTML fallback: %s", e)

    if not entries:
        try:
            r = client.get(board_url, timeout=20)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                for a in soup.find_all("a", href=lambda h: h and "/jobs/" in h):
                    link = a["href"].strip()
                    if link in seen_links:
                        continue
                    seen_links.add(link)
                    title = _ida_ar_title(a.get_text(" ", strip=True), link)
                    if title:
                        entries.append((title, link, None, ""))
        except Exception as e:
            log.warning("IDA scrape failed: %s", e)

    for title, link, posted_iso, content_html in entries:
        info = da.extract_apply_from_html(content_html, link) if content_html else {}
        body_text = re.sub(r"<[^>]+>", " ", html.unescape(content_html or ""))
        cities = tx.cities_from_text(f"{title} {body_text}") or ["حلب", "إدلب"]
        edu = tx.education_from_text(title) or tx.education_from_title(title) or "institute"
        fld = tx.field_from_text(title)
        if fld == "other":
            fld = "health"
        email = info.get("email")
        phones = info.get("phones") or []
        apply_u = info.get("apply_url") or (None if (content_html and (email or phones)) else link)
        jobs.append(Job(
            title=title[:120],
            source="ida",
            post_url=link,
            posted_at=posted_iso or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            employer="رابطة الأطباء المستقلين (IDA)",
            cities=cities,
            education=edu,
            education_from="stated",
            field=fld,
            kind="formal",
            official=False,
            country="sy",
            sector="ngo",
            apply_url=apply_u,
            details_url=link,
            email=email,
            phones=phones,
            apply_types=tx.infer_apply_types(apply_u, phones, False, email),
            confidence=0.9,
            tags=["قطاع طبي", "منظمات إنسانية"],
            raw=f"شاغر لدى رابطة الأطباء المستقلين: {title}" + (f"\n{body_text[:400]}" if body_text.strip() else ""),
        ))
    return jobs


_WORKLINK_FOREIGN_LOC_RE = re.compile(
    r"(?:actual\s+job\s+location|work\s+location|موقع\s+العمل\s+الفعلي)\s*[:\-]?\s*"
    r"(?:qatar|uae|dubai|abu\s+dhabi|saudi|riyadh|jeddah|kuwait|oman|bahrain|jordan|turkey|istanbul|gaziantep|"
    r"قطر|الإمارات|دبي|أبوظبي|السعودية|الرياض|جدة|الكويت|عمان|البحرين|الأردن|تركيا|إسطنبول)",
    re.I,
)


def _extract_worklink_ld(soup: BeautifulSoup) -> dict | None:
    for sc in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(sc.get_text(strip=True) or "{}")
        except Exception:
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return data
    return None


def _parse_worklink_detail(full_url: str, html_text: str, today_str: str) -> Job | None:
    """Parse one WorkLink Syria job page into a verified Job, skipping foreign or expired posts."""
    soup = BeautifulSoup(html_text, "html.parser")
    ld = _extract_worklink_ld(soup)
    if not ld:
        return None
    valid_through = (ld.get("validThrough") or "").strip()[:10]
    if valid_through and valid_through < today_str:
        return None
    title = html.unescape(str(ld.get("title") or "")).strip()
    if len(title) < 3:
        return None
    desc_raw = str(ld.get("description") or "")
    desc_txt = html.unescape(re.sub(r"<[^>]+>", " ", desc_raw)).strip()
    if _WORKLINK_FOREIGN_LOC_RE.search(f"{title} {desc_txt[:500]}"):
        return None

    locs = ld.get("jobLocation") or []
    if isinstance(locs, dict):
        locs = [locs]
    loc_names: list[str] = []
    has_sy = False
    for loc in locs:
        if not isinstance(loc, dict):
            continue
        addr = loc.get("address") or {}
        cc = str(addr.get("addressCountry") or "").upper()
        if cc == "SY":
            has_sy = True
        locality = str(addr.get("addressLocality") or "").strip()
        if locality and locality != "عن بعد":
            loc_names.append(locality)
    if locs and not has_sy and not tx.cities_from_text(" ".join(loc_names) + " " + title):
        return None

    info = da.extract_apply_from_html(html_text, full_url)
    if info.get("closed"):
        return None
    email = info.get("email")
    phones = info.get("phones") or []
    apply_u = info.get("apply_url")
    if not (email or phones or apply_u):
        return None

    org = ld.get("hiringOrganization")
    emp = html.unescape(str(org.get("name") or "")) if isinstance(org, dict) else ""
    emp = emp.strip()
    date_posted = (ld.get("datePosted") or "").strip()[:10]
    posted_at = (date_posted + "T09:00:00+00:00") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_posted) else datetime.now(timezone.utc).isoformat(timespec="seconds")

    city_text = " ".join(loc_names)
    if len(loc_names) >= 10:
        cities = ["عدة محافظات"]
    else:
        cities = tx.cities_from_text(city_text) or tx.cities_from_text(f"{title} {desc_txt[:300]}")

    edu, edu_from = tx.guess_education(title, desc_txt[:800])
    fld = tx.field_from_text(title, desc_txt[:400])
    if "وزارة" in emp or "التنمية الإدارية" in emp or "حكوم" in emp:
        sector, official = "gov", True
        if fld == "other":
            fld = "business"
    elif any(w in emp.lower() for w in ("منظمة", "مؤسسة", "جمعية", "إغاثة", "اللجنة", "الأمم", "ngo", "un ", "relief", "irc", "giz", "care", "mercy")):
        sector, official = "ngo", False
        if fld == "other":
            fld = "ngo"
    else:
        sector, official = "private", False
    if edu is None and sector == "ngo":
        edu, edu_from = "bachelor", "source"

    sub = computer_subfield(title, desc_txt[:200]) if fld == "computer" else None
    app_types = tx.infer_apply_types(apply_u, phones, False, email)
    return Job(
        title=title[:120],
        source="worklink",
        post_url=full_url,
        posted_at=posted_at,
        employer=emp[:100],
        cities=cities,
        education=edu,
        education_from=edu_from,
        field=fld,
        subfield=sub,
        kind="formal",
        official=official,
        country="sy",
        sector=sector,
        apply_url=apply_u,
        details_url=full_url,
        email=email,
        phones=phones,
        deadline=valid_through or None,
        apply_types=app_types or ["site"],
        confidence=0.95,
        tags=["شواغر موثقة"],
        raw=f"{title} — {emp}\n{desc_txt[:800]}",
    )


def scrape_worklink(client: httpx.Client, newest: int | None = None) -> list[Job]:
    """Scrape verified Syrian vacancies from WorkLink Syria via public sitemap + page fallback. `newest`: only that many
    of the latest pages (the last 30 days are over 500 pages: twenty minutes on the free server, every round)."""
    today_str = datetime.now(timezone.utc).date().isoformat()
    cutoff_str = (datetime.now(timezone.utc) - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    jobs: list[Job] = []
    seen_urls: set[str] = set()

    sitemap_urls: list[str] = []
    changed: dict[str, str] = {}
    try:
        sm = client.get("https://worklink.sy/sitemap.xml", timeout=20)
        if sm.status_code == 200 and "<urlset" in sm.text[:400]:
            for u, lm in re.findall(r"<url>\s*<loc>(.*?)</loc>(?:\s*<lastmod>(.*?)</lastmod>)?", sm.text, re.S):
                if "/jobs/" in u and (not lm or lm[:10] >= cutoff_str) and u not in seen_urls:
                    seen_urls.add(u)
                    sitemap_urls.append(u)
                    changed[u] = lm[:10]
        if newest:
            sitemap_urls = sorted(sitemap_urls, key=changed.get, reverse=True)[:newest]
    except Exception as e:
        log.debug("WorkLink sitemap fetch failed: %s", e)

    if sitemap_urls:
        tl = threading.local()
        clients_lock = threading.Lock()
        pool_clients: list[httpx.Client] = []

        def _fetch_one(u: str) -> Job | None:
            c = getattr(tl, "client", None)
            if c is None:
                c = polite.Client(headers={"User-Agent": USER_AGENT}, timeout=15, follow_redirects=True)
                tl.client = c
                with clients_lock:
                    pool_clients.append(c)
            try:
                r = c.get(u)
                if r.status_code != 200:
                    return None
                return _parse_worklink_detail(u, r.text, today_str)
            except Exception:
                return None

        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for j in pool.map(_fetch_one, sitemap_urls):
                    if j is not None:
                        jobs.append(j)
        finally:
            for c in pool_clients:
                c.close()
        if jobs:
            return jobs

    url = "https://worklink.sy/jobs-in-syria"
    try:
        r = client.get(url, timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        seen = set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "/jobs/" in href and href != "/jobs-in-syria":
                full_url = urljoin("https://worklink.sy", href)
                if full_url in seen:
                    continue
                seen.add(full_url)
                raw_text = a.get_text(separator=" | ", strip=True)
                parts = [p.strip() for p in raw_text.split("|") if p.strip()]
                if not parts:
                    continue
                title = parts[0]
                emp = parts[1] if len(parts) > 1 else ""
                loc = parts[3] if len(parts) > 3 else (parts[2] if len(parts) > 2 else "")
                cities = tx.cities_from_text(loc or title) or ["عدة محافظات"]
                is_ngo = any(w in emp for w in ["منظمة", "مؤسسة", "جمعية", "إغاثة", "شفق", "الشام"])
                edu, edu_from = tx.guess_education(title, default="bachelor" if is_ngo else None)
                fld = tx.field_from_text(title)
                job = Job(
                    title=title[:120],
                    source="worklink",
                    post_url=full_url,
                    posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer=emp,
                    cities=cities,
                    education=edu,
                    education_from=edu_from,
                    field=fld if fld != "other" else "ngo",
                    kind="formal",
                    official=False,
                    country="sy",
                    sector="ngo" if is_ngo else "private",
                    apply_url=full_url,
                    details_url=full_url,
                    apply_types=["site", "form"],
                    confidence=0.95,
                    tags=["شواغر موثقة"],
                    raw=raw_text,
                )
                jobs.append(job)
    except Exception as e:
        log.warning("WorkLink scrape failed: %s", e)
    return jobs


_NGO_SLUG_EMPLOYER = (
    ("bahar", "منظمة بهار الإنسانية"),
    ("ihsan", "مؤسسة إحسان للإغاثة والتنمية"),
    ("ataa", "جمعية عطاء للإغاثة الإنسانية"),
    ("acted", "منظمة ACTED الدولية"),
    ("giz", "منظمة GIZ الألمانية"),
    ("onsur", "منظمة أنصر (Onsur)"),
    ("dca", "منظمة DanChurchAid (DCA)"),
    ("amal", "منظمة الأمل الإنسانية"),
    ("wsa", "منظمة دعم النساء والشباب (WSA)"),
    ("united-nations", "وكالة الأمم المتحدة (UN)"),
    ("unrwa", "وكالة الأمم المتحدة (UN)"),
    ("solidarites", "منظمة Solidarités International"),
    ("si-", "منظمة Solidarités International"),
)


def scrape_ngosquare(client: httpx.Client, max_pages: int = 15) -> list[Job]:
    """Scrape humanitarian & UN vacancies from NGO Square across paginated listing pages."""
    jobs: list[Job] = []
    seen: set[str] = set()
    for page in range(1, max_pages + 1):
        url = f"https://ngosquare.com/jobs/?page={page}" if page > 1 else "https://ngosquare.com/jobs/"
        try:
            r = client.get(url, timeout=20)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            found_on_page = 0
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if not (href.startswith("/jobs/") and len(href) > 8 and not any(href.endswith(x) for x in ["/jobs/", "?type=consultancy"])):
                    continue
                link = urljoin("https://ngosquare.com", href)
                if link in seen:
                    continue
                title = a.get_text(strip=True)
                if len(title) <= 3 or any(w in title for w in ["الوظائف", "العربية", "English", "Türkçe", "جميع", "إعادة"]):
                    continue
                seen.add(link)
                found_on_page += 1
                slug = href.split("/")[2] if len(href.split("/")) > 2 else ""
                emp = next((name for key, name in _NGO_SLUG_EMPLOYER if key in slug), "منظمة إنسانية دولية / محلية")
                cities = tx.cities_from_text(title) or (
                    ["حلب"] if "aleppo" in title.lower() else ["دمشق"] if "damascus" in title.lower() else ["عدة محافظات"]
                )
                edu = tx.education_from_text(title) or tx.education_from_title(title) or "bachelor"
                fld = tx.field_from_text(title)
                jobs.append(Job(
                    title=title[:120],
                    source="ngosquare",
                    post_url=link,
                    posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer=emp,
                    cities=cities,
                    education=edu,
                    education_from="stated",
                    field=fld if fld != "other" else "ngo",
                    kind="formal",
                    official=False,
                    country="sy",
                    sector="ngo",
                    apply_url=link,
                    details_url=link,
                    apply_types=["site", "form"],
                    confidence=0.95,
                    tags=["قطاع إنساني", "منظمات دولية"],
                    raw=f"{title} - {emp}",
                ))
            if found_on_page == 0:
                break
        except Exception as e:
            log.warning("NGOSquare page %d scrape failed: %s", page, e)
            break
    return jobs


def scrape_sarc(client: httpx.Client) -> list[Job]:
    """Scrape official vacancies from Syrian Arab Red Crescent (SARC) via WP API + HTML fallback."""
    api_url = "https://sarc.sy/wp-json/wp/v2/posts?per_page=100"
    jobs: list[Job] = []
    seen: set[str] = set()
    try:
        r = client.get(api_url, timeout=20)
        if r.status_code == 200 and r.text.lstrip().startswith("["):
            for it in r.json():
                posted = (it.get("date_gmt") or it.get("date") or "")[:19]
                posted_iso = (posted + "+00:00") if posted else None
                if not _is_recent_iso(posted_iso):
                    continue
                link = (it.get("link") or "").strip()
                if not link or link in seen:
                    continue
                raw_t = (it.get("title") or {}).get("rendered") or ""
                clean_t = html.unescape(re.sub(r"<[^>]+>", " ", raw_t)).strip()
                clean_t = re.sub(r"^(?:شاغر|وظيفة|إعلان توظيف)\s*[:\-–]?\s*", "", clean_t).strip()
                content_html = (it.get("content") or {}).get("rendered") or ""
                info = da.extract_apply_from_html(content_html, link)
                has_job_sig = bool(info.get("email") or info.get("apply_url")) and bool(
                    re.search(
                        r"شاغر|وظيف|توظيف|مسؤول|طبيب|محاسب|مدير|مهندس|منسق|مساعد|فني|معالج|سكرتير|"
                        r"officer|assistant|coordinator|engineer|doctor|nurse|midwife|manager|technician|pharmacist|accountant",
                        clean_t, re.I,
                    )
                )
                if not has_job_sig:
                    continue
                seen.add(link)
                job = _make_wp_job(
                    title=clean_t,
                    source="sarc",
                    link=link,
                    posted_iso=posted_iso,
                    employer="الهلال الأحمر العربي السوري (SARC)",
                    content_html=content_html,
                    default_cities=["دمشق"],
                    default_field="ngo",
                    tags=["الهلال الأحمر", "إغاثة وطبية"],
                )
                if job:
                    jobs.append(job)
    except Exception as e:
        log.debug("SARC WP API failed, trying HTML fallback: %s", e)

    if jobs:
        return jobs

    url = "https://sarc.sy/category/%D9%88%D8%B8%D8%A7%D8%A6%D9%81/"
    try:
        r = client.get(url, timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for h in soup.find_all(["h2", "h3"]):
            a = h.find("a", href=True)
            if a:
                t = a.get_text(strip=True)
                l = a["href"]
                if any(w in t for w in ["شاغر", "وظيفة", "مسؤول", "طبيب", "محاسب", "مدير", "مهندس", "منسق", "مساعد", "فني"]):
                    clean_title = re.sub(r"^(?:شاغر|وظيفة|إعلان توظيف)\s*[:\-–]?\s*", "", t).strip()
                    job = _make_wp_job(
                        title=clean_title,
                        source="sarc",
                        link=l,
                        posted_iso=None,
                        employer="الهلال الأحمر العربي السوري (SARC)",
                        content_html="",
                        default_cities=["دمشق"],
                        default_field="ngo",
                        tags=["الهلال الأحمر", "إغاثة وطبية"],
                    )
                    if job:
                        jobs.append(job)
    except Exception as e:
        log.warning("SARC scrape failed: %s", e)
    return jobs


def _scrape_laravel_api_board(
    client: httpx.Client,
    api_url: str,
    source: str,
    default_cities: list[str],
    default_sector: str = "ngo",
    max_pages: int = 12,
) -> list[Job]:
    """Shared JSON API scraper for JobSyria and NSJobs boards."""
    jobs: list[Job] = []
    seen: set[str] = set()
    today_str = datetime.now(timezone.utc).date().isoformat()
    for page in range(1, max_pages + 1):
        try:
            r = client.get(f"{api_url}?page={page}", timeout=20)
            if r.status_code != 200:
                break
            payload = r.json()
            items = ((payload.get("data") or {}).get("data") or [])
            if not items:
                break
            open_on_page = 0
            for it in items:
                if (it.get("status") or "").lower() != "open":
                    continue
                dl_raw = (it.get("deadline") or "").strip()
                deadline = dl_raw[:10] if re.match(r"\d{4}-\d{2}-\d{2}", dl_raw) else None
                if deadline and deadline < today_str:
                    continue
                open_on_page += 1
                title = html.unescape((it.get("title") or "").strip()).strip(". ")
                if len(title) < 3:
                    continue
                details_u = (it.get("permanent_link") or "").strip() or f"{api_url}/{it.get('id')}"
                if details_u in seen:
                    continue
                seen.add(details_u)
                app_html = it.get("application_link") or ""
                info = da.extract_apply_from_html(app_html, details_u) if app_html else {}
                app_txt = html.unescape(re.sub(r"<[^>]+>", " ", app_html))
                emails = [info["email"]] if info.get("email") else [e for e in tx.emails(app_txt) if da._good_email(e)]
                phones = sorted(set((info.get("phones") or []) + tx.phones(app_txt)))
                apply_u = info.get("apply_url")
                if not apply_u:
                    for u in tx.urls(app_txt):
                        cu = da.strip_tracking(u)
                        if cu and not da.is_disallowed_offline_url(cu):
                            apply_u = cu
                            break
                if not apply_u and not emails and not phones:
                    continue
                cn = it.get("cities_names")
                cn_str = " ".join(cn) if isinstance(cn, list) else str(cn or "")
                cities = tx.cities_from_text(f"{cn_str} {title}") or list(default_cities)
                if re.search(r"تركيا|gaziantep|istanbul|hatay|mersin", f"{cn_str} {title}", re.I) and not tx.cities_from_text(f"{cn_str} {title}"):
                    continue
                emp = ((it.get("client") or {}).get("name") or "").strip() or None
                pub_raw = (it.get("published_at") or "").strip()
                posted_iso = (
                    f"{pub_raw[:10]}T{(pub_raw[11:16] if len(pub_raw) >= 16 else '09:00')}:00+00:00"
                    if re.match(r"\d{4}-\d{2}-\d{2}", pub_raw) else None
                )
                sal_raw = str(it.get("monthly_salary") or "").strip()
                salary = sal_raw if sal_raw and sal_raw not in ("0", "None", "null") else None
                fld = tx.field_from_text(title, emp or "")
                sec = tx.infer_sector(False, fld, emp, f"{title} {emp or ''}", hint=default_sector)
                edu, edu_from = tx.guess_education(title, default="bachelor" if sec == "ngo" else None)
                jobs.append(Job(
                    title=title[:120],
                    source=source,
                    post_url=details_u,
                    posted_at=posted_iso or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer=emp,
                    cities=cities,
                    education=edu,
                    education_from=edu_from,
                    field=fld,
                    subfield=computer_subfield(title) if fld == "computer" else None,
                    kind="formal",
                    official=False,
                    country="sy",
                    sector=sec,
                    apply_url=apply_u,
                    details_url=details_u,
                    email=emails[0] if emails else None,
                    phones=phones,
                    deadline=deadline,
                    salary=salary,
                    apply_types=tx.infer_apply_types(apply_u, phones, False, emails[0] if emails else None),
                    confidence=0.95,
                    tags=[emp] if emp else ["شواغر سوريا"],
                    raw=f"{title}\n{emp or ''}\n{cn_str}\n{app_txt[:600]}".strip(),
                ))
            if open_on_page == 0:
                break
        except Exception as e:
            log.warning("%s page %d scrape failed: %s", source, page, e)
            break
    return jobs


def scrape_jobsyria(client: httpx.Client) -> list[Job]:
    """Scrape active open jobs in Syria from JobSyria REST API."""
    return _scrape_laravel_api_board(client, "https://api.jobsyria.org/api/jobs", "jobsyria", [], "ngo", max_pages=25)


def scrape_nsjobs_web(client: httpx.Client) -> list[Job]:
    """Scrape active open jobs in North-East Syria from NSJobs REST API."""
    return _scrape_laravel_api_board(client, "https://api.nsjobs.net/api/jobs", "nsjobs_web", ["الحسكة", "دير الزور"], "ngo", max_pages=20)


_JOBINSYRIA_LOC_EMP_RE = re.compile(
    r"^(?:منطقة|منطقه|حي|شارع|ساحة|ساحه|كراج|خلف|قرب|مقابل|بجانب|بجوار|طريق|أوتوستراد|اوتستراد|دوار|جسر|مفترق|طلعة|نزلة|مشروع\s+دمر)\b|"
    r"^(?:السليمانية|الجميلية|المزة|المزرعة|الحميدية|القصاع|الزاهرة|الميدان|جرمانا|صحنايا|دوما|باب شرقي|برزة|ركن الدين|كفرسوسة|المالكي|أبو رمانة|الشعلان|البرامكة|المهاجرين|الأشرفية|الموكامبو|الفرقان|الحمدانية|سيف الدولة|صلاح الدين|الأعظمية|ميسلون|السريان|العزيزية|الإذاعة|الكلاسة|أشرفية صحنايا|جمعية الزهراء|الشيخ نجار|حلب الجديدة)$",
    re.I,
)


def _extract_jobinsyria_employer(raw_title: str) -> str:
    clean = html.unescape(re.sub(r"<[^>]+>", " ", raw_title or "")).strip()
    if "—" in clean:
        tail = clean.split("—", 1)[1].strip()
        first = re.split(r"[،,\-–]", tail)[0].strip()
        if 3 <= len(first) <= 60 and not tx.cities_from_text(first) and not _JOBINSYRIA_LOC_EMP_RE.search(first):
            return first
    return ""


def scrape_jobinsyria(client: httpx.Client, max_items: int = 320) -> list[Job]:
    """Job In Syria: the job pages its sitemap lists, newest first (its robots.txt closes the REST API)."""
    now = datetime.now(timezone.utc)
    today_str, cutoff = now.date().isoformat(), (now - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    entries: dict[str, str] = {}
    try:
        index = client.get("https://jobinsyria.com/sitemap_index.xml", timeout=20)
        for sm in re.findall(r"<loc>\s*(https://jobinsyria\.com/job_listing-sitemap\d*\.xml)", index.text) if index.status_code == 200 else ():
            for loc, mod in re.findall(r"<loc>\s*(https://jobinsyria\.com/job/[^<\s]+)\s*</loc>\s*<lastmod>\s*([\d-]{10})", client.get(sm, timeout=25).text):
                if mod >= cutoff:
                    entries[loc] = mod
    except Exception as e:
        log.warning("JobInSyria sitemap failed: %s", e)
    jobs: list[Job] = []
    for link, _ in sorted(entries.items(), key=lambda x: x[1], reverse=True)[:max_items]:
        try:
            r = client.get(link, timeout=20)
            page = BeautifulSoup(r.text, "html.parser") if r.status_code == 200 else None
            jp = page and next((d for t in page.select('script[type="application/ld+json"]') if (d := _ld_job(t.string))), None)
            if not jp:
                continue
            posted_iso = str(jp.get("datePosted") or "") or None
            if not _is_recent_iso(posted_iso, max_days=config.FORMAL_DAYS) or str(jp.get("validThrough") or today_str)[:10] < today_str:
                continue
            raw_t = str(jp.get("title") or "")
            # «قبل أن تتقدّم» and what follows are the site's own advice, not the ad
            text = re.split(r"قبل أن تتقد[ّ]?م|التقديم\s*للتواصل", str(jp.get("description") or ""), maxsplit=1)[0]
            text = re.sub(r"التفاصيل\s*(?=للتواصل)", "\n", text)
            links = "".join(f'<a href="{html.escape(a["href"], quote=True)}">.</a>' for a in page.select("a.btn-apply[href]"))
            addr = ((jp.get("jobLocation") or {}).get("address") or {}) if isinstance(jp.get("jobLocation"), dict) else {}
            place = " ".join(str(addr.get(k) or "") for k in ("streetAddress", "addressLocality", "addressRegion"))
            job = _make_wp_job(
                title=raw_t, source="jobinsyria", link=link, posted_iso=posted_iso,
                employer=_extract_jobinsyria_employer(raw_t), content_html=f"<p>{html.escape(text)}</p>{links}",
                default_cities=tx.cities_from_text(place), default_field="other", tags=["شواغر محلية"],
                # validThrough is the site's own listing end (30 days after posting), not the employer's closing date
                deadline=None, sector="private",
            )
            if job:
                jobs.append(job)
        except Exception as e:
            log.debug("JobInSyria %s failed: %s", link, e)
    return jobs


def _ld_job(text: str | None) -> dict | None:
    """The JobPosting in one structured-data block, if it is one."""
    try:
        d = json.loads(text or "")
    except ValueError:
        return None
    for x in d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []:
        if isinstance(x, dict) and x.get("@type") == "JobPosting":
            return x
    return None


def scrape_srd(client: httpx.Client) -> list[Job]:
    """Scrape active Syria Relief and Development (SRD) vacancies via EN & AR WP APIs."""
    t_start = time.monotonic()
    endpoints = (
        "https://srd.org.tr/wp-json/wp/v2/jobs-vacancies?per_page=60",
        "https://srd.org.tr/ar/wp-json/wp/v2/jobs-vacancies?per_page=60",
    )
    jobs: list[Job] = []
    seen: set[str] = set()
    today_str = datetime.now(timezone.utc).date().isoformat()
    candidates: list[dict] = []
    for url in endpoints:
        try:
            r = client.get(url, timeout=20)
            if r.status_code != 200 or not r.text.lstrip().startswith("["):
                continue
            for it in r.json():
                link = (it.get("link") or "").strip()
                if not link or link in seen:
                    continue
                seen.add(link)
                posted = (it.get("date_gmt") or it.get("date") or "")[:19]
                posted_iso = (posted + "+00:00") if posted else None
                if not _is_recent_iso(posted_iso):
                    continue
                raw_t = (it.get("title") or {}).get("rendered") or ""
                plain_t = html.unescape(re.sub(r"<[^>]+>", " ", raw_t)).strip()
                if not plain_t or _TENDER_NOTICE_RE.search(plain_t) or re.search(r"متطوع|تطوع|volunteer", plain_t, re.I):
                    continue
                candidates.append({
                    "link": link,
                    "posted_iso": posted_iso,
                    "raw_t": raw_t,
                    "content_html": (it.get("content") or {}).get("rendered") or "",
                })
        except Exception as e:
            log.warning("SRD scrape (%s) failed: %s", url, e)

    need_fetch = [c for c in candidates if not c["content_html"]]
    if need_fetch:
        if isinstance(client, httpx.Client):
            def _fetch_detail(item: dict) -> tuple[str, str | None]:
                try:
                    with polite.Client(
                        headers={"User-Agent": USER_AGENT, "Connection": "close"},
                        timeout=httpx.Timeout(8.0, connect=4.0, read=8.0, write=4.0, pool=4.0),
                        follow_redirects=True,
                    ) as c:
                        pr = c.get(item["link"])
                        if pr.status_code == 200:
                            clean_txt = _extract_clean_html_text(pr.text)
                            dl = ex.parse_deadline(clean_txt, item["posted_iso"])
                            return pr.text, dl
                except Exception as pe:
                    log.debug("SRD detail fetch (%s) failed: %s", item["link"], pe)
                return "", None

            pool = ThreadPoolExecutor(max_workers=2)
            try:
                futures = [(item, pool.submit(_fetch_detail, item)) for item in need_fetch]
                for item, fut in futures:
                    if time.monotonic() - t_start > 60:
                        log.warning("SRD detail fetch hit 60s budget; stopping remaining fetches")
                        break
                    try:
                        html_body, dl = fut.result(timeout=12)
                        item["content_html"] = html_body
                        item["deadline"] = dl
                    except Exception as pe:
                        log.debug("SRD detail future (%s) timed out/failed: %s", item["link"], pe)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
        else:
            for item in need_fetch:
                if time.monotonic() - t_start > 45:
                    break
                try:
                    pr = client.get(item["link"], timeout=8)
                    if pr.status_code == 200:
                        item["content_html"] = pr.text
                        clean_txt = _extract_clean_html_text(pr.text)
                        item["deadline"] = ex.parse_deadline(clean_txt, item["posted_iso"])
                except Exception as pe:
                    log.debug("SRD detail fetch (%s) failed: %s", item["link"], pe)

    for c in candidates:
        deadline = c.get("deadline")
        if deadline and deadline < today_str:
            continue
        job = _make_wp_job(
            title=c["raw_t"],
            source="srd",
            link=c["link"],
            posted_iso=c["posted_iso"],
            employer="منظمة سوريا للإغاثة والتنمية (SRD)",
            content_html=c["content_html"],
            default_cities=["إدلب", "حلب"],
            default_field="health",
            tags=["قطاع إنساني", "SRD"],
            deadline=deadline,
        )
        if job:
            jobs.append(job)
    return jobs


def scrape_sened(client: httpx.Client) -> list[Job]:
    """Scrape current Syrian humanitarian vacancies from Sened NGO."""
    jobs: list[Job] = []
    seen: set[str] = set()
    try:
        r = client.get("https://sened.ngo/ar/jobs", timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = da.strip_tracking(a["href"].strip())
            if not href or not re.search(r"airtable\.com/(?:app|shr)|forms\.gle|docs\.google\.com/forms|kobotoolbox\.org", href, re.I):
                continue
            if href in seen:
                continue
            seen.add(href)
            h = a.find_previous(["h1", "h2", "h3", "h4"])
            raw_t = (h.get_text(" ", strip=True) if h else "") or a.get_text(" ", strip=True)
            raw_t = raw_t.replace("- Airtable", "").strip(" /-–|")
            if len(raw_t) < 3 or re.search(r"متطوع|volunteer", raw_t, re.I):
                continue
            cities = tx.cities_from_text(raw_t)
            if re.search(r"gaziantep|hatay|mersin|adana|urfa|adiyaman|غازي عنتاب|هاتاي|مرسين|أضنة|أورفا|أديامان", raw_t, re.I) and not cities:
                continue
            card = a.find_parent(["section", "article"]) or a.find_parent("div")
            card_txt = card.get_text(" ", strip=True) if card else ""
            if re.search(r"\b202[0-5]\b", raw_t + " " + card_txt[:200]):
                continue
            fld = tx.field_from_text(raw_t)
            jobs.append(Job(
                title=raw_t[:120],
                source="sened",
                post_url="https://sened.ngo/ar/jobs",
                posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                employer="منظمة سند (Sened)",
                cities=cities or ["إدلب", "حلب"],
                education=tx.education_from_text(raw_t) or tx.education_from_title(raw_t) or "bachelor",
                education_from="stated",
                field=fld if fld != "other" else "ngo",
                kind="formal",
                official=False,
                country="sy",
                sector="ngo",
                apply_url=href,
                details_url="https://sened.ngo/ar/jobs",
                apply_types=["form", "site"],
                confidence=0.9,
                tags=["منظمات إنسانية", "سند"],
                raw=raw_t,
            ))
            if len(jobs) >= 60:
                break
    except Exception as e:
        log.warning("Sened scrape failed: %s", e)
    return jobs


def scrape_bahar(client: httpx.Client) -> list[Job]:
    """Scrape direct vacancies from Bahar Organization careers page."""
    jobs: list[Job] = []
    seen: set[str] = set()
    try:
        r = client.get("https://bahar.ngo/careers", timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/careers/" not in href or href.rstrip("/").endswith("/careers"):
                continue
            full_u = urljoin("https://bahar.ngo", href)
            if full_u in seen:
                continue
            seen.add(full_u)
            card = a.find_parent(["div", "article", "li"])
            card_txt = card.get_text(" | ", strip=True) if card else ""
            slug_t = href.rstrip("/").split("/")[-1].replace("-", " ")
            title = ""
            if card:
                h = card.find(["h1", "h2", "h3", "h4", "strong"])
                if h:
                    title = h.get_text(" ", strip=True)
            if not title or len(title) < 4 or "details" in title.lower():
                title = slug_t
            if len(title) < 3 or "\ufffd" in title or not re.search(r"[\u0621-\u064Aa-zA-Z]{3,}", title):
                continue
            cities = tx.cities_from_text(card_txt + " " + title) or ["إدلب", "حلب"]
            fld = tx.field_from_text(title)
            jobs.append(Job(
                title=title[:120],
                source="bahar",
                post_url=full_u,
                posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                employer="منظمة بهار (Bahar)",
                cities=cities,
                education=tx.education_from_text(title) or tx.education_from_title(title) or "bachelor",
                education_from="stated",
                field=fld if fld != "other" else "ngo",
                kind="formal",
                official=False,
                country="sy",
                sector="ngo",
                apply_url=full_u,
                details_url=full_u,
                apply_types=["site"],
                confidence=0.9,
                tags=["منظمات إنسانية", "بهار"],
                raw=card_txt[:500] or title,
            ))
    except Exception as e:
        log.warning("Bahar scrape failed: %s", e)
    return jobs


def scrape_ngossyria(client: httpx.Client) -> list[Job]:
    """Scrape recent UN & INGO vacancies across pages 1-19 of NGOsSyria.com."""
    jobs: list[Job] = []
    seen: set[str] = set()
    for page in range(1, 20):
        url = "https://ngossyria.com/" if page == 1 else f"https://ngossyria.com/?page={page}"
        try:
            r = client.get(url, timeout=20)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            new_on_page = 0
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if "/jobs/" not in href:
                    continue
                title = a.get_text(" ", strip=True)
                if not title or len(title) < 4 or "view & apply" in title.lower():
                    continue
                if "\ufffd" in title or not re.search(r"[\u0621-\u064Aa-zA-Z]{3,}", title):
                    continue
                link = urljoin("https://ngossyria.com", href)
                if link in seen:
                    continue
                seen.add(link)
                new_on_page += 1
                cities = tx.cities_from_text(title)
                fld = tx.field_from_text(title)
                jobs.append(Job(
                    title=title[:120],
                    source="ngossyria",
                    post_url=link,
                    posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer="",
                    cities=cities,
                    education=tx.guess_education(title)[0],
                    education_from=tx.guess_education(title)[1],
                    field=fld if fld != "other" else "ngo",
                    kind="formal",
                    official=False,
                    country="sy",
                    sector="ngo",
                    apply_url=link,
                    details_url=link,
                    apply_types=["site"],
                    confidence=0.92,
                    tags=["الأمم المتحدة", "منظمات دولية"],
                    raw=title,
                ))
            if new_on_page == 0:
                break
        except Exception as e:
            log.warning("NGOsSyria page %s failed: %s", page, e)
            break
    return jobs


def scrape_syria_un(client: httpx.Client) -> list[Job]:
    """Scrape active UN agency vacancies published on the UN Syria official portal."""
    jobs: list[Job] = []
    seen: set[str] = set()
    for page_url in ("https://syria.un.org/ar/jobs", "https://syria.un.org/en/jobs"):
        try:
            r = client.get(page_url, timeout=20)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = da.strip_tracking(a["href"].strip())
                if not href or not re.search(r"jobs\.unicef\.org/.+/job/|inspira\.un\.org|jobs\.undp\.org|careers\.un\.org/.+jobdetail", href, re.I):
                    continue
                if href in seen:
                    continue
                seen.add(href)
                title = a.get_text(" ", strip=True)
                if not title or len(title) < 6:
                    continue
                emp = "منظمة اليونيسف (UNICEF)" if "unicef.org" in href.lower() else "الأمم المتحدة في سوريا (UN Syria)"
                cities = tx.cities_from_text(title)
                fld = tx.field_from_text(title)
                jobs.append(Job(
                    title=title[:120],
                    source="un_syria",
                    post_url=page_url,
                    posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer=emp,
                    cities=cities,
                    education=tx.education_from_text(title) or tx.education_from_title(title) or "bachelor",
                    education_from="stated",
                    field=fld if fld != "other" else "ngo",
                    kind="formal",
                    official=False,
                    country="sy",
                    sector="ngo",
                    apply_url=href,
                    details_url=page_url,
                    apply_types=["site"],
                    confidence=0.95,
                    tags=["الأمم المتحدة", "UN Syria"],
                    raw=title,
                ))
        except Exception as e:
            log.warning("UN Syria scrape %s failed: %s", page_url, e)
    return jobs


_UNJOBNET_ID_RE = re.compile(r"/jobs/detail/.+-(\d+)(?:[/?#]|$)")
_TENDER_NOTICE_RE = re.compile(r"\b(?:RFP|RFQ|ITB|EOI|IC-\d+)\b|استدراج\s+عروض|مناقصة", re.I)
_SEEKER_AD_RE = re.compile(r"^\s*(?:أنا\s+|مغتربة\s+|طالبة\s+جامعية\s+|أبحث\s+عن\s+(?:عمل|عقد\s+عمل|شركاء))", re.M)


def _extract_ld_job_posting(soup: BeautifulSoup) -> dict | None:
    """Return the first Schema.org JobPosting dict embedded in HTML."""
    for sc in soup.find_all("script", type="application/ld+json"):
        raw = sc.string or sc.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for obj in items:
            if isinstance(obj, dict) and obj.get("@type") == "JobPosting" and obj.get("title"):
                return obj
    return None


def scrape_unjobnet_country(
    client: httpx.Client,
    slug: str = "syria",
    country: str = "sy",
    source: str = "unjobnet_sy",
    max_pages: int = 6,
    max_details: int = 120,
) -> list[Job]:
    """Scrape UNjobnet country listings via JobPosting JSON-LD and /apply/<id> redirect verification."""
    base = "https://www.unjobnet.org"
    detail_urls: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for page_no in range(1, max_pages + 1):
        page_url = f"{base}/countries/{slug}" + (f"?page={page_no}" if page_no > 1 else "")
        try:
            r = client.get(page_url, timeout=20)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            found_on_page = 0
            for a in soup.select("a[href*='/jobs/detail/']"):
                href = urljoin(base, a["href"].strip())
                m = _UNJOBNET_ID_RE.search(href)
                if not m or m.group(1) in seen_ids:
                    continue
                seen_ids.add(m.group(1))
                detail_urls.append((href, m.group(1)))
                found_on_page += 1
            if found_on_page == 0:
                break
        except Exception as e:
            log.warning("UNjobnet (%s) list %s failed: %s", slug, page_url, e)
            break

    today_str = datetime.now(timezone.utc).date().isoformat()
    formal_cutoff = (datetime.now(timezone.utc) - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    targets = detail_urls[:max_details]

    def _parse_detail(pair: tuple[str, str], http_c: httpx.Client) -> Job | None:
        detail_url, job_id = pair
        try:
            rd = http_c.get(detail_url, timeout=20)
            if rd.status_code != 200:
                return None
            sd = BeautifulSoup(rd.text, "html.parser")
            ld = _extract_ld_job_posting(sd)
            if not ld:
                return None
            title = html.unescape(str(ld.get("title") or "")).strip()
            if not title or _TENDER_NOTICE_RE.search(title):
                return None

            desc_html = html.unescape(str(ld.get("description") or ""))
            desc_soup = BeautifulSoup(desc_html, "html.parser")
            desc_txt = desc_soup.get_text("\n", strip=True)
            if spam.is_spam(f"{title}\n{desc_txt[:500]}"):
                return None
            if country == "tr" and spam.is_tr_citizenship_only(f"{title}\n{desc_txt[:800]}"):
                return None

            posted_raw = str(ld.get("datePosted") or "").strip()
            deadline_raw = str(ld.get("validThrough") or "").strip()
            posted_at = posted_raw if len(posted_raw) >= 10 else None
            deadline = deadline_raw[:10] if len(deadline_raw) >= 10 and re.match(r"\d{4}-\d{2}-\d{2}", deadline_raw) else None
            if deadline and deadline < today_str:
                return None
            if not deadline and posted_at and posted_at[:10] < formal_cutoff:
                return None

            org_obj = ld.get("hiringOrganization") or {}
            employer = html.unescape(str(org_obj.get("name") or "")).strip() if isinstance(org_obj, dict) else ""

            loc_parts: list[str] = []
            loc_obj = ld.get("jobLocation")
            locs = loc_obj if isinstance(loc_obj, list) else ([loc_obj] if isinstance(loc_obj, dict) else [])
            for loc in locs:
                if not isinstance(loc, dict):
                    continue
                addr = loc.get("address") or {}
                if isinstance(addr, dict):
                    for k in ("addressLocality", "addressRegion", "addressCountry"):
                        if addr.get(k):
                            loc_parts.append(str(addr[k]))
            loc_hay = " ".join(loc_parts) + " " + title + " " + desc_txt[:400]
            cities = (
                tx.tr_cities_from_text(loc_hay) or ["عدة ولايات في تركيا"]
                if country == "tr"
                else tx.cities_from_text(loc_hay) or ["عدة محافظات"]
            )

            emails = [e for e in tx.emails(desc_txt) if da._good_email(e)]
            for mail_a in desc_soup.select("a[href^='mailto:']"):
                cand = mail_a["href"][7:].split("?")[0].strip()
                if da._good_email(cand) and cand not in emails:
                    emails.append(cand)
            phones = tx.phones_tr(desc_txt) if country == "tr" else tx.phones(desc_txt)
            gov_links = da.extract_gov_links(desc_txt)
            direct_apply = str(gov_links["best_apply_url"]) if gov_links["best_apply_url"] else f"{base}/apply/{job_id}"

            edu = tx.education_from_text(desc_txt) or tx.education_from_title(title) or "bachelor"
            fld = tx.field_from_text(title, desc_txt[:600])
            if fld == "other":
                fld = "ngo"
            sub = computer_subfield(title, desc_txt[:400])
            if sub:
                fld = "computer"

            return Job(
                title=title[:120],
                source=source,
                post_url=detail_url,
                posted_at=posted_at,
                employer=employer or None,
                cities=cities,
                education=edu,
                education_from="stated" if tx.education_from_text(desc_txt) else "title",
                field=fld,
                subfield=sub,
                kind="formal",
                official=False,
                country=country,
                sector="ngo",
                apply_url=direct_apply,
                details_url=detail_url,
                email=emails[0] if emails else None,
                phones=phones,
                apply_types=tx.infer_apply_types(direct_apply, phones, False, emails[0] if emails else None),
                deadline=deadline,
                confidence=0.92,
                tags=["الأمم المتحدة", "منظمات دولية"] + (["تركيا"] if country == "tr" else []),
                raw=f"{title}\n{employer}\n{desc_txt[:1500]}".strip(),
            )
        except Exception as e:
            log.warning("UNjobnet detail %s failed: %s", detail_url, e)
            return None

    jobs: list[Job] = []
    if isinstance(client, httpx.Client) and len(targets) > 4:
        tl = threading.local()
        lock = threading.Lock()
        pool_clients: list[httpx.Client] = []

        def _worker(pair: tuple[str, str]) -> Job | None:
            c = getattr(tl, "client", None)
            if c is None:
                c = polite.Client(headers={"User-Agent": USER_AGENT}, timeout=18, follow_redirects=True)
                tl.client = c
                with lock:
                    pool_clients.append(c)
            return _parse_detail(pair, c)

        try:
            with ThreadPoolExecutor(max_workers=6) as pool:
                for j in pool.map(_worker, targets):
                    if j is not None:
                        jobs.append(j)
        finally:
            for c in pool_clients:
                c.close()
    else:
        for pair in targets:
            j = _parse_detail(pair, client)
            if j is not None:
                jobs.append(j)
    return jobs


def scrape_unjobnet_syria(client: httpx.Client) -> list[Job]:
    """Scrape UNjobnet Syria listings via shared JobPosting extractor."""
    return scrape_unjobnet_country(client, slug="syria", country="sy", source="unjobnet_sy", max_pages=6, max_details=120)


def scrape_unjobnet_turkey(client: httpx.Client) -> list[Job]:
    """Scrape UNjobnet Turkey listings via shared JobPosting extractor."""
    return scrape_unjobnet_country(client, slug="turkey", country="tr", source="unjobnet_tr", max_pages=6, max_details=120)


def scrape_shafak(client: httpx.Client) -> list[Job]:
    """Scrape active Syria NGO vacancies from Shafak Organization WP REST API (category 65)."""
    api_url = "https://shafak.org/wp-json/wp/v2/posts?categories=65&per_page=100"
    jobs: list[Job] = []
    seen: set[str] = set()
    today_str = datetime.now(timezone.utc).date().isoformat()
    try:
        r = client.get(api_url, timeout=20)
        if r.status_code != 200 or not r.text.lstrip().startswith("["):
            return []
        for it in r.json():
            posted = (it.get("date_gmt") or it.get("date") or "")[:19]
            posted_iso = (posted + "+00:00") if posted else None
            if not _is_recent_iso(posted_iso):
                continue
            link = (it.get("link") or "").strip()
            if not link or link in seen:
                continue
            seen.add(link)
            raw_t = html.unescape(re.sub(r"<[^>]+>", " ", (it.get("title") or {}).get("rendered") or "")).strip()
            if not raw_t or _TENDER_NOTICE_RE.search(raw_t) or re.search(r"متطوع|تطوع|volunteer", raw_t, re.I):
                continue
            content_html = (it.get("content") or {}).get("rendered") or ""
            content_html = re.sub(
                r"(https?://docs\.google\.com/forms/d/[A-Za-z0-9_-]+)/preview\b",
                r"\1/viewform",
                content_html,
            )
            plain = html.unescape(re.sub(r"<[^>]+>", " ", content_html))
            deadline = ex.parse_deadline(plain, posted_iso)
            if deadline and deadline < today_str:
                continue
            job = _make_wp_job(
                title=raw_t,
                source="shafak",
                link=link,
                posted_iso=posted_iso,
                employer="منظمة شفق الإنسانية (Shafak)",
                content_html=content_html,
                default_cities=["حلب", "إدلب"],
                default_field="ngo",
                tags=["منظمات إنسانية", "شفق"],
                deadline=deadline,
                sector="ngo",
            )
            if job and (job.apply_url != link or job.email or job.phones):
                jobs.append(job)
    except Exception as e:
        log.warning("Shafak scrape failed: %s", e)
    return jobs


def _parse_drc_date(raw: str) -> str | None:
    s = (raw or "").strip()
    if not s:
        return None
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def scrape_drc(client: httpx.Client, country: str = "sy") -> list[Job]:
    """Scrape active direct-apply vacancies from Danish Refugee Council (job.drc.ngo) for Syria or Turkey."""
    base = "https://job.drc.ngo"
    today_str = datetime.now(timezone.utc).date().isoformat()
    jobs: list[Job] = []
    try:
        r = client.get(f"{base}/jobs/", timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        matches: list[tuple[str, str, str | None, str | None]] = []
        seen: set[str] = set()
        for art in soup.select("article.jobList__item"):
            ctry = (art.get("data-country") or "").strip().lower()
            if country == "sy":
                if "syria" not in ctry:
                    continue
            else:
                if not any(k in ctry for k in ("turkey", "turkiye", "türkiye")):
                    continue
            title = html.unescape((art.get("data-title") or "").strip())
            if not title or _TENDER_NOTICE_RE.search(title) or re.search(r"\b(?:volunteer|intern(?:ship)?)\b", title, re.I):
                continue
            dl = _parse_drc_date(art.get("data-deadline") or "")
            if dl and dl < today_str:
                continue
            pub_d = _parse_drc_date(art.get("data-published") or "")
            posted_iso = (pub_d + "T09:00:00+00:00") if pub_d else datetime.now(timezone.utc).isoformat(timespec="seconds")
            a = art.find("a", href=True)
            if not a:
                continue
            detail_url = urljoin(base, a["href"].strip())
            if detail_url in seen:
                continue
            seen.add(detail_url)
            matches.append((title, detail_url, posted_iso, dl))

        for title, detail_url, posted_iso, dl in matches:
            try:
                rd = client.get(detail_url, timeout=18)
                if rd.status_code != 200:
                    continue
                ds = BeautifulSoup(rd.text, "html.parser")
                body_txt = ds.get_text("\n", strip=True)
                if country == "tr" and spam.is_tr_citizenship_only(f"{title}\n{body_txt[:1000]}"):
                    continue
                apply_u = None
                for a in ds.find_all("a", href=True):
                    href = da.strip_tracking(a["href"].strip())
                    if href and ("hr-manager.net" in href.lower() or da.is_direct_form_or_ats(href)):
                        apply_u = href
                        break
                if not apply_u:
                    continue
                cities = (
                    tx.tr_cities_from_text(f"{title} {body_txt[:600]}") or ["عدة ولايات في تركيا"]
                    if country == "tr"
                    else tx.cities_from_text(f"{title} {body_txt[:600]}")
                )
                fld = tx.field_from_text(title, body_txt[:400])
                sub = computer_subfield(title, body_txt[:400])
                if sub or fld == "computer":
                    fld, sub = "computer", sub or "DT"
                elif fld == "other":
                    fld = "ngo"
                jobs.append(Job(
                    title=title[:120],
                    source="drc",
                    post_url=detail_url,
                    posted_at=posted_iso,
                    employer="المجلس الدنماركي للاجئين (DRC)",
                    cities=cities,
                    education=tx.education_from_text(body_txt[:1200]) or tx.education_from_title(title) or "bachelor",
                    education_from="stated",
                    field=fld,
                    subfield=sub,
                    kind="formal",
                    official=False,
                    country=country,
                    sector="ngo",
                    apply_url=apply_u,
                    details_url=detail_url,
                    deadline=dl,
                    apply_types=["form", "site"],
                    confidence=0.95,
                    tags=["منظمات دولية", "DRC"] + (["تركيا"] if country == "tr" else []),
                    raw=f"{title}\n{body_txt[:1200]}",
                ))
            except Exception as e:
                log.debug("DRC detail %s failed: %s", detail_url, e)
    except Exception as e:
        log.warning("DRC (%s) scrape failed: %s", country, e)
    return jobs


def scrape_acted(client: httpx.Client, country: str = "sy") -> list[Job]:
    """Scrape active direct-apply vacancies from ACTED official vacancies board."""
    slugs = ("syria",) if country == "sy" else ("turkey", "turkiye")
    jobs: list[Job] = []
    seen: set[str] = set()
    today_str = datetime.now(timezone.utc).date().isoformat()
    for slug in slugs:
        list_url = f"https://www.acted.org/en/get-involved/join-us/vacancies/?tax-country[]={slug}"
        try:
            r = client.get(list_url, timeout=20)
            if r.status_code != 200:
                continue
            detail_urls = sorted(set(re.findall(r"https://www\.acted\.org/en/jobs/[a-z0-9-]+/", r.text)))
            for du in detail_urls:
                if du in seen:
                    continue
                seen.add(du)
                try:
                    rd = client.get(du, timeout=18)
                    if rd.status_code != 200:
                        continue
                    ds = BeautifulSoup(rd.text, "html.parser")
                    h1 = ds.select_one("h1")
                    title = html.unescape(h1.get_text(" ", strip=True)) if h1 else du.rstrip("/").split("/")[-1].replace("-", " ").title()
                    if not title or len(title) < 4 or re.search(r"\b(?:volunteer|intern(?:ship)?)\b", title, re.I):
                        continue
                    body_txt = _extract_clean_html_text(rd.text)
                    if country == "tr" and spam.is_tr_citizenship_only(f"{title}\n{body_txt[:800]}"):
                        continue
                    dl = ex.parse_deadline(body_txt)
                    if dl and dl < today_str:
                        continue
                    apply_u = du.rstrip("/") + "/#form"
                    cities = (
                        tx.tr_cities_from_text(f"{title} {body_txt[:500]}") or ["عدة ولايات في تركيا"]
                        if country == "tr"
                        else tx.cities_from_text(f"{title} {body_txt[:500]}")
                    )
                    fld = tx.field_from_text(title, body_txt[:400])
                    sub = computer_subfield(title, body_txt[:400])
                    if sub or fld == "computer":
                        fld, sub = "computer", sub or "DT"
                    elif fld == "other":
                        fld = "ngo"
                    jobs.append(Job(
                        title=title[:120],
                        source="acted",
                        post_url=du,
                        posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        employer="منظمة أكتيد الدولية (ACTED)",
                        cities=cities,
                        education=tx.education_from_text(body_txt[:1000]) or tx.education_from_title(title) or "bachelor",
                        education_from="stated",
                        field=fld,
                        subfield=sub,
                        kind="formal",
                        official=False,
                        country=country,
                        sector="ngo",
                        apply_url=apply_u,
                        details_url=du,
                        deadline=dl,
                        apply_types=["form", "site"],
                        confidence=0.93,
                        tags=["منظمات دولية", "ACTED"] + (["تركيا"] if country == "tr" else []),
                        raw=f"{title}\n{body_txt[:1200]}",
                    ))
                except Exception as e:
                    log.debug("ACTED detail %s failed: %s", du, e)
        except Exception as e:
            log.warning("ACTED (%s) scrape failed: %s", slug, e)
    return jobs


def scrape_wfp(client: httpx.Client, country: str = "sy") -> list[Job]:
    """Scrape active World Food Programme (WFP) official Workday openings strictly inside Syria or Turkey."""
    api_url = "https://wd3.myworkdaysite.com/wday/cxs/wfp/job_openings/jobs"
    base_apply = "https://wd3.myworkdaysite.com/recruiting/wfp/job_openings"
    kw = "Syria" if country == "sy" else "Turkiye"
    jobs: list[Job] = []
    try:
        r = client.post(
            api_url,
            json={"limit": 40, "offset": 0, "searchText": kw},
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/json", "Accept": "application/json"},
            timeout=18,
        )
        if r.status_code != 200:
            return []
        for it in (r.json().get("jobPostings") or []):
            title = html.unescape(str(it.get("title") or "")).strip()
            ext_path = str(it.get("externalPath") or "").strip()
            loc_txt = str(it.get("locationsText") or "").strip()
            if not title or not ext_path:
                continue
            if re.search(r"\b(?:volunteer|intern(?:ship)?)\b", title, re.I):
                continue
            low_loc = loc_txt.lower()
            if country == "sy":
                if "syria" not in low_loc and not tx.cities_from_text(loc_txt):
                    continue
                cities = tx.cities_from_text(f"{loc_txt} {title}")
            else:
                if not any(k in low_loc for k in ("turkiye", "türkiye", "turkey")) and not tx.tr_cities_from_text(loc_txt):
                    continue
                if spam.is_tr_citizenship_only(f"{title} {loc_txt}"):
                    continue
                cities = tx.tr_cities_from_text(f"{loc_txt} {title}") or ["أنقرة"]
            apply_u = base_apply + ext_path
            fld = tx.field_from_text(title, loc_txt)
            sub = computer_subfield(title)
            if sub or fld == "computer":
                fld, sub = "computer", sub or "DT"
            elif fld == "other":
                fld = "ngo"
            jobs.append(Job(
                title=title[:120],
                source="wfp",
                post_url=apply_u,
                posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                employer="برنامج الأغذية العالمي (WFP)",
                cities=cities,
                education=tx.education_from_title(title) or "bachelor",
                education_from="title",
                field=fld,
                subfield=sub,
                kind="formal",
                official=False,
                country=country,
                sector="ngo",
                apply_url=apply_u,
                details_url=apply_u,
                apply_types=["form", "site"],
                confidence=0.95,
                tags=["الأمم المتحدة", "WFP"] + (["تركيا"] if country == "tr" else []),
                raw=f"{title}\n{loc_txt}",
            ))
    except Exception as e:
        log.warning("WFP (%s) scrape failed: %s", country, e)
    return jobs


_IMPACTPOOL_DL_RE = re.compile(
    r"(?:Application\s+deadline|Closing\s+date)\s*:\s*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
    re.I,
)


def _parse_impactpool_deadline(text: str) -> str | None:
    m = _IMPACTPOOL_DL_RE.search(text or "")
    if not m:
        return None
    val = m.group(1).replace(",", "").strip()
    for fmt in ("%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(val, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def scrape_impactpool_country(
    client: httpx.Client,
    country_param: str = "Syria",
    country: str = "sy",
    source: str = "impactpool_sy",
    max_details: int = 80,
) -> list[Job]:
    """Scrape active UN/INGO vacancies via Impactpool and resolve /apply HTTP 301 straight to the official ATS."""
    base = "https://www.impactpool.org"
    search_url = f"{base}/search?countries%5B%5D={country_param}"
    job_paths: list[str] = []
    seen_ids: set[str] = set()
    try:
        r = client.get(search_url, timeout=20)
        if r.status_code != 200:
            return []
        for path in re.findall(r'href="(/jobs/(\d+))"', r.text):
            full_path, jid = path
            if jid not in seen_ids:
                seen_ids.add(jid)
                job_paths.append(full_path)
    except Exception as e:
        log.warning("Impactpool (%s) list failed: %s", country_param, e)
        return []

    today_str = datetime.now(timezone.utc).date().isoformat()
    targets = job_paths[:max_details]

    def _fetch_one(jpath: str, http_c: httpx.Client) -> Job | None:
        detail_url = base + jpath
        try:
            # 1. Resolve /apply 301 redirect straight to official UN/INGO ATS without login
            ra = http_c.get(detail_url + "/apply", timeout=15, follow_redirects=False)
            raw_loc = (ra.headers.get("location") or "").strip() if ra.status_code in (301, 302, 303, 307, 308) else ""
            if not raw_loc:
                return None
            apply_u = da.strip_tracking(urljoin(base, raw_loc))
            if not apply_u or "impactpool.org" in da._host(apply_u) or "app.unv.org" in apply_u.lower():
                return None
            if da.is_disallowed_offline_url(apply_u) or da.is_strict_portal_wrapper(apply_u):
                return None

            # 2. Parse detail page metadata (title, org, city, deadline, description)
            rd = http_c.get(detail_url, timeout=18)
            if rd.status_code != 200:
                return None
            ds = BeautifulSoup(rd.text, "html.parser")
            main = ds.select_one("main") or ds
            lines = [ln.strip() for ln in main.get_text("\n", strip=True).splitlines() if ln.strip()]
            h1 = ds.select_one("h1")
            title = html.unescape(h1.get_text(" ", strip=True)) if h1 else (lines[0] if lines else "")
            title = re.sub(r"(?<=[A-Za-z0-9])Remote$", "", title).strip()
            if not title or len(title) < 3 or _TENDER_NOTICE_RE.search(title):
                return None
            if re.search(r"\b(?:volunteer|unv|intern(?:ship)?)\b", title, re.I):
                return None

            employer = ""
            city_line = ""
            if lines:
                idx = 0
                for i, ln in enumerate(lines[:5]):
                    if ln == title:
                        idx = i
                        break
                if idx + 1 < len(lines) and len(lines[idx + 1]) <= 90:
                    employer = lines[idx + 1]
                if idx + 2 < len(lines) and len(lines[idx + 2]) <= 60:
                    city_line = lines[idx + 2]
            if re.search(r"\b(?:unv|united nations volunteers)\b", employer, re.I):
                return None

            body_txt = re.sub(r"(?<=[A-Za-z0-9])Remote\b", "", "\n".join(lines[:60]))
            if spam.is_spam(f"{title}\n{body_txt[:500]}"):
                return None
            if country == "tr" and spam.is_tr_citizenship_only(f"{title}\n{body_txt[:1200]}"):
                return None

            deadline = _parse_impactpool_deadline(body_txt)
            if deadline and deadline < today_str:
                return None

            loc_hay = f"{city_line} {title} {body_txt[:500]}"
            if country == "tr":
                tr_cs = tx.tr_cities_from_text(loc_hay)
                if not tr_cs and not re.search(r"\b(?:turkey|turkiye|türkiye|تركيا)\b", loc_hay, re.I):
                    return None
                cities = tr_cs or ["عدة ولايات في تركيا"]
            else:
                sy_cs = tx.cities_from_text(loc_hay)
                if not sy_cs and not re.search(r"\b(?:syria|سوريا)\b", loc_hay, re.I):
                    return None
                cities = sy_cs or ["عدة محافظات"]
            fld = tx.field_from_text(title, body_txt[:600])
            sub = computer_subfield(title, body_txt[:400])
            if sub or fld == "computer":
                fld, sub = "computer", sub or "DT"
            elif fld == "other":
                fld = "ngo"

            return Job(
                title=title[:120],
                source=source,
                post_url=detail_url,
                posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                employer=employer[:100] if employer else None,
                cities=cities,
                education=tx.education_from_text(body_txt) or tx.education_from_title(title) or "bachelor",
                education_from="stated",
                field=fld,
                subfield=sub,
                kind="formal",
                official=False,
                country=country,
                sector="ngo",
                apply_url=apply_u,
                details_url=detail_url,
                deadline=deadline,
                apply_types=["form", "site"],
                confidence=0.93,
                tags=["الأمم المتحدة", "منظمات دولية"] + (["تركيا"] if country == "tr" else []),
                raw=f"{title}\n{employer}\n{body_txt[:1400]}".strip(),
            )
        except Exception as e:
            log.debug("Impactpool detail %s failed: %s", detail_url, e)
            return None

    jobs: list[Job] = []
    if isinstance(client, httpx.Client) and len(targets) > 4:
        tl = threading.local()
        lock = threading.Lock()
        pool_clients: list[httpx.Client] = []

        def _worker(jpath: str) -> Job | None:
            c = getattr(tl, "client", None)
            if c is None:
                c = polite.Client(headers={"User-Agent": USER_AGENT}, timeout=18, follow_redirects=True)
                tl.client = c
                with lock:
                    pool_clients.append(c)
            return _fetch_one(jpath, c)

        try:
            with ThreadPoolExecutor(max_workers=6) as pool:
                for j in pool.map(_worker, targets):
                    if j is not None:
                        jobs.append(j)
        finally:
            for c in pool_clients:
                c.close()
    else:
        for jpath in targets:
            j = _fetch_one(jpath, client)
            if j is not None:
                jobs.append(j)
    return jobs


def scrape_impactpool_syria(client: httpx.Client) -> list[Job]:
    """Scrape active Syria UN/INGO jobs via Impactpool direct ATS redirects."""
    return scrape_impactpool_country(client, country_param="Syria", country="sy", source="impactpool_sy", max_details=80)


def scrape_impactpool_turkey(client: httpx.Client) -> list[Job]:
    """Scrape active Turkey UN/INGO jobs via Impactpool direct ATS redirects."""
    return scrape_impactpool_country(client, country_param="Turkey", country="tr", source="impactpool_tr", max_details=80)


def scrape_syria_jobs_com(client: httpx.Client) -> list[Job]:
    """Scrape active employer vacancies from syria-jobs.com vacancy category RSS feed."""
    feed_base = "https://syria-jobs.com/category/%d9%88%d8%b8%d9%8a%d9%81%d8%a9-%d8%b4%d8%a7%d8%ba%d8%b1%d8%a9-%d9%88%d9%81%d8%b1%d8%b5-%d8%b9%d9%85%d9%84/feed/"
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
        "Referer": "https://www.google.com/",
    }
    today_str = datetime.now(timezone.utc).date().isoformat()
    formal_cutoff = (datetime.now(timezone.utc) - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    jobs: list[Job] = []
    seen_links: set[str] = set()

    for paged in (1, 2):
        url = feed_base if paged == 1 else f"{feed_base}?paged={paged}"
        try:
            r = client.get(url, headers=headers, timeout=20)
            if r.status_code != 200 or "<item>" not in r.text:
                break
            root = ET.fromstring(r.text)
            items = root.findall(".//item")
            if not items:
                break
            recent_on_page = 0
            for it in items:
                title = html.unescape((it.findtext("title") or "").strip())
                link = da.strip_tracking(it.findtext("link") or "")
                pub_raw = (it.findtext("pubDate") or "").strip()
                if not title or not link or link in seen_links:
                    continue
                seen_links.add(link)

                posted_at = None
                if pub_raw:
                    try:
                        dt = parsedate_to_datetime(pub_raw)
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        posted_at = dt.astimezone(timezone.utc).isoformat()
                    except Exception:
                        posted_at = None
                if posted_at and posted_at[:10] < formal_cutoff:
                    continue
                recent_on_page += 1

                body_html = it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or it.findtext("description") or ""
                soup = BeautifulSoup(body_html, "html.parser")
                lines = [ln.strip() for ln in soup.get_text("\n", strip=True).splitlines() if ln.strip()]
                txt = "\n".join(lines)
                if not txt or _SEEKER_AD_RE.search(txt) or spam.is_spam(f"{title}\n{txt[:500]}"):
                    continue
                if ex._ABROAD.search(ex.F(txt)) and not tx.cities_from_text(txt):
                    continue

                deadline = ex.parse_deadline(txt, posted_at)
                if deadline and deadline < today_str:
                    continue

                # Extract phones (href tel: + body text), emails, and non-portal direct apply links
                phones = tx.phones(txt)
                emails = [e for e in tx.emails(txt) if da._good_email(e)]
                ext_links: list[str] = []
                for a in soup.find_all("a", href=True):
                    href = da.clean_url(a["href"])
                    if not href:
                        continue
                    low = href.lower()
                    if low.startswith("tel:"):
                        for p in tx.phones(href[4:]):
                            if p not in phones:
                                phones.append(p)
                    elif low.startswith("mailto:"):
                        cand = href[7:].split("?")[0].strip()
                        if da._good_email(cand) and cand not in emails:
                            emails.append(cand)
                    elif href.startswith(("http://", "https://")) and "syria-jobs.com" not in da._host(href):
                        for p in da.extract_phone_from_wa(href, country="sy"):
                            if p not in phones:
                                phones.append(p)
                        if not da.is_disallowed_offline_url(href) and not da.is_strict_portal_wrapper(href):
                            ext_links.append(href)

                phones = sorted(set(phones))
                gov_links = da.extract_gov_links(txt, extra_links=ext_links)
                ext_links.sort(key=lambda u: 0 if da.is_direct_form_or_ats(u) else 1)
                apply_url = str(gov_links["best_apply_url"]) if gov_links["best_apply_url"] else (ext_links[0] if ext_links else None)
                if not (apply_url or phones or emails):
                    continue

                # Extract employer & city cleanly from structured labels in body
                emp_m = None
                if len(lines) >= 2 and any("الجن" in ln or "طريقة التقدي" in ln for ln in lines[2:5]):
                    cand_emp = lines[1]
                    if (
                        3 <= len(cand_emp) <= 80
                        and not re.match(r"^(?:الجنـ?س|طريقة\s+التقديم|مقر\s+المؤسسة|تفاصيل|المؤهلات)", cand_emp)
                        and "syria-jobs" not in cand_emp.lower()
                    ):
                        emp_m = cand_emp
                city_m = re.search(r"مقر\s+المؤسس[ةه]\s*[:：]\s*([^\n]+)", txt)
                city_hint = city_m.group(1) if city_m else ""
                cities = tx.cities_from_text(city_hint) or tx.cities_from_text(txt[:300]) or ["عدة محافظات"]
                gender = "female" if re.search(r"الجنـ?س\s*[:：]\s*أنثى", txt) else ("male" if re.search(r"الجنـ?س\s*[:：]\s*ذكر", txt) else None)
                edu = tx.education_from_text(txt) or tx.education_from_title(title) or "none"
                fld = tx.field_from_text(title, txt[:500])
                sub = computer_subfield(title, txt[:300])
                if sub or fld == "computer":
                    fld, sub = "computer", sub or "DT"

                jobs.append(Job(
                    title=ex.normalize_title_display(title)[:120],
                    source="syria_jobs",
                    post_url=link,
                    posted_at=posted_at,
                    employer=emp_m,
                    cities=cities,
                    education=edu,
                    education_from="stated" if tx.education_from_text(txt) else "unknown",
                    field=fld,
                    subfield=sub,
                    kind="formal" if (emails or apply_url or deadline) else "quick",
                    official=False,
                    country="sy",
                    sector=tx.infer_sector(False, fld, emp_m, txt),
                    apply_url=apply_url,
                    details_url=link,
                    phones=phones,
                    whatsapp=tx.whatsapp_only(txt) and bool(phones),
                    email=emails[0] if emails else None,
                    apply_types=tx.infer_apply_types(apply_url, phones, bool(phones and tx.whatsapp_only(txt)), emails[0] if emails else None),
                    deadline=deadline,
                    gender=gender,
                    confidence=0.85,
                    raw=txt[:1600],
                ))
            if recent_on_page == 0:
                break
        except Exception as e:
            log.warning("SyriaJobs RSS %s failed: %s", url, e)
            break
    return jobs


def _parse_powerholding_date(raw: str) -> str | None:
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return None
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat() + "T09:00:00+00:00"
        except ValueError:
            continue
    return None


def scrape_powerholding_sy(client: httpx.Client, max_pages: int = 10) -> list[Job]:
    """Scrape active private-sector Syria jobs from Power International Holding SuccessFactors board."""
    base = "https://careers.powerholding-intl.com"
    formal_cutoff = (datetime.now(timezone.utc) - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    jobs: list[Job] = []
    seen: set[str] = set()

    for page in range(max_pages):
        url = f"{base}/search/?q=Syria&sortColumn=referencedate&sortDirection=desc&startrow={page * 25}"
        try:
            r = client.get(url, headers={"User-Agent": USER_AGENT}, timeout=20)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            rows = soup.select("tr.data-row")
            if not rows:
                break
            recent_on_page = 0
            for row in rows:
                a = row.select_one("a.jobTitle-link[href]")
                if not a:
                    continue
                job_url = da.strip_tracking(urljoin(base, a["href"].strip()))
                if not job_url or job_url in seen:
                    continue
                loc_el = row.select_one("span.jobLocation")
                loc_txt = re.sub(r"\s+", " ", loc_el.get_text(" ", strip=True)) if loc_el else ""
                if "syria" not in loc_txt.lower() and ", sy" not in loc_txt.lower():
                    continue
                dt_el = row.select_one("span.jobDate")
                posted_at = _parse_powerholding_date(dt_el.get_text(" ", strip=True) if dt_el else "")
                if posted_at and posted_at[:10] < formal_cutoff:
                    continue
                recent_on_page += 1
                raw_t = html.unescape(a.get_text(" ", strip=True))
                clean_t = ex.normalize_title_display(raw_t, keep_matlob=True).strip()
                if not clean_t or len(clean_t) < 3 or _TENDER_NOTICE_RE.search(clean_t):
                    continue
                if re.search(r"\b(?:volunteer|intern(?:ship)?)\b", clean_t, re.I):
                    continue
                seen.add(job_url)

                cities = tx.cities_from_text(f"{clean_t} {loc_txt}") or ["عدة محافظات"]
                fld = tx.field_from_text(clean_t, loc_txt)
                sub = computer_subfield(clean_t, loc_txt)
                if sub or fld == "computer":
                    fld, sub = "computer", sub or "DT"
                edu, edu_from = tx.guess_education(clean_t)

                jobs.append(Job(
                    title=clean_t[:120],
                    source="powerholding",
                    post_url=job_url,
                    posted_at=posted_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer="Power International Holding",
                    cities=cities,
                    education=edu,
                    education_from=edu_from,
                    field=fld,
                    subfield=sub,
                    kind="formal",
                    official=False,
                    country="sy",
                    sector="private",
                    apply_url=job_url,
                    details_url=job_url,
                    apply_types=["site", "form"],
                    confidence=0.92,
                    tags=["شركات كبرى", "قطاع خاص"],
                    raw=f"{clean_t}\n{loc_txt}",
                ))
            if recent_on_page == 0:
                break
        except Exception as e:
            log.warning("PowerHolding Syria page %s failed: %s", page, e)
            break
    return jobs


_JOBSYRIA_NET_EN_AGE_RE = re.compile(
    r"(\d+)\s+(seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago",
    re.I,
)
_JOBSYRIA_NET_AR_AGE_RE = re.compile(
    r"منذ\s+(?:(\d+)\s*)?(ثاني[ةه]|دقيق[ةه]|دقائق|ساع[ةه]|ساعات|يوم|يومين|أيام|ايام|أسبوع|اسبوع|أسبوعين|أسابيع|شهر|شهرين|أشهر|سنة)",
)
_JOBSYRIA_NET_SHARE_RE = re.compile(r"openShareModal\(\s*['\"]([^'\"]+)['\"]\s*\)")
_JOBSYRIA_NET_GENERIC_EMP_RE = re.compile(r"^(?:شركة|صالة|مكتب|مركز|محل|معمل|مؤسسة|ورشة)$")
_JOBSYRIA_NET_WEAK_TITLE_RE = re.compile(
    r"^(?:لشرك[ةه]\s+|أشخاص\s+يصنعون|مركز\s+\S+\s+يفتح|كفاء[ةه]\s+(?:مميز|مبدع)|لدي[هة]\s+خبر[ةه]|معلم$)"
)
_JOBSYRIA_NET_META_H2_RE = re.compile(r"اكثر\s+من|أكثر\s+من|شواغر\s+متعددة|فرص\s+عمل")


def _parse_jobsyria_net_posted_at(text: str, now_dt: datetime) -> str | None:
    s = text or ""
    m = _JOBSYRIA_NET_EN_AGE_RE.search(s)
    if m:
        n = int(m.group(1))
        unit = m.group(2).lower()
        if unit.startswith("sec"):
            delta = timedelta(seconds=n)
        elif unit.startswith("min"):
            delta = timedelta(minutes=n)
        elif unit.startswith("hour"):
            delta = timedelta(hours=n)
        elif unit.startswith("day"):
            delta = timedelta(days=n)
        elif unit.startswith("week"):
            delta = timedelta(days=n * 7)
        elif unit.startswith("month"):
            delta = timedelta(days=n * 30)
        else:
            delta = timedelta(days=n * 365)
        return (now_dt - delta).isoformat(timespec="seconds")

    am = _JOBSYRIA_NET_AR_AGE_RE.search(s)
    if am:
        num = int(am.group(1)) if am.group(1) else 1
        unit = am.group(2)
        if unit in ("يومين", "أسبوعين", "شهرين") and not am.group(1):
            num = 2
        if "ثان" in unit:
            delta = timedelta(seconds=num)
        elif "دق" in unit:
            delta = timedelta(minutes=num)
        elif "ساع" in unit:
            delta = timedelta(hours=num)
        elif "يوم" in unit or "أيام" in unit or "ايام" in unit:
            delta = timedelta(days=num)
        elif "سب" in unit:
            delta = timedelta(days=num * 7)
        elif "شهر" in unit or "أشهر" in unit:
            delta = timedelta(days=num * 30)
        else:
            delta = timedelta(days=num * 365)
        return (now_dt - delta).isoformat(timespec="seconds")
    return None


def scrape_jobsyria_net(client: httpx.Client, max_pages: int = 20) -> list[Job]:
    """Scrape active Syria private-sector jobs from jobsyria.net keeping only direct phone/email/form paths."""
    base = "https://jobsyria.net"
    now_dt = datetime.now(timezone.utc)
    formal_cutoff = (now_dt - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    jobs: list[Job] = []
    seen_cards: set[str] = set()

    for page in range(1, max_pages + 1):
        url = f"{base}/?page={page}"
        try:
            r = client.get(url, headers={"User-Agent": USER_AGENT}, timeout=20)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            cards = soup.select("article.work-card")
            if not cards:
                break

            recent_on_page = 0
            for idx, card in enumerate(cards):
                share_url = ""
                btn = card.select_one("button[onclick*='openShareModal']")
                if btn:
                    sm = _JOBSYRIA_NET_SHARE_RE.search(btn.get("onclick") or "")
                    if sm:
                        share_url = da.strip_tracking(urljoin(base, sm.group(1).strip()))
                if not share_url:
                    title_a = card.select_one("a[href*='/وظائف/'], a[href*='%D9%88%D8%B8%D8%A7%D8%A6%D9%81']")
                    if title_a:
                        share_url = da.strip_tracking(urljoin(base, title_a["href"].strip()))
                if not share_url:
                    share_url = f"{base}/?page={page}#card-{idx}"
                if share_url in seen_cards:
                    continue
                seen_cards.add(share_url)

                card_meta_txt = card.get_text("\n", strip=True)
                posted_at = _parse_jobsyria_net_posted_at(card_meta_txt, now_dt) or now_dt.isoformat(timespec="seconds")
                if posted_at[:10] < formal_cutoff:
                    continue
                recent_on_page += 1

                full_el = card.select_one(".work-description-full") or card.select_one("p.work-description-text")
                body_txt = (full_el.get_text("\n", strip=True) if full_el else (card.get("data-search") or "")).strip()
                if not body_txt:
                    continue

                badge_city: list[str] = []
                card_emp: str | None = None
                for meta_p in card.select("p.new-style-data"):
                    line_t = meta_p.get_text(" ", strip=True)
                    if "المحافظة:" in line_t or "مكان العمل:" in line_t:
                        for c_found in tx.cities_from_text(line_t):
                            if c_found not in badge_city:
                                badge_city.append(c_found)
                    elif "الجهة المعنية:" in line_t:
                        b_tag = meta_p.find("b")
                        cand_e = (b_tag.get_text(" ", strip=True) if b_tag else line_t.split(":", 1)[-1]).strip()
                        if 3 <= len(cand_e) <= 80 and not _JOBSYRIA_NET_GENERIC_EMP_RE.match(cand_e):
                            card_emp = cand_e
                if not badge_city:
                    for sp in card.select("span"):
                        sp_t = sp.get_text(" ", strip=True)
                        if len(sp_t) <= 30:
                            cs = tx.cities_from_text(sp_t)
                            if cs:
                                badge_city.extend(c for c in cs if c not in badge_city)

                tel_phones: list[str] = []
                emails: list[str] = []
                ext_links: list[str] = []
                for a in card.find_all("a", href=True):
                    href = da.clean_url(a["href"])
                    if not href:
                        continue
                    low = href.lower()
                    if low.startswith("tel:"):
                        for p in tx.phones(href[4:]):
                            if p not in tel_phones:
                                tel_phones.append(p)
                    elif low.startswith("mailto:"):
                        em = href[7:].split("?")[0].strip()
                        if da._good_email(em) and em not in emails:
                            emails.append(em)
                    elif href.startswith(("http://", "https://")) and "jobsyria.net" not in da._host(href):
                        for p in da.extract_phone_from_wa(href, country="sy"):
                            if p not in tel_phones:
                                tel_phones.append(p)
                        if not da.is_disallowed_offline_url(href) and not da.is_strict_portal_wrapper(href):
                            ext_links.append(href)

                h2 = card.select_one("h2")
                h2_t = ex.normalize_title_display(h2.get_text(" ", strip=True), keep_matlob=True).strip() if h2 else ""
                extracted = ex.extract(
                    body_txt,
                    "jobsyria_net",
                    share_url,
                    posted_at,
                    "quick",
                    ext_links,
                    country="sy",
                    sector="private",
                )
                if not extracted:
                    if h2_t and not _JOBSYRIA_NET_META_H2_RE.search(h2_t):
                        extracted = ex.extract(
                            f"{h2_t}\n{body_txt}",
                            "jobsyria_net",
                            share_url,
                            posted_at,
                            "quick",
                            ext_links,
                            country="sy",
                            sector="private",
                        )
                elif (
                    len(extracted) == 1
                    and len(h2_t) >= 3
                    and not _JOBSYRIA_NET_META_H2_RE.search(h2_t)
                    and ex._good_title(h2_t)
                    and _JOBSYRIA_NET_WEAK_TITLE_RE.search(extracted[0].title)
                ):
                    extracted[0].title = h2_t[:120]
                    fld = tx.field_from_text(extracted[0].title, body_txt[:300])
                    sub = computer_subfield(extracted[0].title, body_txt[:300])
                    if sub or fld == "computer":
                        extracted[0].field, extracted[0].subfield = "computer", sub or "DT"
                    else:
                        extracted[0].field = fld
                    if extracted[0].education_from in ("title", "unknown"):
                        new_edu = tx.education_from_text(body_txt) or tx.education_from_title(h2_t)
                        if new_edu:
                            extracted[0].education = new_edu

                for j in extracted:
                    if j.spam:
                        continue
                    if not j.cities and badge_city:
                        j.cities = list(badge_city)
                    if not j.employer and card_emp:
                        j.employer = card_emp
                    for p in tel_phones:
                        if p not in j.phones:
                            j.phones.append(p)
                    for em in emails:
                        if not j.email:
                            j.email = em
                    if j.apply_url and (
                        "jobsyria.net" in da._host(j.apply_url)
                        or da.is_strict_portal_wrapper(j.apply_url)
                        or da.is_disallowed_offline_url(j.apply_url)
                    ):
                        j.apply_url = None
                    if not j.apply_url and ext_links:
                        j.apply_url = ext_links[0]
                    if not (j.phones or j.email or j.apply_url):
                        continue
                    j.details_url = share_url
                    j.apply_types = tx.infer_apply_types(j.apply_url, j.phones, j.whatsapp, j.email)
                    jobs.append(j)
            if recent_on_page == 0:
                break
        except Exception as e:
            log.warning("JobSyria.net page %s failed: %s", page, e)
            break
    return jobs


# ---------------------------------------------------------------- Syrian Corporates & Private Universities
def scrape_careers_page_hcd(client: httpx.Client, max_pages: int = 3) -> list[Job]:
    """Scrape active corporate, pharma, engineering, and HR openings from HCD Syria on careers-page.com."""
    base_url = "https://www.careers-page.com/platform-human-capital-development"
    jobs: list[Job] = []
    seen: set[str] = set()
    entries: list[tuple[str, str, str]] = []
    for page in range(1, max_pages + 1):
        list_url = base_url if page == 1 else f"{base_url}?page={page}"
        try:
            r = client.get(list_url, timeout=18)
            if r.status_code != 200:
                break
            unwrapped_html = re.sub(r"</?template[^>]*>", "", r.text, flags=re.I)
            soup = BeautifulSoup(unwrapped_html, "html.parser")
            found_on_page = 0
            for li in soup.select("li.media"):
                a = li.find("a", href=True)
                if not a or "/platform-human-capital-development/job/" not in a["href"]:
                    continue
                job_u = da.strip_tracking(urljoin("https://www.careers-page.com", a["href"].strip()))
                if not job_u or job_u in seen:
                    continue
                h5 = li.select_one("h5, h4")
                title = html.unescape(h5.get_text(" ", strip=True) if h5 else a.get_text(" ", strip=True)).strip()
                if not title or len(title) < 2:
                    continue
                seen.add(job_u)
                found_on_page += 1
                meta_txt = html.unescape(li.get_text(" | ", strip=True))
                entries.append((title, job_u, meta_txt))
            if found_on_page == 0:
                break
        except Exception as e:
            log.warning("HCD careers-page %s failed: %s", page, e)
            break

    for title, job_u, meta_txt in entries:
        body_txt = meta_txt
        try:
            dr = client.get(job_u, timeout=14)
            if dr.status_code == 200 and not da._CLOSED_PAGE_RE.search(dr.text):
                body_txt = _extract_clean_html_text(dr.text) or meta_txt
        except Exception:
            pass
        clean_t = ex.normalize_title_display(title, keep_matlob=True)
        if not clean_t or not ex._good_title(clean_t):
            clean_t = title.strip()
        cities = tx.cities_from_text(f"{clean_t} {body_txt[:1200]}") or ["دمشق"]
        fld = tx.field_from_text(clean_t, body_txt[:500])
        sub = computer_subfield(clean_t, body_txt[:400])
        if sub or fld == "computer":
            fld = "computer"
            sub = sub or "DT"
        elif fld == "other":
            fld = "business"
        edu, edu_from = tx.guess_education(clean_t, body_txt[:1500])
        tasks, skills = ex._extract_tasks_and_skills(body_txt[:2000])
        jobs.append(Job(
            title=clean_t[:120],
            source="hcd_syria",
            post_url=job_u,
            posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            employer="منصة تنمية رأس المال البشري (HCD Syria)",
            cities=cities,
            education=edu,
            education_from=edu_from,
            field=fld,
            subfield=sub,
            kind="formal",
            official=False,
            country="sy",
            sector="private",
            apply_url=job_u,
            details_url=job_u,
            apply_types=["site", "form"],
            tasks=tasks,
            skills=skills,
            confidence=0.94,
            tags=["شركات سورية", "توظيف مباشر"],
            raw=f"{clean_t}\n{body_txt[:1500]}".strip(),
        ))
    return jobs


def scrape_beeorder_sy(client: httpx.Client) -> list[Job]:
    """Scrape active openings across Damascus, Aleppo, Lattakia & Tartous from BeeOrder Syria."""
    url = "https://careers.beeorder.com/jobs"
    jobs: list[Job] = []
    seen: set[str] = set()
    try:
        r = client.get(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html, */*"}, timeout=18)
        if r.status_code != 200:
            return []
        html_text = (r.json().get("html") or "") if r.text.lstrip().startswith("{") else r.text
        soup = BeautifulSoup(html_text, "html.parser")
        for card in soup.select("article.job-card, .job-card"):
            h2 = card.find(["h2", "h3"])
            a = card.find("a", href=True)
            if not h2 or not a:
                continue
            title = html.unescape(h2.get_text(" ", strip=True)).strip()
            job_u = da.strip_tracking(urljoin(url, a["href"].strip()))
            if not title or not job_u or job_u in seen:
                continue
            seen.add(job_u)
            card_txt = html.unescape(card.get_text(" | ", strip=True))
            cities = tx.cities_from_text(f"{title} {card_txt}") or ["دمشق"]
            fld = tx.field_from_text(title, card_txt)
            sub = computer_subfield(title, card_txt)
            if sub or fld == "computer":
                fld = "computer"
                sub = sub or "DT"
            elif fld == "other":
                fld = "sales"
            sh = "دوام جزئي" if "دوام جزئي" in card_txt else "دوام كامل"
            jobs.append(Job(
                title=title[:120],
                source="beeorder",
                post_url=job_u,
                posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                employer="شركة بي أوردر (BeeOrder)",
                cities=cities,
                education=tx.guess_education(title)[0],
                education_from=tx.guess_education(title)[1],
                field=fld,
                subfield=sub,
                kind="formal",
                official=False,
                country="sy",
                sector="private",
                apply_url=job_u,
                details_url=job_u,
                shift=sh,
                apply_types=["site", "form"],
                confidence=0.95,
                tags=["شركات تقنية", "BeeOrder"],
                raw=f"{title}\nشركة بي أوردر (BeeOrder)\n{card_txt}",
            ))
    except Exception as e:
        log.warning("BeeOrder scrape failed: %s", e)
    return jobs


def _parse_hkn_close_date(text: str) -> str | None:
    m = re.search(r"Closes\s+(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", text or "", re.I)
    if not m:
        return None
    val = m.group(1).strip()
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(val, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def scrape_hknsyria(client: httpx.Client) -> list[Job]:
    """Scrape active energy, engineering & logistics openings in Al-Hasakah from HKN Syria."""
    url = "https://hknsyria.com/Careers/Index"
    jobs: list[Job] = []
    seen: set[str] = set()
    today_str = datetime.now(timezone.utc).date().isoformat()
    try:
        r = client.get(url, timeout=18)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/Careers/Details/" not in href:
                continue
            job_u = da.strip_tracking(urljoin("https://hknsyria.com", href))
            if not job_u or job_u in seen:
                continue
            seen.add(job_u)
            parts = [p.strip() for p in html.unescape(a.get_text(" | ", strip=True)).split("|") if p.strip()]
            if not parts:
                continue
            title = parts[0]
            if len(title) < 3:
                continue
            card_txt = " | ".join(parts)
            deadline = _parse_hkn_close_date(card_txt)
            if deadline and deadline < today_str:
                continue
            cities = tx.cities_from_text(card_txt) or ["الحسكة"]
            fld = tx.field_from_text(title, card_txt)
            if fld == "other":
                fld = "engineering"
            jobs.append(Job(
                title=title[:120],
                source="hknsyria",
                post_url=job_u,
                posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                employer="شركة HKN Syria للطاقة",
                cities=cities,
                education=tx.guess_education(title, card_txt)[0],
                education_from=tx.guess_education(title, card_txt)[1],
                field=fld,
                kind="formal",
                official=False,
                country="sy",
                sector="private",
                apply_url=job_u,
                details_url=job_u,
                deadline=deadline,
                shift="دوام كامل",
                apply_types=["site", "form"],
                confidence=0.95,
                tags=["قطاع الطاقة", "هندسة", "الحسكة"],
                raw=f"{title}\nشركة HKN Syria\n{card_txt}",
            ))
    except Exception as e:
        log.warning("HKN Syria scrape failed: %s", e)
    return jobs


def _parse_ssf_detail(page_url: str, html_text: str, today_str: str) -> Job | None:
    """One vacancy of the Syrian sovereign fund's own portal, with the closing date the fund itself gives."""
    soup = BeautifulSoup(html_text, "html.parser")
    main = soup.find("main") or soup
    h1 = main.find("h1")
    title = re.sub(r"\s+", " ", h1.get_text(" ", strip=True)).strip() if h1 else ""
    # no «apply» button: the vacancy is closed, though its page is still there
    if len(title) < 3 or not main.find("a", href=re.compile(r"/Applications/Apply/\d+")):
        return None
    meta = [re.sub(r"\s+", " ", s.get_text(" ", strip=True)) for s in main.select(".jd-meta > span")]
    posted = main.select_one(".jd-meta time[datetime]")
    deadline = None
    for box in main.select(".jd-facts > div"):
        dt, when = box.find("dt"), box.find("time")
        if dt and when and "آخر موعد" in dt.get_text():
            deadline = (when.get("datetime") or "")[:10] or None
    if deadline and deadline < today_str:
        return None
    article = main.find("article") or main
    text = "\n".join(ln for ln in (re.sub(r"\s+", " ", x).strip() for x in article.get_text("\n").splitlines())
                     if ln and ln not in ("تقدّم الآن", "كل الوظائف"))
    posted_day = (posted.get("datetime") or "")[:10] if posted else ""
    edu, edu_from = tx.guess_education(title, text)
    return Job(
        title=title[:120],
        source="ssf_gov",
        post_url=page_url,
        posted_at=(posted_day or today_str) + "T09:00:00+00:00",
        employer="الصندوق السيادي السوري",
        cities=tx.cities_from_text(" ".join(meta[1:2])),
        education=edu,
        education_from=edu_from,
        field=tx.field_from_text(title, " ".join(meta[:1])),
        kind="formal",
        official=True,
        country="sy",
        sector="gov",
        apply_url=page_url,
        details_url=page_url,
        deadline=deadline,
        apply_types=["site", "form"],
        confidence=0.95,
        seen_open=today_str,
        raw=f"{title} — الصندوق السيادي السوري\n{' | '.join(meta)}\n{text[:1500]}",
    )


def scrape_ssf(client: httpx.Client, max_items: int = 80) -> list[Job]:
    """Open vacancies on recruitment.ssf.gov.sy, ten to a page as its «more» button loads them."""
    base, today_str = "https://recruitment.ssf.gov.sy", datetime.now(timezone.utc).date().isoformat()
    ids: list[str] = []
    while len(ids) < max_items:
        r = client.get(f"{base}/Jobs/LoadMore?skip={len(ids)}", headers={"X-Requested-With": "fetch"}, timeout=20)
        fresh = [i for i in dict.fromkeys(re.findall(r'data-job-id="(\d+)"', r.text)) if i not in ids] if r.status_code == 200 else []
        ids += fresh
        if len(fresh) < 10:
            break
    jobs = []
    for i in ids[:max_items]:
        page_url = f"{base}/Jobs/Details/{i}"
        try:
            r = client.get(page_url, timeout=20)
            job = _parse_ssf_detail(page_url, r.text, today_str) if r.status_code == 200 else None
        except httpx.HTTPError:
            continue
        if job:
            jobs.append(job)
    return jobs


def scrape_elffa_sy(client: httpx.Client) -> list[Job]:
    """Scrape software & digital media openings from Elffa tech portal."""
    url = "https://www.elffa.com/careers"
    jobs: list[Job] = []
    seen: set[str] = set()
    try:
        r = client.get(url, timeout=18)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        role_urls: list[str] = []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/careers/" in href and not href.rstrip("/").endswith("/careers"):
                full_u = da.strip_tracking(urljoin("https://www.elffa.com", href))
                if full_u and full_u not in seen:
                    seen.add(full_u)
                    role_urls.append(full_u)
        for ru in role_urls:
            try:
                dr = client.get(ru, timeout=14)
                if dr.status_code != 200 or da._CLOSED_PAGE_RE.search(dr.text):
                    continue
                ds = BeautifulSoup(dr.text, "html.parser")
                h1 = ds.find("h1")
                title = html.unescape(h1.get_text(" ", strip=True)) if h1 else ru.rstrip("/").split("/")[-1].replace("-", " ").title()
                if not title or len(title) < 3:
                    continue
                body_txt = _extract_clean_html_text(dr.text)
                cities = tx.cities_from_text(body_txt) or ["دمشق"]
                fld = tx.field_from_text(title, body_txt[:400])
                sub = computer_subfield(title, body_txt[:400])
                if sub or fld == "computer":
                    fld = "computer"
                    sub = sub or "SE"
                tasks, skills = ex._extract_tasks_and_skills(body_txt[:2000])
                jobs.append(Job(
                    title=title[:120],
                    source="elffa",
                    post_url=ru,
                    posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer="شركة Elffa التقنية",
                    cities=cities,
                    education="bachelor",
                    education_from="title",
                    field=fld,
                    subfield=sub,
                    kind="formal",
                    official=False,
                    country="sy",
                    sector="private",
                    apply_url=ru,
                    details_url=ru,
                    apply_types=["site", "form"],
                    tasks=tasks,
                    skills=skills,
                    confidence=0.94,
                    tags=["شركات برمجية", "Elffa"],
                    raw=f"{title}\nشركة Elffa\n{body_txt[:1200]}",
                ))
            except Exception as de:
                log.debug("Elffa detail %s failed: %s", ru, de)
    except Exception as e:
        log.warning("Elffa scrape failed: %s", e)
    return jobs


def scrape_onecash_sy(client: httpx.Client) -> list[Job]:
    """Scrape active financial & accounting openings in Lattakia from OneCash Syria."""
    url = "https://onecash-latakia-production-2bb5.up.railway.app/careers"
    jobs: list[Job] = []
    seen: set[str] = set()
    today_str = datetime.now(timezone.utc).date().isoformat()
    try:
        r = client.get(url, timeout=15)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/careers/apply/" not in href:
                continue
            apply_u = da.strip_tracking(urljoin(url, href))
            if not apply_u or apply_u in seen:
                continue
            seen.add(apply_u)
            card_txt = html.unescape(a.get_text(" | ", strip=True))
            if "التقديم مغلق" in card_txt or "مغلقة حالياً" in card_txt:
                continue
            parts = [p.strip() for p in card_txt.split("|") if p.strip() and "قدّم الآن" not in p]
            title = parts[0] if parts else "محاسب — شركة ون كاش"
            m_dl = re.search(r"(\d{4}-\d{2}-\d{2})", card_txt)
            deadline = m_dl.group(1) if m_dl else None
            if deadline and deadline < today_str:
                continue
            cities = tx.cities_from_text(card_txt) or ["اللاذقية"]
            fld = tx.field_from_text(title, card_txt)
            if fld == "other":
                fld = "business"
            sh = "دوام جزئي" if "دوام جزئي" in card_txt else "دوام كامل"
            jobs.append(Job(
                title=title[:120],
                source="onecash",
                post_url=apply_u,
                posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                employer="شركة ون كاش للصرافة والحوالات المالية (OneCash)",
                cities=cities,
                education="bachelor",
                education_from="title",
                field=fld,
                kind="formal",
                official=False,
                country="sy",
                sector="private",
                apply_url=apply_u,
                details_url=url,
                deadline=deadline,
                shift=sh,
                apply_types=["site", "form"],
                confidence=0.95,
                tags=["مصارف وصرافة", "اللاذقية"],
                raw=f"{title}\nشركة ون كاش — اللاذقية\n{card_txt}",
            ))
    except Exception as e:
        log.warning("OneCash scrape failed: %s", e)
    return jobs


def scrape_syrian_private_universities(client: httpx.Client) -> list[Job]:
    """Scrape active academic & administrative recruitment portals of Syrian private universities (HPU Homs & AU Tartous)."""
    jobs: list[Job] = []
    seen: set[str] = set()

    # 1. Al-Hawash Private University (جامعة الحواش الخاصة — حمص)
    hpu_hub = "https://hpu.edu.sy/ar/%d9%88%d8%b8%d8%a7%d8%a6%d9%81-%d8%a3%d8%b9%d8%b6%d8%a7%d8%a1-%d9%87%d9%8a%d8%a6%d8%a9-%d8%aa%d8%b9%d9%84%d9%8a%d9%85%d9%8a%d8%a9-2026-2027/"
    try:
        r = client.get(hpu_hub, timeout=18)
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "html.parser")
            hpu_links: list[str] = []
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                txt = a.get_text(" ", strip=True)
                if ("قدّم" in txt or "قدم" in txt or "توظيف" in href) and "hpu.edu.sy/ar/" in href:
                    full_u = da.strip_tracking(href)
                    if full_u and full_u not in seen and full_u != hpu_hub:
                        seen.add(full_u)
                        hpu_links.append(full_u)
            for hu in hpu_links:
                try:
                    dr = client.get(hu, timeout=15)
                    if dr.status_code != 200 or "wpcf7" not in dr.text:
                        continue
                    ds = BeautifulSoup(dr.text, "html.parser")
                    h1 = ds.find("h1")
                    raw_t = html.unescape(h1.get_text(" ", strip=True)) if h1 else "توظيف أعضاء هيئة تعليمية وخريجين — جامعة الحواش الخاصة"
                    clean_t = re.sub(r"\s*2026(?:-2027)?\s*$", "", raw_t).strip()
                    edu = "phd" if "دكتوراه" in clean_t else "master" if "ماجستير" in clean_t else "bachelor"
                    jobs.append(Job(
                        title=clean_t[:120],
                        source="hpu_uni",
                        post_url=hu,
                        posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        employer="جامعة الحواش الخاصة (HPU)",
                        cities=["حمص"],
                        education=edu,
                        education_from="stated",
                        field="education",
                        kind="formal",
                        official=False,
                        country="sy",
                        sector="private",
                        apply_url=hu,
                        details_url=hu,
                        apply_types=["site", "form"],
                        confidence=0.95,
                        tags=["جامعات سورية", "تعليم عالي", "حمص"],
                        raw=f"{raw_t}\nجامعة الحواش الخاصة — حمص (وادي النضارة)",
                    ))
                except Exception as he:
                    log.debug("HPU detail %s failed: %s", hu, he)
    except Exception as e:
        log.warning("HPU university scrape failed: %s", e)

    # 2. Al-Andalus University for Medical Sciences (جامعة الأندلس الخاصة للعلوم الطبية — طرطوس)
    au_home = "https://au.edu.sy/home"
    try:
        r = client.get(au_home, timeout=18)
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if "/job/" not in href or "/en/job/" in href:
                    continue
                full_u = da.strip_tracking(urljoin("https://au.edu.sy", href))
                if not full_u or full_u in seen:
                    continue
                seen.add(full_u)
                label = html.unescape(a.get_text(" ", strip=True)).strip()
                if "الهيئة التعليمية" in label or "alhyy-altaalymy" in full_u:
                    title = "عضو هيئة تعليمية وتدريسية — جامعة الأندلس الخاصة للعلوم الطبية"
                    fld = "education"
                else:
                    title = "شواغر الكادر الإداري والفني — جامعة الأندلس الخاصة للعلوم الطبية"
                    fld = "business"
                jobs.append(Job(
                    title=title,
                    source="au_uni",
                    post_url=full_u,
                    posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    employer="جامعة الأندلس الخاصة للعلوم الطبية",
                    cities=["طرطوس"],
                    education="bachelor",
                    education_from="stated",
                    field=fld,
                    kind="formal",
                    official=False,
                    country="sy",
                    sector="private",
                    apply_url=full_u,
                    details_url=full_u,
                    apply_types=["site", "form"],
                    confidence=0.94,
                    tags=["جامعات سورية", "طرطوس"],
                    raw=f"{title}\nجامعة الأندلس الخاصة للعلوم الطبية — طرطوس (القدموس)",
                ))
    except Exception as e:
        log.warning("Al-Andalus University scrape failed: %s", e)

    return jobs



# ------------------------------------------------------------------ tawzeefportal.com
_TP_BASE = "https://tawzeefportal.com"


def _tp_embedded(html_text: str, key_prefix: str) -> list[dict]:
    """The page's own server-rendered data: every {"result": …} block whose cache key starts with key_prefix."""
    out: list[dict] = []
    for m in re.finditer(r'"(%s[^"]*)"\s*:\s*\{"result"' % re.escape(key_prefix), html_text):
        j = html_text.find('{"result"', m.start())
        depth = 0
        for k in range(j, len(html_text)):
            ch = html_text[k]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        out.append(json.loads(html_text[j:k + 1]).get("result") or {})
                    except ValueError:
                        pass
                    break
    return out


# Employers that post through the portal: each one's public page lists its ten newest jobs. The front page of the jobs
# list shows only twelve for everyone together (and its API is closed to robots), so most jobs are found on these pages.
_TP_COMPANIES = (34, 166, 23, 276, 57, 12, 94, 279, 93, 14, 364, 1, 399, 379, 101, 402, 367, 409, 365, 120, 404, 416, 21,
                 389, 15, 403, 17, 16, 351, 410, 392, 424, 385, 11, 372, 371, 169, 19, 100, 417, 360, 323, 18, 3)
_TP_QUICK_NEWEST, _TP_QUICK_OLDER = 40, 30  # job pages opened by a quick round
# Pages that gather the jobs of many employers: their name is not the employer's
_TP_GROUP_RE = re.compile(r"^(?:منظمات|شركات|خدمات التوظيف|منصة التوظيف|بوابة التوظيف|صلة للتوظيف|الهيئات والمؤسسات العامة)$")


def _tp_employer(company) -> str | None:
    name = re.sub(r"\s+", " ", str((company or {}).get("companyName") or "")).strip()
    name = re.sub(r"^وظائف\s+", "", name)
    return None if len(name) < 3 or _TP_GROUP_RE.match(name) else name[:100]


def _tp_list(client: httpx.Client, quick: bool) -> list[dict]:
    """Every open job found on the portal's public lists: all jobs, each employer's page, and (full) each category's."""
    r = client.get(f"{_TP_BASE}/jobs", timeout=25)
    if r.status_code != 200:
        return []
    found: dict[str, dict] = {}

    def take(page: str) -> None:
        for res in _tp_embedded(page, "LIST_JOBS/") + _tp_embedded(page, "PUBLIC_COMPANY_JOBS/"):
            for x in res.get("items") or []:
                if isinstance(x, dict) and x.get("slug"):
                    found.setdefault(str(x["slug"]), x)

    def visit(path: str) -> None:
        try:
            p = client.get(f"{_TP_BASE}{path}", timeout=25)
            if p.status_code == 200:
                take(p.text)
        except httpx.HTTPError as e:
            log.debug("tawzeefportal %s failed: %s", path, e)

    take(r.text)
    if not quick:
        for slug in dict.fromkeys(re.findall(r'"slug":"([a-z0-9-]+)","description":[^{}]{0,200}?"parentId":', r.text)):
            visit(f"/categories/{slug}")
    seen_co: set[int] = set()
    known = list(_TP_COMPANIES)
    while True:  # employers met on the way are visited too
        known += [c for x in found.values() if isinstance(c := (x.get("company") or {}).get("id"), int)]
        todo = [c for c in dict.fromkeys(known) if c not in seen_co]
        if not todo:
            break
        for c in todo:
            seen_co.add(c)
            visit(f"/companies/{c}")
    return list(found.values())


def scrape_tawzeefportal(client: httpx.Client, seen: set[str] | None = None, quick: bool = False,
                         stored: frozenset[str] | set[str] = frozenset()) -> list[Job]:
    """tawzeefportal.com: the open jobs on its public pages, then each job's own page for the apply link, email or
    phone. `quick`: the newest ones and a part of the others, so new postings are caught as they appear.
    `stored`: links of the job pages already in the database; a quick round opens the others first."""
    today_str = datetime.now(timezone.utc).date().isoformat()

    def number(it: dict) -> int:
        m = re.search(r"(\d+)$", str(it["slug"]))
        return int(m.group(1)) if m else 0

    # a job without a closing date may be a year old: only dated ones, or ones published lately
    recent = (datetime.now(timezone.utc) - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    items = [it for it in _tp_list(client, quick)
             if (it.get("expiresAt") and str(it["expiresAt"])[:10] >= today_str)
             or (not it.get("expiresAt") and str(it.get("publishedAt") or "9999")[:10] >= recent)]
    items.sort(key=number, reverse=True)
    if quick:
        if stored:  # a ministry can post three hundred at once: pages not in yet go first, not the same newest forty
            items.sort(key=lambda it: f"{_TP_BASE}/jobs/{it['slug']}" in stored)
        older = items[_TP_QUICK_NEWEST:]  # a different part of the others each hour, so all are read within a day
        parts = max(1, -(-len(older) // _TP_QUICK_OLDER))
        at = int(datetime.now(timezone.utc).timestamp() // 3600) % parts * _TP_QUICK_OLDER
        items = items[:_TP_QUICK_NEWEST] + older[at:at + _TP_QUICK_OLDER]
    jobs: list[Job] = []
    done: set[str] = set()
    for it in items:
        slug = str(it["slug"])
        if slug in done or (seen is not None and slug in seen):
            continue
        done.add(slug)
        url = f"{_TP_BASE}/jobs/{slug}"
        try:
            dr = client.get(url, timeout=25)
            if dr.status_code != 200:
                continue
            det = next(iter(_tp_embedded(dr.text, "JOB_DETAILS/")), None)
            if not det or not det.get("title"):
                continue
            title = ex.normalize_title_display(str(det["title"]), keep_matlob=True).strip()
            text_parts = [title]
            for k in ("description", "requirements", "benefits"):
                if det.get(k):
                    text_parts.append(BeautifulSoup(str(det[k]), "html.parser").get_text("\n", strip=True))
            state = (det.get("state") or {}).get("name") if isinstance(det.get("state"), dict) else None
            city = (det.get("city") or {}).get("name") if isinstance(det.get("city"), dict) else None
            if state:
                text_parts.append(f"مكان العمل: {state}{' - ' + city if city else ''}")
            if det.get("salaryText") and not det.get("hideSalary"):
                text_parts.append(f"الراتب: {det['salaryText']} {det.get('currencyText') or ''}")
            body = "\n".join(text_parts)
            apply_url = da.clean_url(str(det.get("applyUrl") or "")) or None
            if apply_url and (da.is_disallowed_offline_url(apply_url) or "tawzeefportal" in da._host(apply_url)):
                apply_url = None
            email = str(det.get("applyEmail") or "").strip() or None
            if email and not da._good_email(email):
                email = None
            phones = tx.phones(str(det.get("applyPhone") or ""))
            if not (apply_url or email or phones):
                continue  # applying only through an account on the portal: not a direct way
            posted = str(det.get("publishedAt") or it.get("publishedAt") or "").replace("Z", "+00:00")
            extracted = ex.extract(body, "tawzeefportal", url, posted or None, "formal",
                                   [apply_url] if apply_url else [], country="sy")
            if not extracted:
                continue
            j = extracted[0]
            if ex._good_title(title):
                j.title = title[:120]
            if state and state in tx.CITIES and not j.cities:
                j.cities = [state]
            j.apply_url = apply_url
            j.email = email
            j.phones = sorted(set(phones))
            j.whatsapp = bool(det.get("contactViaWhatsApp")) and bool(phones)
            exp = str(det.get("expiresAt") or "")[:10]
            if exp and (not j.deadline or exp < j.deadline):
                j.deadline = exp
            j.details_url = url
            if not j.employer:
                j.employer = _tp_employer(det.get("company"))
            j.apply_types = tx.infer_apply_types(j.apply_url, j.phones, j.whatsapp, j.email)
            if not j.spam:
                jobs.append(j)
        except Exception as e:
            log.debug("tawzeefportal %s failed: %s", url, e)
    return jobs


_FORSA_SITEMAP = "https://forsa-sy.com/sitemap-jobs.xml"
_FORSA_ID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/?$", re.I)


def ld_jobposting(html_text: str) -> dict | None:
    """The JobPosting block a job page carries for search engines (schema.org structured data)."""
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html_text, re.S):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                return it
    return None


def scrape_forsa_sy(client: httpx.Client, max_items: int = 600, seen: set[str] | None = None) -> list[Job]:
    """forsa-sy.com: Syrian jobs board. Its jobs sitemap lists every open job (Arabic + English URL each; ids are
    time-ordered, so the largest are the newest). People apply on the job page with a free Forsa account, so these
    jobs are marked «التقديم بحساب على الموقع»; a phone or email written in the ad is offered too."""
    today_str = datetime.now(timezone.utc).date().isoformat()
    r = client.get(_FORSA_SITEMAP, timeout=25)
    if r.status_code != 200:
        return []
    by_id: dict[str, str] = {}
    for loc in re.findall(r"<loc>\s*([^<\s]+)", r.text):
        m = _FORSA_ID_RE.search(loc)
        if m and "/jobs/" in loc and (m.group(1) not in by_id or "/ar/" in loc):
            by_id[m.group(1)] = loc
    jobs: list[Job] = []
    for jid in sorted(by_id, reverse=True)[:max_items]:
        url = by_id[jid]
        if seen is not None and url in seen:
            continue
        try:
            dr = client.get(url, timeout=25)
            if dr.status_code != 200:
                continue
            jp = ld_jobposting(dr.text)
            if not jp or not jp.get("title"):
                continue
            valid = str(jp.get("validThrough") or "")[:10]
            if valid and valid < today_str:
                continue
            title = ex.normalize_title_display(str(jp["title"]), keep_matlob=True).strip()
            org = jp.get("hiringOrganization") if isinstance(jp.get("hiringOrganization"), dict) else {}
            employer = (org.get("name") or "").strip() or None
            loc = jp.get("jobLocation") if isinstance(jp.get("jobLocation"), dict) else {}
            addr = (loc.get("address") if isinstance(loc, dict) else None) or {}
            place = " ".join(str(addr.get(k) or "") for k in ("addressRegion", "addressLocality") if addr.get(k) and addr.get(k) != "غير ذلك")
            # a jobs board: every page is a vacancy, so say so (short English ads otherwise read as «not a job post»)
            parts = [f"إعلان وظيفة شاغرة: {title}", BeautifulSoup(str(jp.get("description") or ""), "html.parser").get_text("\n", strip=True)]
            if place:
                parts.append(f"مكان العمل: {place}")
            if employer:
                parts.append(f"الجهة: {employer}")
            sal = jp.get("baseSalary")
            if isinstance(sal, dict) and isinstance(sal.get("value"), dict):
                v = sal["value"]
                lo, hi = v.get("minValue") or v.get("value"), v.get("maxValue")
                if lo:
                    parts.append(f"الراتب: {lo}{'-' + str(hi) if hi and hi != lo else ''} {sal.get('currency') or ''}")
            months = (jp.get("experienceRequirements") or {}).get("monthsOfExperience") if isinstance(jp.get("experienceRequirements"), dict) else None
            if months:
                parts.append(f"الخبرة: {max(1, round(int(months) / 12))} سنوات")
            body = "\n".join(p for p in parts if p)
            posted = str(jp.get("datePosted") or "").replace("Z", "+00:00") or None
            extracted = ex.extract(body, "forsa_sy", url, posted, "formal", [url], country="sy")
            if not extracted:
                continue
            j = extracted[0]
            if ex._good_title(title):
                j.title = title[:120]
            if employer and not j.employer:
                j.employer = employer
            for c in tx.cities_from_text(place):
                if c not in j.cities:
                    j.cities.append(c)
            j.apply_url = url
            j.details_url = url
            if valid and (not j.deadline or valid < j.deadline):
                j.deadline = valid
            j.apply_types = tx.infer_apply_types(j.apply_url, j.phones, j.whatsapp, j.email)
            if not j.spam:
                jobs.append(j)
        except Exception as e:
            log.debug("forsa-sy %s failed: %s", url, e)
    return jobs


# job.sy («SyriaJOB», since 2006): the big organisations' board. Every vacancy has a number that only goes up, so the
# newest are found by probing past the last known one; each page names the job, employer, city, field and dates, and
# its requirements are a PDF. People apply there with a free job.sy account.
_JOBSY_FLOOR = 52860
_JOBSY_VIEW = "https://www.job.sy/company/vacancy/view.php?id={}"
_JOBSY_CITY = {
    "damascus": "دمشق", "rural damascus": "ريف دمشق", "aleppo": "حلب", "homs": "حمص", "hamah": "حماة", "hama": "حماة",
    "lattakia": "اللاذقية", "latakia": "اللاذقية", "tartous": "طرطوس", "tartus": "طرطوس", "idleb": "إدلب", "idlib": "إدلب",
    "rakka": "الرقة", "raqqa": "الرقة", "der al zour": "دير الزور", "deir ez-zor": "دير الزور", "deir ezzor": "دير الزور",
    "hassakeh": "الحسكة", "hasakah": "الحسكة", "qamishli": "القامشلي", "daraa": "درعا", "sweida": "السويداء",
    "suwayda": "السويداء", "quneitra": "القنيطرة", "der alzour": "دير الزور", "deir alzour": "دير الزور",
    "deir ez zor": "دير الزور", "deir-ez-zor": "دير الزور", "al-hasakah": "الحسكة", "hasaka": "الحسكة", "hassake": "الحسكة",
    "al qamishli": "القامشلي", "qamishly": "القامشلي", "raqqah": "الرقة", "al-raqqa": "الرقة", "manbij": "منبج",
    "kobani": "عين العرب", "afrin": "عفرين", "azaz": "اعزاز", "tabqa": "الطبقة", "homs governorate": "حمص",
    "damascus countryside": "ريف دمشق", "rif dimashq": "ريف دمشق", "rif damascus": "ريف دمشق", "as-suwayda": "السويداء",
    "dara'a": "درعا", "dar'a": "درعا", "al-mayadin": "الميادين", "mayadin": "الميادين", "albukamal": "البوكمال",
}


def _jobsy_cell(page: str, caption: str) -> str | None:
    m = re.search(r"captionClass2'>\s*" + re.escape(caption) + r"\s*</div><div id='tableCell'[^>]*>(.*?)</div>", page, re.S)
    if not m:
        return None
    return html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).strip() or None


def _jobsy_date(raw: str | None) -> str | None:
    try:
        return datetime.strptime((raw or "").strip(), "%b %d, %Y").date().isoformat()
    except ValueError:
        return None


def _jobsy_page(client: httpx.Client, jid: int) -> str | None:
    r = client.get(_JOBSY_VIEW.format(jid), timeout=20)
    if r.status_code != 200 or "captionClass2'>" not in r.text:
        return None
    return r.text if _jobsy_cell(r.text, "Job Title") else None


def scrape_jobsy(client: httpx.Client, window: int = 260, floor: int = _JOBSY_FLOOR) -> list[Job]:
    """The newest job.sy vacancies: find the top number, then read the last `window` numbers (about ten days)."""
    top = floor
    probe = floor
    while probe < floor + 5000:  # step up in jumps while any of three neighbours exists
        if any(_jobsy_page(client, probe + d) for d in (0, 1, 2)):
            top = probe
            probe += 40
        else:
            break
    misses, jid = 0, top + 1
    while misses < 8:  # walk past the last jump to the very newest number
        if _jobsy_page(client, jid):
            top, misses = jid, 0
        else:
            misses += 1
        jid += 1
    today_str = datetime.now(timezone.utc).date().isoformat()
    jobs: list[Job] = []
    for jid in range(top, max(top - window, 0), -1):
        try:
            page = _jobsy_page(client, jid)
            if not page:
                continue
            country = (_jobsy_cell(page, "Country") or "").lower()
            if country and country != "syria":
                continue
            expiry = _jobsy_date(_jobsy_cell(page, "Expiry Date"))
            if expiry and expiry < today_str:
                continue
            title = ex.normalize_title_display(_jobsy_cell(page, "Job Title") or "", keep_matlob=True).strip(" -_.")
            title = re.sub(r"\s*-\s*Re-?announced\.?$|^\s*Re-?(?:advertised|announced)\s*[:\-–]\s*", "", title, flags=re.I).strip()
            if len(title) < 3:
                continue
            employer = _jobsy_cell(page, "To work for")
            city_en = (_jobsy_cell(page, "City") or "").strip()
            cities = [c for c in dict.fromkeys(_JOBSY_CITY.get(x.strip().lower()) for x in re.split(r"[/,&|]|\s+-\s+|\band\b", city_en)) if c] \
                or tx.cities_from_text(city_en) or tx.cities_from_text(title) \
                or (["عدة محافظات"] if re.search(r"several|multiple|all\s+governorates|various|syria", city_en, re.I) else [])
            city = "، ".join(cities)
            field_en = _jobsy_cell(page, "Field of Work") or ""
            jtype = _jobsy_cell(page, "Job Type") or ""
            about = _jobsy_cell(page, "About us") or ""
            posted = _jobsy_date(_jobsy_cell(page, "Posted On"))
            url = _JOBSY_VIEW.format(jid)
            pdf = re.search(r"href='\.\./\.\./file/download\.php\?path=([0-9A-Za-z_.-]+\.pdf)'", page)
            details = f"https://www.job.sy/file/download.php?path={pdf.group(1)}" if pdf else url
            body = "\n".join(p for p in (
                f"المسمى الوظيفي: {title}",
                f"الجهة: {employer}" if employer else "",
                f"مكان العمل: {city or city_en}" if (city or city_en) else "",
                f"مجال العمل: {field_en}" if field_en else "",
                f"نوع الدوام: {'دوام كامل' if 'full' in jtype.lower() else 'دوام جزئي' if 'part' in jtype.lower() else jtype}" if jtype else "",
                about[:600],
            ) if p)
            extracted = ex.extract(body, "jobsy", url, (posted + "T08:00:00+00:00") if posted else None, "formal", [url], country="sy")
            if not extracted:
                continue
            j = extracted[0]
            if ex._good_title(title):
                j.title = title[:120]
            if employer:
                j.employer = employer
            if cities:
                j.cities = cities
            j.apply_url = url
            j.details_url = details
            j.deadline = expiry or j.deadline
            j.sector = "ngo" if re.search(r"humanitarian|ngo|relief|aid|council|foundation|organization|unicef|wfp|msf|frontières|corps|international|world|iom|undp|unhcr|unfpa", f"{field_en} {employer}", re.I) else (j.sector or "private")
            if j.sector == "ngo" and (not j.field or j.field == "other"):
                j.field = "ngo"
            j.apply_types = tx.infer_apply_types(j.apply_url, j.phones, j.whatsapp, j.email)
            if "job.sy" not in " ".join(j.tags or []):
                j.tags = list(j.tags or []) + ["job.sy"]
            if not j.spam:
                jobs.append(j)
        except Exception as e:  # noqa: BLE001 — one page that fails to read is skipped
            log.debug("job.sy %s failed: %s", jid, e)
    return jobs


QUICK_NEW_LINKS = 150


def _newest_links_first(jobs: list[Job], cache: dict, limit: int = QUICK_NEW_LINKS) -> list[Job]:
    """A quick round opens at most `limit` links it hasn't opened before, the newest ads first; the others wait for the
    next round. The answers are remembered, so it catches up; opening them all at once took longer than a step may."""
    keep, asked = set(), set()
    for i, j in sorted(enumerate(jobs), key=lambda x: x[1].posted_at or "", reverse=True):
        key = (da.strip_tracking(j.apply_url or ""), getattr(j, "country", "sy") or "sy")
        known = not key[0] or key in cache or key in asked or da._host(key[0]) == "wa.me" or (
            da.is_direct_form_or_ats(key[0]) and not da.is_shortener(key[0]) and not da.is_wrapper_portal(key[0]))
        if not known:
            if len(asked) >= limit:
                continue
            asked.add(key)
        keep.add(i)
    return [j for i, j in enumerate(jobs) if i in keep]


def _warm_resolve_cache(jobs: list[Job], cache: dict, max_workers: int = 8) -> None:
    """Resolve pending wrapper/shortener URLs concurrently into cache for large batches."""
    today_str = datetime.now(timezone.utc).date().isoformat()
    formal_cutoff = (datetime.now(timezone.utc) - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
    pending: list[tuple[str, str]] = []
    seen_u: set[tuple[str, str]] = set()
    for j in jobs:
        if j.deadline and j.deadline < today_str:
            continue
        if not j.deadline and j.posted_at and j.posted_at[:10] < formal_cutoff:
            continue
        u = da.strip_tracking(j.apply_url or "")
        ctry = getattr(j, "country", "sy") or "sy"
        if not u or (u, ctry) in seen_u or (u, ctry) in cache:
            continue
        if da.is_disallowed_offline_url(u) or da._host(u) == "wa.me":
            continue
        if da.is_shortener(u) or da.is_wrapper_portal(u) or not da.is_direct_form_or_ats(u):
            seen_u.add((u, ctry))
            pending.append((u, ctry))
    if len(pending) <= 15:
        return
    tl = threading.local()
    lock = threading.Lock()
    clients: list[httpx.Client] = []

    def _worker(pair: tuple[str, str]) -> tuple[tuple[str, str], dict]:
        u, ctry = pair
        c = getattr(tl, "client", None)
        if c is None:
            c = polite.Client(headers={"User-Agent": USER_AGENT}, timeout=12, follow_redirects=True)
            tl.client = c
            with lock:
                clients.append(c)
        return pair, da._resolve_url_live(u, c, {}, country=ctry)

    try:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for pair, res in pool.map(_worker, pending):
                cache[pair] = res
    finally:
        for c in clients:
            c.close()


def fetch_all_web_portal_jobs(client: httpx.Client | None = None, cache: dict | None = None, quick: bool = False,
                              piece: tuple[int, int] = (1, 1), stored: frozenset[str] | set[str] = frozenset(),
                              moad_read: dict[str, str] | None = None) -> list[Job]:
    """Fetch all verified Syrian web portal jobs and unwrap every link to a direct apply path. `piece` (2, 4): only the
    second quarter of the sites. `moad_read`: when each government vacancy page was last read."""
    own = client is None
    client = client or polite.Client(headers={"User-Agent": USER_AGENT}, timeout=25, follow_redirects=True)
    cache = cache if cache is not None else {}
    all_jobs: list[Job] = []
    scrapers = (
        scrape_sema,
        scrape_ataa,
        scrape_ida,
        scrape_shafak,
        (lambda c: scrape_worklink(c, newest=90 if quick else None)),
        (lambda c: scrape_ngosquare(c, max_pages=5 if quick else 25)),
        scrape_sarc,
        scrape_jobsyria,
        scrape_nsjobs_web,
        (lambda c: scrape_forsa_sy(c, max_items=60 if quick else 600)),
        (lambda c: scrape_jobsy(c, window=60 if quick else 260)),
        # not in the same quarter as WorkLink, the other long one: a step has ten minutes
        (lambda c: scrape_tawzeefportal(c, quick=quick, stored=stored)),
        (lambda c: scrape_jobinsyria(c, max_items=25 if quick else 200)),
        scrape_srd,
        scrape_sened,
        scrape_bahar,
        scrape_ngossyria,
        scrape_syria_un,
        scrape_unjobnet_syria,
        scrape_drc,
        scrape_acted,
        scrape_wfp,
        scrape_impactpool_syria,
        scrape_syria_jobs_com,
        (lambda c: scrape_powerholding_sy(c, max_pages=2 if quick else 10)),
        (lambda c: scrape_jobsyria_net(c, max_pages=3 if quick else 20)),
        (lambda c: scrape_careers_page_hcd(c, max_pages=2 if quick else 3)),
        scrape_beeorder_sy,
        scrape_hknsyria,
        scrape_ssf,
        (lambda c: scrape_moad_portal(c, quick=quick, stored=stored, read=moad_read)),
        (lambda c: scrape_sy_jobsintr(c, quick=quick, stored=stored)),
        scrape_darmesek,
        (lambda c: scrape_gulfsands(c, quick=quick)),
        (lambda c: scrape_jobs_sy(c, quick=quick)),
        scrape_elffa_sy,
        scrape_onecash_sy,
        scrape_syrian_private_universities,
    )[piece[0] - 1::piece[1]]
    try:
        for fn in scrapers:
            try:
                all_jobs.extend(fn(client))
            except Exception as e:
                log.warning("%s failed: %s", fn.__name__, e)
        today_str = datetime.now(timezone.utc).date().isoformat()
        formal_cutoff = (datetime.now(timezone.utc) - timedelta(days=config.FORMAL_DAYS)).date().isoformat()
        all_jobs = [
            j for j in all_jobs
            if not (j.deadline and j.deadline < today_str)
            # an opening its own page still offers today isn't old, whatever day it was posted
            and not (not j.deadline and not j.seen_open and j.posted_at and j.posted_at[:10] < formal_cutoff)
        ]
        if quick:
            all_jobs = _newest_links_first(all_jobs, cache)
        if isinstance(client, httpx.Client):
            _warm_resolve_cache(all_jobs, cache)
        return [j for j in all_jobs if da.resolve_job_apply(j, client=client, cache=cache)]
    finally:
        if own:
            client.close()
