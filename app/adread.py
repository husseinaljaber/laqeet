"""Read an employer's own words («مطلوب محاسب لشركة النور بدمشق…») into the fields of the posting form.

The collectors' reader (app/extract.py) drops an ad it isn't sure about, which is right for channels nobody checks.
Here the employer is looking at the form: every field we do find is filled, and the rest is left for them to write.
"""
from __future__ import annotations

import re

from . import direct_apply as da
from . import taxonomy as tx

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_L = "ء-يًٌٍَُِّْ"  # Arabic letters and vowel marks
_CALL = re.compile(
    r"(?:المسمى الوظيفي|الوظيفة|الشاغر|المطلوب)\s*[:：]\s*|"
    r"(?:تعلن|يعلن|اعلن|أعلن)[^\n:]{0,60}?(?:حاجت(?:ها|ه|نا)|توفر|رغبت(?:ها|ه))\s*(?:إلى|الى|ل(?=ـ|\s*:)|لـ|عن|في توظيف|بتوظيف)?\s*(?:شاغر\s*)?[:：]?\s*|"
    r"(?<![" + _L + r"])(?:مطلوب(?:ة|ين)?|يلزمنا|بيلزمنا|لازمنا|لازمني|بدنا|بدها|بدو|بدي|محتاجين|محتاج|بحاجة|نحتاج|نبحث عن|تبحث عن|عم ندور على|عم دور على)"
    r"\s*(?:إلى|الى|لـ|ل(?=\s)|على)?\s*(?:للعمل\s*)?[:：]?\s*", re.I)
_CALL_EN = re.compile(r"(?:we(?:'re| are)\s+(?:hiring|looking for)|looking for|hiring|wanted|job title|position)\s*[:：]?\s*(?:an?\s+)?", re.I)
# where the trade ends and the rest of the sentence starts
_PLACE_WORDS = ("شركة|شركتنا|مؤسسة|منظمة|جمعية|مطعم|كافيه|كافتيريا|مقهى|محل|محلات|معمل|مصنع|ورشة|مكتب|مركز|عيادة|عيادات|مشفى|مستشفى|"
                "صيدلية|صالون|فندق|مدرسة|معهد|روضة|متجر|سوبرماركت|سوبر ماركت|مول|مخبز|فرن|استوديو|وكالة|مستودع|مغسل|مكتبة|ماركت")
_PLACE_WORDS_FOLD = _PLACE_WORDS.replace("ة", "[ةه]")
_END = re.compile(
    r"\s+(?:لل|ل|ب|في\s+|ضمن\s+|عند\s+|لدى\s+|لصالح\s+)(?:ال|ل)?(?:" + _PLACE_WORDS_FOLD + r")(?![" + _L + r"])|"
    r"\s+(?:للعمل|للدوام|تشتغل|يشتغل|يشتغلوا|ليعمل|لتعمل|براتب|راتب|الراتب|بدوام|دوام|الدوام|بخبرة|خبرة|الخبرة|بشرط|شرط|يرجى|الرجاء|للتواصل|التواصل|"
    r"تواصل|واتساب|رقمي|رقم|هاتف|العمر|عمر|يجيد|تجيد|لديه|عنده|عندها|من ال|بمنطقة|منطقة|full[- ]?time|part[- ]?time|send|needed|required|wanted|to join|in|at|for|with)(?![" + _L + r"A-Za-z])|"
    r"[،,.\n|:;!()]|\s+[-–]\s+", re.I)
_EMPLOYER = re.compile(
    r"(?<![" + _L + r"])(?:(?:لل|ل|ب|في\s+|لدى\s+)?(?:ال|ل)?)(" + _PLACE_WORDS_FOLD + r")(?![" + _L + r"])((?: +[" + _L + r"A-Za-z&.'’-]+){0,4})")
_NAME_STOP = re.compile(
    r"^(?:في|ب|بال|من|عن|على|إلى|الى|تعلن|يعلن|بدها|بدو|بدنا|بحاجة|براتب|راتب|الراتب|دوام|بدوام|للعمل|للتواصل|التواصل|تواصل|خبرة|بخبرة|مع|و|رقم|رقمي|"
    r"واتساب|منطقة|بمنطقة|حي|شارع|قرب|جانب|مطلوب|شرط|بشرط|من)$")
_PERSON = {**dict.fromkeys(("بنت", "صبية", "موظفة", "فتاة", "آنسة", "انسة"), "موظفة"), **dict.fromkeys(("شب", "شاب", "موظف", "عامل"), "موظف"),
           **dict.fromkeys(("شباب", "موظفين", "عمال"), "موظفين")}
_NOT_TITLE = re.compile(r"^(?:مرحبا|السلام|هاي|hello|hi|عاجل|فرصة عمل|وظيفة شاغرة|إعلان|اعلان)\b", re.I)


def _cities(text: str) -> tuple[list[str], list[str]]:
    return tx.cities_from_text(text), tx.tr_cities_from_text(text)


def _places_in(word: str) -> bool:
    w = re.sub(r"^(?:بال|بـ|ب|في)", "", word)
    return any(_cities(x)[0] or _cities(x)[1] for x in (word, w) if len(x) > 2)


def _trim_places(words: list[str]) -> list[str]:
    for i, w in enumerate(words):
        if _NAME_STOP.match(w) or _places_in(w) or (i and re.match(r"^ب(?:ال)?[" + _L + "]{4,}$", w)):
            return words[:i]
    return words


def _title(chunk: str) -> str:
    chunk = chunk.strip(" -–•*ـ:،.\t")
    if m := _END.search(" " + chunk):
        chunk = (" " + chunk)[:m.start()].strip()
    words = []
    for w in chunk.split():
        if words and (_NAME_STOP.match(w) or _places_in(w) or re.search(r"\d{4}", w)):
            break
        words.append(w)
    return " ".join(words[:8]).strip(" -–•*ـ:،.")


def _titles(text: str) -> list[str]:
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    found: list[str] = []
    m = _CALL.search(text) or _CALL_EN.search(text)
    if m:
        rest = text[m.end():].lstrip(" ـ:：\n")
        for line in rest.split("\n"):  # «بحاجة إلى:» and then a list
            if not (b := re.match(r"\s*(?:[-–•*✅🔹▪️]+|\d+[.)-])\s*(.+)", line)):
                break
            found.append(_title(b.group(1)))
        if not found:
            found.append(_title(rest.lstrip()))
    elif m := re.search(r"^(.{3,60}?)\s+(?:needed|required|wanted)\b", text, re.I | re.M):
        found.append(_title(m.group(1)))
    if not any(found) and lines and not _NOT_TITLE.match(lines[0]):
        t = _title(lines[0])
        from .jobtitle import names_a_job
        if names_a_job(t):
            found.append(t)
    if len(found) == 1:  # «شيف شاورما وعامل جلي»: two jobs on one line
        from .jobtitle import names_a_job
        a, sep, b = found[0].partition(" و")
        if sep and " " in b and names_a_job(a) and names_a_job(b):
            found = [a, b]
    return list(dict.fromkeys(t for t in found if len(t) >= 3))[:6]


def _employer(text: str, city: str | None) -> str | None:
    best = None
    for m in _EMPLOYER.finditer(text):
        name = _trim_places(m.group(2).split())
        if name:
            return f"{m.group(1)} {' '.join(name)}".strip(" .،")[:120]
        best = best or m.group(1)
    return f"{best} في {city}" if best and city else best


def _details(text: str, contacts: list[str]) -> str:
    """The ad without its contact lines: those have fields of their own, and the site shows them on a button."""
    out = []
    for line in text.split("\n"):
        bare = re.sub(r"\D", "", line.translate(_DIGITS))
        if any(c in bare or c.lstrip("0") in bare for c in contacts) or "@" in line or re.search(r"https?://|wa\.me", line):
            rest = re.sub(r"[\d+\s()-]{8,}|\S+@\S+|https?://\S+|wa\.me\S*", " ", line.translate(_DIGITS))
            rest = re.sub(r"(?:و?لل?تواصل|التواصل|واتساب|واتس|هاتف|موبايل|رقمي|الرقم|رقم|اتصال|عبر|على|(?:ا|إ)?رسال السيرة(?: الذاتية)?|send cv to|email|إيميل|ايميل)\s*[:：/]?", " ", rest, flags=re.I)
            line = re.sub(r"\s+", " ", rest).strip(" -–:،,./")
            if len(line) < 12:
                continue
        out.append(line.rstrip())
    return "\n".join(out).strip()[:3000]


def _pay(text: str) -> str | None:
    """«2500000 ليرة دوام مسائي»: only the pay, the rest has its own field."""
    return re.split(r"\s+(?:و?ال)?(?:دوام|بدوام|خبرة|مع|للتواصل|التواصل|من الساعة)(?![" + _L + "])", tx.salary(text) or "")[0].strip(" ،,-") or None


def read(text: str) -> dict:
    """Fields for the form; a field that isn't in the ad is None. `titles` has every job the ad names."""
    text = re.sub(r"[ \t]+", " ", (text or "").replace("\r", "")).strip()[:3000]
    plain = text.translate(_DIGITS)
    sy_phones, tr_phones = tx.phones(plain), tx.phones_tr(plain)
    sy, tr = _cities(plain)
    country = "tr" if (tr and not sy) or (tr_phones and not sy_phones and not sy) else "sy"
    cities, phones = (tr, tr_phones) if country == "tr" else (sy, sy_phones)
    city = next((c for c in cities if not c.startswith("عدة")), None)
    emails = tx.emails(plain)
    link = next((da.strip_tracking(u) for u in tx.urls(plain)
                 if "wa.me" not in u and not (da.is_disallowed_offline_url(u) or da.is_strict_portal_wrapper(u) or da.is_shortener(u))), None)
    titles = _titles(plain)
    first = titles[0] if titles else ""
    employer = _employer(plain, city)
    if first in _PERSON and employer:  # «بدي بنت تشتغل بمحل ألبسة»: who, but not what for
        first = titles[0] = f"{_PERSON[first]} للعمل في {employer.split(' في ')[0]}"
    return {
        "titles": titles, "title": first or None, "country": country, "city": city, "employer": employer,
        "phone": phones[0] if phones else None, "email": emails[0] if emails else None, "apply_url": link,
        "salary": _pay(plain), "shift": tx.shift(plain), "experience": tx.experience_years(plain),
        "gender": tx.gender(first) or (tx.gender(plain) if len(titles) < 2 else None), "education": tx.education_from_text(plain),
        "remote": "عن بعد" in tx.job_tags(plain), "details": _details(text, [*sy_phones, *tr_phones]) or None,
    }
