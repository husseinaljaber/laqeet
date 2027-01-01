"""Pages people land on from a search engine: «وظائف في حلب», «وظائف محاسبين في دمشق».

Everything on them is counted from the open jobs when the page is built. A page with only a few jobs still opens for
whoever has its link, but asks search engines to leave it out and is not in the sitemap: a near-empty page helps nobody.
"""
from __future__ import annotations

import html
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

from . import config, db, seo
from . import taxonomy as tx

SHOWN = 40      # jobs listed on one page; the board has the rest
MIN_CITY = 3    # fewer open jobs than this: not for search engines
MIN_ROLE = 5

# slug -> (name in the data, name on the page)
COUNTRIES = {"syria": ("sy", "سوريا"), "turkey": ("tr", "تركيا")}
_SY = {
    "damascus": "دمشق", "rural-damascus": "ريف دمشق", "aleppo": "حلب", "homs": "حمص", "hama": "حماة",
    "latakia": "اللاذقية", "tartus": "طرطوس", "idlib": "إدلب", "daraa": "درعا", "sweida": "السويداء",
    "quneitra": "القنيطرة", "deir-ezzor": "دير الزور", "hasakah": "الحسكة", "raqqa": "الرقة",
}
_TR = {
    "istanbul": "إسطنبول", "gaziantep": "غازي عنتاب", "mersin": "مرسين", "ankara": "أنقرة", "bursa": "بورصة",
    "hatay": "هاتاي (أنطاكيا)", "izmir": "إزمير", "konya": "قونيا", "sanliurfa": "شانلي أورفا", "adana": "أضنة",
    "kayseri": "قيصري", "kilis": "كليس", "trabzon": "طرابزون", "antalya": "أنطاليا", "kocaeli": "قوجه إيلي",
    "sakarya": "ساكاريا", "samsun": "سامسون",
}
CITY = {**{s: ("sy", n) for s, n in _SY.items()}, **{s: ("tr", n) for s, n in _TR.items()}}
CITY_SLUG = {name: slug for slug, (_, name) in CITY.items()}

# slug -> (label in api.POPULAR_ROLES, how the page says it). Headings use the singular in _ASKED, as people type it.
ROLES = {
    "accountant": ("محاسب", "محاسبين"), "sales": ("مبيعات", "مبيعات"),
    "customer-service": ("خدمة عملاء", "خدمة عملاء"), "engineer": ("مهندس", "مهندسين"),
    "teacher": ("تدريس", "مدرّسين"), "driver": ("سائق", "سائقين"),
    "secretary": ("سكرتيرة وإداري", "سكرتارية واستقبال"), "medical": ("طب وتمريض", "طب وتمريض"),
    "design": ("تصميم", "تصميم"), "programming": ("برمجة وتقنية", "برمجة وتقنية"),
    "restaurants": ("مطاعم وكافيهات", "مطاعم وكافيهات"), "factory": ("عمال إنتاج", "عمال إنتاج"),
    "marketing": ("تسويق وسوشال", "تسويق وسوشال ميديا"), "data-entry": ("مدخل بيانات", "إدخال بيانات"),
    "translator": ("ترجمة", "ترجمة"), "warehouse": ("مستودعات", "مستودعات"),
}
_ASKED = {"accountant": "محاسب", "engineer": "مهندس", "teacher": "مدرّس", "driver": "سائق", "translator": "مترجم"}
ROLE_SLUG = {lbl: slug for slug, (lbl, _) in ROLES.items()}


def place_of(slug: str) -> tuple[str, str, str | None] | None:
    """(country, name on the page, city as stored) for the first part of the address."""
    if slug in COUNTRIES:
        cc, name = COUNTRIES[slug]
        return cc, name, None
    if slug in CITY:
        cc, name = CITY[slug]
        return cc, name.split(" (")[0], name
    return None


def job_rows(rows, roles_of) -> list[dict]:
    """The few facts these pages need from each open job, so one light read serves all of them."""
    return [{
        "id": r["id"], "title": r["title"] or "", "cities": [c for c in (r["cities"] or "").split("|") if c],
        "employer": _employer(r["j_employer"]), "salary": r["j_salary"], "posted": (r["posted_at"] or "")[:10],
        "edu": r["education"], "exp": r["experience"], "roles": roles_of(r["title"] or ""),
    } for r in rows]


def _employer(name: str | None) -> str:
    name = (name or "").strip()
    return "" if name in db._PLACEHOLDER_EMP or name.lower() in db._PLACEHOLDER_EMP else name


def pick(jobs: list[dict], city: str | None, role: str | None = None) -> list[dict]:
    return [j for j in jobs if (not city or city in j["cities"]) and (not role or role in j["roles"])]


def counts(jobs: list[dict]) -> dict[str, int]:
    """Open jobs per address under one country: cities, roles in the country, and roles in each city."""
    out: Counter = Counter()
    for j in jobs:
        roles = [ROLE_SLUG[r] for r in j["roles"] if r in ROLE_SLUG]
        slugs = {CITY_SLUG[c] for c in j["cities"] if c in CITY_SLUG}
        for s in [*slugs, ""]:
            out[s] += 1
            for r in roles:
                out[f"{s}/{r}"] += 1
    return dict(out)


def paths(jobs: list[dict], country_slug: str) -> list[str]:
    """The addresses worth a search engine's time right now."""
    out = []
    for key, n in counts(jobs).items():
        slug, _, role = key.partition("/")
        if slug and CITY[slug][0] != COUNTRIES[country_slug][0]:
            continue
        if n >= (MIN_ROLE if role else MIN_CITY):
            out.append(f"/jobs/{slug or country_slug}" + (f"/{role}" if role else ""))
    return sorted(out)


def _ago(day: str, today: date) -> str:
    try:
        n = (today - date.fromisoformat(day)).days
    except ValueError:
        return ""
    if n <= 0:
        return "اليوم"
    return {1: "مبارح", 2: "قبل يومين"}.get(n) or (f"قبل {n} أيام" if n <= 10 else f"قبل {n} يوم")


def _jobs_word(n: int) -> str:
    """«فرصة وحدة», «فرصتين», «5 فرص», «388 فرصة»."""
    if n == 1:
        return "فرصة عمل وحدة"
    if n == 2:
        return "فرصتين عمل"
    return f"{n} فرص عمل" if 3 <= n % 100 <= 10 else f"{n} فرصة عمل"


def nav() -> str:
    links = (("/?view=jobs", "briefcase", "الوظائف"), ("/cv.html", "file-text", "سيرتي الذاتية"),
             ("/pulse.html", "bar-chart", "نبض السوق"), ("/scam.html", "shield-check", "رادار النصب"),
             ("/employer.html", "megaphone", "انشر وظيفة"))
    items = "".join(
        f'<a class="site-nav-link{" is-active" if i == 0 else ""}" href="{u}"><i data-ico="{ico}" data-ico-cls="ico-sm"></i>'
        f"<span>{t}</span></a>" for i, (u, ico, t) in enumerate(links))
    return f"""<nav class="site-nav" aria-label="التنقل الرئيسي">
  <div class="inner site-nav-inner">
    <a class="site-brand" href="/">
      <img class="site-brand-mark" src="/icons/icon.svg" alt="" width="36" height="36">
      <span class="site-brand-text">
        <span class="site-brand-name">{html.escape(config.SITE_NAME)}</span>
        <span class="site-brand-sub">سوريا وتركيا</span>
      </span>
    </a>
    <div class="site-nav-links">{items}</div>
    <div class="site-nav-actions">
      <button type="button" class="nav-icon-btn" data-theme-toggle aria-label="تبديل وضع الألوان">
        <span class="theme-ico"></span><span class="theme-lbl">الليلي</span>
      </button>
      <button type="button" class="nav-icon-btn nav-menu-btn" data-nav-menu-toggle aria-label="القائمة" aria-expanded="false">
        <i data-ico="menu"></i>
      </button>
    </div>
  </div>
</nav>"""


def _shell(base: str, path: str, title: str, desc: str, body: str, index: bool, ld: list[dict]) -> str:
    e = html.escape
    url = f"{base}{path}"
    return f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<meta name="theme-color" content="#0B1C16">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{e(config.SITE_NAME)}">
<meta property="og:locale" content="ar_AR">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{e(url)}">
<meta property="og:image" content="{e(base)}/icons/og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<link rel="canonical" href="{e(url)}">
{'' if index else '<meta name="robots" content="noindex,follow">'}
{''.join(seo.ld_script(x) for x in ld)}
<link rel="icon" href="/icons/icon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Alexandria:wght@700;800&family=IBM+Plex+Sans+Arabic:wght@400;700&display=swap">
<link rel="stylesheet" href="/app.css?v=76"><link rel="stylesheet" href="/page.css?v=76">
<script src="/ui.js?v=70"></script>
</head><body>
{nav()}
{body}
</body></html>"""


def _crumbs(base: str, trail: list[tuple[str, str]]) -> tuple[str, dict]:
    links = " <span aria-hidden=\"true\">‹</span> ".join(
        f'<a href="{u}">{html.escape(t)}</a>' if i < len(trail) - 1 else f'<span aria-current="page">{html.escape(t)}</span>'
        for i, (u, t) in enumerate(trail))
    ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": t, "item": f"{base}{u}"} for i, (u, t) in enumerate(trail, 1)]}
    return f'<nav class="crumbs" aria-label="مكانك بالموقع">{links}</nav>', ld


def _tiles(items: list[tuple[str, str, int]]) -> str:
    return '<ul class="place-links">' + "".join(
        f'<li><a href="{u}"><span>{html.escape(t)}</span><b>{n}</b></a></li>' for u, t, n in items) + "</ul>"


def _job_li(j: dict, today: date, in_city: str | None) -> str:
    e = html.escape
    where = "، ".join(j["cities"][:3]) if j["cities"] and j["cities"] != [in_city] else ""
    facts = " · ".join(e(x) for x in (j["employer"], where, tx.EDU_LABEL.get(j["edu"] or "", ""), _ago(j["posted"], today)) if x)
    pay = f'<span class="pay">{e(str(j["salary"]))}</span>' if j["salary"] else ""
    return f'<li><a href="/j/{j["id"]}"><h3>{e(j["title"])}</h3><p>{facts}</p>{pay}</a></li>'


def render(place_slug: str, role_slug: str | None, jobs: list[dict], base: str) -> str | None:
    """`jobs`: every open job of the country (job_rows). None when there is no such address."""
    place = place_of(place_slug)
    if not place or (role_slug and role_slug not in ROLES):
        return None
    cc, name, city = place
    country_slug = next(s for s, (c, _) in COUNTRIES.items() if c == cc)
    role_lbl, role_name = ROLES[role_slug] if role_slug else (None, None)
    found = pick(jobs, city, role_lbl)
    n, today = len(found), datetime.now(timezone.utc).date()
    week = (today - timedelta(days=7)).isoformat()
    n_week = sum(1 for j in found if j["posted"] >= week)
    n_pay = sum(1 for j in found if j["salary"])
    n_free = sum(1 for j in found if j["edu"] in ("none", "basic"))
    what = f"وظائف {_ASKED.get(role_slug, role_name)}" if role_name else "وظائف"
    path = f"/jobs/{place_slug}" + (f"/{role_slug}" if role_slug else "")
    head = f"{what} في {name}"
    title = (f"{head}: {_jobs_word(n)} مفتوحة | {config.SITE_NAME}" if n else f"{head} | {config.SITE_NAME}")
    top = [x for x, _ in Counter(j["employer"] for j in found if j["employer"]).most_common(6)]
    desc = (f"{_jobs_word(n)} مفتوحة{' لـ' + role_name if role_name else ''} في {name}"
            + (f"، منها {n_week} نزلت هالأسبوع" if n_week else "")
            + ". قدّم مباشرة وببلاش، والإعلانات المنتهية والمكررة منشيلها.") if n else \
        f"ما في إعلانات {'لـ' + role_name + ' ' if role_name else ''}مفتوحة هلّق في {name}. شوف أقرب فرص العمل على {config.SITE_NAME}."

    # the numbers stand right under it, so the line on the page doesn't say them again
    sub = "قدّم مباشرة وببلاش. الإعلانات المنتهية والمكررة منشيلها أول بأول." if n else desc

    trail = [("/jobs", "كل المدن"), (f"/jobs/{country_slug}", COUNTRIES[country_slug][1])]
    if city:
        trail.append((f"/jobs/{place_slug}", name))
    if role_slug:
        trail.append((path, role_name))
    crumbs, crumb_ld = _crumbs(base, trail)

    board = "/?" + urlencode({"view": "jobs", "country": cc, **({"city": city} if city else {}),
                              **({"role": role_lbl} if role_lbl else {})})
    facts = [(str(n), "مفتوحة هلّق"), (str(n_week), "نزلت هالأسبوع")]
    if n_free:
        facts.append((str(n_free), "بلا شهادة"))
    if n_pay:
        facts.append((str(n_pay), "الراتب مذكور"))
    facts_html = '<ul class="place-facts">' + "".join(f"<li><b>{v}</b><span>{t}</span></li>" for v, t in facts) + "</ul>" if n else ""

    by = counts(jobs)
    role_items = sorted(((f"/jobs/{place_slug}/{s}", nm, by.get(f"{place_slug if city else ''}/{s}", 0))
                         for s, (_, nm) in ROLES.items() if s != role_slug), key=lambda x: -x[2])
    role_items = [x for x in role_items if x[2] >= MIN_ROLE]
    cities = _SY if cc == "sy" else _TR
    suffix = f"/{role_slug}" if role_slug else ""
    city_items = sorted(((f"/jobs/{s}{suffix}", nm.split(" (")[0], by.get(s + suffix, 0)) for s, nm in cities.items() if nm != city),
                        key=lambda x: -x[2])
    city_items = [x for x in city_items if x[2] >= (MIN_ROLE if role_slug else 1)]

    if n:
        listing = f"""<section class="box"><h2>أحدث الإعلانات</h2>
  <ol class="place-jobs">{''.join(_job_li(j, today, city) for j in found[:SHOWN])}</ol>
  <a class="btn primary" href="{html.escape(board)}">{'شوفهم كلهم مع الفلاتر' if n > SHOWN else 'افتحهم مع الفلاتر'}</a></section>"""
    else:
        up = f"/jobs/{place_slug}" if role_slug else f"/jobs/{country_slug}"
        up_name = name if role_slug else COUNTRIES[country_slug][1]
        listing = f"""<section class="box"><h2>ما في إعلانات مفتوحة هلّق</h2>
  <p>الإعلانات الجديدة بتنضاف كل ساعة تقريباً. لهلّق فيك تشوف الباقي.</p>
  <a class="btn primary" href="{up}">كل الوظائف في {html.escape(up_name)}</a></section>"""
    who = (f'<section class="box"><h2>مين عم يوظّف في {html.escape(name)}؟</h2><p class="place-who">{html.escape("، ".join(top))}</p></section>'
           if len(top) >= 3 else "")
    roles_html = (f'<section class="box"><h2>{"شغل تاني" if role_slug else "حسب المهنة"} في {html.escape(name)}</h2>{_tiles(role_items)}</section>'
                  if role_items else "")
    cities_html = (f'<section class="box"><h2>{html.escape(what) if role_slug else "وظائف"} {"في مدن تانية" if city else "حسب المدينة"}</h2>{_tiles(city_items)}</section>'
                   if city_items else "")
    guide = ('<p class="place-note">شغلك بتركيا بدو إذن عمل؟ <a href="/turkey-work.html">اقرا الدليل المختصر</a>.</p>' if cc == "tr" else "")
    body = f"""<section class="hero slim"><div class="inner">
  {crumbs}
  <h1>{html.escape(head)}</h1>
  <p class="sub">{html.escape(sub)}</p>
  {facts_html}
</div></section>
<main class="inner page">
  {listing}{roles_html}{cities_html}{who}
  <p class="place-note">التقديم على الشغل ببلاش دايماً. إذا حدا طلب منك مصاري، لا تدفع، و<a href="/scam.html">افحص الإعلان</a>.</p>{guide}
</main>"""
    ld = [crumb_ld]
    if n:
        ld.append({"@context": "https://schema.org", "@type": "ItemList", "name": head, "numberOfItems": min(n, SHOWN),
                   "itemListElement": [{"@type": "ListItem", "position": i, "url": f"{base}/j/{j['id']}"}
                                       for i, j in enumerate(found[:SHOWN], 1)]})
    return _shell(base, path, title, desc, body, n >= (MIN_ROLE if role_slug else MIN_CITY), ld)


def render_all(jobs_by_country: dict[str, list[dict]], base: str) -> str:
    """/jobs: every city and every trade of both countries on one page."""
    parts, total = [], 0
    for slug, (cc, name) in COUNTRIES.items():
        jobs = jobs_by_country[cc]
        by, total = counts(jobs), total + len(jobs)
        cities = sorted(((f"/jobs/{s}", nm.split(" (")[0], by.get(s, 0)) for s, nm in (_SY if cc == "sy" else _TR).items()),
                        key=lambda x: -x[2])
        roles = sorted(((f"/jobs/{slug}/{s}", nm, by.get(f"/{s}", 0)) for s, (_, nm) in ROLES.items()), key=lambda x: -x[2])
        parts.append(f'<section class="box"><h2><a href="/jobs/{slug}">وظائف في {name}</a></h2>'
                     f'{_tiles([x for x in cities if x[2]])}<h3>حسب المهنة</h3>{_tiles([x for x in roles if x[2] >= MIN_ROLE])}</section>')
    title = f"وظائف سوريا وتركيا حسب المدينة والمهنة | {config.SITE_NAME}"
    desc = f"{_jobs_word(total)} مفتوحة بسوريا وتركيا. اختار مدينتك أو مهنتك وقدّم مباشرة وببلاش."
    crumbs, ld = _crumbs(base, [("/", config.SITE_NAME), ("/jobs", "كل المدن")])
    body = f"""<section class="hero slim"><div class="inner">{crumbs}
  <h1>الوظائف حسب المدينة والمهنة</h1><p class="sub">{html.escape(desc)}</p></div></section>
<main class="inner page">{''.join(parts)}</main>"""
    return _shell(base, "/jobs", title, desc, body, True, [ld])


def links_for_job(j: dict) -> str:
    """On a job's own page: the way to more of the same, by its city and trade."""
    from .api import _title_roles
    slug = next((CITY_SLUG[c] for c in j.get("cities") or [] if c in CITY_SLUG), None)
    if not slug:
        slug = next(s for s, (c, _) in COUNTRIES.items() if c == ("tr" if j.get("country") == "tr" else "sy"))
    name = place_of(slug)[1]
    out = [(f"/jobs/{slug}", f"كل الوظائف في {name}")]
    out += [(f"/jobs/{slug}/{ROLE_SLUG[r]}", f"وظائف {ROLES[ROLE_SLUG[r]][1]} في {name}")
            for r in _title_roles(j.get("title") or "")[:2] if r in ROLE_SLUG]
    return '<nav class="place-more" aria-label="وظائف مشابهة">' + "".join(
        f'<a class="btn ghost" href="{u}">{html.escape(t)}</a>' for u, t in out) + "</nav>"
