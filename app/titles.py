"""Shorter, cleaner job titles for display.

Many sites put the whole ad line in the title: «عاملة جلي (دوام مسائي 4 عصراً 12 ليلاً) فندق ومطعم بيت الشرق، حي الجلاء،
حماة», or an English sentence: «experienced Project Manager to join our team in Damascus (On site)». The card already
shows the employer and the city, so the title keeps the job itself: «عاملة جلي», «Project Manager».

Display only: the stored title (used for search and duplicate matching) is never changed, so this is safe to tune.

Also: «CONSORTIUM MANAGER (INT11988)» → «Consortium Manager»; «Associate Projects Officer - Daily Paid Opportunity -
Grade 14 - Syria Field Office» → «Associate Projects Officer»; and a slogan or heading that names no job («هل تمتلك
الشغف…», «فرصة استشارية», «Join Mehad Organization») → the job named in the ad text, when the text names exactly one.
"""
from __future__ import annotations

import re

from . import taxonomy as tx
from .translate import ADJS, NOUNS, PLACES, ROLES, _PLACE_PHRASES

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


_COUNTRY_RE = re.compile(r"^(?:(?:في|ب)\s*)?(?:سوريا|سورية|تركيا|الجمهورية العربية السورية)$")


def _is_place(seg: str) -> bool:
    seg = re.sub(r"\([^()]*\)", " ", seg).strip(" -–،,.")  # «اللاذقية (قسطل معاف)» is still a place
    if not seg:
        return True
    if _AREA_RE.search(seg) or _COUNTRY_RE.match(seg):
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


_MAIN_CITIES = frozenset(tx.fold(c) for c in (*tx.CITIES, *tx.TR_CITIES, "حماه", "ادلب", "اسطنبول", "استنبول", "الشام",
                                              "عنتاب", "غازي عنتاب", "انطاكيا", "الريحانية"))


def _employer_from(biz: str) -> str:
    """«مركز طبي في أبو رمانة» → «مركز طبي»; «صيدلية بجرمانا» stays (the place says which one); «مطعم بدوام» → ""."""
    biz = re.sub(r"\s*\([^()]*\)", " ", biz)
    biz = _drop_place_tail(biz)
    biz = re.split(r"\s+(?:الواقع|الواقعة|الكائن|الكائنة|براتب|راتب|الراتب|اجور|أجور|بدوام|دوام|للعمل|يرجى|للتواصل|للتقديم|"
                   r"مطلوب|يطلب|تطلب|بحاجة|مواصلات|موصلات|شرط|بشرط)(?:\s|$)", biz, maxsplit=1)[0]
    biz = re.sub(r"\s+", " ", biz).strip(" -–،,.")
    words = biz.split()
    if len(words) >= 2 and words[1] in ("ب", "بـ", "ل", "لـ"):
        return ""  # «ورشة ب المزينة»
    # a name of 2+ words without the place: «مركز طبي في أبو رمانة», «شركة شحن بإسطنبول» → drop the place
    head = re.split(r"\s+(?:في|قرب|ضمن|بجانب|مقابل|خلف|عند|ب|بـ|-|–)\s+|\s+ب(?=(?:مدينة|منطقة|منطقه|حي|شارع|ميدان|ساحة|"
                    r"ريف|مساكن|ضاحية|سوق|طريق|دوار|محافظة)(?:\s|$))", biz, maxsplit=1)[0].strip()
    ws = head.split()
    for i in range(1, len(ws)):
        if re.match(r"^(?:ب|بال|في)[ء-ي]", ws[i]) and _cities(" ".join(ws[i:])):
            head = " ".join(ws[:i])
            break
    if _words(head) >= 2:
        biz = head
    elif _words(head) == 1:  # «شركة في حلب» says no more than the city line under it; «مطعم في المزة» does
        rest = re.sub(r"^(?:في|ب|بـ)\s*|^ب(?=[ء-ي]{3})", "", biz[len(head):].strip(" -–")).strip()
        rest = re.sub(r"^(?:مدينة|مدينه|محافظة|ولاية)\s+", "", rest)
        if tx.fold(rest) in _MAIN_CITIES:
            return ""
    biz = re.sub(r"\s+(?:بريف|ريف|في|ب|ل)$", "", biz)
    return biz if 2 <= _words(biz) <= 6 and len(biz) <= 45 else ""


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
        if depth_at[bm.start()] != 0 or "+" in s[bm.start():]:
            continue
        if _DANGLING_PREP_RE.search(before) and not re.search(r"(?:^|\s)و$", before):
            stripped = re.sub(r"(?:\s+(?:للعمل|للعمل لدى|للعمل في|للعمل ضمن))?\s*(?:في|لدى|ضمن|مع|ب|ل|لـ)$", "", before).strip()
            if re.search(r"(?:^|\s)عند$", before):
                continue  # «… عند صالة الجوهرة» is a landmark, not the employer
            if _words(stripped) >= 2 and _words(s[bm.start():]) >= 2 and not _ROLE_BEFORE_PLACE_RE.search(stripped):
                return stripped, s[bm.start():].strip()
            continue
        if _words(before) >= 2 and not _ROLE_BEFORE_PLACE_RE.search(before):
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


# ---------------------------------------------------------------- English titles
# Kept in capitals by the smart case below (checked before any word list).
_ACRONYMS = frozenset("""
UN UNDP UNHCR UNICEF UNFPA UNOPS UNRWA UNESCO UNHAS UNDSS UNMAS UNIDO UNEP OCHA WFP WHO IOM FAO ILO ICRC IFRC SARC
NGO INGO NGOS IT ICT HR MEAL WASH HSE EHS OHS TVET PSEA AAP GBV PSS MHPSS CCCM NFI NFIS CVA MPCA FSL ECD IDP IDPS
EORE NTS HMA GIS IM AI ML UI UX QA QC PR CEO CFO COO CTO CV SEO SMM ERP CRM SAP CAD BIM MEP HVAC CCTV GPS POS ATM
PHP SQL AWS API IOS IRC NRC DRC IMC MSF SCI SAMS ACF IDA SRD AHF PIN GOAL CARE ACTED HI NPA MAG HQ MENA NES NWS KSA
UAE USA UK EU ECHO BHA USAID GIZ KFW JICA DTM AIT ECAR SFO DPC CDDU VR AR PMP CPA ACCA CMA CFA IELTS TOEFL ESL EFL SNFI
OCC AGL BHS ERL SEP MHM IEC
F&B FMCG P&O R&D M&E B2B B2C SME SMES PMO CSR KPI LLC CO NO GS SC SB TA FT PT
""".split())
_SMALL_EN = frozenset("a an and as at by de des du en et for from in into la le les of on or per the to via vs with".split())
# Real words (title-cased even when short), from the translator's dictionary plus common short words.
_EN_WORDS = (frozenset(w for k in (*ROLES, *NOUNS, *ADJS) for w in re.findall(r"[a-z]+", k))
             | frozenset("""team lead head data unit area site food cash case loan farm desk shop work help line care safe road
part time full base chef cook host club fund bank call sale tech test tour wood yard zone hall home life land sea art law
aid oil gas air new old top key big web app hub day job pay tax lab box net car bar tea spa gym pet toy mid sub pro non
vice staff event front back main post plan risk mine fire fuel goal hire sales store field local legal airport budget
project office unit sector media travel""".split())) \
    - frozenset(a.lower() for a in _ACRONYMS)


def _smart_case(s: str) -> str:
    """«CONSORTIUM MANAGER» → «Consortium Manager»; acronyms (UNICEF, MEAL, HR) and codes (SC5, G-6) stay."""
    count = [0]

    def fix(m: re.Match) -> str:
        w, start = m.group(0), m.start()
        first = count[0] == 0
        count[0] += 1
        up, low = w.upper(), w.lower()
        prev = s[start - 1] if start else " "
        nxt = s[m.end()] if m.end() < len(s) else " "
        if up in _ACRONYMS or nxt.isdigit() or prev.isdigit():
            return up if up in _ACRONYMS else w
        if (up + nxt + s[m.end() + 1:m.end() + 2]).upper() in _ACRONYMS:  # «F&B», «P&O»
            return w
        if prev == "-" and len(w) == 1:
            return low  # «CHARGE-E» → «Charge-e»
        if low in _SMALL_EN and not first:
            return low
        if len(w) <= 4 and low not in _EN_WORDS and low not in _SMALL_EN:
            return w  # an unknown short word is most likely an acronym (CP, NTS, WASL)
        return w[0] + w[1:].lower()

    return re.sub(r"[A-Za-z]+", fix, s)


def _uncap(t: str) -> str:
    """All-capital English → normal case; in a mixed title only runs of 2+ capital words («(CALL CENTER)»)."""
    if not re.search(r"[A-Z]", t):
        return t
    if not re.search(r"[ء-ي]", t):
        letters = re.findall(r"[A-Za-z]", t)
        if not re.search(r"[a-z]", t) and len(letters) >= 4:
            return _smart_case(t)
    return re.sub(r"(?<![A-Za-z])[A-Z]{2,}(?:[ &/\-]+[A-Z]{2,})+(?![A-Za-z])",
                  lambda m: _smart_case(m.group(0)), t)


# Places named in English titles (lower case). The translator knows the big ones; these are the towns NGOs post for.
_EN_PLACE_NAMES = frozenset(PLACES) - {"remote", "roster"} | frozenset(_PLACE_PHRASES) - {
    "home based", "work from home"} | frozenset("""
khan shaykhun|khan shaykhon|khan sheikhoun|khan sheikhun|kafr nobol|kafranbel|kafr nabl|al hbit|hbit|tabni|hajin|atmeh|
atma|sarmada|harem|salqin|ariha|saraqib|jisr al-shughur|jisr ash-shughur|maarat al-numan|maarat al numan|al-bab|al bab|
jarablus|tal rifaat|tell rifaat|douma|jaramana|sahnaya|qudsaya|banias|jableh|salamiyah|salamieh|masyaf|izraa|busra|
shahba|as-suwayda|al mayadin|al-mayadin|al-bukamal|al bukamal|abu kamal|albukamal|ar-raqqa|al-raqqa|raqqah|deir-ezzor|
dier ezzor|deir ez zour|idleb|antakya|hatay|ankara|izmir|bursa|konya|sanliurfa|şanlıurfa|urfa|kilis|mersin|adana|
reyhanli|reyhanlı|kahramanmaras|kahramanmaraş|malatya|adiyaman|adıyaman|mardin|amman|beirut|lebanon|iraq|erbil|europe|
central asia|middle east|whole of syria|türkiye|turkiye|syrian arab republic|rif dimashq|damascus countryside|
aleppo countryside|northern syria|north syria|ne syria|nw syria|north-east syria|north-west syria|southern syria|
south syria|al-hasakeh|al hasakeh|hasakeh|ain al-arab|tal tamer|al-tabqa|al-qamishli|qamishly|homs countryside|
hama countryside|daraa countryside|al-sweida|tartous countryside|ras al-ain|al-hol|al hol|al-raqqa countryside|
hassakah|hassaka|hassake|hasake|hasakeh|al-hasakah city|alkasra|al-kasra|kasra|mar shurin|marshourin|hamar labdeh|rastan|
al-rastan|talbiseh|talbisa|houla|al-houla|jinderis|jandairis|jindires|sarmin|binnish|taftanaz|atarib|al-atarib|
darat izza|al-mansurah|mansurah|ayn issa|ain issa|rabia|tell abyad|ras al-ayn|ras al ayn|susat|shaddadi|al-shaddadi|
amuda|qahtaniyah|malikiyah|al-malikiyah|yabroud|nabk|zabadani|daraya|qatana|sanamayn|nawa|jasim|tafas|bosra|
palmyra|tadmur|qusayr|safita|qardaha|haffa|saraqeb|saraqib|jisr al shughur|reyhanlı|deir ezour|deir ezzour|
dier ez-zor|abu kamal city|hama city|homs city|aleppo city|idlib city|raqqa city|azaz city
""".replace("\n", "").split("|"))
_EN_PLACE_RE = re.compile(r"(?<![a-zı-ş])(?:" + "|".join(sorted((re.escape(p) for p in _EN_PLACE_NAMES if p), key=len, reverse=True))
                          + r")(?![a-zı-ş])")
_EN_PLACE_FILLER = frozenset("""al el ad as ar an and & / , - area areas city cities town towns village office field sub
sub-office suboffice governorate governorates province district region countryside rural north south east west
northern southern eastern western central northeast northwest north-east north-west based in dpc o/p op sfo wos
""".split())

# Segments of an English title that say nothing about the job itself
_EN_NOISE_RE = re.compile(
    r"^(?:daily\s+paid(?:\s+opportunit(?:y|ies))?|(?:national|international|local)(?:\s+(?:staff|position|post|consultant|"
    r"consultancy|only|recruitment|hire))?|(?:for\s+)?(?:syrian|turkish)s?(?:\s+nationals?)?(?:\s+only)?|"
    r"(?:office|home|field)[\s-]based|remote(?:ly)?|on[\s-]?site|hybrid|(?:full|part)[\s-]time|f\.?t\.?|p\.?t\.?|t\.?a\.?|fta|"
    r"temporary(?:\s+appointment)?|short[\s-]term\b.*|long[\s-]term\b.*|re-?advertised|re-?advertisement|re-?announced|"
    r"re-?posted|urgent(?:ly)?(?:\s+(?:recruitment|hiring|vacancy))?|m/f|f/m|h/f|f/h|m/w|w/m|male/female|female/male|"
    r"on[\s-]call(?:\s+position)?|(?:grade|level|g|p|gs|sb|sc|no|lica|ns|nob|noa|noc|nod)\s*[-.]?\s*[a-d]?\d{0,2}|"
    r"(?:\d+\s+)?(?:positions?|posts?|vacanc(?:y|ies)|openings?)|\d{1,3}|\d+(?:\.\d+)?\s+(?:months?|days?|weeks?|years?)|"
    r"expat(?:riate)?|[mfhwxd](?:\s*/\s*[mfhwxd]){1,2}|ecamena|ecar|eca|emro|wcar|esar|cddu|"
    r"employment\s+ad(?:vertisement)?|job\s+(?:ad|advertisement|announcement|opportunity|vacancy|offer)|"
    r"vacancy\s+announcement|(?:we(?:'|’)?re\s+|now\s+)?hiring|re-?advertisement|"
    r".*\b(?:assignment|contract)\b.*\b(?:months?|days?|weeks?|years?)\b.*|(?:int|req|job|ref|va|vn)\s*[-#]?\s*\d+.*|"
    r"(?:[a-z&]+\s+){0,5}region|contrat\s+local|local\s+contract|cdd|cdi|based\s+in\b.*|office|field|sfo|wos)$",
    re.I,
)


def _en_bare(seg: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\([^()]*\)", " ", seg)).strip(" -–—,;:/.*").lower()


def _en_noise(seg: str) -> bool:
    bare = _en_bare(seg)
    return not bare or bool(_EN_NOISE_RE.match(bare))


def _en_place(seg: str) -> bool:
    """«Homs and Aleppo», «Hama, Lattakia and Daraa Areas», «Syria Field Office», «DPC O/P Istanbul»."""
    bare = _en_bare(seg)
    if not bare:
        return False
    rest = _EN_PLACE_RE.sub(" ", bare)
    if rest == bare:
        return False
    return all(w in _EN_PLACE_FILLER for w in re.findall(r"[^\s,]+", rest))


def _en_mentions_place(seg: str) -> bool:
    bare = _en_bare(seg)
    return bool(bare) and len(bare.split()) <= 4 and bool(_EN_PLACE_RE.search(bare))


def _dash_parts(s: str, en: bool) -> list[str]:
    """Split on dashes that separate parts («A - B», «A– B», «A -B»), never inside brackets or a word («Non-Technical»)."""
    sep = re.compile(r"\s+[-–—|]\s*|\s*[-–—|]\s+|–|—" if en else r"\s+[-–—|]\s*|\s*[-–—|]\s+")
    parts, depth, last = [], 0, 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            m = sep.match(s, i)
            if m and m.end() > i:
                parts.append(s[last:i])
                last = i = m.end()
                continue
        i += 1
    parts.append(s[last:])
    return [p.strip() for p in parts if p.strip()]


def _tidy_en(t: str) -> str:
    """Drop what is not the job from an English title: codes, grades, contract terms, places, «Daily Paid Opportunity»."""
    t0 = t
    t = re.sub(r"^(?:[A-Z]{1,4}[-\s#]?)?\d{2,5}[-/]\d{2,4}\s+(?=[A-Za-z])", "", t)  # «VA058-2026 Site Maintenance…»
    t = re.sub(r"\s*[*x×]\s*\d{1,2}\s*$", "", t)  # «Field Casual Worker*3»
    t = re.sub(r"\)\s*[-–—]\s*(?=[A-Za-z])", ") - ", t)  # «Officer (Roster)-Hama»
    t = re.sub(r"(\s*)\(\s*([^()]*?)\s*\)", lambda m: " " if _en_noise(m.group(2)) or _en_place(m.group(2))
               else f"{m.group(1)}({m.group(2)})", t)
    t = re.sub(r"\s*\([^()]*$", "", t)  # an unclosed bracket at the end
    t = re.sub(r"\s+", " ", t).strip()
    parts = _dash_parts(t, en=True)
    while len(parts) > 1 and (_en_place(parts[0]) or (_en_noise(parts[0]) and not _EN_ROLE_IN_RE.search(parts[0]))):
        parts.pop(0)  # «Syria - Damascus - Joint Initiatives Manager», «CONTRAT LOCAL - CHARGE-E DE GESTION»
    if len(parts) == 1 and (_en_place(parts[0]) or _en_noise(parts[0])):
        return t0  # «CDDU - SYRIA»: no job in it at all
    if parts:
        keep = [parts[0]]
        for p in parts[1:]:
            if _en_noise(p) or _en_place(p) or _en_mentions_place(p) or _en_unknown_name(p):
                continue
            p = _en_trailing_place(p)
            room = 9 if _words(keep[0]) <= 2 else 7  # «Assistant - Support to the Pharmaceutical Sector»
            if _words(_en_bare(p)) > 4 and _words(keep[0]) > 2:
                break
            if _words(keep[0]) + _words(p) > room:
                p = re.sub(r"\s*\([^()]*\)", "", p).strip()
            if p and _words(keep[0]) + _words(p) <= room:
                keep.append(p)  # «Vocational Training Instructor - Welding and Sheet Metal»
            break
        t = " - ".join(keep)
    commas = _top_level_parts(t)
    while len(commas) > 1 and (_en_noise(commas[-1]) or _en_place(commas[-1]) or _en_unknown_name(commas[-1])
                               or (_en_mentions_place(commas[-1]) and _en_other_words(commas[-1]) <= 2)):
        commas.pop()  # «Electrical Engineer, Aleppo, Damascus, Homs, Syria»
    t = ", ".join(commas)
    t = _en_trailing_place(t)
    t = re.sub(r"\s+(?:G|GS|P|NO|SB|SC)-?\d{1,2}$", "", t)  # «Education Technical Assistant G4»
    t = re.sub(r"\s+[-–(]?\s*(?:part|full)[\s-]time\)?$", "", t, flags=re.I)
    t = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", t))
    t = re.sub(r"\s+,", ",", re.sub(r"\s+", " ", t)).strip(" -–—,;:/*")
    return t if len(t) >= 3 else t0


def _en_trailing_place(t: str) -> str:
    """«Site Maintenance Assistant Qamishli» → «Site Maintenance Assistant»; «… Manager for Syria» → «… Manager»."""
    for n in (4, 3, 2, 1):
        words = t.split()
        if len(words) > n + 1:
            tail = " ".join(words[-n:])
            if _en_place(tail) and ")" not in tail:
                head = re.sub(r"\s+(?:for|in|at|based|-|–)$", "", " ".join(words[:-n]), flags=re.I)
                if _words(head) >= 2 or _EN_ROLE_END_RE.search(head):
                    return head
                break
    return t


def _en_other_words(seg: str) -> int:
    rest = _EN_PLACE_RE.sub(" ", _en_bare(seg))
    return len([w for w in re.findall(r"[^\s,]+", rest) if w not in _EN_PLACE_FILLER])


_EN_PLACE_PREFIX = frozenset("""al el ad ar as ash at az kafr kfar tal tell deir dayr ain ayn jabal jebel khan ras bab
abu umm maarat jisr qasr beit bayt mar wadi sheikh shaykh bir hamar""".split())


def _en_unknown_name(seg: str) -> bool:
    """«Mar Shurin», «Al-Rastan», «Hamar Labdeh»: a Syrian place name (Al-, Kafr, Tal, Deir…) that no list knows."""
    bare = re.sub(r"\([^()]*\)", " ", seg).strip(" -–—,")
    raw = bare.split()
    if not 1 <= len(raw) <= 3 or raw[0].split("-")[0].lower() not in _EN_PLACE_PREFIX:
        return False
    words = [w for w in re.split(r"[\s-]+", bare) if w]
    if not all(re.fullmatch(r"[A-Z][a-z']+", w) for w in words):
        return False
    return not any(w.lower() in _EN_WORDS or w.upper() in _ACRONYMS or w.lower() in _SMALL_EN
                   for w in words if w.lower() not in _EN_PLACE_PREFIX)


_EN_ROLE_ALT = "|".join(sorted(map(re.escape, ROLES), key=len, reverse=True))
_EN_ROLE_END_RE = re.compile(r"\b(?:" + _EN_ROLE_ALT + r")\s*$", re.I)
_EN_ROLE_IN_RE = re.compile(r"\b(?:" + _EN_ROLE_ALT + r")\b", re.I)


# ---------------------------------------------------------------- Slogans and headings → the job named in the text
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿←-⇿■-◿️‍⃣]")
_GENERIC_WORD = r"(?:فرص|فرصة|فرصه|وظائف|وظيفة|وظيفه|شاغر|شواغر|شاغرا|شاغراً|إعلان|اعلان|إعلانات|اعلانات)"
_GENERIC_TITLE_RE = re.compile(
    r"^" + _GENERIC_WORD + r"(?:\s+(?:عمل|العمل|وظيفية|وظيفيه|وظيفي|وظيفيا|وظيفياً|توظيف|التوظيف|شاغرة|شاغره|متعددة|متنوعة|"
    r"متنوعه|جديدة|جديده|جديد|مهنية|مهنيه|استشارية|استشاريه|للعرب|الوظائف|مميزة|ذهبية|واسعة|واسعه|متاحة|متاحه|اليوم|عاجلة|"
    r"عاجل|توظيف))*(?:\s+(?:في|ب|لدى|مع|ضمن)\s*[^()]{0,40})?$"
)
_SENTENCE_RE = re.compile(
    r"^(?:هل|اذا|إذا|سيكون|كن|كوني|انضم|انضمي|نحن|يسر|يسرنا|يسعد|يسعدنا|تلتزم|يلتزم|تعمل|يعمل|تدعو|يدعو|ندعو|تسعى|يسعى|"
    r"نسعى|نتطلع|تتطلع|هي|هو|ابدأ|ابدا|اكتشف|احصل|لا تفوت|لا تفوّت|من الجامعة|المزيد من|جديدة مع|تبحث|يبحث|نبحث|أبحث|"
    r"ابحث|تعلن|يعلن|نعلن|أعلنت|اعلنت|أعلن|اعلن)(?:\s|$)|[؟?!]|\s(?:هي|هو)\s"
)
_EN_TASK_RE = re.compile(
    r"^(?:good|strong|excellent|ability|knowledge|experience|proven|fluent|minimum|at\s+least|deliver|coordinate|"
    r"identify|raise|greet|ensure|support|conduct|provide|prepare|monitor|maintain|develop|assist|manage|facilitate|"
    r"organi[sz]e|implement|collect|review|participate|follow|plan|track|handle|answer|receive|keep|perform|carry|"
    r"contribute|promote|build|establish|strengthen|join|we|we're|we’re|our|the|a|an|this|hiring|vacancy|career|job)\b",
    re.I,
)
_AR_ROLE_START = re.compile(
    r"^(?:مستشار|منسق|مسؤول|مسئول|مدير|محاسب|مهندس|طبيب|ممرض|سائق|مساعد|موظف|عامل|فني|مدرس|معلم|بائع|كاشير|سكرتير|صيدلاني|"
    r"مصمم|مبرمج|أخصائي|اخصائي|مشرف|حارس|طباخ|شيف|نادل|مسوق|مترجم|خياط|كهربائي|حلاق|مربي|باحث|ميسر|مدرب|قائد|عضو|منشط|"
    r"مراقب|مدقق|مندوب|ضابط|خبير|استشاري|مختص|إداري|اداري|محرر|كاتب|مصور|مونتير|مقدم|مذيع|أمين|امين|موزع|نجار|حداد|دهان|"
    r"سباك|ميكانيكي|لحام|حلواني|فران|خباز|قابلة|مخبري|معالج|مرشد|محامي|رئيس|نائب|متطوع|ممثل|مستلم|منظف|معاون|عاملة|موظفة|مديرة|"
    r"حرس|سكرتاريا|مسوّق|وجه\s+إعلاني|وجه\s+اعلاني|موديل|عارض|مضيف|كومي|معلّم|صيدلانية|صيدلانيه|ممرضة|محاسبة|مندوبة)"
)
_ROLE_CUT_RE = re.compile(
    r"\s*(?:[.،,؛;!؟?>|«»\"]|\s[-–—]\s|\n)|\s+(?:مكان|مقر|الموقع|تعلن|تبحث|يبحث|نبحث|للانضمام|للعمل|لدعم|لدى|ضمن|يتمتع|تتمتع|"
    r"يمتلك|تمتلك|لديه|لديها|يجيد|تجيد|يتقن|تتقن|ذو|ذات|بخبرة|بشرط|شرط|الشروط|المهام|عدد|نوع|طبيعة|براتب|الراتب|دوام|للتقديم|"
    r"التقديم|يرجى|في\s+(?:مدينة|محافظة|منطقة|مركز|مشفى|مكتب|شركة|فرع)|Location|Duty|Deadline)(?=\s|$|[:：])",
    re.I,
)
_ROLE = r"([^\n]{2,90})"
_TEXT_ROLE_RES = [  # in order of trust: the first pattern that names a job wins
    re.compile(r"^\s*(?:إعلان|اعلان)\s+(?:وظيفة|وظيفه)(?:\s+شاغرة)?\s*[:：]\s*([^\n]{2,90})$", re.M),  # the ad's own title line
    re.compile(r"شاغر\s+وظيفي\s*[-–—:|：]\s*" + _ROLE),
    re.compile(r"(?:وظيفة|فرصة)\s+شاغرة\s*[-–—:|：]\s*" + _ROLE),
    re.compile(r"(?:المسم[ىي]|المنصب|الشاغر)\s*الوظيف[يى]\s*[:：]\s*" + _ROLE),
    re.compile(r"(?<![ء-ي])(?:لمنصب|لشغل\s+منصب|لشغل\s+وظيفة|بمنصب|بمسمى|لوظيفة)\s+" + _ROLE),  # not «المنصب»
    re.compile(r"(?:فرصة|فرص)\s+(?:عمل|استشارية|توظيف|تطوع|تطوّع)\s*[|:：–—-]\s*" + _ROLE),
    re.compile(r"\b(?:Vacancy\s+Announcement|Job\s+Title|Position(?:\s+Title)?|Vacancy)\s*[:：–—-]\s*"
               r"([A-Za-z][A-Za-z &/()+.,'-]{2,70}?)(?=\s*(?:\n|$|[ء-ي]|\s[-–—|]\s|\b(?:Location|Duty|Deadline)\b))", re.I),
    re.compile(r"(?<![ء-ي])(?:تبحث|يبحث|نبحث|أبحث|ابحث)\s+(?:[^\n]{0,60}?\s)?عن\s+" + _ROLE),
    re.compile(r"(?<![ء-ي])(?:لاستقطاب|لتعيين|لتوظيف|حاجتها\s+(?:إلى|الى|ل)|حاجته\s+(?:إلى|الى|ل))\s*" + _ROLE),
    re.compile(r"^\s*(?:مطلوب|مطلوبة|يلزمنا)\s+" + _ROLE, re.M),  # read in the first lines only (see below)
]
_NOT_A_ROLE_RE = re.compile(
    r"^(?:" + _GENERIC_WORD[3:-1] + r"|عدة|عده|مجموعة|مجموعه|كوادر|أصحاب|اصحاب|متقدم|متقدمين|متقدمات|الراغبين|الراغبات|"
    r"أشخاص|اشخاص|شخص|مرشحين|مرشحات|الوظائف|الشواغر|شغل|فتح|تخصيص|توفر|توفير|العمل|عمل)(?:\s|$)|التالية|الآتية|الاتية|"
    r"التالي|الآتي|الاتي|^(?:موظفين|موظفات|عمال|عاملين|شباب|صبايا)(?:\s+(?:مؤهلين|مؤهلات|جدد|متميزين|للعمل))?$"
)


def _clean_line(s: str) -> str:
    s = _EMOJI_RE.sub(" ", s).replace("_", " ")  # «#المسمى_الوظيفي:»
    s = re.sub(r"^[\s•▪◾◽*#\-–—>]+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _cut_role(s: str) -> str:
    s = s.strip(" -–—:|*#")
    m = _ROLE_CUT_RE.search(s, 2)
    if m:
        s = s[:m.start()]
    return s.strip(" -–—:|،,.*")


def _good_role(r: str) -> bool:
    """A job name: short, not «فرص عمل…» or «الشواغر التالية», and with a job word in it («محاسب», «Officer»)."""
    if not (2 <= len(r) <= 70 and 1 <= _words(r) <= 8 and re.match(r"[ء-يA-Za-z]", r)):
        return False
    if _NOT_A_ROLE_RE.search(r) or re.match(r"^(?:في|من|على|إلى|الى|عن|مع|ل|ب)\s", r):
        return False
    bare = re.sub(r"[\u064B-\u0652\u0640]", "", r)  # harakat and tatweel: «مُدير» is «مدير»
    return bool(_AR_ROLE_START.match(bare) or _EN_ROLE_IN_RE.search(bare))


def _role_from_text(title: str, text: str) -> str:
    """The one job an ad names («… لمنصب حارس (Guard) للعمل في…» → «حارس (Guard)»), or "" if none or several."""
    lines = [ln for ln in (_clean_line(x) for x in f"{title}\n{text}".splitlines()) if ln]
    body = "\n".join(lines[:80])
    many = bool(_LIST_POST_RE.search(body))  # «… ضمن الشواغر التالية:» lists several jobs
    for i, rx in enumerate(_TEXT_ROLE_RES):
        if many and i:
            break
        found: dict[str, str] = {}
        for m in rx.finditer(body if i < len(_TEXT_ROLE_RES) - 1 else "\n".join(lines[:3])):
            r = _cut_role(m.group(1))
            if _good_role(r):
                found.setdefault(re.sub(r"\([^()]*\)|\s+|/ة|ة", "", r), r)  # «حارس (Guard)» and «حارس» are one job
        if found:
            keys = sorted(found, key=len)
            if all(k.startswith(keys[0]) for k in keys):
                return found[keys[0]]  # «موظفة مبيعات» and «موظفة مبيعات متميزة»: one job, the plain name
            return ""  # several different jobs: don't pick one
    # «📢 فرص عمل في مهاد / 📍 حلب / 🔹 مستشار طبي»: one short line near the top that is a job
    if many:
        return ""
    shorts = [ln for ln in lines[1:12] if _words(ln) <= 5 and _AR_ROLE_START.match(ln) and _good_role(ln)
              and not re.match(r"^\S+\s+(?:عن|على|في|ب|من|مع|إلى|الى)(?:\s|$)", ln)]
    return shorts[0] if len(set(shorts)) == 1 else ""


_LIST_POST_RE = re.compile(r"(?:الشواغر|الوظائف|للوظائف|للشواغر|الاختصاصات|التخصصات|المجالات|المناصب|للمناصب|الفرص|المهن)\s+"
                           r"(?:الشاغرة\s+)?(?:التالية|الآتية|الاتية)|following\s+(?:positions|vacancies|roles)", re.I)
_COUNT_RE = re.compile(
    r"(\d{1,4})\s+(?:شاغرا|شاغراً|شاغر|شواغر|وظيفة|وظيفه|وظائف|فرصة|فرصه|فرص)\s*(?:وظيفيا|وظيفياً|وظيفي|وظيفية|عمل)?\s+"
    r"(?:لدى|في|مع)\s+([^\n،,.|]{3,70})"
)


def _needs_text(t: str) -> bool:
    if re.search(r"[ء-ي]", t):
        if _ANNOUNCE_RE.match(t) or _NEED_RE.match(t):
            return False  # «تعلن شركة X عن حاجتها لمحاسب»: the job is in the title
        return bool(_SENTENCE_RE.search(t) or _GENERIC_TITLE_RE.match(t) or _EMOJI_RE.search(t))
    return bool(_EN_TASK_RE.match(t)) and (not _EN_ROLE_END_RE.search(t) or _words(t) >= 7)


def _calm_slogan(t: str) -> str:
    """«🎨 فرصة تطوّع مميزة في قسم الإعلام!» → «فرصة تطوّع في قسم الإعلام»: no emoji, no hype, the first clause."""
    s = re.sub(r"\s+", " ", _EMOJI_RE.sub(" ", t)).strip()
    first = re.split(r"\s*[!؟?]+\s*", s)[0].strip()
    if _words(first) >= 2:
        s = first
    s = re.sub(r"\s+(?:ذهبية|ذهبيه|مميزة|مميزه|رائعة|رائعه|حصرية|حصريه|استثنائية|مذهلة)(?=\s|$)", "", s)
    return s.strip(" -–—!؟?.،,")


# ---------------------------------------------------------------- The display title
_LEAD_RE = re.compile(
    r"^(?:من\s+رسائلكم|من\s+رسائلكن|وصلنا)\s*[:：-]?\s*|"
    r"^(?:مطلو+ب|مطلو+بة|مطلوبين|نبحث عن|أبحث عن|ابحث عن|نحتاج|بحاجة الى|بحاجة إلى|يلزم|يلزمنا)\s*[:：-]?\s+|"
    r"^(?:نعلن|نحن)\s+عن\s+حاجتنا\s+(?:إلى|الى|ل)\s*|"
    r"^(?:إعلان|اعلان)\s+(?:استقطاب|توظيف|تعيين)\s*(?:ل(?=[ء-ي]{3}))?\s*|"
    r"^(?:فرصة|فرص)\s+(?:عمل\s+)?(?:مميزة|ذهبية|رائعة|حصرية|جديدة|متاحة)\s*ل(?=[ء-ي]{3})|"
    r"^شاغر\s+(?!وظيفي|وظيفيا|عمل)(?=[ء-ي]+\s+[ء-ي])|"
    r"^(?:رفد|تعزيز)\s+(?:فريق|كادر)\s+(?:عمل)?(?:ها|ه|نا)?\s*(?:بـ|ب)\s*"
)
_EMP_TAIL_RE = re.compile(r"\s+لدى\s+(?P<emp>(?:[ء-ي]+(?:\s+[ء-يA-Za-z&]+){1,5})|[A-Z][A-Za-z&]{2,}(?:\s+[A-Za-z&]+){0,3})$")
# «شركة SUBUL CARGO عن حاجتها إلى موظف…» (the site dropped «تعلن»)
_NEED_RE = re.compile(r"^(?P<emp>(?:شركة|شركه|مؤسسة|مؤسسه|مطعم|مركز|معمل|مصنع|منظمة|جمعية|مكتب)\s.{2,60}?)\s+(?:عن\s+)?"
                      r"(?:حاجتها|حاجته)\s+(?:الى|إلى|ل|لـ)\s*")
# Words that are part of a place at the end of a title: «… محافظة دير الزور», «… مكتب حلب المركزي», «… قرب طريق الباب»
_AR_PLACE_WORDS = frozenset("""محافظة محافظه مدينة مدينه منطقة منطقه ريف بريف حي بحي شارع بشارع ساحة مشروع مساكن ضاحية بلدة
قرية طريق اوتوستراد أوتوستراد دوار جانب بجانب قرب بالقرب مقابل خلف بجوار لمكتب بمكتب لفرع بفرع داخل المركزي الرئيسي
الشمالي الجنوبي الشرقي الغربي الشمالية الجنوبية الشرقية الغربية شمال جنوب شرق غرب وسط الأوروبية الأوروبي الاسيوية
الآسيوية سوريا سورية تركيا و""".split())
_AR_NOT_CITY = frozenset(["الشام", "بالشام", "للشام"])
_AR_PREP = frozenset("في ب من إلى الى ل لـ ضمن داخل عند".split())
_AR_COUNTRIES = frozenset("سوريا سورية بسوريا بسورية تركيا بتركيا لبنان العراق الأردن الاردن".split()) | {
    "الجمهورية العربية السورية"}


def _city_full(phrase: str) -> bool:
    """The whole phrase is one place name («دير الزور», «بأشرفية صحنايا», «ركن الدين»), not words with a city in them."""
    f, ft = tx.fold(phrase), tx._fold_tr(phrase)
    return (any(rx.fullmatch(f) for _, rx in tx._CITY_RE) or any(rx.fullmatch(f) for _, rx in tx._NEIGHBORHOOD_RE)
            or any(rx.fullmatch(ft) for _, rx in tx._TR_CITY_RE))


def _is_city_words(ws: list[str]) -> bool:
    phrase = " ".join(ws)
    if phrase in _AR_NOT_CITY or not re.fullmatch(r"[ء-يA-Za-zÇĞİÖŞÜçğıöşü' ]+", phrase):
        return False
    return phrase in _AR_COUNTRIES or _city_full(phrase)


def _place_word(w: str) -> bool:
    return w in _AR_PLACE_WORDS or (len(w) > 3 and w[0] == "ب" and w[1:] in _AR_PLACE_WORDS)  # «بمدينة», «بمساكن»


def _trailing_places(words: list[str]) -> tuple[int, bool]:
    """Where the run of place words at the end starts, and whether it names a place (not only «شمال» or «مكتب»)."""
    i, saw_city = len(words), False
    while i > 0:
        for n in (3, 2, 1):
            if i - n >= 0 and _is_city_words(words[i - n:i]):
                i -= n
                saw_city = True
                break
        else:
            w = words[i - 1]
            if _place_word(w) or (w in ("مكتب", "فرع") and i < len(words)):
                i -= 1
                continue
            break
    return i, saw_city


def _drop_ar_place_words(s: str) -> str:
    """Drop a place at the end that has no comma or dash before it: «معلم لحام أرغون دمشق» → «معلم لحام أرغون»,
    «قابلة قانونية محافظة دير الزور» → «قابلة قانونية»; «محاسب في دمشق» stays (too short to need it), and so does
    «معلم حمص» (a cook, not a city)."""
    words = s.split()
    if not words or ")" in words[-1] or tx._FALSE_CITY_CONTEXT.search(tx.fold(s)):
        return s
    i, saw_city = _trailing_places(words)
    if not saw_city or i == len(words):
        return s
    if words[i] in ("مكتب", "فرع") and i > 0 and _ROLE_BEFORE_PLACE_RE.search(words[i - 1]):
        i += 1  # «مدير مكتب حلب» → «مدير مكتب»
    while i < len(words) and words[i] == "و":
        i += 1
    head = words[:i]
    if head and head[-1] in _AR_PREP:
        if len(words) < 4 or _words(" ".join(head[:-1])) < 2:
            return s  # «محاسب في دمشق»
        head = head[:-1]
    if not head or (len(head) == 1 and not _AR_ROLE_START.match(head[0])):
        return s
    return " ".join(head)


def _drop_place_brackets(s: str) -> str:
    """«مسؤول الشؤون المالية (دمشق)», «Legal Assistant (Damascus)» → without the place; «(مركز نوى)» stays."""
    def repl(m: re.Match) -> str:
        inner = m.group(1).strip()
        if not re.search(r"[ء-ي]", inner):
            return " " if _en_place(inner) else m.group(0)
        words = re.sub(r"[/،,\-–]", " ", inner).split()
        i, saw_city = _trailing_places(words)
        return " " if words and i == 0 and saw_city else m.group(0)
    out = re.sub(r"\s+", " ", re.sub(r"\s*\(([^()]{2,60})\)", repl, s)).strip(" -–،,")
    return out if len(out) >= 3 else s


# «موظف مؤهل لشغل وظيفة منسق مبيعات», «تعلن شركتنا … لاستقطاب موظفة مبيعات» → the job after it
_ROLE_AFTER_RE = re.compile(r"(?:^|\s)(?:لشغل\s+(?:وظيفة|وظيفه|منصب|شاغر)|لمنصب|لوظيفة|بمسمى|لاستقطاب|لتعيين|لتوظيف)\s+(?P<role>.+)$")


def _tidy_ar(t: str, source: str, has_emp: bool = False) -> tuple[str, str]:
    found_emp = ""
    t = re.sub(r"\s*[-–]\s*فرص عمل للعرب.*$", "", t)  # a site's name glued to every title
    m = _ANNOUNCE_RE.match(t) or _NEED_RE.match(t)
    if m and _words(t[m.end():]) >= 1:
        found_emp = m.group(1).strip()
        t = t[m.end():].strip()
    # «فرص وظيفية في مصرف خاص(موظف تيلر / امين صندوق • موظف خدمة الزبائن)» → the jobs, and the bank as employer
    gm = re.match(r"^" + _GENERIC_WORD + r"(?:\s+[ء-ي]+){0,2}?\s+(?:في|لدى)\s*([^()]{3,40}?)\s*\(([^()]{3,120})\)", t)
    if gm and _AR_ROLE_START.match(gm.group(2).strip()):
        return gm.group(2).strip(), gm.group(1).strip()
    for _ in range(2):
        lead = _LEAD_RE.match(t)
        if lead and _words(t[lead.end():]) >= 1:
            t = t[lead.end():]
    nxt = t[6:].split()[:1]
    if t.startswith("للعمل ") and nxt and _words(t) >= 3 and (_AR_ROLE_START.match(nxt[0]) or not (
            nxt[0] in ("في", "لدى", "مع", "ضمن", "عند", "على", "لدينا", "معنا") or nxt[0].startswith("ب"))):
        t = t[6:]  # «للعمل موظفة استقبال», «للعمل صبية تمتلك»; «للعمل في مطعم», «للعمل بمطعم فلافل» stay
    rm = _ROLE_AFTER_RE.search(t)
    if rm and _AR_ROLE_START.match(rm.group("role")) and _words(t[:rm.start()]) <= 14:
        role = _cut_role(rm.group("role"))
        if _good_role(role):
            t = role
    t = re.sub(r"(?<![ء-ي])(في|من|على)\s+\1(?![ء-ي])", r"\1", t)  # «طبيب أطفال في في مركز…»
    t = re.sub(r"\s+(?:يمتلك|تمتلك|يتقن|تتقن|يجيد|تجيد|لديه|لديها|ذو|ذات|ذوات|ذوي)$", "", t)  # a title cut mid-sentence
    t = re.sub(r"\s+للانضمام\s+(?:إلى|الى|ل)\s+(?:فريق|كادر)\s*(?:العمل|عملها|عمله|عملنا)?(?:\s+لدي(?:ها|ه|نا))?$", "", t)
    em = _EMP_TAIL_RE.search(t)
    if em:
        head = re.sub(r"\s+(?:للعمل|لعمل)$", "", t[:em.start()]).strip()
        if _words(head) >= 2:
            if not found_emp:
                found_emp = em.group("emp").strip()
            t = head
    short = _drop_place_tail(t)
    parts = _dash_parts(short, en=False)
    if len(parts) > 1:  # «… WASH سوريا- الرقة -دير الزور(الميادين)»
        n = len(parts)
        while len(parts) > 1 and (re.fullmatch(r"[\d٠-٩#/\s]+", parts[-1]) or (
                _is_place(parts[-1]) and re.sub(r"\([^()]*\)", "", parts[-1]).strip(" -–"))):
            parts.pop()  # a place, or a reference number («-2611012»); not «(Fleet Supervisor)»
        if len(parts) < n:
            short = " - ".join(parts)
    # «صيدلانية لاستلام صيدلية في صيدلية بالزاهرة» → split where «في/لدى/ضمن <business>» starts, not at the first business word
    biz_at = re.search(r"\s(?:في|لدى|ضمن|ل|لـ|ب|بـ|مع)\s+(?=" + _BUSINESS_RE.pattern + r")(?!مركز\s+(?:ال)?اتصال)", short)
    if biz_at and "+" not in short[biz_at.end():] and short.count("(") == short.count(")"):
        head = re.sub(r"\s+(?:للعمل|لعمل)$", "", short[:biz_at.start()]).strip()
        biz = short[biz_at.end():].strip()
        emp_b = _employer_from(biz)
        # cut only when the business moves to the employer line: «معلم عربي للعمل في مطعم» keeps «مطعم» (a cook)
        if (_words(head) >= 2 and _words(biz) >= 2 and (emp_b or has_emp) and not _ROLE_BEFORE_PLACE_RE.search(head)
                and head.count("(") == head.count(")")):
            short = head
            if not found_emp:
                found_emp = emp_b
    if source == "jobinsyria" or _words(short) > 7 or ")" in short:
        head, biz = _split_business(short)
        emp_b = _employer_from(biz) if biz else ""
        if head != short and _words(head) >= 1 and (not biz or emp_b or has_emp):
            short = head
            if biz and not found_emp:
                found_emp = emp_b
    if _words(short) > 3:
        tm = _WORK_IN_TAIL_RE.search(short)
        if tm and _cities(tm.group(0)):
            cut = short[:tm.start()].strip()
            cut = re.sub(r"\s+(?:لشركة|لدى|في)\s*$", "", cut).strip()
            if _words(cut) >= 3 and _BUSINESS_RE.fullmatch(cut.split()[-1]) and not _ROLE_BEFORE_PLACE_RE.search(
                    " ".join(cut.split()[:-1])):
                cut = " ".join(cut.split()[:-1])  # «معلم فيبر غلاس مصنع (في جرمانا)» → «معلم فيبر غلاس»
            if _words(cut) >= 2:
                short = cut
    short = _trim_parens(short) if _words(short) > 6 else short
    short = _drop_place_brackets(_drop_place_tail(short))
    short = _drop_ar_place_words(short.strip(" -–،,.:+/"))
    short = re.sub(r"\s+(?:بدوام|دوام)$", "", short)  # a title cut off mid-phrase
    return short.strip(" -–،,.:+/"), found_emp


# One word left from a cut sentence («يصل» from «يصل الراتب إلى…»), not a job like «طورنجي» or «صحفي»
_CUT_WORD_RE = re.compile(r"^(?:يصل|يحدد|يتم|متوفر|متوفرة|مميزة|مميز|بشرط|نقطة|للتوظيف|يرجى)$")


def tidy_title(title: str, source: str = "", employer: str = "", text: str = "") -> tuple[str, str]:
    """(display title, employer found in the title or the ad text, or ""). Returns the title unchanged when unsure.

    ``text`` is the ad's own text: it's read only when the title is a slogan, a question or a heading with no job in it.
    """
    t = re.sub(r"\s+", " ", (title or "")).strip()
    if not t:
        return t, ""
    original = t
    found_emp = ""
    if text and _needs_text(t):
        role = _role_from_text(t, text)
        if role:
            t = role
        elif re.search(r"[ء-ي]", t) and (cm := _COUNT_RE.search(f"{t}\n{text}")):
            emp = re.split(r"\s+(?:في|ب|ضمن|مختلف|بمختلف|عن|من|على|حسب|وفق|لشغل|ل)\s", _cut_role(cm.group(2)))[0]
            emp = " ".join(emp.split()[:6])
            t, found_emp = f"{cm.group(1)} شاغر وظيفي", (emp if _words(emp) >= 2 else "")
    # «يصل» (from «يصل الراتب إلى…»): one word that is no job → the ad's opening words («فرصه عمل للشباب والبنات»)
    if text and t == original and re.fullmatch(r"[ء-ي]+", t) and _CUT_WORD_RE.match(t):
        first = _clean_line(re.split(r"\s*[·\n]\s*", text.strip(), maxsplit=1)[0])
        if 2 <= _words(first) <= 7 and t not in first.split() and (
                re.match(r"(?:فرص|فرصة|فرصه)\s", first) or _good_role(first)):
            t = first
    if re.search(r"[ء-ي]", t) and (_EMOJI_RE.search(t) or "!" in t):
        t = _calm_slogan(t) or t

    if re.search(r"[A-Za-z]", t) and not re.search(r"[ء-ي]", t):
        m = _EN_SENTENCE_RE.match(t)
        if m:
            role = m.group("role").strip(" -–,.")
            role = re.sub(r"^(?:an?|the)\s+", "", role, flags=re.I)
            role = re.sub(r"^(?:[a-z][a-z-]+\s+)+(?=[A-Z])", "", role)  # «hands-on Storekeeper» → «Storekeeper»
            generic = re.fullmatch(r"(?:professionals?|candidates?|individuals?|people|persons?|talents?|team\s+members?|"
                                   r"applicants?|staff|employees?|graduates?)", role, re.I)
            if 2 <= len(role) and _words(role) <= 7 and not generic:
                t = role[0].upper() + role[1:]
        elif (m := _EN_WITH_RE.match(t)) and _EN_ROLE_END_RE.search(m.group("role")):
            t = m.group("role")  # «Sales Manager Fluent in Arabic and English with 3+ Years…» → «Sales Manager»
        short = _uncap(_tidy_en(t))
        if employer:
            found_emp = ""
        return (short, found_emp) if len(short) >= 3 else (original, "")

    short, emp2 = _tidy_ar(t, source, has_emp=bool(employer))
    found_emp = found_emp or emp2
    short = _uncap(short)
    if len(short) < 3:
        return original, found_emp if not employer else ""
    if employer:
        found_emp = ""
    return short, found_emp


_EN_WITH_RE = re.compile(
    r"^(?P<role>[A-Z][A-Za-z&/'\- ]{2,60}?)\s+(?:with\s+(?:\d|at\s+least|an?\s|broad|strong|proven|solid|extensive|"
    r"excellent|good|experience)|fluent\s+in|speaking\s|for\s+(?:an?|our|the)\s)"
)
