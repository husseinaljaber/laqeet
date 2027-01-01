"""The last look at the ads before people see them.

Runs after every collection and once per version when the server starts. It is a set of rules about the finished rows,
whatever source they came from: the title names a job, the field follows the title, the employer is a real name, the
closing date is one the employer wrote, a job is listed once, and pay-to-trade sales are not jobs."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import date

from . import jobtitle as jt
from . import taxonomy as tx
from .arabic import soft_fold
from .models import Job
from .translate import title_ar

POLISH_VERSION = "10"

# --- titles ---------------------------------------------------------------------------------------------------------
_SUBJECT_RE = re.compile(
    r"^(?:ال)?(?:رياضيات|لغ[ةه] (?:عربي[ةه]|انكليزي[ةه]|انجليزي[ةه]|إنكليزي[ةه]|إنجليزي[ةه]|فرنسي[ةه]|تركي[ةه])|اللغ[ةه] (?:العربي[ةه]|الإنكليزي[ةه]|الإنجليزي[ةه]|الانكليزي[ةه]|الفرنسي[ةه])|"
    r"تربي[ةه] إسلامي[ةه]|قر[آا]ن الكريم|حساب الذهني|مواد العلمي[ةه]|فيزياء|كيمياء|علوم|تاريخ|جغرافيا)$")
_ENG_RE = re.compile(r"^(?:ال)?هندس[ةه] (?:ال)?(مدني|معماري|كهربائي|ميكانيكي|زراعي|معلوماتي|صناعي)[ةه]$")
_NOUN_TITLE = {
    "المطابخ والطهي": "عمال مطبخ وطهاة", "المطاعم والأغذية والمشروبات": "عمال مطاعم وكافيهات",
    "خدمة العملاء": "موظف/ة خدمة عملاء", "إدخال بيانات": "مدخل/ة بيانات", "كول سنتر": "موظف/ة كول سنتر",
    "التغليف": "عامل/ة تغليف", "الموارد البشرية": "موظف/ة موارد بشرية",
}
_INTRO_RE = re.compile(
    r"^(?:(?:فرص عمل في تركيا|فرصة عمل)\s*[-–:]\s*(?:وظيف[ةه]\s+)?|(?:تعلن|يعلن|تبحث|يبحث|ترغب|يرغب|تطلب|يطلب)\s+[^\n]{3,60}?\s+(?:عن حاجت(?:ها|ه|نا)\s*(?:إلى|الى|ل(?=\S))?|عن|بتوظيف|بتعيين)\s*|"
    r"(?:فتح باب (?:التوظيف|التقديم)\s+)?لاستقطاب\s+|(?:نبحث|عم نبحث|نحن نبحث|عم ندور|عم دور)\s*(?:عن|على)\s*|رفد (?:فريقه|فريقها|كادره|كادرها)(?: الوظيفي)?\s+ب|مطلوب[ةه]?\s+|شاغر\s+(?!وظيفي))")
_SPELLING = (("موطف", "موظف"), ("مستراتيجي", "استراتيجي"), ("قائد الدولة", "المدير القطري"), ("قائد المنطقة", "مدير المنطقة"),
             ("CONTRAT LOCAL - CHARGE-E DE GESTION - F/H", "Chargé(e) de gestion"), ("LOGISTICS Manage ", "Logistics Manager "),
             ("Associste", "Associate"), ("Resoures", "Resources"), ("Filed Engineer", "Field Engineer"), ("محتمعية", "مجتمعية"))
_TAIL_RE = re.compile(r"\s*[،,]\s*صفحة\s*\d+\s*$|\s*[-–]\s*العدد\s*\d+\s*$")


# Filing codes an office puts before or after the job's name: «20261222 Job Announcement …», «VA26P203V01 Team Assistant (LS1)»
_CODE_RE = re.compile(r"^(?:20\d{6}\s+|VA\d{2}P\d+V\d+\s+)|^(?:job|vacancy) (?:announcement|notice)\s*[-–:]?\s+|\s*[-–]\s*\d{6,}$|\s+-\s+\d{4,}(?=\)$)", re.I)
_TWICE_RE = re.compile(r"(?<!\w)([ء-ي]{3,}) \1(?!\w)")


def bare_title(title: str) -> str:
    """The title without filing codes, a word written twice, or loose brackets."""
    bare = _TWICE_RE.sub(r"\1", _CODE_RE.sub("", _CODE_RE.sub("", (title or "").strip())))
    return re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", bare if len(bare) >= 4 else title or ""))


def polish_title(title: str) -> str:
    """«رياضيات» in an ad for a school means a maths teacher; «الهندسة المدنية» means a civil engineer."""
    title = bare_title(title)
    t = _TAIL_RE.sub("", re.sub(r"\s+", " ", title or "").strip(" *-–:•،")).strip()
    for wrong, right in _SPELLING:
        t = t.replace(wrong, right)
    core = _INTRO_RE.sub("", t).strip(" :،-")
    if core != t and 4 <= len(core) <= 70 and jt.names_a_job(core) and not jt.is_vague(core):
        t = core
    if m := _ENG_RE.match(t):
        return f"مهندس/ة {m.group(1)}"
    if _SUBJECT_RE.match(t):
        return f"مدرّس/ة {t}"
    return _NOUN_TITLE.get(t, t)


# A public body's call for many posts at once has no single job name: «شواغر متعددة لدى وزارة…», «صفوف قوى الأمن الداخلي»
_PUBLIC_CALL_RE = re.compile(r"^(?:شواغر|إعلان توظيف|توظيف|مسابق[ةه]|صفوف قوى|التطوع|تطوع)\s+\S+\s+\S+")


# --- fields ---------------------------------------------------------------------------------------------------------
_SOFTWARE_RE = re.compile(
    r"\b(?:ai|ml|llm|machine learning|dev\s?ops|devsecops|software|data|qa|sre|cloud|platform|backend|back-end|front-?end|full[- ]?stack|"
    r"cyber\w*|security engineer|network|kubernetes|linux|python|java|web|mobile apps?|automation engineer|blockchain|infra\w*)\b|"
    r"برمج|تعلم الي|ذكاء اصطناع|شبكات|ديف اوبس|سيبران", re.I)
_BUILD_RE = re.compile(
    r"\b(?:civil|mechanical|electrical|electromechanical|hvac|mep|lv|mv|hse|site|project|planning|cost|quantity|production|reservoir|"
    r"laboratory|agl|plc|bms|wells?|fuel|waste|environmental|surveyor|construction|piping|welding|pipeline|power generation)\b|"
    r"مدني|معماري|ميكانيك|كهربا|مساح|تخطيط|انشاءات|بناء|رقابه تكاليف|بيئي|صحه وسلامه مهنيه|موقع", re.I)
_WASH_RE = re.compile(r"\bwash\b|مياه وصرف|المياه والاصحاح", re.I)
_MORE_FIELDS = [(f, re.compile(soft_fold(p), re.I)) for f, p in (
    ("engineering", r"صح[ةه] وسلام[ةه] مهني|\bhse\b|انشاءات|(?:مشرف|رئيس عمال|فورمان).*(?:بناء|ورشات|foreman)|foreman|مراقب ورشات|quantity surveyor|"
                    r"\b(?:lv|mv|agl|bhs)\b|superintendent|electromechanical|civil inspector|هندسي|draftsman|design coordinator|دراسات فنيه|surveyor|welding|construction|power generation|\bengineer\b"),
    ("computer", r"نظم معلومات|\bai\b|cyber|mobile apps|fintech|digital workspace|دعم الفني|اداره (?:ال)?(?:بيانات|معلومات)|data management|نظام تخطيط الموارد|blockchain"),
    ("media", r"تواصل (?:ال)?اجتماعي|صحفي|مراسل|مدير ابداعي|مدقق لغوي|وجه اعلاني|فيديو|content writer|كاتب استقصائي|copy ?writer|videographer|media presenter|content editor|تصوير (?:ال)?(?:ملابس|موديلات)|علاقات عام"),
    ("ngo", r"\bprotection\b|موظف[هة]? حمايه|مساعد/?[هة]? حمايه|معاون حمايه|مراقب حمايه|حمايه الاسره|مشروع الحمايه|ال?دعم ال?نفسي|\bmhpss\b|اجتماعي[هة]?$|\(social|"
            r"اداره الحالات|مديره حاله|البعثه|انساني|المخلفات المتفجره|الكوارث|مساءله|المياومه|القطري|المنطقه|disaster|الضحايا|اعاده ادماج|المبادرات المشتركه|ائتلاف|hygiene|water trucking|"
            r"برامج|programme|monitoring|community accountability|الحلول المستدامه|متطوع|المخيمات|kolaylaştırıcı|izleme|جوده مياه|المناخ|تطوع"),
    ("health", r"صحه|مكافحه العدوي|علاج البديل|médicaux|طبيين|كيميائي|chemist"),
    ("hospitality", r"كافي ?شوب|اراكيل|اركيل|مضيف|ستيوارد|ويتر|حلواني|للطبخ|شوكولاته|نواشف|food and beverage|غريل|مقلاه|guest service|فروج|جلي\b"),
    ("cleaning", r"مغسله|مغسل\b|مغسل سيارات|غسيل|منظف|laundry|ستيل|بوليش سيارات"),
    ("industry", r"بخاخ|حبيك|كهربجي|صناع?\b|تركيب|تغليف|امبلاج|فني ميكانيك|القسم الفني|maintenance|electrical|mechanical|technician|production|مطبعه|تكييف|بوليش|فيميه|منجد|اليات|ضمان (?:ال)?جوده|quality|مراقب جوده|fleet|اسطول|عامل بناء|مرافق|بلاط|دهان|"
                 r"معلمين \(عدد|مصبغه|الازياء|بالشك|equipment"),
    ("care", r"سشوار|صبغات|اضافر|رموش|بالشعر|بمجال الشعر|صالون|مكياج"),
    ("retail", r"احذيه|بمول|المول\b|ديفاكتو|ملبوسات|البسطه|مركز تجاري|المولات|تعبئه طلبات"),
    ("education", r"تسميع|لغه انكليزيه|لغه انجليزيه|انسه حلقه|كوتش|learning|مدرّس|مدرس"),
    ("sales", r"زبائن|عملاء|مشتركين|حجوزات|رحلات سياحيه|العمره|reservation|valet|passenger|carpark|customer success|customer support|public relations|contact center|google ads|"
              r"product specialist|lost and found|leasing|تاجير|ramp control|terminal|مسوق|نمو|market research|event staff|فعاليات|occ\b"),
    ("security", r"الامن الداخلي|امن (?:موقع|ميداني)|الامن والاتصال|site security|firefighting|insider risk"),
    ("law", r"الامتثال|general counsel|compliance"),
    ("business", r"رواتب|payroll|compensation|حسابات|تنفيذي|executive|مساعد[هة]? مدير|نائب مدير|مدير (?:عام|فرع|منطقه|تخطيط|تشغيلي)|area manager|امين سر|ديوان|"
                 r"مدقق داخلي|كونترول|analyst|محلل اعمال|استيراد|تصدير|وثائق|document|توريد|supply|امداد|مخزون|inventory|تامين|insurance|virtual assistant|business|"
                 r"استثمار|مراقب دخل|مستودع|storekeeper|tender|receptionist|office|مدقق بيانات|سكرتاريا|ممتلكات|property|المخاطر|risk|consultant|chief of staff|شؤون موظفين|اقامات|القنصليه|الشؤون الاوروبيه|طلبات|material|رقابه تكاليف|مدير حسابات|administrator"),
)]


def settle_field(title: str, field: str, sector: str = "", remote: bool = False) -> str:
    """The field the title itself names wins over one guessed from the rest of the ad."""
    if not re.search(r"[ء-ي]", title or ""):  # «Storekeeper»: judge it with its Arabic name beside it, as the card shows it
        title = f"{title_ar(title or '') or ''} {title or ''}".strip()
    t = soft_fold(title or "")
    f = tx.field_from_text(title or "", "")
    if f == "other":
        if field and field != "other":
            return field
        return next((k for k, rx in _MORE_FIELDS if rx.search(t)), "other")
    if f == field:
        return f
    if field not in ("", "other") and _PUBLIC_CALL_RE.match(title):
        return field  # «إعلان توظيف لحملة شهادة الدكتوراه»: the word «توظيف» isn't the field
    if _WASH_RE.search(t):
        return "engineering" if "مهندس" in t else "ngo"
    if field == "law" or (field == "ngo" and f in ("business", "education", "media", "industry", "health", "law", "sales")):
        return field  # an aid agency's own support jobs stay with the aid agencies
    if f == "engineering":
        if field != "ngo" and _SOFTWARE_RE.search(t) and not _BUILD_RE.search(t):
            return "computer"
        if field == "computer" and (remote or not _BUILD_RE.search(t)):
            return "computer"
    if field == "computer" and _SOFTWARE_RE.search(t) and f in ("business", "sales", "media"):
        return "computer"
    return f


# --- employers ------------------------------------------------------------------------------------------------------
_FAKE_EMP_RE = re.compile(
    r"^(?:forsa|confidential|contract|intro\.jobs|منظم[ةه] إنساني[ةه] دولي[ةه] / محلي[ةه]|منصة إلكترونية|منظمات ومؤسسات في تركيا|"
    r"مجموعة من البنوك والشركات والمؤسسات|شركة)$", re.I)
# NGO Square puts the organisation at the end of the ad's address: /jobs/<title>-<organisation>-<6 hex>/
_SLUG_EMP = {
    "unhcr": "المفوضية السامية لشؤون اللاجئين (UNHCR)", "npa": "المساعدات الشعبية النرويجية (NPA)", "acf": "العمل ضد الجوع (ACF)",
    "the-day-after": "منظمة اليوم التالي (The Day After)", "irc": "لجنة الإنقاذ الدولية (IRC)", "dca": "المساعدات الكنسية الدنماركية (DCA)",
    "iyd": "منظمة IYD", "concern": "منظمة Concern Worldwide", "drc": "المجلس الدنماركي للاجئين (DRC)",
    "save-the-children": "منظمة أنقذوا الأطفال (Save the Children)", "iom": "المنظمة الدولية للهجرة (IOM)", "nef": "مؤسسة الشرق الأدنى (NEF)",
    "onsur": "منظمة أنصر (Onsur)", "sams": "الجمعية الطبية السورية الأميركية (SAMS)", "oxfam-gb": "منظمة أوكسفام (Oxfam)",
    "gsf": "الصندوق العالمي للناجين (GSF)", "mrd": "منظمة MRD", "war-child": "منظمة War Child", "amal": "منظمة الأمل الإنسانية",
    "hamap": "منظمة HAMAP", "acted": "منظمة ACTED الدولية", "syrian-forum": "المنتدى السوري", "relief-international": "منظمة Relief International",
    "national-ri": "منظمة Relief International", "reach": "مبادرة REACH", "world-vision": "منظمة الرؤية العالمية (World Vision)", "medglobal": "منظمة MedGlobal",
    "civic": "منظمة CIVIC", "awo-international": "منظمة AWO International", "la-chaine-de-lespoir": "منظمة La Chaîne de l'Espoir",
    "expertise-france": "Expertise France", "hi": "منظمة الإنسانية والإدماج (HI)", "sycac": "منظمة SyCAC", "nsppl": "منظمة NSPPL",
    "bahar": "منظمة بهار الإنسانية", "crs": "خدمات الإغاثة الكاثوليكية (CRS)", "islamic-relief": "الإغاثة الإسلامية (Islamic Relief)",
    "unrwa": "وكالة الأونروا (UNRWA)", "ida": "منظمة IDA", "wfp": "برنامج الأغذية العالمي (WFP)", "care": "منظمة CARE", "mdm": "أطباء العالم (MdM)",
    "mdm-t": "أطباء العالم (MdM)", "goal": "منظمة GOAL", "tgh": "منظمة Triangle (TGH)", "thet": "منظمة THET", "mag": "المجموعة الاستشارية للألغام (MAG)",
    "ihsan": "مؤسسة إحسان للإغاثة والتنمية", "ataa-relief": "جمعية عطاء للإغاثة الإنسانية", "ataa": "جمعية عطاء للإغاثة الإنسانية",
    "giz": "منظمة GIZ الألمانية", "solidarites-international": "منظمة Solidarités International", "nrc": "المجلس النرويجي للاجئين (NRC)",
    "unicef": "منظمة اليونيسف (UNICEF)", "unfpa": "صندوق الأمم المتحدة للسكان (UNFPA)", "undp": "برنامج الأمم المتحدة الإنمائي (UNDP)",
    "halo-trust": "منظمة The HALO Trust", "coopi": "منظمة COOPI", "intersos": "منظمة INTERSOS", "wsa": "منظمة دعم النساء والشباب (WSA)",
}
# One organisation, one name: the same employer came in under several spellings from different sources.
_CANON = [(re.compile(p, re.I), n) for p, n in (
    (r"danchurchaid|كنسي[ةه] الدنماركي|\bDCA\b", _SLUG_EMP["dca"]),
    (r"danish refugee|الدنماركي للاجئين", _SLUG_EMP["drc"]),
    (r"norwegian refugee|النرويجي للاجئين", _SLUG_EMP["nrc"]),
    (r"norwegian people|الشعبي[ةه] النرويجي", _SLUG_EMP["npa"]),
    (r"international organization for migration|الدولي[ةه] للهجر[ةه]", _SLUG_EMP["iom"]),
    (r"ihsan\s?rd|إحسان للإغاث|احسان للاغاث|إحسان للاغاث", _SLUG_EMP["ihsan"]),
    (r"^CARE(?: international)?$", _SLUG_EMP["care"]),
    (r"المتحدة لشؤون اللاجئين|السامية.*لاجئين|^UNHCR", _SLUG_EMP["unhcr"]),
    (r"^(?:save the children|أنقذوا الأطفال)", _SLUG_EMP["save-the-children"]),
    (r"syrian american medical|الطبية السورية الأمي?ر", _SLUG_EMP["sams"]),
    (r"^وزارة الخارجية والمغتربين(?: السورية)?$", "وزارة الخارجية والمغتربين"),
    (r"^(?:world health organi[sz]ation|منظمة الصحة العالمية)", "منظمة الصحة العالمية (WHO)"),
    (r"^ICRC\b|اللجنة الدولية للصليب", "اللجنة الدولية للصليب الأحمر (ICRC)"),
)]


def employer_from_slug(url: str) -> str:
    """The organisation named at the end of an NGO Square address, or '' when it isn't one we know."""
    m = re.search(r"ngosquare\.com/jobs/([^/?#]+?)(?:-[0-9a-f]{6})?/?$", url or "")
    if not m:
        return ""
    slug = m.group(1).lower()
    return next((_SLUG_EMP[k] for k in sorted(_SLUG_EMP, key=len, reverse=True) if slug.endswith("-" + k)), "")


def settle_employer(emp: str | None, source: str, post_url: str) -> str | None:
    e = (emp or "").strip()
    if source == "ngosquare":
        # the listing guessed the name from any part of the address («amal» inside «al-mayadin»): the end of it is exact
        e = employer_from_slug(post_url) or ("" if _FAKE_EMP_RE.match(e) else e)
    from .db import NO_NAME_RE
    if not e or _FAKE_EMP_RE.match(e) or NO_NAME_RE.search(e):
        return None
    return next((n for rx, n in _CANON if rx.search(e)), e)


# --- closing dates --------------------------------------------------------------------------------------------------
# These boards stamp every ad with «posted + N days»: when the listing comes down, not a date the employer chose.
_LISTING_DAYS = {
    "worklink": (365, 366), "forsa_sy": (28, 31), "jobsy": (30, 30), "salamjobs": (60, 60), "jobs_in_istanbul": (60, 62),
    "jobsintr_web": (60, 62), "himalayas": (28, 61), "jobicy": (29, 32), "weworkremotely": (29, 33), "workingnomads": (29, 32),
    "mahereen": (29, 31), "remotive": (29, 61), "rwfa": (29, 31), "baaeed": (29, 31), "jobinsyria": (30, 30),
}


def is_listing_end(source: str, posted_at: str, deadline: str | None) -> bool:
    if not deadline or not posted_at:
        return False
    span = _LISTING_DAYS.get(source, (0, -1))
    try:
        days = (date.fromisoformat(deadline[:10]) - date.fromisoformat(posted_at[:10])).days
        # nobody takes applications for a year: WorkLink's «+365» also arrives through channels that copy its ads
        return days >= 350 or span[0] <= days <= span[1]
    except ValueError:
        return False


def clean_new(job: Job) -> str | None:
    """The same rules on an ad the moment it is stored, so a collection under way never shows what this pass removed
    before. Returns the day its listing comes down when that was posing as a closing date."""
    job.title = bare_title(job.title)
    job.employer = settle_employer(job.employer, job.source, job.post_url or "")
    if is_listing_end(job.source, job.posted_at, job.deadline):
        listing, job.deadline = job.deadline[:10], None
        return listing
    return None


# --- what is not a job ----------------------------------------------------------------------------------------------
_TRADING_EMP_RE = re.compile(r"\bfx\b|fx ?global|forex|فوركس|otet ?market|تداول", re.I)
_TRADING_TEXT_RE = re.compile(r"ريتنشن|\bretention\b[^\n]{0,30}(?:sales|agent)|لشرك[ةه] تداول|شرك[ةه] (?:تداول|فوركس)|fx ?global|otet ?market|مجال (?:الفوركس|التداول)|"
                              r"\bdefi trader\b|record (?:pov|first-person) videos?|medical lab report holder", re.I)


def is_trading_floor(title: str, employer: str | None, raw: str) -> bool:
    """Phone sales for forex «academies» (retention = calling a client back for one more deposit), and gigs that pay for
    clips or papers: not jobs a person can build on, and the first kind often ends in court."""
    return bool(_TRADING_EMP_RE.search(employer or "") or _TRADING_TEXT_RE.search(f"{title}\n{raw or ''}"))


_TR_OFFICIAL = ("gelbaslacom", "abilan_tr")
_TR_REFUGEE_EMP_RE = re.compile(r"sığınmacı|mülteci|refugee|göçmen|doktorlar|destek derne|hayata destek|للاجئين|أطباء العالم|دعم الحياة|migration|world health|الهجرة", re.I)


# --- the pass -------------------------------------------------------------------------------------------------------
def _twin_key(r: sqlite3.Row, d: dict) -> tuple | None:
    emp = d.get("employer")
    title = re.sub(r"\W+", "", soft_fold(d.get("title") or "").lower())
    if len(title) < 4:
        return None
    who = re.sub(r"\W+", "", soft_fold(emp).lower()) if emp else "|".join(sorted(d.get("phones") or [])) or (d.get("email") or "")
    return (r["country"], title, who, "،".join(sorted(d.get("cities") or []))) if who else None


# Their readers used to write «دمشق» when the page named no city: a guess, wrong for a base in Hasakah
_GUESSED_DAMASCUS = frozenset({"ngossyria", "syria_un", "drc", "acted", "wfp", "ida", "jobsyria", "jobinsyria"})
_DAMASCUS_RE = re.compile(r"دمشق|الشام|damas", re.I)


def run(con: sqlite3.Connection, since: str | None = None) -> dict[str, int]:
    """Apply every rule to the rows people can see. Safe to run again: a clean table doesn't change. With `since`, rows not
    stored after that moment (already clean) are only compared with the new ones: seconds instead of half a minute on the
    free server."""
    from . import adtitle, db, extract
    from .sources.company_ats import _OPEN_TO_ARABS_RE

    n = dict.fromkeys(("titles", "hidden", "review", "fields", "employers", "cities", "deadlines", "expired", "twins"), 0)
    today = date.today().isoformat()
    n["revived"] = revive(con)
    n["expired"] += drop_closed_fund_ads(con)
    rows = con.execute("SELECT id, title, source, posted_at, kind, country, field, sector, deadline, expires_on, updated_at, data FROM jobs "
                       "WHERE status='live' AND source != 'employer' ORDER BY posted_at DESC, id DESC").fetchall()
    named = {json.loads(r["data"]).get("post_url") for r in rows if jt.names_a_job(r["title"])}
    twins: dict[tuple, int] = {}

    def hide(r, status: str, why: str) -> None:
        con.execute("UPDATE jobs SET status=? WHERE id=?", (status, r["id"]))
        n[why] += 1

    for i, r in enumerate(rows):
        if i % 50 == 49:
            con.commit()  # let visitors' own writes in
        d = json.loads(r["data"])
        if since and (r["updated_at"] or "") < since:
            if (key := _twin_key(r, d)) and key not in twins:
                twins[key] = r["id"]
                continue
            if not key:
                continue
        src, raw, post = r["source"], d.get("raw") or "", d.get("post_url") or ""
        remote = src in db.REMOTE_SOURCES
        before = json.dumps(d, ensure_ascii=False)

        emp = settle_employer(d.get("employer"), src, post)
        if emp != (d.get("employer") or None):
            d["employer"] = emp
            n["employers"] += 1
        if is_trading_floor(r["title"] or "", emp, raw):
            hide(r, "rejected", "hidden")
            continue
        if src in _TR_OFFICIAL and not re.search(r"[ء-ي]{3}", r["title"] or "") and not _OPEN_TO_ARABS_RE.search(raw) \
                and not _TR_REFUGEE_EMP_RE.search(f"{emp} {raw[:600]}"):
            hide(r, "rejected", "hidden")  # a Turkish-only call from a consulate or a public body: written for citizens
            continue

        title = polish_title(r["title"] or "")
        public_call = bool(d.get("official") or r["sector"] == "gov" or emp) and _PUBLIC_CALL_RE.match(title)
        if not remote and not public_call and (not jt.names_a_job(title) or jt.is_vague(title)):
            better = ""
            if raw:
                try:
                    found = extract.extract(raw, source=src, post_url=post, posted_at=r["posted_at"],
                                            default_kind=r["kind"] or "formal", country=r["country"])
                    cand = polish_title(found[0].title or "") if len(found) == 1 else ""
                except Exception:  # noqa: BLE001 — a post the extractor can't read keeps its old title
                    cand = ""
                if cand and len(cand) <= 70 and jt.names_a_job(cand) and not jt.is_vague(cand) and not extract.is_broken_title(cand):
                    better = cand
                else:
                    better = adtitle.from_ad(raw)
            if better:
                title = better
            elif jt.names_a_job(title) and (d.get("specialty") or d.get("field") not in (None, "", "other")):
                extra = (d.get("specialty") or "").strip()[:50] or tx.FIELD_LABEL.get(d["field"], "").split(" (")[0]
                title = f"{title} — {extra}"
            else:
                hide(r, "rejected" if post in named else "review", "hidden" if post in named else "review")
                continue
        if title != r["title"]:
            d["title"] = title
            n["titles"] += 1

        field = settle_field(title, r["field"] or "other", r["sector"] or "", remote)
        if field != d.get("field") or field != r["field"]:
            d["field"], d["subfield"] = field, None
            n["fields"] += 1
            before = ""  # the column and the JSON may disagree: write both

        # the summary is left out: it was written from the guess («… في دمشق — التقديم عبر»)
        if src in _GUESSED_DAMASCUS and d.get("cities") == ["دمشق"] and not _DAMASCUS_RE.search(
                f"{title} {raw} {post} {d.get('apply_url') or ''}"):
            d["cities"] = tx.cities_from_text(title)
            if "في دمشق" in (d.get("summary") or ""):
                d["summary"] = None
            n["cities"] += 1
        if src == "ngossyria" and d.get("education_from") == "stated":  # its reader wrote «bachelor, stated» for every job
            d["education"], d["education_from"] = tx.guess_education(title, raw)
            con.execute("UPDATE jobs SET education=?, education_from=? WHERE id=?",
                        (d["education"], d["education_from"], r["id"]))

        expires = r["expires_on"]
        if r["deadline"] and r["deadline"] != d.get("deadline"):
            d["deadline"] = r["deadline"]  # extended since: the column has the newer date
        if is_listing_end(src, r["posted_at"], d.get("deadline")):
            d["deadline"] = None
            n["deadlines"] += 1
            listing = (r["deadline"] or "9999")[:10]
            expires = min(listing, db.expires_on(Job(title=title, source=src, post_url="", posted_at=r["posted_at"],
                                                     country=r["country"], kind=r["kind"] or "formal", apply_types=d.get("apply_types") or [])))

        key = _twin_key(r, d)
        if key and key in twins:
            db.hide_twin(con, r["id"], twins[key])
            n["twins"] += 1
            continue
        if json.dumps(d, ensure_ascii=False) != before or expires != r["expires_on"]:
            gone = bool(expires and expires < today)
            n["expired"] += gone
            con.execute("UPDATE jobs SET title=?, field=?, subfield=?, cities=?, deadline=?, expires_on=?, status=?, data=? WHERE id=?",
                        (d["title"], d.get("field"), d.get("subfield"),
                         "|" + "|".join(d["cities"]) + "|" if d.get("cities") else "", d.get("deadline"), expires,
                         "expired" if gone else "live", json.dumps(d, ensure_ascii=False), r["id"]))
            db.sync_fts(con, r["id"], d)
            if gone:
                continue
        if key:
            twins[key] = r["id"]
    con.commit()
    if any(n.values()):
        logging.getLogger("polish").info("polish: %s", n)
    return n


def revive(con: sqlite3.Connection) -> int:
    """Ads that wait for a person only because their title named no job, while the ad itself names it: give them that
    title and show them. One row for each post, and none that a visitor reported or that no one can apply to."""
    from . import adtitle, config, db, extract, spam

    today = date.today().isoformat()
    shown = {(json.loads(r["data"]).get("post_url") or "") for r in con.execute("SELECT data FROM jobs WHERE status='live'")}
    back = 0
    for r in con.execute("SELECT id, title, source, data FROM jobs WHERE status='review' AND reports=0 AND source != 'employer' "
                         "AND COALESCE(expires_on, '9999') >= ? AND COALESCE(deadline, '9999') >= ? ORDER BY first_seen, id", (today, today)).fetchall():
        d = json.loads(r["data"])
        raw, post = d.get("raw") or "", d.get("post_url") or ""
        if (d.get("confidence") or 0) < config.REVIEW_BELOW or d.get("spam") or (post and post in shown) \
                or not (d.get("phones") or d.get("email") or d.get("apply_url")) or not adtitle.is_job_offer(raw) or spam.is_spam(raw):
            continue
        title = polish_title(r["title"] or "")
        if not jt.names_a_job(title) or jt.is_vague(title) or extract.is_broken_title(title):
            title = adtitle.from_ad(raw)
        if not title:
            continue
        d["title"] = title
        con.execute("UPDATE jobs SET title=?, status='live', data=?, updated_at=? WHERE id=?",
                    (title, json.dumps(d, ensure_ascii=False), db.now(), r["id"]))
        db.sync_fts(con, r["id"], d)
        shown.add(post)
        back += 1
    con.commit()
    return back


def join_requirement_rows(con: sqlite3.Connection) -> int:
    """One ad whose requirements («برامج التدريب المهني») or places («دروشا ريف دمشق: 1») were read as jobs of their own:
    it becomes the one job it names under «المسمى الوظيفي», and the other rows go. CV advice goes too."""
    from . import db, extract
    posts: dict[tuple, list] = {}
    gone = 0
    for r in con.execute("SELECT id, title, source, posted_at, kind, country, data FROM jobs WHERE status='live' AND source != 'employer' "
                         "AND data LIKE '%https://t.me/%' ORDER BY first_seen, id").fetchall():
        d = json.loads(r["data"])
        raw = d.get("raw") or ""
        if "t.me/" in (d.get("post_url") or "") and raw:
            if extract.is_cv_tip(raw.strip().splitlines()[0], raw):
                con.execute("UPDATE jobs SET status='rejected' WHERE id=?", (r["id"],))
                gone += 1
            else:
                posts.setdefault((d["post_url"], raw), []).append((r, d))
    for (url, raw), rows in posts.items():
        if len(rows) < 2 or not extract._the_labelled_job(raw, [(r["title"],) for r, _ in rows]):
            continue
        r, d = rows[0]
        found = extract.extract(raw, r["source"], url, r["posted_at"], r["kind"] or "formal", [d["apply_url"]] if d.get("apply_url") else [],
                                country=r["country"])
        if len(found) != 1 or not jt.names_a_job(found[0].title):
            continue
        d.update(title=found[0].title, cities=found[0].cities or d.get("cities") or [])
        con.execute("UPDATE jobs SET title=?, cities=?, data=?, updated_at=? WHERE id=?",
                    (d["title"], "|" + "|".join(d["cities"]) + "|" if d["cities"] else "", json.dumps(d, ensure_ascii=False), db.now(), r["id"]))
        for k in db.dedupe_keys(found[0]):
            con.execute("INSERT OR IGNORE INTO job_keys VALUES (?,?)", (k, r["id"]))
        db.sync_fts(con, r["id"], d)
        for other, _ in rows[1:]:
            db.hide_twin(con, other["id"], r["id"])
            gone += 1
    con.commit()
    return gone


_FUND = "recruitment.ssf.gov.sy"


def drop_closed_fund_ads(con: sqlite3.Connection) -> int:
    """The fund's portal lists every vacancy it has open, and we read all of it. An older ad from a channel that only
    links to the portal's front page is one of those (already here with its own page) or has closed."""
    today = date.today().isoformat()
    open_now = [json.loads(r["data"]) for r in con.execute("SELECT data FROM jobs WHERE status='live' AND data LIKE ?", (f"%{_FUND}/Jobs/Details/%",))]
    seen = max((d.get("seen_open") or "" for d in open_now), default="")
    if len(open_now) < 5 or not seen:
        return 0
    gone = [r["id"] for r in con.execute("SELECT id, posted_at, data FROM jobs WHERE status='live' AND posted_at < ? AND data LIKE ?", (seen, f"%{_FUND}%"))
            if _FUND in ((d := json.loads(r["data"])).get("apply_url") or "") and "/Details/" not in d["apply_url"]
            and not d.get("phones") and not d.get("email") and seen <= today]
    con.executemany("UPDATE jobs SET status='expired' WHERE id=?", [(i,) for i in gone])
    con.commit()
    return len(gone)


def run_once(con: sqlite3.Connection) -> dict[str, int] | None:
    """At server start: once per version of these rules."""
    done = con.execute("SELECT value FROM meta WHERE key='polish'").fetchone()
    if done and done["value"] == POLISH_VERSION:
        return None
    from . import db
    joined = join_requirement_rows(con) + db.split_mixed_calls(con) + db.merge_same_call(con)
    n = run(con) | {"joined": joined}
    con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('polish', ?)", (POLISH_VERSION,))
    con.commit()
    return n
