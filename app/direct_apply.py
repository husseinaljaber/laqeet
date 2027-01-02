"""Direct-apply URL verification and wrapper unwrapping.

Guarantees that every job displayed on Laqeet offers a real, verified way to apply:
- a direct application form / ATS / official recruitment link, OR
- a real email address, OR
- a verified Syrian phone / WhatsApp number.

Listing aggregators (tawzeefportal, job.sy, hanwazafak, baaeed, indeed, linkedin),
social feeds/channels (facebook, instagram, t.me, whatsapp.com/channel, wa.me/message),
and bare Drive folders are never kept as `apply_url`. Wrapper/detail pages (ataarelief,
worklink, ngosquare, sarc, shafak, srd, ida, sema, reliefweb) and URL shorteners are
unwrapped to the real inner application link, email, or phone.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup
import httpx

from . import taxonomy as tx
from .models import Job

log = logging.getLogger("direct_apply")

_SOCIAL_HOSTS = {
    "t.me", "telegram.me", "telegram.dog", "facebook.com", "fb.com", "fb.watch",
    "m.facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com",
    "youtu.be", "tiktok.com", "snapchat.com", "threads.net", "pinterest.com",
}

_AGGREGATOR_HOSTS = {
    "tawzeefportal.com", "job.sy", "hanwazafak.com", "baaeed.com", "indeed.com",
    "eg.indeed.com", "tr.indeed.com", "jooble.org", "bayt.com", "wuzzuf.net", "forasna.com",
    "akhtaboot.com", "tanqeeb.com", "unjobs.org", "gulftalent.com",
    "naukrigulf.com", "linkedin.com", "glassdoor.com", "remotive.com",
    "himalayas.app", "jobicy.com", "weworkremotely.com", "workingnomads.com", "freelancer.com", "upwork.com", "mostaql.com", "khamsat.com",
    "syrianjobs.net", "jobs.sy", "phoenijobs.sy", "lmo.sy",
    "mahereen.com", "wazifturk.com", "kariyer.net", "eleman.net", "yenibiris.com",
    "isinolsun.com", "opensooq.com", "tr.opensooq.com", "impactpool.org", "ureed.com",
}

_SHORTENER_HOSTS = {
    "bit.ly", "shorturl.at", "tinyurl.com", "share.google", "cutt.ly",
    "is.gd", "rebrand.ly", "rb.gy", "t.co", "ow.ly", "lnkd.in", "tr.ee", "goo.gl", "q.me-qr.com", "unf.pa",
    "syr.now", "acr.ps", "molh.am", "sl1nk.com",
}

_STRICT_PORTAL_HOSTS = {
    "worklink.sy", "jobinsyria.com", "reliefweb.int", "unjobs.org", "unjobnet.org", "ngosquare.com",
    "jobsyria.org", "jobsyria.net", "nsjobs.net", "ngossyria.com", "syria.un.org", "sqrjobs.net",
    "syria-jobs.com", "jobsintr.net", "salamjobs.com", "adwhit.com", "ab-ilan.com",
    "sana.sy", "mohe.gov.sy", "spu.edu.sy", "jude.edu.sy", "spc.sy",
    "mikrotiksyria.com", "lgsprefabsy.com", "almaqala.blog", "arabicline.com",
    "tawzeefportal.com",  # only its single-job pages (/jobs/<slug>); listings stay aggregator, see is_aggregator_or_wall
}

_WRAPPER_HOSTS = _STRICT_PORTAL_HOSTS | {
    "ataarelief.org", "sarc.sy", "shafak.org", "srd.org.tr", "ahf.ngo", "dan-ngo.org",
    "sanad.ngo", "sened.ngo", "bahar.ngo", "sema-sy.org", "ida-org.com",
    "solidarites.org", "acu-sy.org", "beyazeller.org", "ipv-sy.org", "medglobal.org",
    "ghirasalkhaeer.com", "sycac.org", "ghawth.org", "salam-sy.org", "medica.sy", "acted.org",
}

_DIRECT_FORM_OR_ATS_RE = re.compile(
    r"(?:docs\.google\.com/forms|forms\.gle|forms\.office\.com|forms\.cloud\.microsoft|"
    r"(?:ee(?:-eu)?|kf|kc)\.kobotoolbox\.org|(?:ee|kf|kc)\.humanitarianresponse\.info|enketo\.ona\.io|"
    r"(?:[a-z0-9-]+\.)*(?:kobo[a-z0-9-]*|enketo[a-z0-9-]*)\.[a-z0-9.-]+/x/|lmms\.org/x/|"
    r"formstack\.com|wufoo\.com|cognitoforms\.com|smartsheet\.com/b/form|survey123\.arcgis\.com|forms\.zohopublic\.com|"
    r"(?:form\.)?jotform\.com|typeform\.com|airtable\.com/(?:app|shr)|tally\.so|surveymonkey\.com|"
    r"zfrmz\.com|script\.google\.com/macros/|form\.goldyol\.com|"
    r"jobs-in-istanbul\.com/(?:ar|en|tr)/jobs/[^/?#]+|"  # its own quick-apply form, no account needed
    r"mahereen\.com/jobs/[^/?#]+/[^/?#]+/[^/?#]+/\d+-|(?<![\w-])(?:www\.)?jobs\.sy/offer/\d+-|forsa-sy\.com/(?:ar|en)/jobs/[^/?#]+|job\.sy/company/vacancy/view\.php\?id=\d+|"  # apply with a board account
    r"adwhit\.com/ar/[^/?#]+-\d+/?(?:[?#]|$)|"

    r"apply\.hiring\.moad\.gov\.sy|moad\.gov\.sy/recruitment/(?:jobs|main)|"
    r"cloud\.[a-z0-9-]+\.gov\.sy/(?:index\.php/)?apps/forms|forms\.[a-z0-9-]+\.gov\.sy|"
    r"hr\.mofaex\.gov\.sy|career\.moenergy\.gov\.sy|"
    r"solidarites\.org/.+/submit-your-application|acted\.org/en/jobs/[^/]+/?(?:#form)?|"
    r"career\.ihsanrd\.org|jobs\.unicef\.org|careers\.un\.org|careers\.unops\.org|jobs\.oxfam\.org|"
    r"careers\.rescue\.org|careers\.mercycorps\.org|jobs\.savethechildren\.net|careers\.msf\.org|careers\.wvi\.org|"
    r"jobs\.undp\.org/cj_view_job\.cfm|careers\.ilo\.org|jobs\.fao\.org|careers\.who\.int|careers\.wfp\.org|careers\.unhcr\.org|jobs\.iom\.int|"
    r"inspira\.un\.org/psp/.+HRS_JOB_OPENING_ID|"
    r"bamboohr\.com/careers/\d+|(?!www\.)[a-z0-9-]+\.hrpeak\.com/(?:[a-z0-9]{8,}|\S+\.job)|hr-manager\.net|baseilowcloud\.com|emply\.com|jobs\.tdh\.org|jobvite\.com|"
    r"greenhouse\.io|lever\.co|myworkdayjobs\.com|myworkdaysite\.com|smartrecruiters\.com|workable\.com|"
    r"recruitee\.com|taleo\.net|successfactors\.(?:com|eu)|oraclecloud\.com|ultipro\.com|csod\.com|"
    r"zohorecruit\.com|odoo\.com/jobs|webcruiter\.no|employ\.acf-e\.org|careers-page\.com|"
    r"sams-hr\.com|talkpu\.sh|erp\.bonyan-ngo\.org|sssd-ngo\.net|alignerr\.com|mercor\.com|creativetaskflow\.com|"
    r"sened\.org\.tr/job_ad/|ee\.moi-sy\.com|"
    r"web\.inform\.unicef\.org/x/|cloud\.[a-z0-9-]+\.gov\.sy/(?:index\.php/)?apps/formvox/|"
    r"erp\.nasaemkhair\.org/Apps/ApplyJob/|apps\.muzungo\.com/jobs/apply/|jobs\.personio\.(?:de|com)|"
    r"sy\.medglobal\.org/(?:(?:en|ar)/)?jobs/apply/|rise\.yallago\.net/careers/|jobs\.hro\.ong/Jobs/Apply|"
    r"careers\.beeorder\.com/jobs/\d+|hknsyria\.com/Careers/Details/\d+|elffa\.com/careers/[^/?#]+|"
    r"ipv-sy\.org/job-archive/[^/?#]+|au\.edu\.sy/(?:en/)?job/[^/?#]+|"
    r"hpu\.edu\.sy/ar/(?:%d8%aa%d9%88%d8%b8%d9%8a%d9%81|%d8%a7%d8%b9%d9%84%d8%a7%d9%86-%d8%aa%d9%88%d8%b8%d9%8a%d9%81|توظيف|اعلان-توظيف)[^/?#]*|"
    r"onecash-latakia-production-2bb5\.up\.railway\.app/careers/apply/|"
    r"jobs\.oxfam\.org\.uk|careers\.powerholding-intl\.com/job/|cv\.inoportal\.com/[^/]+/(?:Basvuru|IlanDetay)/|"
    r"inoportal\.com|careers\.ifrc\.org|(?!www\.lumesse\.com/?$)[a-z0-9.-]*lumesse\.[a-z]{2,}/.+|icims\.com|applytojob\.com|"
    r"breezy\.hr|ashbyhq\.com|career\d*\.successfactors\.eu|fa\.em\d+\.oraclecloud\.com)",
    re.I,
)

_NON_JOB_LANDING_RE = re.compile(
    r"(?:/account/(?:applicants|login|register)|/recruiting-agencies/?$|ab-ilan\.com/ngocareers/?$|"
    r"inspira\.un\.org/psp/[^/]+/\?cmd=login|cibeg\.taleo\.net|jobs\.unicef\.org/jobs/search/?$|"
    r"mahereen\.com/login|salamjobs\.com/login|jobsintr\.net/(?:account|login|register)|"
    r"recruitment\.ssf\.gov\.sy/(?:Account|Applications/Apply)|"
    r"^(?:https?://)?(?:www\.)?(?:hrpeak\.com|lumesse\.com)/?$|"
    r"^(?:https?://)?hire\.trakstar\.com/?$|^(?:https?://)?careers\.rescue\.org/?$|"
    r"ats\.in-recruiting\.com/prova-gratuita|intranet\.medair\.org/Recruitment/RecPublic/newSubscription|"
    r"forsa-sy\.com(?!/(?:ar|en)/jobs/[^/?#]+)|shamhr\.com)",
    re.I,
)

# Official employer/government hiring portals that legitimately require candidate sign-up/login
ACCOUNT_PORTAL_HOST_SUBSTRS = (
    "hiring.moad.gov.sy",  # the older portal; moad.gov.sy itself opens its form without an account
    "forsa-sy.com",
    "job.sy",
    "mahereen.com",
    "adwhit.com",
    "ssf.gov.sy",
    "powerholding-intl.com",
    "myworkdayjobs.com",
    "myworkdaysite.com",
    "oraclecloud.com",
    "successfactors.",
    "taleo.net",
    "csod.com",
    "inspira.un.org",
    "careers.un.org",
    "careers.unops.org",
    "jobs.unicef.org",
    "jobs.undp.org",
    "jobs.fao.org",
    "careers.who.int",
    "jobs.iom.int",
    "jobs.oxfam.org",
    "careers.icmpd.org",
    "jobs.ebrd.com",
    "careers.ifrc.org",
    "icims.com",
    "webcruiter.no",
    "hr-manager.net",
    "jobs.jobvite.com",
    "recruiting2.ultipro.com",
)


def requires_portal_account(url: str | None) -> bool:
    """True when the apply URL leads to an official employer/government ATS portal requiring account login."""
    if not url:
        return False
    h = _host(url)
    return h == "jobs.sy" or any(sub in h for sub in ACCOUNT_PORTAL_HOST_SUBSTRS)

_IGNORE_EMAIL_SUBSTRS = (
    "ngosquare.com", "ida-org.com", "worklink.sy", "tawzeefportal", "hanwazafak",
    "contact@jobinsyria.com", "info@phoenitech.", "info@jobsyria.org", "info@ngossyria.com", "info@lmo.sy",
    "info@syria-jobs.com", "info@ssf.gov.sy", "info@unjobnet.org",
    "info@sarc-sy.org", "info@shafak.org", "info@srd.org.tr", "info@ataarelief.org",
    "info@sema-sy.org", "info@bahar.ngo", "info@sened.ngo",
    "info@jobsintr.net", "info@salamjobs.com", "info@mahereen.com", "info@wazifturk.com",
    "info@ab-ilan.com", "info@adwhit.com", "employee@gmail.com", "kvkk@", "global.inclusion@wfp.org",
    "tenders@", "tender@", "procurement@",
    "noreply@", "no-reply@", "donotreply@", "webmaster@", "wordpress@", "wixpress",
    "sentry.io", "example.com", "domain.com", ".png", ".jpg", ".svg",
)

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
}

_CLOSED_PAGE_RE = re.compile(
    r"no longer accepting (?:applications|responses)|this job has expired|expired job|position has been filled|"
    r"application already expired|opportunity is no longer available|this job is closed|"
    r"vacancy (?:is )?closed|applications? (?:are|is) (?:now )?closed|"
    r"تم الانتهاء من التقديم|لم تعد متاح[ةه]?|انتهى موعد التقديم|انتهى التقديم|انتهت صلاحية|"
    r"تم [إا]غلاق (?:الشاغر|التقديم|الفرصة)|تم [إا]يقاف التقديم|تمت تعبئة الشاغر|الشاغر لم يعد متاح|"
    r"فرصة منتهية|لم يعد هذا النموذج يقبل|لم يعد يقبل ردود|"
    r"başvuru süresi dolmuştur|ilan yayından kaldırılmıştır|ilan süresi doldu|başvurular sona ermiştir",
    re.I,
)


def _host(url: str) -> str:
    return urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")


def _matches_domain_set(host: str, domains: set[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


_RTL_CONTROL_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]+")
_URL_TRIM_CHARS = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u200b\u200c\u200d.,،؛;:!()[]{}<>«»\"' \t\r\n"
_SCHEME_LESS_URL_RE = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?$", re.I)

_GOV_LINK_PATTERNS: dict[str, re.Pattern[str]] = {
    "moad_apply": re.compile(
        r"(?:https?://)?bit\.ly/applying[A-Za-z0-9_-]+",
        re.I,
    ),
    "moad_details": re.compile(
        r"(?:https?://)?bit\.ly/hiring[A-Za-z0-9_-]+",
        re.I,
    ),
    "kobotoolbox": re.compile(
        r"https?://(?:ee(?:-eu)?|kf|kc)\.(?:kobotoolbox\.org|humanitarianresponse\.info)/[^\s<>\"'،؛)\]]+",
        re.I,
    ),
    "gov_portal_apply": re.compile(
        r"https?://(?:"
        r"cloud\.[a-z0-9-]+\.gov\.sy/(?:index\.php/)?apps/forms/[^\s<>\"'،؛)\]]+|"
        r"forms\.[a-z0-9-]+\.gov\.sy/[^\s<>\"'،؛)\]]+|"
        r"apply\.hiring\.moad\.gov\.sy/[^\s<>\"'،؛)\]]*|"
        r"moad\.gov\.sy/recruitment/(?:jobs|main)[^\s<>\"'،؛)\]]*|"
        r"recruitment\.ssf\.gov\.sy/Jobs[^\s<>\"'،؛)\]]*|"
        r"career\.moenergy\.gov\.sy/[^\s<>\"'،؛)\]]*|"
        r"hr\.mofaex\.gov\.sy/[^\s<>\"'،؛)\]]*"
        r")",
        re.I,
    ),
    "external_forms": re.compile(
        r"https?://(?:"
        r"forms\.gle/[A-Za-z0-9_-]+|"
        r"docs\.google\.com/forms/d/e/[A-Za-z0-9_-]+/[^\s<>\"'،؛)\]]*|"
        r"forms\.(?:office\.com|cloud\.microsoft)/[^\s<>\"'،؛)\]]+"
        r")",
        re.I,
    ),
    "other_shortlinks": re.compile(
        r"(?:https?://)?(?:bit\.ly|tinyurl\.com|t\.ly)/(?!applying|hiring)[A-Za-z0-9_-]+",
        re.I,
    ),
}


def clean_url(url: str) -> str:
    """Strip hidden bidi/zero-width chars & Arabic punctuation from URL and add https:// if scheme-less."""
    if not url:
        return ""
    cleaned = _RTL_CONTROL_RE.sub("", url).strip(_URL_TRIM_CHARS).strip()
    cleaned = _RTL_CONTROL_RE.sub("", cleaned)
    if not cleaned:
        return ""
    if not cleaned.lower().startswith(("http://", "https://")) and _SCHEME_LESS_URL_RE.match(cleaned):
        cleaned = f"https://{cleaned}"
    return cleaned


def extract_gov_links(text: str, extra_links: list[str] | None = None) -> dict[str, object]:
    """Extract and separate Syrian gov/NGO direct apply forms vs hiring info/PDF cards."""
    parts = [text or ""]
    if extra_links:
        parts.append(" ".join(str(x) for x in extra_links if x))
    hay = _RTL_CONTROL_RE.sub("", "\n".join(parts))

    found: dict[str, list[str]] = {}
    for key, pattern in _GOV_LINK_PATTERNS.items():
        seen: list[str] = []
        for m in pattern.finditer(hay):
            u = clean_url(m.group(0))
            if u and u not in seen:
                seen.append(u)
        found[key] = seen

    apply_candidates = (
        found["moad_apply"]
        + found["gov_portal_apply"]
        + found["kobotoolbox"]
        + found["external_forms"]
    )
    all_apply = list(dict.fromkeys(apply_candidates))
    best_apply = all_apply[0] if all_apply else (found["other_shortlinks"][0] if found["other_shortlinks"] else None)
    details_url = found["moad_details"][0] if found["moad_details"] else None

    return {
        "best_apply_url": best_apply,
        "details_url": details_url,
        "all_apply_urls": all_apply,
        "all_details_urls": found["moad_details"],
        "shortlinks": found["other_shortlinks"],
        "has_direct_apply": bool(all_apply),
        "is_details_only": bool(details_url) and not bool(all_apply) and not bool(found["other_shortlinks"]),
    }


async def resolve_short_url(url: str, timeout: float = 5.0) -> str:
    """Async helper to unwrap shortlinks (bit.ly / tinyurl / t.ly) to their final destination."""
    u = clean_url(url)
    if not u:
        return ""
    try:
        async with httpx.AsyncClient(follow_redirects=True, headers=_BROWSER_HEADERS, timeout=timeout) as client:
            resp = await client.head(u)
            if resp.status_code in (405, 403):
                resp = await client.get(u)
            return clean_url(str(resp.url))
    except Exception:
        return u


def strip_tracking(url: str) -> str:
    """Drop noisy query parameters (fbclid, utm_*, highlightedUpdateUrn) and invisible RTL marks."""
    cleaned = clean_url(url)
    if not cleaned:
        return ""
    try:
        p = urlparse(cleaned)
    except ValueError:
        return cleaned
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    qs = parse_qs(p.query, keep_blank_values=True)
    drop = {k for k in qs if k.lower().startswith("utm_") or k.lower() in {"fbclid", "gclid", "mc_cid", "mc_eid", "rcm"}}
    if not drop:
        return cleaned
    kept = [(k, v) for k, vals in qs.items() if k not in drop for v in vals]
    return urlunparse(p._replace(query=urlencode(kept)))


def is_social_or_channel(url: str) -> bool:
    u = url.lower()
    h = _host(u)
    if _matches_domain_set(h, _SOCIAL_HOSTS):
        return True
    if "whatsapp.com/channel" in u or "chat.whatsapp.com/" in u or "wa.me/message/" in u:
        return True
    if "whatsapp.com/send" in u and "phone=" not in u:
        return True
    # Pure wa.me/?text=... share buttons without phone recipient
    if h == "wa.me" and urlparse(u).path.strip("/") == "":
        return True
    return False


def is_file_folder_or_viewer(url: str) -> bool:
    h = _host(url)
    u = url.lower()
    if h == "drive.google.com" or (h == "docs.google.com" and "/forms" not in u):
        return True
    if h.endswith("sharepoint.com") or h == "onedrive.live.com" or h == "dropbox.com":
        return True
    if h in ("maps.app.goo.gl", "maps.google.com") or (h == "goo.gl" and "/maps" in u) or ("/maps/" in u and "google." in h):
        return True
    return False


# Aggregators whose single-job pages carry the employer's own apply link («قدّم عبر موقع الجهة»): those pages are
# opened and unwrapped like any wrapper; their listing and company pages are still never used.
_ACCOUNT_BOARD_JOB_RE = (  # job pages of boards where people apply with a free account on the board (user's choice)
    r"https?://(?:www\.)?adwhit\.com/ar/[^/?#]+-\d+/?(?:[?#].*)?$|"
    r"https?://(?:www\.)?jobs\.sy/offer/\d+-[^/?#\s]+/?$|"
    r"https?://(?:www\.)?mahereen\.com/jobs/[^/?#]+/[^/?#]+/[^/?#]+/\d+-[^/?#]+/?(?:[?#].*)?$|"
    r"https?://(?:www\.)?forsa-sy\.com/(?:ar|en)/jobs/[^/?#]*[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/?(?:[?#].*)?$|"
    r"https?://(?:www\.)?job\.sy/company/vacancy/view\.php\?id=\d+$"
)
# Jooble is the one aggregator we list on purpose, through its API and its own job links («عبر Jooble»)
JOOBLE_LINK_RE = r"https?://(?:[a-z]{2}\.)?jooble\.org/(?:desc|away|jdp)/-?\d+[^\s]*"
# Remote-job boards we list through their public APIs (app/sources/remote_jobs.py): their job pages are the source
HIMALAYAS_JOB_RE = r"https?://(?:www\.)?himalayas\.app/companies/[a-z0-9-]+/jobs/[a-z0-9-]+/?"
JOBICY_JOB_RE = r"https?://(?:www\.)?jobicy\.com/jobs/\d+-[a-z0-9-]+/?"
WWR_JOB_RE = r"https?://(?:www\.)?weworkremotely\.com/remote-jobs/[a-z0-9-]+/?"
WORKINGNOMADS_JOB_RE = r"https?://(?:www\.)?workingnomads\.com/job(?:s|/go)/[a-z0-9-]+/?"
REMOTIVE_JOB_RE = r"https?://(?:www\.)?remotive\.com/remote-jobs/[a-z0-9-]+/[a-z0-9-]+/?"
RWFA_JOB_RE = r"https?://(?:www\.)?realworkfromanywhere\.com/jobs/[a-z0-9-]+/?"
BAAEED_JOB_RE = r"https?://(?:www\.)?baaeed\.com/remote-jobs/[^/?#\s]+/?"
_AGGREGATOR_JOB_PAGE_RE = re.compile(
    r"^(?:https?://(?:www\.)?tawzeefportal\.com/jobs/[a-z0-9-]*\d+/?(?:[?#].*)?$|" + JOOBLE_LINK_RE + "$|"
    + HIMALAYAS_JOB_RE + "$|" + JOBICY_JOB_RE + "$|" + WWR_JOB_RE + "$|"
    + WORKINGNOMADS_JOB_RE + "$|" + REMOTIVE_JOB_RE + "$|" + RWFA_JOB_RE + "$|" + BAAEED_JOB_RE + "$|" + _ACCOUNT_BOARD_JOB_RE + ")", re.I
)


def is_aggregator_or_wall(url: str) -> bool:
    if _AGGREGATOR_JOB_PAGE_RE.match(url or ""):
        return False
    return _matches_domain_set(_host(url), _AGGREGATOR_HOSTS)


def is_shortener(url: str) -> bool:
    return _matches_domain_set(_host(url), _SHORTENER_HOSTS)


_ACCOUNT_BOARD_JOB_PAGE_RE = re.compile(_ACCOUNT_BOARD_JOB_RE, re.I)


def is_strict_portal_wrapper(url: str) -> bool:
    if _ACCOUNT_BOARD_JOB_PAGE_RE.match(url or ""):  # e.g. an adwhit job page: people apply there with an account
        return False
    return _matches_domain_set(_host(url), _STRICT_PORTAL_HOSTS)


def is_wrapper_portal(url: str) -> bool:
    return _matches_domain_set(_host(url), _WRAPPER_HOSTS)


def is_direct_form_or_ats(url: str) -> bool:
    h = _host(url)
    if h in ("accounts.google.com", "login.microsoftonline.com", "login.live.com"):
        return False
    if is_social_or_channel(url) or is_aggregator_or_wall(url) or is_file_folder_or_viewer(url) or is_strict_portal_wrapper(url) or _NON_JOB_LANDING_RE.search(url or ""):
        return False
    if _DIRECT_FORM_OR_ATS_RE.search(url):
        return True
    if h in ("career.alboraq-syr.com", "hr.mabcoonline.com", "recruitment.sams-hr.com"):
        return True
    if h in ("darmesek.com", "www.darmesek.com"):  # each job's page takes the CV right there, no account
        return bool(re.fullmatch(r"/ar/jobs/[a-z0-9-]+/?", urlparse(url).path))
    if h == "gulfsands.com":  # «Apply Now» on the company's own opening shows its email to people only
        return bool(re.fullmatch(r"/vacancies/[a-z0-9-]+/?", urlparse(url).path))
    if h.startswith(("apply.", "career.", "careers.", "jobs.", "hire.", "hiring.", "recruitment.", "hr.")):
        p = urlparse(url)
        return bool(p.path.strip("/") or p.query)
    return False


def is_disallowed_offline_url(url: str) -> bool:
    """Fast static check when no HTTP client is available."""
    return is_social_or_channel(url) or is_aggregator_or_wall(url) or is_file_folder_or_viewer(url) or bool(_NON_JOB_LANDING_RE.search(url or ""))


def extract_phone_from_wa(url: str, country: str = "sy") -> list[str]:
    if country == "tr":
        m = re.search(r"(?:wa\.me/|phone=(?:%2B|\+)?)(?:90|0090|\+90)?(5\d{9})\b", url, re.I)
        if m:
            p = "0" + m.group(1)
            return [] if p in tx._TR_BAD_PHONES else [p]
        return []
    m = re.search(r"(?:wa\.me/|phone=(?:%2B|\+)?)(?:963|00963|\+963)?(9\d{8})\b", url, re.I)
    return ["0" + m.group(1)] if m else []


def _decode_cf_email(hex_str: str) -> str:
    """Decode Cloudflare email-protection XOR hex strings served in HTML anchors."""
    try:
        data = bytes.fromhex(hex_str.strip())
        if len(data) < 4:
            return ""
        key = data[0]
        return bytes(b ^ key for b in data[1:]).decode("utf-8", errors="ignore").strip()
    except Exception:
        return ""


def _good_email(em: str) -> bool:
    low = em.lower().strip(".,;:")
    if any(bad in low for bad in _IGNORE_EMAIL_SUBSTRS):
        return False
    return bool(re.fullmatch(r"[\w.+-]+@(?:[\w-]+\.)+[a-z]{2,}", low, re.I))


def _has_application_form(soup: BeautifulSoup, page_url: str = "") -> bool:
    """True when the page embeds an actual direct application HTML form (never on third-party wrapper boards)."""
    if page_url and is_strict_portal_wrapper(page_url):
        return False
    for form in soup.find_all("form"):
        cls_id = " ".join(form.get("class") or []) + " " + (form.get("id") or "") + " " + (form.get("action") or "")
        if re.search(r"search|login|register|newsletter|subscribe|comment|forgot|filter|s=", cls_id, re.I):
            continue
        if re.search(r"formio|hr_recruitment|/website/form/", cls_id, re.I):
            return True
        if form.find("input", attrs={"type": "file"}):
            return True
        inputs = [i.get("name", "") + " " + i.get("placeholder", "") + " " + i.get("type", "")
                  for i in form.find_all(["input", "textarea", "select"]) if i.get("type") not in ("hidden", "submit", "button")]
        joined = " ".join(inputs).lower()
        if len(inputs) >= 3 and re.search(r"name|الاسم|email|ايميل|البريد|phone|هاتف|cv|resume|سيرة|cover|تقديم", joined):
            return True
    return False


def _score_candidate_link(href: str, text: str, page_url: str) -> int:
    """Rank external/anchor candidates found on a job page; higher is better, <=0 ignored."""
    low_href = href.lower()
    low_txt = text.lower()
    if low_href.startswith(("#", "javascript:", "tel:", "mailto:")) or "wa.me/" in low_href or "whatsapp.com/" in low_href or "/cdn-cgi/l/email-protection" in low_href:
        return 0
    full = urljoin(page_url, href)
    if not full.startswith(("http://", "https://")):
        return 0
    if is_social_or_channel(full) or is_aggregator_or_wall(full) or is_file_folder_or_viewer(full) or _NON_JOB_LANDING_RE.search(full):
        return 0
    # Avoid self links, pagination, language switchers, category pages, and cross-portal promo cards
    page_host = _host(page_url)
    full_host = _host(full)
    if is_strict_portal_wrapper(full):
        return 0
    if urlparse(full).path.rstrip("/") == urlparse(page_url).path.rstrip("/"):
        return 0
    if re.search(r"[?&](?:lang|replytocom|share)=|/category/|/tag/|/jobs/?$|/vacancies/?$|/wp-login|/login|/account/|/register|/signin|/ngocareers/?$|/advertise", low_href):
        return 0
    if is_direct_form_or_ats(full):
        return 100
    if is_shortener(full):
        return 75
    if re.search(r"apply|تقديم|قد[ّ]?م|استمارة|التسجيل|توظيف|application|recruit|başvuru|basvuru|career|job_ad|vacanc|tıklay", low_txt + " " + low_href):
        return 60
    return 0


_SCRIPT_BLOCK_RE = re.compile(r"<(script|style|noscript|template)\b[^>]*>.*?</\1\s*>", re.S | re.I)


def _visible_text(node) -> str:
    return " ".join(t.strip() for t in node.find_all(string=True)
                    if t.parent is not None and t.parent.name not in ("script", "style", "noscript", "template") and t.strip())


def extract_apply_from_html(html_text: str, page_url: str, country: str = "sy") -> dict:
    """Pull direct form/ATS URLs, career emails, phones, and internal form signal from HTML."""
    soup = BeautifulSoup(html_text, "html.parser")
    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for noise in soup.select(
        ".sj-card, .similar, .similar-jobs, .related, .related-jobs, .sidebar, "
        "[class*='sidebar'], [class*='related'], [class*='similar'], "
        "header, footer, nav, aside, .site-footer, .site-header"
    ):
        if getattr(noise, "attrs", None) is None or noise.name in ("html", "body", "main", "article"):
            continue
        cls = " ".join(noise.get("class") or []).lower()
        if "no-sidebar" in cls or "without-sidebar" in cls:
            continue
        noise.decompose()
    main_node = soup.find("article") or soup.find("main") or soup.select_one(".entry-content,.post-content,.job-description,.ck-content,.content-single") or soup
    main_text = main_node.get_text(" ", strip=True)
    # Check closed/expired banners across de-noised body & title (covers top alert banners outside <main>/<article>).
    # Only visible text: app pages (Next.js etc.) ship every UI string, «انتهت صلاحية…» included, inside <script> JSON.
    closed_haystack = " ".join(x for x in (page_title, _visible_text(main_node), _visible_text(soup)) if x)
    closed = bool(_CLOSED_PAGE_RE.search(closed_haystack))
    phone_fn = tx.phones_tr if country == "tr" else tx.phones

    best_url = None
    best_score = 0
    for a in main_node.find_all("a", href=True):
        href = a["href"].strip()
        sc = _score_candidate_link(href, a.get_text(" ", strip=True), page_url)
        if sc > best_score:
            best_score = sc
            best_url = strip_tracking(urljoin(page_url, href))

    # Elementor/page-builder templates often place the Apply CTA button outside <article>/<main>
    if best_score < 90 and main_node is not soup:
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            full = strip_tracking(urljoin(page_url, href))
            if not full or not is_direct_form_or_ats(full):
                continue
            sc = _score_candidate_link(href, a.get_text(" ", strip=True), page_url)
            if sc >= 90 and sc > best_score:
                best_score = sc
                best_url = full
        if best_score < 85:
            page_h = _host(page_url)
            for a in soup.select(".tdb-sacff-type-url a[href]"):
                href = a["href"].strip()
                full = strip_tracking(urljoin(page_url, href))
                if (
                    not full
                    or not full.startswith(("http://", "https://"))
                    or _host(full) == page_h
                    or is_disallowed_offline_url(full)
                    or is_strict_portal_wrapper(full)
                ):
                    continue
                sc = max(_score_candidate_link(href, a.get_text(" ", strip=True), page_url), 85)
                if sc > best_score:
                    best_score = sc
                    best_url = full
                    break

    # Also check embedded iframes (JotForm / Google Forms / Kobo) inside main content (or de-noised soup)
    if best_score < 90:
        iframe_nodes = main_node.find_all("iframe", src=True)
        if not iframe_nodes and main_node is not soup:
            iframe_nodes = soup.find_all("iframe", src=True)
        for fr in iframe_nodes:
            src = fr["src"].strip()
            if _DIRECT_FORM_OR_ATS_RE.search(src):
                best_url = strip_tracking(urljoin(page_url, src))
                best_score = 95
                break

    # Extract mailto:, Cloudflare email-protection, tel:/wa.me phones, and body emails/phones strictly inside main_node
    emails: list[str] = []
    wa_phones: list[str] = []
    for a in main_node.find_all("a", href=True):
        href = a["href"].strip()
        low = href.lower()
        if low.startswith("mailto:"):
            cand = unquote(href[7:].split("?", 1)[0]).strip()
            if _good_email(cand) and cand not in emails:
                emails.append(cand)
        elif "/cdn-cgi/l/email-protection#" in low:
            cand = _decode_cf_email(href.split("#", 1)[1].split("?", 1)[0])
            if _good_email(cand) and cand not in emails:
                emails.append(cand)
        else:
            for wp in extract_phone_from_wa(href, country=country):
                if wp not in wa_phones:
                    wa_phones.append(wp)
            if low.startswith("tel:"):
                for tp in phone_fn(unquote(href[4:])):
                    if tp not in wa_phones:
                        wa_phones.append(tp)

    for el in main_node.find_all(attrs={"data-cfemail": True}):
        cand = _decode_cf_email(el.get("data-cfemail") or "")
        if _good_email(cand) and cand not in emails:
            emails.append(cand)

    for em in tx.emails(main_text):
        if _good_email(em) and em not in emails:
            emails.append(em)

    # TagDiv/template themes place custom contact/email fields outside <article>/<main>
    if not emails and main_node is not soup:
        for el in soup.find_all(attrs={"data-cfemail": True}):
            cand = _decode_cf_email(el.get("data-cfemail") or "")
            if _good_email(cand) and cand not in emails:
                emails.append(cand)
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            low = href.lower()
            if "/cdn-cgi/l/email-protection#" in low:
                cand = _decode_cf_email(href.split("#", 1)[1].split("?", 1)[0])
                if _good_email(cand) and cand not in emails:
                    emails.append(cand)
            elif low.startswith("mailto:"):
                cand = unquote(href[7:].split("?", 1)[0]).strip()
                if _good_email(cand) and cand not in emails:
                    emails.append(cand)

    # Prefer career/hr/job emails first
    emails.sort(key=lambda e: 0 if re.search(r"career|hr|job|recruit|apply|cv|talent|وظ|توظيف", e, re.I) else 1)
    phones = sorted(p for p in set(phone_fn(main_text) + wa_phones) if p not in ("05385844484",))

    # Also catch raw form URLs pasted as plain text without <a>
    if not best_url:
        for u in tx.urls(main_text):
            if is_direct_form_or_ats(u) and not _NON_JOB_LANDING_RE.search(u):
                best_url = strip_tracking(u)
                break

    has_form = _has_application_form(main_node, page_url) or (main_node is not soup and _has_application_form(soup, page_url))
    return {
        "apply_url": best_url,
        "email": emails[0] if emails else None,
        "phones": phones,
        "has_internal_form": has_form,
        "closed": closed,
    }


def _resolve_url_live(url: str, client: httpx.Client, cache: dict, depth: int = 0, country: str = "sy") -> dict:
    """Resolve shorteners & wrapper portals with an in-memory per-run cache."""
    cache_key = (url, country)
    if cache_key in cache:
        return cache[cache_key]
    res = {"status": 0, "final_url": url, "apply_url": None, "email": None, "phones": [], "has_internal_form": False, "closed": False, "dead": False}
    if "/cdn-cgi/l/email-protection#" in url.lower():
        em = _decode_cf_email(url.split("#", 1)[1].split("?", 1)[0])
        if _good_email(em):
            res["email"] = em
        else:
            res["dead"] = True
        cache[cache_key] = res
        return res
    try:
        r = client.get(url, headers=_BROWSER_HEADERS, timeout=12, follow_redirects=True)
        res["status"] = r.status_code
        final = strip_tracking(str(r.url)) or url
        if _host(final) == "accounts.google.com":
            qs = parse_qs(urlparse(final).query)
            cont_list = qs.get("continue") or []
            if cont_list:
                cont = strip_tracking(cont_list[0])
                if cont.startswith("https://docs.google.com/forms/") and "/closedform" not in cont.lower():
                    final = cont
        res["final_url"] = final
        if r.status_code in (404, 410):
            res["dead"] = True
            cache[cache_key] = res
            return res
        if is_disallowed_offline_url(final):
            res["dead"] = True
            cache[cache_key] = res
            return res
        ct = r.headers.get("content-type", "").lower()
        is_html = r.status_code == 200 and "html" in ct
        if "/closedform" in final.lower():
            res["closed"] = True
            cache[cache_key] = res
            return res
        if is_direct_form_or_ats(final):
            if is_html or (r.status_code in (401, 403) and "html" in ct):
                page_html = r.content.decode("utf-8", "replace") if (r.encoding or "").lower() in ("", "iso-8859-1", "latin-1") else r.text
                if _CLOSED_PAGE_RE.search(_SCRIPT_BLOCK_RE.sub(" ", page_html)):
                    res["closed"] = True
                    cache[cache_key] = res
                    return res
            res["apply_url"] = final
            cache[cache_key] = res
            return res
        if is_html:
            page_html = r.content.decode("utf-8", "replace") if (r.encoding or "").lower() in ("", "iso-8859-1", "latin-1") else r.text
            info = extract_apply_from_html(page_html, final, country=country)
            res.update(info)
            if res["closed"]:
                cache[cache_key] = res
                return res
            next_u = res["apply_url"]
            if (
                next_u
                and depth < 2
                and (is_shortener(next_u) or (is_wrapper_portal(next_u) and not is_direct_form_or_ats(next_u)))
            ):
                sub = _resolve_url_live(next_u, client, cache, depth + 1, country=country)
                if sub.get("closed"):
                    res["closed"] = True
                    res["apply_url"] = None
                elif sub.get("apply_url"):
                    res["apply_url"] = sub["apply_url"]
                elif sub.get("email") or sub.get("phones"):
                    res["apply_url"] = None
                    if not res.get("email") and sub.get("email"):
                        res["email"] = sub["email"]
                    res["phones"] = sorted(set((res.get("phones") or []) + (sub.get("phones") or [])))
                elif sub.get("has_internal_form") and not is_strict_portal_wrapper(sub.get("final_url") or ""):
                    res["apply_url"] = sub["final_url"]
                elif sub.get("dead") or is_shortener(next_u) or is_strict_portal_wrapper(next_u) or sub.get("status") != 200:
                    res["apply_url"] = None
    except Exception as e:
        log.debug("resolve %s failed: %s", url, e)
    cache[cache_key] = res
    return res


def _try_live_candidate(cand: str, job: Job, client: httpx.Client, cache: dict, country: str) -> tuple[bool, bool, bool]:
    """Attempt live resolution of one candidate URL; return (verified_live, got_apply_path, is_closed)."""
    res = _resolve_url_live(cand, client, cache, country=country)
    if res["closed"]:
        return False, False, True
    if res["dead"] or res["status"] in (404, 410):
        return False, False, False
    if res["status"] == 200:
        if res["email"] and not job.email:
            job.email = res["email"]
        for p in res["phones"]:
            if p not in job.phones:
                job.phones.append(p)
        job.phones = sorted(set(job.phones))

        if res["apply_url"] and not is_strict_portal_wrapper(res["apply_url"]):
            if cand != res["apply_url"] and not job.details_url and not is_shortener(cand):
                job.details_url = cand
            job.apply_url = res["apply_url"]
            return True, True, False
        if (res["has_internal_form"] and not is_strict_portal_wrapper(res["final_url"])) or is_direct_form_or_ats(res["final_url"]):
            job.apply_url = res["final_url"]
            return True, True, False
        if res["email"] or res["phones"]:
            # Applying is via email or phone on the detail page; move article link to details_url.
            if not job.details_url:
                job.details_url = res["final_url"]
            job.apply_url = None
            return False, True, False
        return False, False, False
    if res["status"] in (401, 403) and res["apply_url"] and is_direct_form_or_ats(res["apply_url"]):
        if cand != res["apply_url"] and not job.details_url and not is_shortener(cand):
            job.details_url = cand
        job.apply_url = res["apply_url"]
        return True, True, False
    # Non-200 / WAF 202 / timeout on wrapper or shortener or unverified portal: never expose unverified wrapper as apply_url.
    if is_wrapper_portal(cand) and (job.email or job.phones) and not job.details_url:
        job.details_url = cand
    return False, False, False


def _backup_candidates(job: Job, exclude_urls: set[str]) -> list[str]:
    """Gather up to 3 backup apply URLs attached by extract() or present in raw text, ordered best-first."""
    raw_cands = list(getattr(job, "_candidate_urls", None) or []) + tx.urls(getattr(job, "raw", "") or "")
    out: list[str] = []
    seen = set(exclude_urls)
    for raw_u in raw_cands:
        u = strip_tracking(raw_u)
        if not u or u in seen or not u.startswith(("http://", "https://")):
            continue
        seen.add(u)
        if is_disallowed_offline_url(u) or _host(u) in ("wa.me", "api.whatsapp.com"):
            continue
        out.append(u)
    out.sort(key=lambda u: 0 if is_direct_form_or_ats(u) else (1 if is_shortener(u) else 2))
    return out[:3]


def resolve_job_apply(job: Job, client: httpx.Client | None = None, cache: dict | None = None, strict: bool = True) -> bool:
    """Normalize/unwrap a job's apply link and return True iff it has a real way to apply."""
    cache = cache if cache is not None else {}
    country = "tr" if getattr(job, "country", "sy") == "tr" else "sy"

    # 1. Clean URLs, rescue email mistyped as URL, & extract embedded wa.me / api.whatsapp.com phones
    if job.email:
        em = job.email.strip()
        job.email = em if _good_email(em) else None
    if job.apply_url:
        raw_netloc = urlparse(job.apply_url if "://" in job.apply_url else f"https://{job.apply_url}").netloc
        if "@" in raw_netloc and _good_email(raw_netloc):
            if not job.email:
                job.email = raw_netloc.strip()
            job.apply_url = None
        else:
            job.apply_url = strip_tracking(job.apply_url) or None
    if job.details_url:
        job.details_url = strip_tracking(job.details_url) or None
    if job.apply_url:
        wa_p = extract_phone_from_wa(job.apply_url, country=country)
        if wa_p:
            job.whatsapp = True
            for p in wa_p:
                if p not in job.phones:
                    job.phones.append(p)
            job.phones = sorted(set(job.phones))
            if _host(job.apply_url) == "api.whatsapp.com":
                job.apply_url = None
            elif _host(job.apply_url) == "wa.me":
                # Strip pre-filled third-party ?text= query so frontend/share always brands via منصة لقيت
                parsed_wa = urlparse(job.apply_url)
                digits = re.sub(r"\D+", "", parsed_wa.path or "")
                job.apply_url = f"https://wa.me/{digits}" if digits else None

    # 2. Enforce static rejections (aggregators, social, channels, folders/maps)
    if job.apply_url and is_disallowed_offline_url(job.apply_url):
        job.apply_url = None

    # 3. Live resolution for shorteners, wrapper pages, unverified generic URLs, and multi-link backup recovery
    verified_live = False
    should_resolve = (
        client is not None
        and job.apply_url
        and _host(job.apply_url) not in ("wa.me", "api.whatsapp.com")
        and (
            is_shortener(job.apply_url)
            or is_strict_portal_wrapper(job.apply_url)
            or is_wrapper_portal(job.apply_url)
            or not is_direct_form_or_ats(job.apply_url)
        )
    )
    tried_urls: set[str] = set()
    primary_closed = False
    primary_ok = True
    if should_resolve and job.apply_url:
        orig = job.apply_url
        tried_urls.add(orig)
        verified_live, primary_ok, primary_closed = _try_live_candidate(orig, job, client, cache, country)
        if not primary_ok:
            job.apply_url = None

    if client is not None and not job.apply_url and (not should_resolve or not primary_ok):
        if job.details_url:
            tried_urls.add(job.details_url)
        recovered = False
        for alt in _backup_candidates(job, tried_urls):
            tried_urls.add(alt)
            v_live, ok, _closed = _try_live_candidate(alt, job, client, cache, country)
            if ok:
                verified_live = v_live
                recovered = True
                break
        if primary_closed and not recovered:
            job.apply_url = None
            job.email = None
            job.phones = []
            return False

    # 4. Final strict guarantee: apply_url must NEVER remain a shortener or intermediary wrapper portal
    # Never treat portal-wide floating support numbers (e.g. Adwhit's 05385844484) as employer contact
    job.phones = [p for p in (job.phones or []) if p != "05385844484"]
    if job.apply_url and "5385844484" in job.apply_url:
        job.apply_url = None
    if job.apply_url and is_disallowed_offline_url(job.apply_url):
        job.apply_url = None
    if strict and job.apply_url:
        if (
            is_shortener(job.apply_url)
            or is_strict_portal_wrapper(job.apply_url)
            or (is_wrapper_portal(job.apply_url) and not is_direct_form_or_ats(job.apply_url) and not verified_live)
        ):
            job.apply_url = None

    has_way = bool(job.apply_url or job.phones or job.email)
    if not has_way:
        return False

    job.apply_types = tx.infer_apply_types(job.apply_url, job.phones, job.whatsapp, job.email)
    return True
