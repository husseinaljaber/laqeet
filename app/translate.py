"""Arabic for English job titles, by rules and a dictionary (no AI, no cost).

«Senior Protection Officer – Aleppo» → «موظف حماية أول - حلب». Arabic puts the job first, then what it's about,
then the adjectives: role + nouns (an English compound read backwards: «Supply Chain» → «سلسلة توريد») + adjectives.
A title is translated only when every word of its main part is known; otherwise nothing is shown (a wrong
translation is worse than none). The result is shown as an approximate help under the original title.
"""
from __future__ import annotations

import re
from functools import lru_cache

# The job itself (the head of the phrase).
ROLES = {
    "officer": "موظف", "manager": "مدير", "assistant": "مساعد", "coordinator": "منسق", "engineer": "مهندس",
    "specialist": "أخصائي", "consultant": "استشاري", "leader": "قائد", "supervisor": "مشرف", "advisor": "مستشار",
    "adviser": "مستشار", "facilitator": "ميسّر", "trainer": "مدرب", "associate": "معاون", "director": "مدير",
    "analyst": "محلل", "developer": "مطور", "designer": "مصمم", "representative": "ممثل", "agent": "مندوب",
    "driver": "سائق", "guard": "حارس", "cleaner": "عامل نظافة", "accountant": "محاسب", "nurse": "ممرض",
    "technician": "فني", "operator": "مشغّل", "worker": "عامل", "caseworker": "عامل حالة", "enumerator": "عدّاد",
    "monitor": "مراقب", "editor": "محرر", "creator": "صانع", "intern": "متدرب", "expert": "خبير",
    "administrator": "مسؤول", "controller": "مراقب", "architect": "مهندس معماري", "buyer": "مسؤول مشتريات",
    "cashier": "كاشير", "receptionist": "موظف استقبال", "secretary": "سكرتير", "translator": "مترجم",
    "interpreter": "مترجم فوري", "teacher": "مدرس", "lawyer": "محامي", "pharmacist": "صيدلاني", "doctor": "طبيب",
    "physician": "طبيب", "midwife": "قابلة", "chef": "شيف", "cook": "طباخ", "waiter": "نادل", "barista": "باريستا",
    "electrician": "كهربائي", "plumber": "سبّاك", "mechanic": "ميكانيكي", "storekeeper": "أمين مستودع",
    "employee": "موظف", "clerk": "كاتب", "salesperson": "مندوب مبيعات",
    "member": "عضو", "staff": "موظفين", "head": "رئيس", "lead": "مسؤول", "instructor": "مدرب", "tutor": "مدرس",
    "programmer": "مبرمج", "accountants": "محاسبين", "nurses": "ممرضين", "engineers": "مهندسين", "drivers": "سائقين",
    "volunteer": "متطوع", "volunteers": "متطوعين", "photographer": "مصور", "writer": "كاتب", "copywriter": "كاتب محتوى",
    "moderator": "مشرف", "auditor": "مدقق", "dispatcher": "منسق شحن", "porter": "عامل", "labourer": "عامل",
    "laborer": "عامل", "packer": "عامل تعبئة", "tailor": "خياط", "baker": "خباز", "butcher": "لحام", "janitor": "آذن",
    "therapist": "معالج", "psychologist": "أخصائي نفسي", "dentist": "طبيب أسنان", "veterinarian": "طبيب بيطري",
    "surveyor": "مسّاح", "draftsman": "رسّام هندسي", "foreman": "رئيس عمال", "welder": "لحّام", "carpenter": "نجار",
    "painter": "دهّان", "housekeeper": "عامل تدبير منزلي", "babysitter": "جليسة أطفال", "nanny": "مربية",
    "caregiver": "مقدم رعاية", "paramedic": "مسعف", "researcher": "باحث", "economist": "اقتصادي",
    "statistician": "إحصائي", "planner": "مخطط", "investigator": "محقق", "recruiter": "مسؤول توظيف",
    "generalist": "عام", "officers": "موظفين", "managers": "مدراء", "workers": "عمال", "mobilizer": "محشّد",
    "mobilizers": "محشّدين", "promoter": "مروّج", "promoters": "مروّجين", "strategist": "مخطط استراتيجي",
    "partner": "شريك", "attendant": "عامل", "physiotherapist": "معالج فيزيائي", "co-coordinator": "منسق مشارك",
    "agents": "موظفين", "modeler": "مصمم نماذج", "specialists": "أخصائيين", "assistants": "مساعدين",
    "consultants": "استشاريين", "technicians": "فنيين", "teachers": "مدرسين", "cooks": "طباخين", "waiters": "نادلين",
    "cashiers": "كاشيرية", "guards": "حراس", "cleaners": "عمال نظافة", "operators": "مشغلين", "trainers": "مدربين",
    "translators": "مترجمين", "designers": "مصممين", "developers": "مطورين", "representatives": "ممثلين",
    "coordinators": "منسقين", "supervisors": "مشرفين", "salesman": "مندوب مبيعات", "saleswoman": "مندوبة مبيعات",
}

# What the job is about (nouns, indefinite).
NOUNS = {
    "protection": "حماية", "project": "مشروع", "projects": "مشاريع", "finance": "مالية", "wash": "مياه وصرف صحي",
    "meal": "متابعة وتقييم", "hr": "موارد بشرية", "logistics": "لوجستيات", "health": "صحة", "security": "أمن",
    "data": "بيانات", "operations": "عمليات", "sales": "مبيعات", "programme": "برنامج", "program": "برنامج",
    "programs": "برامج", "programmes": "برامج", "shelter": "مأوى", "nutrition": "تغذية",
    "mhpss": "صحة نفسية ودعم نفسي", "pss": "دعم نفسي", "media": "إعلام", "liaison": "تواصل", "education": "تعليم",
    "information": "معلومات", "it": "تقنية معلومات", "procurement": "مشتريات", "marketing": "تسويق",
    "administration": "إدارة", "child": "طفل", "children": "أطفال", "grants": "منح", "grant": "منح",
    "rehabilitation": "إعادة تأهيل", "planning": "تخطيط", "partnerships": "شراكات", "partnership": "شراكات",
    "community": "مجتمع", "training": "تدريب", "access": "وصول", "risk": "مخاطر", "research": "بحث",
    "development": "تطوير", "survey": "مسح", "reporting": "تقارير", "safety": "سلامة", "food": "غذاء",
    "quality": "جودة", "content": "محتوى", "recruitment": "توظيف", "monitoring": "متابعة", "business": "أعمال",
    "communication": "تواصل", "communications": "اتصالات", "control": "رقابة", "design": "تصميم", "video": "فيديو",
    "hygiene": "نظافة", "cost": "تكاليف", "budgeting": "موازنة", "budget": "موازنة", "gender": "نوع اجتماعي",
    "response": "استجابة", "relations": "علاقات", "account": "حسابات", "accounts": "حسابات", "customer": "عملاء",
    "case": "حالات", "facilities": "مرافق", "mobilization": "تعبئة", "mobilisation": "تعبئة",
    "accountability": "مساءلة", "governance": "حوكمة", "compliance": "امتثال", "emergency": "طوارئ",
    "capacity": "قدرات", "evaluation": "تقييم", "distribution": "توزيع", "market": "سوق", "employment": "توظيف",
    "engagement": "مشاركة", "return": "عودة", "recovery": "تعافي", "livelihood": "سبل عيش",
    "livelihoods": "سبل عيش", "cash": "نقد", "gbv": "عنف قائم على النوع الاجتماعي", "documentation": "توثيق",
    "warehouse": "مستودع", "store": "مستودع", "fleet": "أسطول", "transport": "نقل", "inventory": "مخزون",
    "software": "برمجيات", "network": "شبكات", "networks": "شبكات", "systems": "أنظمة", "system": "أنظمة",
    "database": "قواعد بيانات", "accounting": "محاسبة", "audit": "تدقيق", "treasury": "خزينة", "payroll": "رواتب",
    "tax": "ضرائب", "insurance": "تأمين", "pharmacy": "صيدلية", "laboratory": "مختبر", "lab": "مختبر",
    "radiology": "أشعة", "dental": "أسنان", "physiotherapy": "علاج فيزيائي", "maintenance": "صيانة",
    "construction": "بناء", "water": "مياه", "sanitation": "صرف صحي", "energy": "طاقة", "climate": "مناخ",
    "mine": "ألغام", "office": "مكتب", "site": "موقع", "team": "فريق", "area": "منطقة", "sector": "قطاع",
    "management": "إدارة", "supply": "توريد", "chain": "سلسلة", "human": "إنسان", "rights": "حقوق",
    "resources": "موارد", "entry": "إدخال", "service": "خدمة", "services": "خدمات", "assistance": "مساعدة",
    "victim": "ضحايا", "victims": "ضحايا", "registration": "تسجيل", "inclusion": "دمج", "disability": "إعاقة",
    "youth": "شباب", "women": "نساء", "school": "مدرسة", "sewing": "خياطة", "mathematics": "رياضيات",
    "math": "رياضيات", "english": "لغة إنكليزية", "arabic": "لغة عربية", "french": "لغة فرنسية",
    "turkish": "لغة تركية", "kitchen": "مطبخ", "restaurant": "مطعم", "hotel": "فندق", "hospitality": "ضيافة",
    "retail": "تجزئة", "store's": "مستودع", "front": "أمامي", "desk": "مكتب", "call": "اتصال", "center": "مركز",
    "centre": "مركز", "web": "ويب", "mobile": "موبايل", "graphic": "جرافيك", "graphics": "جرافيك",
    "brand": "علامة تجارية", "branding": "علامة تجارية", "events": "فعاليات", "event": "فعاليات",
    "leasing": "تأجير", "legal": "شؤون قانونية", "policy": "سياسات", "advocacy": "مناصرة", "peace": "سلام",
    "peacebuilding": "بناء سلام", "cohesion": "تماسك", "agriculture": "زراعة", "irrigation": "ري",
    "infrastructure": "بنية تحتية", "housing": "إسكان", "property": "ممتلكات", "land": "أراضي",
    "explosive": "متفجرات", "ordnance": "ذخائر", "eore": "توعية بمخاطر الذخائر", "tvet": "تعليم وتدريب مهني",
    "fsl": "أمن غذائي وسبل عيش", "erl": "تعافي مبكر وسبل عيش", "mpca": "مساعدات نقدية", "im": "إدارة معلومات",
    "hse": "صحة وسلامة مهنية", "qa": "ضبط جودة", "qc": "ضبط جودة", "ngo": "منظمات", "integration": "دمج",
    "operation": "عمليات", "airport": "مطار", "airside": "ساحة طيران", "documents": "وثائق", "document": "وثائق",
    "psychosocial": "دعم نفسي اجتماعي", "nfi": "مواد غير غذائية", "cccm": "إدارة مخيمات", "camp": "مخيم",
    "camps": "مخيمات", "pharmaceutical": "أدوية", "medicine": "طب", "nursing": "تمريض",
    "support": "دعم", "telesales": "مبيعات هاتفية", "equipment": "معدات", "engineering": "هندسة", "technology": "تكنولوجيا",
    "coordination": "تنسيق", "government": "حكومة", "materials": "مواد", "activities": "أنشطة",
    "proposals": "مقترحات", "proposal": "مقترحات", "study": "دراسة", "performance": "أداء", "loan": "قروض",
    "loans": "قروض", "reports": "تقارير", "growth": "نمو", "change": "تغيير", "kpi": "مؤشرات أداء",
    "assets": "أصول", "asset": "أصول", "finance's": "مالية", "translation": "ترجمة",
    "interpretation": "ترجمة فورية", "transportation": "نقل", "shipping": "شحن", "export": "تصدير",
    "import": "استيراد", "e-commerce": "تجارة إلكترونية", "ecommerce": "تجارة إلكترونية", "seo": "تحسين محركات بحث",
    "ux": "تجربة مستخدم", "ui": "واجهات مستخدم", "devops": "ديف أوبس", "cloud": "حوسبة سحابية",
    "cybersecurity": "أمن سيبراني", "telecom": "اتصالات", "telecommunications": "اتصالات", "banking": "مصارف",
    "credit": "ائتمان", "collection": "تحصيل", "collections": "تحصيل", "risk's": "مخاطر", "legal's": "قانونية",
    "cleaning": "تنظيف", "catering": "تقديم طعام", "production": "إنتاج", "factory": "معمل", "packaging": "تعبئة وتغليف",
    "textile": "نسيج", "textiles": "نسيج", "garment": "ألبسة", "fashion": "أزياء", "beauty": "تجميل",
    "elderly": "مسنين", "disabilities": "إعاقة", "refugee": "لاجئين", "refugees": "لاجئين", "idp": "نازحين",
    "idps": "نازحين", "displacement": "نزوح", "mine's": "ألغام", "demining": "إزالة ألغام", "clearance": "إزالة",
    "laundry": "مغسلة", "interior": "ديكور", "automation": "أتمتة", "facility": "مرافق", "secretariat": "سكرتاريا",
    "culture": "ثقافة", "pr": "علاقات عامة", "people": "أفراد", "task": "مهام", "building": "مبنى", "stakeholder": "أصحاب مصلحة",
    "dentistry": "طب أسنان", "tourism": "سياحة", "travel": "سفر", "airline": "طيران", "aviation": "طيران",
    "export's": "تصدير", "logistic": "لوجستيات", "purchasing": "مشتريات", "purchase": "مشتريات", "office's": "مكتب",
    "e-mail": "بريد", "email": "بريد", "instagram": "إنستغرام", "tiktok": "تيك توك", "ads": "إعلانات",
    "advertising": "إعلان", "photography": "تصوير", "videography": "تصوير فيديو", "editing": "مونتاج",
    "montage": "مونتاج", "motion": "موشن", "copywriting": "كتابة محتوى", "store's'": "مستودع", "showroom": "صالة عرض",
    "clinic": "عيادة", "hospital": "مشفى", "school's": "مدرسة", "kindergarten": "روضة", "nursery": "حضانة",
}

# Describe the job (placed after the nouns in Arabic).
ADJS = {
    "senior": "أول", "sr": "أول", "junior": "مبتدئ", "jr": "مبتدئ", "field": "ميداني", "national": "وطني",
    "technical": "تقني", "medical": "طبي", "executive": "تنفيذي", "general": "عام", "regional": "إقليمي",
    "international": "دولي", "local": "محلي", "administrative": "إداري", "admin": "إداري", "financial": "مالي",
    "digital": "رقمي", "creative": "إبداعي", "chief": "رئيسي", "principal": "رئيسي", "country": "قطري",
    "electrical": "كهربائي", "mechanical": "ميكانيكي", "civil": "مدني", "environmental": "بيئي",
    "architectural": "معماري", "structural": "إنشائي", "social": "اجتماعي", "economic": "اقتصادي",
    "humanitarian": "إنساني", "mental": "نفسي", "public": "عام", "clinical": "سريري", "commercial": "تجاري",
    "industrial": "صناعي", "solar": "شمسي", "vocational": "مهني", "early": "مبكر", "daily": "مياومة",
    "temporary": "مؤقت", "interim": "مؤقت", "acting": "بالوكالة", "mobile's": "متنقل", "sales'": "مبيعات",
    "online": "أونلاين", "remote": "عن بعد", "female": "(أنثى)", "male": "(ذكر)", "freelance": "مستقل",
    "accounting": "محاسبي", "customer-service": "خدمة عملاء", "full-stack": "فول ستاك", "frontend": "واجهات",
    "backend": "خلفي", "senior-level": "أول", "entry-level": "مبتدئ", "professional": "محترف",
    "non-technical": "غير تقني", "expat": "أجنبي", "experienced": "خبير", "skilled": "ماهر", "certified": "معتمد",
    "ground": "أرضي", "cyber": "سيبراني", "corporate": "للشركات", "functional": "وظيفي", "sub-national": "فرعي",
    "arabic-speaking": "يتحدث العربية", "bilingual": "ثنائي اللغة", "assistant's": "مساعد", "dental": "أسنان",
}

# Before the job: «Deputy Manager» → «نائب مدير».
PREFIXES = {"deputy": "نائب", "vice": "نائب"}

PLACES = {
    "syria": "سوريا", "damascus": "دمشق", "aleppo": "حلب", "homs": "حمص", "hama": "حماة", "hamah": "حماة",
    "latakia": "اللاذقية", "lattakia": "اللاذقية", "tartous": "طرطوس", "tartus": "طرطوس", "idlib": "إدلب",
    "raqqa": "الرقة", "deir": "دير الزور", "hasakah": "الحسكة", "hasaka": "الحسكة", "hassakeh": "الحسكة",
    "qamishli": "القامشلي", "daraa": "درعا", "dara'a": "درعا", "sweida": "السويداء", "suwayda": "السويداء",
    "mayadin": "الميادين", "bukamal": "البوكمال", "istanbul": "إسطنبول", "gaziantep": "غازي عنتاب",
    "turkey": "تركيا", "türkiye": "تركيا", "jordan": "الأردن", "manbij": "منبج", "azaz": "اعزاز", "afrin": "عفرين",
    "kobani": "كوباني", "tabqa": "الطبقة", "quneitra": "القنيطرة", "remote": "عن بعد", "roster": "قائمة احتياط",
}
_PLACE_PHRASES = {
    "deir ez zor": "دير الزور", "deir ezzor": "دير الزور", "deir ez-zor": "دير الزور", "deir ezour": "دير الزور",
    "deir-ez-zor": "دير الزور", "deir al zour": "دير الزور", "deir ez-zour": "دير الزور", "al hasakah": "الحسكة",
    "al-hasakah": "الحسكة", "ras al ain": "رأس العين", "ras al ayn": "رأس العين", "tal abyad": "تل أبيض",
    "ain issa": "عين عيسى", "rural damascus": "ريف دمشق", "north east syria": "شمال شرق سوريا",
    "northeast syria": "شمال شرق سوريا", "north west syria": "شمال غرب سوريا", "northwest syria": "شمال غرب سوريا",
    "nes": "شمال شرق سوريا", "nws": "شمال غرب سوريا", "home based": "من البيت", "work from home": "من البيت",
}

# Fixed phrases read as one unit.
PHRASES = {
    "human resources": ("noun", "موارد بشرية"), "supply chain": ("noun", "سلسلة توريد"),
    "case management": ("noun", "إدارة حالات"), "case worker": ("role", "عامل حالة"),
    "social worker": ("role", "أخصائي اجتماعي"), "data entry": ("noun", "إدخال بيانات"),
    "call center": ("noun", "مركز اتصال"), "call centre": ("noun", "مركز اتصال"),
    "customer service": ("noun", "خدمة عملاء"), "front desk": ("noun", "استقبال"),
    "public health": ("noun", "صحة عامة"), "mental health": ("noun", "صحة نفسية"),
    "child protection": ("noun", "حماية طفل"), "food security": ("noun", "أمن غذائي"),
    "early recovery": ("noun", "تعافي مبكر"), "information management": ("noun", "إدارة معلومات"),
    "project management": ("noun", "إدارة مشاريع"), "human rights": ("noun", "حقوق إنسان"),
    "social media": ("noun", "وسائل تواصل اجتماعي"), "graphic designer": ("role", "مصمم جرافيك"),
    "team leader": ("role", "قائد فريق"), "team lead": ("role", "قائد فريق"), "project manager": ("role", "مدير مشروع"),
    "sales representative": ("role", "مندوب مبيعات"), "sales agent": ("role", "مندوب مبيعات"),
    "sales rep": ("role", "مندوب مبيعات"), "office boy": ("role", "مستخدم"), "delivery driver": ("role", "سائق توصيل"),
    "data analyst": ("role", "محلل بيانات"), "data scientist": ("role", "عالم بيانات"),
    "risk education": ("noun", "توعية بالمخاطر"), "explosive ordnance": ("noun", "ذخائر متفجرة"),
    "victim assistance": ("noun", "مساعدة ضحايا"), "capacity building": ("noun", "بناء قدرات"),
    "quality assurance": ("noun", "ضمان جودة"), "quality control": ("noun", "ضبط جودة"),
    "health and safety": ("noun", "صحة وسلامة"), "monitoring and evaluation": ("noun", "متابعة وتقييم"),
    "m&e": ("noun", "متابعة وتقييم"), "m & e": ("noun", "متابعة وتقييم"), "qa / qc": ("noun", "ضبط جودة"),
    "qa/qc": ("noun", "ضبط جودة"), "r & d": ("noun", "بحث وتطوير"), "community mobilization": ("noun", "تعبئة مجتمعية"),
    "community engagement": ("noun", "مشاركة مجتمعية"), "full stack": ("adj", "فول ستاك"),
    "part time": ("adj", "دوام جزئي"), "part-time": ("adj", "دوام جزئي"), "full time": ("adj", "دوام كامل"),
    "full-time": ("adj", "دوام كامل"), "head of office": ("role", "رئيس مكتب"), "head of mission": ("role", "رئيس بعثة"),
    "head of": ("prefix", "رئيس قسم"), "machine learning": ("noun", "تعلم آلي"),
    "artificial intelligence": ("noun", "ذكاء اصطناعي"), "real estate": ("noun", "عقارات"),
    "store keeper": ("role", "أمين مستودع"), "security guard": ("role", "حارس أمن"),
    "nfi distribution": ("noun", "توزيع مواد غير غذائية"),
}

SKIP = {"for", "of", "the", "a", "an", "in", "at", "to", "with", "on", "based", "position", "job", "vacancy",
        "required", "urgent", "urgently", "needed", "hiring", "wanted", "new", "re", "advertisement",
        "readvertisement", "advertised", "ad", "-", "–"}
CONJ = {"and", "&", "/"}

_SPLIT = re.compile(r"\s+[-–—|]\s+|\s*[()\[\]]\s*|\s*[,،]\s*")
_WORD = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)*|&|/")


def _items(text: str):
    orig = _WORD.findall(re.sub(r"[A-Za-z]+", lambda m: m.group(0), text))
    words = [w.lower() for w in orig]
    out, i = [], 0
    while i < len(words):
        for n in (3, 2):
            phrase = " ".join(words[i:i + n])
            if n <= len(words) - i and phrase in PHRASES:
                kind, ar = PHRASES[phrase]
                out.append((kind, ar))
                i += n
                break
        else:
            w = words[i]
            i += 1
            if w in SKIP:
                continue
            if w in CONJ:
                out.append(("conj", "و"))
            elif w in PREFIXES:
                out.append(("prefix", PREFIXES[w]))
            elif w in ROLES:
                out.append(("role", ROLES[w]))
            elif w in NOUNS:
                out.append(("noun", NOUNS[w]))
            elif w in ADJS:
                out.append(("adj", ADJS[w]))
            elif w in PLACES:
                out.append(("place", PLACES[w]))
            elif w in ("al", "el", "ez", "zor", "ezzor", "zour", "ezour"):
                continue  # pieces of place names («Deir Ez Zor»)
            elif re.fullmatch(r"[A-Z]{2,6}", orig[i - 1]):
                out.append(("noun", orig[i - 1]))  # an acronym stays as written: «ALS», «BIM», «SEO»
            else:
                return None  # an unknown word: don't guess
    return out


def _segment(text: str) -> str | None:
    items = _items(text)
    if not items:
        return None
    roles = [i for i, (k, _) in enumerate(items) if k == "role"]
    prefixes_only = [ar for k, ar in items if k == "prefix"]
    if not roles and prefixes_only:  # «Head of Finance» → «رئيس قسم مالية»
        nouns_only = [ar for k, ar in items if k == "noun"]
        return " ".join(prefixes_only + list(reversed(nouns_only))) if nouns_only else None
    if not roles:
        return None
    if len(roles) > 1 and items[roles[0]][1] != "مساعد":
        return None  # two jobs in one title («Administrator & Support Engineer»): better nothing than a mix
    places = list(dict.fromkeys(ar for k, ar in items if k == "place"))
    head = roles[-1]
    prefixes = [ar for k, ar in items if k == "prefix"]
    before_roles = [ar for i, (k, ar) in enumerate(items) if k == "role" and i != head]  # «Assistant Manager»
    head_ar = items[head][1]
    nouns: list[str] = []
    adjs: list[str] = []
    # English compounds read backwards in Arabic; «X and Y» keeps its order.
    groups: list[list[str]] = [[]]
    for k, ar in items:
        if k == "noun":
            groups[-1].append(ar)
        elif k == "conj":
            groups.append([])
        elif k == "adj":
            adjs.append(ar)
    parts = list(dict.fromkeys(" ".join(reversed(g)) for g in groups if g))  # «QA/QC» → once
    if parts:
        nouns.append(parts[0] + "".join(" و" + p for p in parts[1:]))
    words = prefixes + [head_ar] if not before_roles else prefixes + before_roles + [head_ar]
    if before_roles and before_roles[-1] == "مساعد":
        words = prefixes + ["مساعد", head_ar]
    out = " ".join(words + nouns + list(dict.fromkeys(reversed(adjs)))).replace("  ", " ").strip()
    return out + ("".join(" - " + p for p in places) if places else "")


def _only_adjs(text: str) -> str | None:
    """A trailing piece like «(Female)» or «National»."""
    items = _items(text)
    if items and all(k == "adj" for k, _ in items):
        return " ".join(ar for _, ar in items)
    return None


def _place(text: str) -> str | None:
    t = re.sub(r"\s+", " ", text.lower().strip(" .:"))
    if t in _PLACE_PHRASES:
        return _PLACE_PHRASES[t]
    words = [w for w in re.findall(r"[a-z']+", t) if w not in ("al", "el", "city", "office", "governorate", "and")]
    if words and all(w in PLACES or w in ("ez", "zor", "ezzor", "zour") for w in words):
        names = list(dict.fromkeys(PLACES[w] for w in words if w in PLACES))
        return "، ".join(names) or None
    return None


# French titles (ads for francophones in Istanbul): French already puts the job first, then what describes it.
FR_WORDS = {
    "conseiller": "مستشار", "conseillers": "مستشارين", "conseillère": "مستشارة", "conseillères": "مستشارات",
    "commercial": "مندوب مبيعات", "commerciaux": "مندوبي مبيعات", "commerciale": "مندوبة مبيعات",
    "vendeur": "بائع", "vendeuse": "بائعة", "vendeurs": "باعة", "développeur": "مطور", "ingénieur": "مهندس",
    "comptable": "محاسب", "chauffeur": "سائق", "traducteur": "مترجم", "traductrice": "مترجمة", "interprète": "مترجم فوري",
    "infirmier": "ممرض", "infirmière": "ممرضة", "médecin": "طبيب", "serveur": "نادل", "serveuse": "نادلة",
    "cuisinier": "طباخ", "réceptionniste": "موظف استقبال", "secrétaire": "سكرتير", "responsable": "مسؤول",
    "agent": "موظف", "agents": "موظفين", "technicien": "فني", "directeur": "مدير", "directrice": "مديرة",
    "gestionnaire": "مدير", "assistant": "مساعد", "assistante": "مساعدة", "coordinateur": "منسق",
    "téléconseiller": "موظف مركز اتصال", "téléconseillers": "موظفي مركز اتصال", "représentant": "ممثل",
    "médical": "طبي", "médicaux": "طبيين", "médicale": "طبية", "clientèle": "عملاء", "client": "عملاء", "ventes": "مبيعات",
    "vente": "مبيعات", "service": "خدمة", "marketing": "تسويق", "tourisme": "سياحة", "santé": "صحة",
    "francophone": "يتحدث الفرنسية", "francophones": "يتحدثون الفرنسية", "français": "فرنسي", "dentaire": "أسنان",
    "esthétique": "تجميل", "immobilier": "عقارات", "senior": "أول", "junior": "مبتدئ", "commerciales": "مبيعات",
}
_FR_SKIP = {"de", "du", "des", "en", "la", "le", "les", "d", "l", "et", "à", "au", "aux"}


def _french(t: str) -> str | None:
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœæ]+", t.lower())
    if not words or not any(w in FR_WORDS and w not in ("médical", "médicaux", "médicale", "senior", "junior") for w in words):
        return None
    out = []
    for w in words:
        if w in _FR_SKIP:
            continue
        if w not in FR_WORDS:
            return None
        out.append(FR_WORDS[w])
    return " ".join(out) or None


@lru_cache(maxsize=20000)
def title_ar(title: str) -> str | None:
    """Arabic for a title written in English, or None if it isn't (fully) understood or already Arabic."""
    t = (title or "").strip()
    if not t or re.search(r"[؀-ۿ]", t) or not re.match(r"[A-Za-z]", t):
        return None
    pieces = [p for p in _SPLIT.split(t) if p and p.strip()]
    if not pieces:
        return None
    main = _segment(pieces[0])
    if not main:
        return _french(t) if re.search(r"[àâçéèêëîïôûùüÿœ]|\b(?:conseill|commerci|vendeu|responsable)", t.lower()) else None
    extra = []
    for p in pieces[1:]:
        ar = _place(p) or _segment(p) or _only_adjs(p)
        if ar:
            extra.append(ar)
    return " - ".join(dict.fromkeys([main] + extra))
