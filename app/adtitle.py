"""The job's name read from the body of an ad whose title came out as something else.

Ads open in many ways, so the line taken as the title can be «شاغر وظيفي», «دوام» or «المتاح» while the job stands in the
text: «المسمى الوظيفي: محاسب», «شاغر وظيفي - طبيب اختصاصي», «مطلوب: / صبية للعمل بمحل ألبسة». This reads those places
only, and gives nothing when the ad is not one job offer: someone looking for work, a course, a tender, a survey."""
from __future__ import annotations

import re

from . import jobtitle as jt

_JUNK = re.compile(r"[*_~`#•▪◾🔹🔸‼️✔✅☑➡⬅👇👉]|[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200b-\u200f\u20e3]")
_BULLET = re.compile(r"^\s*(?:\(?\d{1,2}\s*[-_.):]+\s*[-–]?|[-–.>·])\s*")

# The writer wants a job, or offers something that isn't one
_NOT_AN_OFFER = re.compile(jt.fold(
    r"عم (?:ا?دور|بدور|ندور) (?:على|ع) (?:فرصه|شغل|عمل)|ابحث عن (?:عمل|فرصه|وظيفه)|(?:انا|اني) (?:خريج|طبيب|مهندس|محاسب|شاب|صبيه|طالب)|"
    r"من البريد|مطلوب (?:فرصه )?(?:عمل|شغل) (?:\S+ )?ل ?(?:صبيه|شاب|شب)|باحث عن عمل|"
    r"باب التسجيل|استبيان|فكره مبادره|المبادرات المجتمعيه|باب الانضمام|"
    r"خدمه استيجار|استدراج عروض|عروض اسعار|مناقصه|دروب ?شوب|البيع المباشر|تسويق شبكي|عمل عن بعد تبدا من هنا|"
    r"يستاجر|للايجار|اعطاء المواد|كوجوه اعلانيه"))

# A free course is the subject when it opens the post; further down it is what the employer offers the new staff
_COURSE = re.compile(jt.fold(r"(?:دوره|دورات|برنامج|برامج|تدريب|ورشه) (?:تدريبيه? )?مجاني"))

_LABEL = r"(?:المسمى\s+الوظيفي|المسمي\s+الوظيفي|اسم\s+الوظيف[ةه]|عنوان\s+الوظيف[ةه]|الوظيف[ةه]\s+المطلوب[ةه]|الوظيف[ةه]|الشاغر\s+الوظيفي|الشاغر\s+المطلوب|الشاغر|job\s+title|position|vacancy)"
_LABELLED = re.compile(rf"^{_LABEL}\s*[:：\-–]\s*(.*)$", re.I)
_UNDER_TITLE = re.compile(r"(?:ضمن|لشغل|وفق)\s+(?:المسمى|المسمي|الشاغر|شاغر)(?![ء-ي])(?:\s+الوظيفي)?(?:\s+التالي)?\s*[:：]?\s*(.*)$")
_VACANCY = re.compile(r"^(?:إعلان\s+)?(?:شاغر|فرص[ةه])\s+(?:وظيفي[ةه]?|عمل)\s*[-–|:：]\s*(.+)$")
_VACANCY_AT = re.compile(r"^(?:إعلان\s+)?(?:شاغر|فرص[ةه])\s+(?:وظيفي[ةه]?|عمل)(?:\s+(?:لدى|في)\s+.+)?$")
_WANTED = re.compile(r"(?:^|\s)مطلوب(?:[ةه]|ين)?(?:\s+في\s+[ء-ي]+)?\s*[:：]?\s*(.*)$")
_NEEDS = re.compile(
    r"(?:حاجت(?:ها|ه|نا)|بحاج[ةه])\s+(?:الماس[ةه]\s+)?(?:إلى|الى|ل(?:ـ)?(?=\s?[ء-ي]))\s*(?:توظيف|تعيين|تعين)?\s*(.*)$|"
    r"(?:برفد|رفد)\s+(?:كوادر|كادر|فريق|فرع)(?:ها|ه|نا)(?:\s+(?:الوظيفي|في\s+[ء-ي]+))?\s+(?:بمنصب\s*[:：]?\s*|ب(?:ـ)?\s*)(.*)$|"
    r"توفر\s+(?:شاغر|شواغر)\s+(?!وظيف|عمل|في\s|لدى|ضمن|ل)(.*)$|(?:بمنصب|لمنصب)\s*[:：]?\s*(.*)$|(?:توظيف|تعيين)\s*[:：]\s*(.*)$|نبحث\s+عن\s+(.*)$|(?:تطلب|يطلب)\s*[:：]?\s*(.*)$")

# «… الشواغر التالية:», «يعلن عن حاجته لانضمام:»: the jobs are the lines below
_LIST_OPENS = re.compile(r"(?:التالي[ةه]?|حاجت(?:ها|ه|نا)[^:]{0,40}|الشواغر(?:\s+المطلوب[ةه])?|مطلوب(?:ين)?)\s*[:：]\s*$|(?:الشواغر|شاغر|المسمى)\S*(?:\s+\S+){0,3}\s+التالي[ةه]?$")

_NOT_A_NAME = re.compile(r"^(?:ات|مشروع|برنامج|بيت|للعمل|قسم|مركز|[إا]علانات?)\s|\b(?:experience|skills?|knowledge|ability|years?)\b", re.I)

# Where the job's name ends and its description starts
_STOP = re.compile(
    r"\s*(?:[،,؛:：|.!؟?\n]|\s/\s|(?:\s[-–]\s)|\s(?:وفق|وذلك|حسب|ضمن\s+(?:الشروط|فريق|بيئ|المشروع)|لبق|نشيط|مبدع|متميز|مميز|يمتلك|تمتلك|يمتلكون|الشغل|المكان|الدوام|ب\s(?=[ء-ي]+$)|للانضمام|لينضم|لتنضم|يكون|تكون|يفضل|بشرط|شرط|ذو\s|ذات\s|ذوي\s|لديه|لديها|يتمتع|"
    r"تتمتع|ممن|بخبر[ةه]|مع\s+(?:خبر[ةه]|منام[ةه])|من\s+(?:الساع[ةه]|عمر|سكان|ذوي)|عمر(?:ه|ها)?\s|عدد\s|براتب|الراتب|يجيد|تجيد|الخبر[ةه]|حصرا|بدء[اًا]|"
    r"ل(?:لتواصل|لمهتمين)|في\s+(?:المجالات|مدين[ةه])|التالي[ةه]?))")


def _lines(raw: str) -> list[str]:
    out = []
    for ln in (raw or "").splitlines():
        ln = re.sub(r"\s+", " ", _JUNK.sub(" ", ln)).strip()
        ln = _BULLET.sub("", ln).strip(" -–،.|>")
        if len(ln) >= 3:
            out.append(ln)
    return out


def _name(piece: str) -> str:
    """The job's name at the head of a line, or nothing."""
    from . import extract, polish

    s = re.sub(r"\s+", " ", piece or "").strip(" -–:،.|/")
    s = re.sub(r"^(?:ال)?(?:تالي[ةه]?|منصب|وظيف[ةه]|شاغر)(?![ء-ي])\s*[:：]?\s*", "", s)
    s = re.sub(r"^[\d٠-٩]+\s*[-–.)]?\s*(?=[ء-ي])", "", s)
    # «شاغر وظيفي - طبيب اختصاصي - جراحة صدرية»: the speciality is part of the name
    s = re.sub(r"^(طبيب(?:/?[ةه])?\s+(?:اختصاصي|أخصائي|اخصائي)(?:[ةه])?)\s*[-–]\s*", r"\1 ", s)
    if s.startswith("للعمل ") and jt.names_a_job(s[6:]) and jt.fold(s[6:]).split()[0] not in ("في", "لدي", "ضمن", "علي"):
        s = s[6:]
    m = _STOP.search(s, 3)
    if m:
        s = s[:m.start()]
    if s.count("(") != s.count(")"):
        s = s.split("(")[0]
    s = polish.polish_title(s.strip(" -–:،.|/"))
    if len(s) > 60:
        s = s[:61].rsplit(" ", 1)[0]
        s = re.sub(r"\s(?:و|أو|او|في|من|على|ضمن|إلى|الى|مع|عن|و\S+)$", "", s)
    s = re.sub(r"\sب\s(?=[ء-ي]{3})", " ب", s)
    s = re.sub(r"^(طبيب(?:/?[ةه])?) (?:اختصاصي|أخصائي)[ةه]? ((?:اختصاصي|أخصائي|اخصائي)[ةه]?\s)", r"\1 \2", s)
    if len(s) < 4 or _NOT_A_NAME.search(s) or not jt.names_a_job(s) or jt.is_vague(s) or extract.is_broken_title(s):
        return ""
    return s


def is_job_offer(raw: str) -> bool:
    """False for a post by someone who looks for work, or about a course, a tender, a survey or network selling."""
    t = jt.fold(re.sub(r"\s+", " ", _JUNK.sub(" ", raw or "")))
    return not _NOT_AN_OFFER.search(t) and not _COURSE.search(t[:140])


def from_ad(raw: str) -> str:
    """The job's name as the ad itself writes it, or an empty string when it is not plainly there."""
    if not is_job_offer(raw):
        return ""
    lines = _lines(raw)[:16]
    for i, ln in enumerate(lines):
        after = lines[i + 1] if i + 1 < len(lines) else ""
        for rx in (_LABELLED, _UNDER_TITLE, _VACANCY, _VACANCY_AT, _WANTED, _NEEDS):
            m = rx.search(ln)
            if not m:
                continue
            said = next((g for g in m.groups() if g), "") if m.groups() else ""
            # «مطلوب:» alone on its line, or «شاغر وظيفي لدى منظمة…»: the job is on the next one
            if name := (_name(said) or (_name(after) if len(said) < 4 else "")):
                return name
        if _LIST_OPENS.search(ln) and (name := _name(after)):
            return name
    # «منظمة أمل / المدير القطري / الرابط»: a forwarded card of a few lines, the job alone on one of them
    short = [ln for ln in lines if not re.search(r"https?:|www\.|@|\d{6}", ln)]
    if len(short) <= 3:
        for ln in short:
            if len(ln) <= 80 and (name := _name(re.split(r"\s[-–]\s", ln)[0])):
                return name
    return ""
