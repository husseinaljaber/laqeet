"""Does this title name a job? The one gate every ad passes before it is shown.

Ads are free text, so a line of the ad can end up as its title: «الاسم», «مكان السكن», «ما بيستسلم من أول لأ»,
«20,000 راتب مقطوع». A list of forbidden words never ends; this asks the opposite question: is there a word for a
person who does a job (محاسب, عاملة, Officer), near the start, in a line that isn't a sentence about something else?"""
from __future__ import annotations

import functools
import re

from .arabic import soft_fold


def fold(s: str) -> str:
    """Letters unified (ة→ه, ى→ي, أإآ→ا) and the hamza seats too: مسؤول→مسوول, أخصائي→اخصايي. Safe on regex sources."""
    return soft_fold(s).replace("ؤ", "و").replace("ئ", "ي").replace("ء", "")


def _rx(p: str, flags=0):
    return re.compile(fold(p), flags)

# Words for people at work, folded (أ→ا, ة→ه, ى→ي). Matched as whole words with ال/و/ل/ب in front and gender/plural endings.
_ROLE_STEMS = """
موظف عامل عمال عاملين عاملون عاملات شغيل شغيله مدير مدراء اداري مساعد معاون مسوول مسئول مشرف مهندس مهندسين مهندسات فني تقني محاسب
معلم معلمي معلمو مدرس استاذ اساتذه سائق سواق سائقو شوفير شيف طباخ طاه طهاه كاشير منسق ميسر اخصاءي اخصائي اختصاصي خبير خبراء مستشار استشاري
باحث مراقب مدقق مراسل صحفي صحافي اعلامي كاتب امين رئيس رءيس قائد قاءد نائب ناءب حارس حرس حراس صانع صناع صنايعي كوتش مدرب مضيف
مصفف حلاق كوافير خبيره مندوب مسوق مبيعات سيلز بائع باءع باعه مصمم مصور مونتير مونيتير محرر مترجم مبرمج مطور محلل ممرض طبيب اطباء
صيدلي صيدلاني صيادله قابله قابلات مخبري كيميائي كيمياءي كيميائيين معالج مثقف محامي قانوني سكرتير سكرتاريا ريسبشن استقبال مدخل مدخلي ضارب
نجار حداد دهان بلاط كهربائي كهرباءي كهربجي سباك ميكانيكي لحام خياط حبيك كوي كواء مكوجي خراط مخرطجي منجد بخاخ جلي نادل نادله ويتر ستيوارد استيوارد
باريستا بارمان ساقي كابتن كباتن حلواني خباز فران لحام جزار قصاب ناطور بواب مستخدم مراسله عتال حمال مزارع بستاني راعي مربي مربيه جليسه خادم خادمه
مذيع مقدم مقدمه ممثل وكيل موزع مورد محصل جابي منفذ منفذين مشغل مشغلي مركب فاحص حويص منظف مغسل متدرب متدربين متطوع متطوعين
كاتبه ناشر ناسخ مخرج منتج ممول صراف مصرفي تيلر عارضه موديل كومي فورمان راقصه بارع مخلص جمركي شحان اراكيل اركيله اركيلجي
داعم مرشد موجه عضو اعضاء كادر كوادر طاقم داتا مشتريات مساح معقب مفتش مصلح منتسب مخطط رسام خطاط فنان مغني سفير وسيط سمسار مضيفات قاضي كبير
كهربائيين صنع نقاش مبلط طيان معمار بناء مليس قصير مطبعجي مجلد حدادين نجارين خياطين جرسون غرسون شاورمجي سناك معجناتي مقطع
مضمد مسعف مشرح مقيم مداوم دكتور دكتوره طلاب مستلم حضانه بروفيسور محاضر عميد معيد اكاديمي مهني حرفي مختص مختصين متخصص متخصصه مستقل
مسعفين مبدع يوتيوبر بلوجر مؤثر موثر منشط مصممي فوتوشوب مونتاج ايروبيك سباح منقذ غطاس طيار ملاح بحار ربان قبطان محرك فلاح استراتيجي
مسعف محشد مروج امراه بلاط محاضره كوميك روضه ناقل موظفتا محاسبو مسوولي مديري مساعدي موظفي فنيي كاتبي مشرفي مدققي امناء رؤساء روساء قاده خبازين طباخين منسقي ميسري مندوبي وكلاء مصرفيين حدادي نجاري
موظفو مندوبو مهندسو مساعدو فنيو عاملو سائقي سائقين صيدلانيه جراح بيطري مخبريه عاملا عاملتا موظفتان موظفتين مشرفو معلمتان
مقيم نجارو صناعي مكتبي ملحق محقق مثبت محضر مزين مدبر مراجع مامور مؤهل قيم مشغله ترجمان مفسر مركبي مشغلو نساج حائك غزال صباغ
جباله بليط لياس مستخدمين معلمين عداد عدادين معد معده قابلات محام
""".split()
_END = r"(?:ه|ا|ين|ون|ات|ان|يه|يين|يون|ي|و|ي?ه?\s*/\s*ه|تين|تان)?"
_ROLE_RE = re.compile(r"(?<![ء-ي])(?:ال|و|لل|ل|ب|ك|وال|بال)?(?:" + "|".join(sorted({fold(s) for s in _ROLE_STEMS}, key=len, reverse=True)) +
                      r")" + _END + r"(?![ء-ي])")
# «شاب للعمل في محل ألبسة», «صبية سشوار»: a person wanted for named work. On their own («شباب عزيمة») they name nothing.
_PERSON_RE = _rx(r"^(?:\d+\s*)?(?:ال|ل)?(?:شاب|شابه|شابين|شابات|شباب|شب|شبين|شاب او فتاه|شب او صبيه|صبيه|صبايا|انسه|انسات|فتاه|امراه|فتيات|بنت|بنات|رجل|سيده|سيدات|"
                        r"شخص|اشخاص|عاءله|عائله|شغيله|شغيل)(?![ء-ي])")
_PLACE_OF_WORK_RE = _rx(
    r"(?<![ء-ي])(?:للعمل|عمل|للشغل|لتصوير|للظهور|للرد|لتحميل|لتنزيل|لتوصيل|لتعبيه|لتعبئه|للطبخ|للتنظيف|للبيع|لبيع|لرعايه|"
    r"(?:ل|ب|في )?(?:محل|مكتب|معمل|مطعم|مطبخ|كافيه|كافي|صالون|صيدليه|ورشه|مصنع|مستودع|مول|فرن|عياده|مخبز|سوبر|ماركت|مغسله|بوفيه)|"
    r"سشوار|صبغات|اضافر|رموش|شعر|اراكيل|توصيل|دليفري|تصوير|لغه|رياضيات|حلقه|تسميع|تكسي|كاش|مركز|عيادات|اعشاب|بسطه|صاله)")
_WORKPLACE_NAMED = re.compile(r"(?:للعمل|للشغل|عمل)\s+(?:\S+\s+){0,2}\S+")
_EN_RE = re.compile(
    r"\b(?:officer|manager|assistant|associate|coordinator|engineer|specialist|advis[eo]r|consultant|director|lead(?:er)?|head|analyst|"
    r"developer|designer|driver|guard|nurse|doctor|physician|midwife|pharmacist|teacher|trainer|tutor|instructor|accountant|auditor|"
    r"supervisor|technician|operator|clerk|agent|representative|rep|sales|cashier|chef|cook|waiter|barista|cleaner|worker|labou?rer|"
    r"foreman|expert|researcher|editor|writer|translator|interpreter|programmer|architect|administrator|admin|secretary|receptionist|"
    r"executive|chief|president|vp|partner|recruiter|controller|inspector|surveyor|planner|buyer|intern(?:ship)?|trainee|volunteer|"
    r"facilitator|focal point|liaison|monitor|enumerator|psychologist|counsel(?:l?or)?|lawyer|attorney|scientist|strategist|marketer|"
    r"producer|photographer|videographer|animator|artist|moderator|presenter|creator|copywriter|annotator|evaluator|reviewer|owner|"
    r"steward|host(?:ess)?|mechanic|electrician|plumber|carpenter|welder|painter|tailor|fundraiser|registrar|librarian|cto|ceo|cfo|"
    r"coo|hr|qa|sre|devops|full[- ]?stack|front[- ]?end|back[- ]?end|staff|member|deputy|fellow|messenger|storekeeper|warehouse|"
    r"educator|professor|lecturer|dentist|surgeon|therapist|caregiver|nanny|tester|sdr|bdr|roster|consultancy|merchandiser|"
    r"supporter|helper|hand|superintendent|commander|captain|pilot|crew|broker|dispatcher|estimator|paralegal|ambassador|"
    r"freelancer|contractor|virtual|generalist|engineering|operations|marketing|support|support worker|team|rater|linguist|"
    r"attendant|medic|paramedic|nutritionist|chemist|journalist|physiotherapist|collector|mobili[sz]er|searcher|coach|contributor|mentor|"
    r"agronomist|vet|veterinarian|draftsman|draughtsman|accounts payable|accounts receivable|transcriptionist|trader|offr|directore?|associste|data entry|call center|help desk|builder|matchmaker|council|solutions|science|"
    r"personel\w*|eleman\w*|uzman\w*|sorumlu\w*|müdür\w*|asistan\w*|çalışan\w*|öğretmen\w*|doktor\w*|hemşire\w*|mühendis\w*|"
    r"danışman\w*|tercüman\w*|temsilci\w*|koordinatör\w*|yönetici\w*|kolaylaştırıcı\w*|görevli\w*|şoför\w*|garson\w*|aşçı\w*|kurye\w*|"
    r"satış|muhasebe\w*|sekreter\w*|usta\w*|işçi\w*|psikolog\w*|avukat\w*|vendeurs?|vendeuses?|conseillers?|conseillères?|assistante?s?|chargée?|"
    r"responsable|commerciale?s?|agents?|infirmi\w+|chauffeur\w*|enseignante?s?)s?\b", re.I)
# Work named by itself, without a person word: «إدخال بيانات», «كول سنتر», «الهندسة المدنية», «تركيب أبواب ألمنيوم».
_WORK_RE = _rx(r"^(?:ال|لل|ل)?(?:كول سنتر|كوميك|مستخدمه|وجه اعلا[نم]ي|خدمه (?:العملاء|الزباين|زباين|عملاء)|ادخال بيانات|دلفري|ديليفري|توصيل|تركيب|صيانه|هندسه|تسويق|محاسبه|"
               r"تنظيف|تغليف|تعبئه|تخطيط|موارد بشريه|امن وحراسه|لوجستي|بلاطين|ترتيب وبيع|عمليات الشحن|مطابخ والطهي|مطاعم والاغذيه|تدبير الفندقي|"
               r"قاطعه? تذاكر|(?:مسجل|موثق)ه?(?:\s*/\s*موثقه?)? (?:ال)?بيانات|"
               r"امبلاج|بنات (?:امبلاج|تسويق)|قسم \S+|وظايف \S+)(?![ء-ي])|^(?:للعمل|للشغل)\s+(?:في|ب|ضمن|على|لدى)")
# A sentence or a field label, whatever words it holds.
_SENTENCE_RE = _rx(
    r"^(?:الاسم|مكان السكن|الجنس|العدد|التفاصيل|المتاح|الشاغر|الخبرات|خبرات|خبره|شروط|الشروط|المؤهل|الموهل|ثانيا|اولا|المهام|رقم|عنوان|"
    r"يدعو|تدعو|يعلن|تعلن|ندعو|ترغب|يرغب|تسعي|يسعي|تطلب|يطلب|نحن|لان|لانكم|ليست|ليس|عندك|بتحب|بيحب|بيعرف|بيفتح|بتتحمل|بتعرف|ما ب|شو |كيف|"
    r"عم |فنحنا|يلا |اهلا|اهدافك|احتياجاتكم|بالتوفيق|يمكن|تم |فرص عمل|فرص العمل|فرص توظيف|فرصه|عمل عن|عمل بفتره|لديه|علي |ل?شواغر|شاغر|108|تطوير الاعمال|بحلب|من )|^(?:تبحث|يبحث|نبحث|لمعرفه|وللاطلاع|للاطلاع|للانضمام|للراغب|من الساعه|من سكان|"
    r"علي الراغبين|كن |متاحه|متوفر|انضم|انضمام|الاولويه|اعاده الاعلان|دوره |الدوره|مقدمه عن|التحكم ب|قايد الدوله|كفاءات|السلميه|ساعد|لصالح|لدينا|مكونات|المتغيرات|المداخل|"
    r"الحساسات|شاشات|تجدد|رفد|معرفه|قدره|دقه|شخصيه|لديه|لطيف|شاطره|يجيد|يجيدون|نمكن|بنتين يستاجر|الساده|سياره|لمعرف|منصب$|مجموعه من|"
    r"استكمال|حضور|التزام|رفع التقارير|الرد علي|مطابقه|تنظيم الفواتير|اللغه .{0,14} اليوم|priority|we |our |you |job \d|about|all |define |"
    r"اعلانات الوظائف|اصحاب|الموردون|من الموردين|يومي،|بنك |البنك |مصرف |مجموعه |شركه |منظمه |مارس هي|وزاره |مديريه |مركز )|"
    r"راتب مقطوع|تعويض طبيعه|بدل طعام|بدل مواصلات|(?:^|\s)(?:هي|هو) (?:منظمه|شركه|مؤسسه)|شاركوا|^\S+$(?<=كفاءات)", re.I)
_LONE_RE = _rx(r"^(?:موظف|موظفين|موظفون|موظفات|اخصاءي|اخصائي|عمال|عاملين|عاملون|عاملات|عمال وعاملات|عاملون وعاملات|كوادر|كادر|كادر كامل|اعضاء|"
                      r"مسوول|مسوول اداره|مدير|مساعد|مهندس|فني|خبير|مشرف|منسق|مختص|شاب|شباب|صبيه|صبايا|انسه|فتاه|شب|شب صغير|شاب صغير|"
                      r"ذكور|اناث)(?:\s*/?\s*ه)?(?:\s*(?:و|او|/)\s*(?:موظف\w*|عامل\w*|صبيه|صبايا|فتاه|شابه|شباب|انثي|اناث))?"
                      r"(?:\s+(?:للعمل|شباب|بخبره|ذو خبره|متنوعين))?$")


@functools.lru_cache(maxsize=40000)
def names_a_job(title: str | None) -> bool:
    """True when the title says what the job is («محاسب», «شاب للعمل في محل ألبسة», «Finance Officer»)."""
    raw = (title or "").strip(" *-–:•.،")
    if len(raw) < 3:
        return False
    t = re.sub(r"[ـ\u064b-\u0652]", "", fold(raw)).strip()
    t = re.sub(r"\s+", " ", t)
    if _SENTENCE_RE.search(t):
        return False
    if _EN_RE.search(raw) or _WORK_RE.search(t):
        return True
    if m := _ROLE_RE.search(t):
        # the role opens the title; far inside a long line it is somebody the sentence talks about
        return len(t[:m.start()].split()) <= 4
    return bool(_PERSON_RE.match(t) and (_PLACE_OF_WORK_RE.search(t) or _WORKPLACE_NAMED.search(t)))


@functools.lru_cache(maxsize=40000)
def is_vague(title: str | None) -> bool:
    """A role word with nothing after it («موظفين», «أخصائي»): true, but it doesn't tell the seeker what the job is."""
    t = re.sub(r"\s+", " ", re.sub(r"\((?:[a-z ]*|ذكر|انثي|اناث|عدد \d+)\)", "", fold(title or ""), flags=re.I)).strip(" *-–:•.،")
    return bool(_LONE_RE.match(t))
