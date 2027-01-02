"""Settings in one place. Everything can be overridden with an environment variable of the same name."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SITE_NAME = os.getenv("SITE_NAME", "لقيت")          # change the platform's name here only
SITE_NAME_EN = os.getenv("SITE_NAME_EN", "Laqeet")
DB_PATH = Path(os.getenv("DB_PATH", ROOT / "data" / "laqeet.db"))
PDF_DIR = Path(os.getenv("PDF_DIR", ROOT / "data" / "pdfs"))
CHANNELS_PATH = Path(os.getenv("CHANNELS_PATH", ROOT / "data" / "channels.json"))
FRONTEND_DIR = ROOT / "frontend"
# The Flutter app's web build (cd mobile && flutter build web --base-href /app/), served at /app when present.
APP_WEB_DIR = Path(os.environ.get("APP_WEB_DIR") or (
    ROOT / "mobile" / "build" / "web" if (ROOT / "mobile" / "build" / "web").is_dir() else ROOT / "webapp"))

# Public Telegram channels we read, loaded from data/channels.json so scaling to 300-400 sources needs no code edits.
_DEFAULT_CHANNELS = {
    "SyMOAD": {"source": "moad", "label": "وزارة التنمية الإدارية", "kind": "formal", "official": True, "country": "sy", "sector": "gov"},
    "wazafne175": {"source": "wazafne", "label": "وظفني || SYR", "kind": "formal", "official": False, "country": "sy"},
    "tawzeef_platform": {"source": "tawzeef", "label": "منصة التوظيف", "kind": "formal", "official": False, "country": "sy"},
    "syrianjobs2": {"source": "syrianjobs", "label": "فرص عمل في سوريا", "kind": "quick", "official": False, "country": "sy", "sector": "private"},
}


def load_channels() -> dict[str, dict]:
    if CHANNELS_PATH.exists():
        try:
            data = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data:
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return _DEFAULT_CHANNELS


CHANNELS = load_channels()
SOURCE_LABEL = {v["source"]: v["label"] for v in CHANNELS.values()} | {
    "employer": "صاحب العمل مباشرة",
    "reliefweb": "منصة ريليف ويب (منظمات وأمم متحدة)",
    "sema": "الرابطة الطبية للمغتربين (SEMA)",
    "ataa": "جمعية عطاء للإغاثة الإنسانية",
    "ida": "رابطة الأطباء المستقلين (IDA)",
    "worklink": "منصة ورك لينك (WorkLink Syria)",
    "ngosquare": "منصة ساحة المنظمات (NGO Square)",
    "sarc": "الهلال الأحمر العربي السوري (SARC)",
    "jobsyria": "منصة JobSyria",
    "nsjobs_web": "منصة NS Jobs",
    "jobinsyria": "منصة Job In Syria",
    "srd": "منظمة سوريا للإغاثة والتنمية (SRD)",
    "sened": "منظمة سند (Sened)",
    "bahar": "منظمة بهار (Bahar)",
    "ngossyria": "بوابة منظمات سوريا (NGOs Syria)",
    "un_syria": "بوابة الأمم المتحدة في سوريا (UN Syria)",
    "unjobnet_sy": "بوابة UNjobnet (وظائف الأمم المتحدة)",
    "unjobnet_tr": "بوابة UNjobnet تركيا (منظمات وأمم متحدة)",
    "impactpool_sy": "منظمات دولية وأمم متحدة (Impactpool)",
    "impactpool_tr": "منظمات دولية وأمم متحدة في تركيا (Impactpool)",
    "shafak": "منظمة شفق الإنسانية (Shafak)",
    "drc": "المجلس الدنماركي للاجئين (DRC)",
    "acted": "منظمة أكتيد الدولية (ACTED)",
    "wfp": "برنامج الأغذية العالمي (WFP)",
    "syria_jobs": "موقع وظائف سوريا (Syria Jobs)",
    "moad_portal": "بوابة الوظائف الحكومية (وزارة التنمية الإدارية)",
    "sy_jobsintr": "موقع فرص عمل في سوريا",
    "jobs_sy": "موقع Jobs.sy",
    "gulfsands": "صفحة توظيف Gulfsands للنفط",
    "darmesek": "دارمسك للتوظيف",
    "ssf_gov": "الصندوق السيادي السوري (بوابة التوظيف الرسمية)",
    "jobsintr_web": "موقع فرص عمل في تركيا",
    "adwhit_web": "موقع أدويت للوظائف",
    "salamjobs": "منصة سلام جوبز",
    "wazifturk": "منصة وظيفتورك",
    "jobs_in_istanbul": "Jobs in Istanbul",
    "forsa_sy": "منصة فرصة (Forsa)",
    "jobsy": "موقع job.sy (سوق التوظيف السوري)",
    "mahereen": "منصة ماهرين (Mahereen)",
    "tawzeefportal": "بوابة التوظيف (Tawzeef Portal)",
    "abilan_tr": "بوابة وظائف المنظمات في تركيا (AB-İlan)",
    "jooble": "Jooble (موقع بيجمع إعلانات من مواقع تانية)",
    "himalayas": "Himalayas (شغل عن بعد)",
    "jobicy": "Jobicy (شغل عن بعد)",
    "weworkremotely": "We Work Remotely (شغل عن بعد)",
    "workingnomads": "Working Nomads (شغل عن بعد)",
    "remotive": "Remotive (شغل عن بعد)",
    "baaeed": "بعيد (شغل عن بعد)",
    "rwfa": "Real Work From Anywhere (شغل عن بعد)",
    "powerholding": "مجموعة باور إنترناشيونال القابضة (Power Holding)",
    "jobsyria_net": "شبكة وظائف سوريا (JobSyria.net)",
    "ihsanrd": "منظمة إحسان للإغاثة والتنمية (IhsanRD)",
    "medglobal": "منظمة ميدغلوبال (MedGlobal Syria)",
    "ahf": "مؤسسة الأمين للمساندة الإنسانية (AHF)",
    "hro": "منظمة إحياء الأمل (Hope Revival)",
    "salam_sy": "منظمة سلام سوريا (Salam)",
    "ghiras": "منظمة غراس الخير الإنسانية",
    "un_careers": "الأمم المتحدة (UN Careers)",
    "npa": "المساعدات الشعبية النرويجية (NPA)",
    "wvi": "منظمة الرؤية العالمية (World Vision)",
    "unhcr": "المفوضية السامية لشؤون اللاجئين (UNHCR)",
    "nrc": "المجلس النرويجي للاجئين (NRC)",
    "undp": "برنامج الأمم المتحدة الإنمائي (UNDP)",
    "relief_intl": "منظمة الإغاثة الدولية (Relief International)",
    "mag_intl": "المجموعة الاستشارية للألغام (MAG)",
    "warchild": "منظمة وور تشايلد (War Child)",
    "goal_syria": "منظمة غول الدولية (GOAL Syria)",
    "dunya_doktorlari": "أطباء العالم (Dünya Doktorları / MDM-T)",
    "hayata_destek": "جمعية دعم الحياة (Hayata Destek)",
    "irc": "لجنة الإنقاذ الدولية (IRC)",
    "nef": "مؤسسة الشرق الأدنى (NEF)",
    "solidarites": "منظمة Solidarités International",
    "sard": "منظمة سارد للإغاثة والتنمية (SARD)",
    "ipv_sy": "منظمة IPV Syria",
    "ihh": "هيئة الإغاثة الإنسانية (IHH)",
    "beeorder": "شركة بي أوردر (BeeOrder)",
    "hknsyria": "شركة HKN Syria للطاقة",
    "elffa": "شركة Elffa التقنية",
    "onecash": "شركة ون كاش المالية (OneCash)",
    "hcd_syria": "منصة تنمية رأس المال البشري (HCD)",
    "hpu_uni": "جامعة الحواش الخاصة (HPU)",
    "au_uni": "جامعة الأندلس الخاصة للعلوم الطبية",
    "httpOrganizationalExamTemplates": "بنك نماذج امتحانات المنظمات والوظائف",
    "jobrona": "صفحات التوظيف عند الشركات والمنظمات نفسها",
    # company careers pages (app/sources/company_ats.py)
    "co_trendyol": "صفحة توظيف Trendyol",
    "co_insiderone": "صفحة توظيف Insider",
    "co_dreamgames": "صفحة توظيف Dream Games",
    "co_getmidas": "صفحة توظيف Midas",
    "co_commencis": "صفحة توظيف Commencis",
    "co_grand": "صفحة توظيف Grand Games",
    "co_spyke-games": "صفحة توظيف Spyke Games",
    "co_picus": "صفحة توظيف Picus Security",
    "co_dataroid": "صفحة توظيف Dataroid",
    "co_cypher-games": "صفحة توظيف Cypher Games",
    "co_mobile-action": "صفحة توظيف MobileAction",
    "co_iyzico": "صفحة توظيف iyzico",
    "co_codeway": "صفحة توظيف Codeway",
    "co_boschgroup": "صفحة توظيف Bosch",
    "co_deliveryhero": "صفحة توظيف Delivery Hero (Yemeksepeti)",
}

OFFICIAL_GOV_SOURCES = frozenset({
    "moad", "SyMOAD", "moi", "mohe", "moe", "moh", "moeai", "mof", "mocait",
    "moe_energy", "moa", "mopwah", "damascusgovrnorat", "sana", "hiast",
    "damascus_univ", "svu", "ssf_gov", "moad_portal",
})
OFFICIAL_NGO_SOURCES = frozenset({
    "sarc", "syredcrescent", "sema", "ataa", "ida", "srd", "sened", "bahar",
    "shafak", "drc", "acted", "wfp", "violet", "org_vio", "takaful",
    "takafulalsham", "un_syria", "reliefweb", "unjobnet_sy", "unjobnet_tr",
    "impactpool_sy", "impactpool_tr", "ihsanrd", "medglobal", "ahf", "hro",
    "salam_sy", "ghiras", "un_careers", "npa", "wvi", "unhcr", "nrc", "undp",
    "relief_intl", "mag_intl", "warchild", "goal_syria", "dunya_doktorlari",
    "hayata_destek", "irc", "nef", "solidarites", "sard", "ipv_sy", "ihh",
})

HISTORY_DAYS = int(os.getenv("HISTORY_DAYS", 183))      # show the last ~6 months
QUICK_DAYS = int(os.getenv("QUICK_DAYS", 21))           # quick jobs expire 21 days after posting
TR_QUICK_DAYS = int(os.getenv("TR_QUICK_DAYS", 30))     # in Turkey 30: fewer ads there, and the boards list them for longer
SEEN_OPEN_DAYS = int(os.getenv("SEEN_OPEN_DAYS", 5))    # past those, a job stays this long after its employer's page last listed it
FORMAL_DAYS = int(os.getenv("FORMAL_DAYS", 30))         # formal jobs without a deadline: 30 days
UPDATE_MINUTES = int(os.getenv("UPDATE_MINUTES", 20))   # collector interval (every 20 minutes)
if os.getenv("RENDER"):  # the free server slows down for everyone while it collects: once an hour there
    UPDATE_MINUTES = max(UPDATE_MINUTES, 60)
# GitHub collects every few hours and publishes the snapshot as a release file. A free Render server loses its disk
# when it sleeps, so on boot it fetches that file when it is newer than the one in the code. Empty turns it off;
# on Render it is on by default.
SEED_URL = os.getenv("SEED_URL", "https://github.com/husseinaljaber/laqeet/releases/download/seed-latest/seed_jobs.jsonl.gz"
                     if os.getenv("RENDER") else "")
REQUEST_GAP = float(os.getenv("REQUEST_GAP", 1.2))      # seconds between requests to one host (≥1 s, be polite)
REPORTS_TO_HIDE = int(os.getenv("REPORTS_TO_HIDE", 3))  # «بلّغ عن إعلان»: hide after this many reports
REVIEW_BELOW = float(os.getenv("REVIEW_BELOW", 0.5))    # confidence under this goes to the review queue

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")              # protects /admin; empty = admin disabled

# ---------------------------------------------------------------- accounts (mobile app and site)
SECRET_KEY = os.getenv("SECRET_KEY", "")                 # signs login tokens; set a long random value in production
ACCESS_TOKEN_MINUTES = int(os.getenv("ACCESS_TOKEN_MINUTES", 15))
REFRESH_TOKEN_DAYS = int(os.getenv("REFRESH_TOKEN_DAYS", 30))
SMTP_HOST = os.getenv("SMTP_HOST", "")                   # email for verification / reset codes (see app/mailer.py)
SMTP_PORT = int(os.getenv("SMTP_PORT", 587))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
MAIL_FROM = os.getenv("MAIL_FROM", "")
OWNER_EMAIL = os.getenv("OWNER_EMAIL", "") or MAIL_FROM  # told when an employer's ad waits for review
# Brevo's HTTPS email API (free: 300 emails a day). Use this on hosts that block SMTP ports, like free Render.
# MAIL_FROM must be a sender verified in Brevo. When set, it is used instead of SMTP.
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")  # optional LLM extractor
LLM_MODEL = os.getenv("LLM_MODEL", "claude-haiku-5-5")
LLM_DAILY_LIMIT = int(os.getenv("LLM_DAILY_LIMIT", 300))  # most AI requests per day (only for posts the rules can't read)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "").lstrip("@")  # so the app can link an account to the bot
# Phone notifications: the Firebase service-account JSON (Firebase console → Project settings → Service accounts →
# Generate new private key), pasted as one line. Empty = notifications are only logged (development).
FCM_SERVICE_ACCOUNT = os.getenv("FCM_SERVICE_ACCOUNT", "")
# Free Turso database where accounts and other people-made data are copied, so they survive restarts on hosts
# that wipe the disk (free Render). See app/persist.py. Both empty = off.
TURSO_DATABASE_URL = os.getenv("TURSO_DATABASE_URL", "")
TURSO_AUTH_TOKEN = os.getenv("TURSO_AUTH_TOKEN", "")
CITY_CHANNELS = os.getenv("CITY_CHANNELS", "")         # JSON city → public channel, see app/city_channels.py
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "")         # your Telegram chat id: daily note when sources break (optional)
TG_API_ID = int(os.getenv("TG_API_ID") or 0)
TG_API_HASH = os.getenv("TG_API_HASH", "")
TG_STRING_SESSION = os.getenv("TG_STRING_SESSION", "")
PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8000")
if PUBLIC_URL.rstrip("/") == "https://laqeet.onrender.com":  # the address before the domain; it still answers
    PUBLIC_URL = "https://laqeet.work"
# Play Store app (Trusted Web Activity): the Android package name and its signing-key SHA-256 fingerprint(s),
# comma-separated. Both set = /.well-known/assetlinks.json is served so the app opens the site full screen.
TWA_PACKAGE = os.getenv("TWA_PACKAGE", "")
# The Flutter app. Links to /j/<id> open it directly once these are set (Android: the SHA-256 of the Play signing key,
# from Play Console → App integrity; iOS: the Apple Developer Team ID). Empty = the verification files return 404.
APP_ANDROID_PACKAGE = os.getenv("APP_ANDROID_PACKAGE", "com.laqeet.app")
APP_SHA256 = [x.strip() for x in os.getenv("APP_SHA256", "").split(",") if x.strip()]
APP_IOS_TEAM_ID = os.getenv("APP_IOS_TEAM_ID", "")
APP_IOS_BUNDLE = os.getenv("APP_IOS_BUNDLE", "com.laqeet.app")
APP_PLAY_URL = os.getenv("APP_PLAY_URL", "")  # shown as «نزّل التطبيق» on shared job pages once published
TWA_SHA256 = [x.strip() for x in os.getenv("TWA_SHA256", "").split(",") if x.strip()]
