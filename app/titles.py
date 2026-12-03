"""Shorter, cleaner job titles for display.

Many sites put the whole ad line in the title: «عاملة جلي (دوام مسائي 4 عصراً 12 ليلاً) فندق ومطعم بيت الشرق، حي الجلاء،
حماة», or an English sentence: «experienced Project Manager to join our team in Damascus (On site)». The card already
shows the employer and the city, so the title keeps the job itself: «عاملة جلي», «Project Manager».

Display only: the stored title (used for search and duplicate matching) is never changed, so this is safe to tune.
"""
from __future__ import annotations

import re

from . import taxonomy as tx

# A place, not a job: «حي الفرقان», «شارع النيل», «ساحة النجمة», «مزة فيلات غربية»…
_AREA_RE = re.compile(
    r"^(?:منطقة|منطقه|حي|شارع|ساحة|ساحه|كراج|خلف|قرب|مقابل|بجانب|بجوار|طريق|أوتوستراد|اوتوستراد|اوتستراد|دوار|جسر|"
    r"مفترق|طلعة|نزلة|مشروع|ضاحية|ضاحيه|مدينة|مدينه|بلدة|بلده|قرية|قريه|سوق|المنطقة الصناعية|مساكن)\b"
)
# The kind of place that is hiring: the start of the employer part of a title
_BUSINESS_WORDS = (
    "شركة", "شركه", "معمل", "مصنع", "مطعم", "مطاعم", "فندق", "صالة", "صاله", "عيادة", "عياده", "مشفى", "مستشفى",
    "متجر", "محل", "محلات", "مدرسة", "مدرسه", "روضة", "روضه", "مكتب", "مركز", "مشغل", "ورشة", "ورشه", "كافيه",
    "كافيتيريا", "مقهى", "صيدلية", "صيدليه", "مخبز", "فرن", "سوبر", "سوبرماركت", "مول", "معهد", "جمعية", "مؤسسة",
    "مؤسسه", "مستودع", "مول", "صالون", "مغسلة", "مغسله", "مكتبة", "مكتبه", "وكالة", "وكاله", "مجمع", "معرض", "مختبر",
    "مخبر", "حضانة", "حضانه", "أكاديمية", "اكاديمية", "منشأة", "مطبعة", "مطبعه", "بنك", "مصرف", "مزرعة", "مزرعه",
    "مكتب", "استوديو", "ستوديو", "شركات", "منظمة", "منظمه",
)
_BUSINESS_RE = re.compile(r"(?<![ء-ي])(?:" + "|".join(sorted(set(_BUSINESS_WORDS), key=len, reverse=True)) + r")(?![ء-ي])")

# «تعلن شركة X عن حاجتها لموظف…» → «موظف…» (and the company becomes the employer)
_ANNOUNCE_RE = re.compile(r"^(?:تعلن|يعلن|تبحث|يبحث)\s+(.{3,70}?)\s+(?:عن\s+)?(?:حاجتها|حاجته|رغبتها|رغبته)\s+(?:الى|إلى|ل|لـ)\s*", re.S)
# «… للعمل في إسطنبول» / «… في مصنعنا في أرناؤوط كوي» at the end (only cut when the tail names a city)
_WORK_IN_TAIL_RE = re.compile(r"\s+(?:(?:للعمل|للعمل لدى|للعمل لدينا|للعمل معنا)\s+)?(?:في|ب(?=[ء-ي]))\s*(?:[^\s()]+)(?:\s+[^\s()]+){0,4}$")
# «كابتن صالة», «مدير مطعم», «محاسبة محل»: the place word belongs to the job here
_ROLE_BEFORE_PLACE_RE = re.compile(
    r"(?:^|\s)(?:كابتن|موظف|موظفة|كومي|عامل|عاملة|عمال|مسؤول|مسؤولة|مدير|مديرة|محاسب|محاسبة|مستخدم|مستخدمة|مشرف|مشرفة|"
    r"شيف|معلم|معلمة|معلّم|سائق|مندوب|بائع|بائعة|مساعد|مساعدة)$"
)
_DANGLING_PREP_RE = re.compile(r"(?:^|\s)(?:في|لدى|ضمن|عند|مع|ب|ل|لـ|و)$")

# English sentence titles
_EN_SENTENCE_RE = re.compile(
    r"^(?:(?:an?|the)\s+)?(?:(?:highly\s+)?(?:experienced|qualified|motivated|talented|skilled|dedicated|passionate)\s+)*"
    r"(?P<role>[A-Za-z][A-Za-z&/().,'\- ]{2,60}?)\s+"
    r"(?:to\s+(?:join|lead|support|work|manage|help)|who\s|that\s|is\s+(?:required|needed|wanted)|are\s+(?:required|needed|wanted)|"
    r"wanted\b|needed\b|required\b)",
    re.I,
)


def _words(s: str) -> int:
    return len(s.split())


def _cities(text: str) -> list[str]:
    text = re.sub(r"[/\\|]", " ", text or "")
    return tx.cities_from_text(text) or tx.tr_cities_from_text(text)


def _is_place(seg: str) -> bool:
    seg = re.sub(r"\([^()]*\)", " ", seg).strip(" -–،,.")  # «اللاذقية (قسطل معاف)» is still a place
    if not seg:
        return True
    if _AREA_RE.search(seg):
        return True
    return _words(seg) <= 4 and bool(_cities(seg))


def _top_level_parts(s: str) -> list[str]:
    """Split on commas that are not inside brackets: «سائق (بخبرة، دوام 9) شركة، حلب» → 2 parts."""
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch in "،," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur).strip())
    return [x for x in parts if x]


def _drop_place_tail(s: str) -> str:
    """«…، حي الجلاء، حماة» → «…»: trailing comma parts that are places."""
    parts = _top_level_parts(s)
    n = len(parts)
    while len(parts) > 1 and _is_place(parts[-1]):
        parts.pop()
    return s if len(parts) == n else "، ".join(parts)


def _employer_from(biz: str) -> str:
    """«مركز طبي في أبو رمانة» → «مركز طبي»; a lone «شركة» says nothing, so it's dropped."""
    biz = _drop_place_tail(biz)
    biz = re.split(r"\s+(?:في|قرب|ضمن|بجانب|مقابل|خلف)\s+", biz, maxsplit=1)[0].strip(" -–،,.")
    return biz if _words(biz) >= 2 and len(biz) <= 50 else ""


def _split_business(s: str) -> tuple[str, str]:
    """«عاملات تعبئة وتغليف (تدريب متاح) معمل أدوية» → («عاملات تعبئة وتغليف (تدريب متاح)», «معمل أدوية»)."""
    m = re.search(r"\)", s)
    if m and m.end() < len(s):
        head, rest = s[:m.end()].strip(), s[m.end():].strip()
        if rest and _BUSINESS_RE.match(rest):
            return head, rest
        if rest and (_is_place(rest) or _words(rest) <= 4):
            return head, ""  # «(ريلز معماري) مزة فيلات غربية»: what's left is a place
    depth_at = []
    depth = 0
    for ch in s:
        depth_at.append(depth)
        depth += (ch == "(") - (ch == ")")
    for bm in _BUSINESS_RE.finditer(s):
        before = s[:bm.start()].strip()
        if (depth_at[bm.start()] == 0 and _words(before) >= 2 and not _DANGLING_PREP_RE.search(before)
                and not _ROLE_BEFORE_PLACE_RE.search(before) and "+" not in s[bm.start():]):
            return before, s[bm.start():].strip()
    return s, ""


def _trim_parens(s: str) -> str:
    """Keep a short note in brackets («(بخبرة)»), drop a long one («(دوام مسائي 4 عصراً 12 ليلاً)»)."""
    def keep(m: re.Match) -> str:
        inner = m.group(1)
        if _words(inner) <= 3 or (re.search(r"[A-Za-z]", inner) and not re.search(r"[ء-ي]", inner) and _words(inner) <= 6):
            return m.group(0)  # a short note, or the English name of the job
        return ""
    return re.sub(r"\s*\(([^()]*)\)", keep, s).strip()


def tidy_title(title: str, source: str = "", employer: str = "") -> tuple[str, str]:
    """(display title, employer found in the title or ""). Returns the title unchanged when unsure."""
    t = re.sub(r"\s+", " ", (title or "")).strip()
    if not t:
        return t, ""
    found_emp = ""

    # English sentence → the role
    if re.search(r"[A-Za-z]", t) and not re.search(r"[ء-ي]", t):
        m = _EN_SENTENCE_RE.match(t)
        if m:
            role = m.group("role").strip(" -–,.")
            role = re.sub(r"^(?:an?|the)\s+", "", role, flags=re.I)
            generic = re.fullmatch(r"(?:professionals?|candidates?|individuals?|people|persons?|talents?|team\s+members?|"
                                   r"applicants?|staff|employees?|graduates?)", role, re.I)
            if 2 <= len(role) and _words(role) <= 7 and not generic:
                return role[0].upper() + role[1:], ""
        return t, ""

    m = _ANNOUNCE_RE.match(t)
    if m and _words(t[m.end():]) >= 1:
        found_emp = m.group(1).strip()
        t = t[m.end():].strip()

    lead = re.match(r"^(?:مطلوب|مطلوبة|مطلوبين|نبحث عن|نحتاج|بحاجة الى|بحاجة إلى|يلزم|يلزمنا)\s*[:：-]?\s+", t)
    if lead and _words(t[lead.end():]) >= 1:
        t = t[lead.end():]
    short = _drop_place_tail(t)
    if source == "jobinsyria" or _words(short) > 7 or ")" in short:
        head, biz = _split_business(short)
        if head != short and _words(head) >= 1:
            short = head
            if biz and not found_emp:
                found_emp = _employer_from(biz)
    if _words(short) > 3:
        tm = _WORK_IN_TAIL_RE.search(short)
        if tm and _cities(tm.group(0)):
            cut = short[:tm.start()].strip()
            cut = re.sub(r"\s+(?:لشركة|لدى|في)\s*$", "", cut).strip()
            if _words(cut) >= 2:
                short = cut
    short = _trim_parens(short) if _words(short) > 6 else short
    short = _drop_place_tail(short)
    short = short.strip(" -–،,.:+")
    if len(short) < 3:
        return t, found_emp
    if employer:
        found_emp = ""
    return short, found_emp
