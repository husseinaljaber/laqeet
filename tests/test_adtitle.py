"""The job's name found in the body of an ad, the ads that come back with it, and the fund's own portal."""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from app import adtitle, db, polish
from app.models import Job
from app.sources import web_portals

SOON = (date.today() + timedelta(days=9)).isoformat()


@pytest.fixture
def con(tmp_path):
    c = db.connect(str(tmp_path / "a.db"))
    yield c
    c.close()


@pytest.mark.parametrize("ad, name", [
    ("#فرصة_عمل\nشاغر وظيفي - طبيب اختصاصي - جراحة صدرية\n> مكان العمل:\nمشفى الشرطة", "طبيب اختصاصي جراحة صدرية"),
    ("📢 شاغر وظيفي لدى مؤسسة الآغا خان (Aga Khan Foundation)\n• سائق (Driver)\n📍 مكان العمل: دمشق", "سائق (Driver)"),
    ("#طرطوس\n\n*مطلوب:\nموظفة مسائي لمحل ألبسة نسائية في طرطوس\nمن الساعة 3", "موظفة مسائي لمحل ألبسة نسائية في طرطوس"),
    ("بيبول انيد\nالوظيفة : مساعد MEAL مراقبة وتقييم\nمكان العمل : الرقة", "مساعد MEAL مراقبة وتقييم"),
    ("تعلن وحدة تنسيق الدعم عن حاجتها لرفد كوادرها بمنصب:\nعامل التوعية الميداني للمياه", "عامل التوعية الميداني للمياه"),
    ("مخبز حلويات غربية\nيعلن عن حاجته لانضمام:\n\n✔️ باريستا\n🕔 الدوام:", "باريستا"),
    ("انروا\nمسؤول دعم البرامج الميدانية، صفحة 4\nhttps://reliefweb.int/job/1", "مسؤول دعم البرامج الميدانية"),
])
def test_name_is_read_from_the_ad(ad, name):
    assert adtitle.from_ad(ad) == name


@pytest.mark.parametrize("ad", [
    "مرحبا أنا خريجة هندسة معلوماتية\nعم دور على فرصة عمل اونلاين\n0956610610",
    "مطلوب فرصة عمل صباحية ل صبية\nاو موظفة مبيعات في دمشق",
    "متوفر فرصة عمل اونلاين\nالعمل عبارة عن تسويق عبر نظام دروب شوبينج\nمطلوب: موظفة مبيعات",
    "عن فتح باب التسجيل في تدريب مهندسين\nالوظيفة: مهندس",
    "مطلوب بنتين يستأجروا مع بنات\nبيت بالغمقة الشرقية",
    "إعلان عن توفر شواغر وظيفية\nللتواصل على الرقم",
])
def test_nothing_from_an_ad_that_is_no_job_offer(ad):
    assert adtitle.from_ad(ad) == ""


def _held(con, title, raw, post, **kw):
    kw = {"phones": ["+963944111222"], "confidence": 1.0} | kw
    jid, _ = db.upsert(con, Job(title=title, source="takatuf", post_url=post, posted_at=db.now(), cities=["حلب"], country="sy",
                                kind="formal", raw=raw, **kw), status="review")
    return jid


def test_held_ads_come_back_with_their_name(con):
    ad = "📢 شاغر وظيفي لدى منظمة هاند\n💼 مسؤول المتابعة والتقييم\n📍 حلب"
    good = _held(con, "شاغر وظيفي", ad, "https://t.me/takatuf/1")
    twin = _held(con, "المؤهلات", ad + "\nثانية", "https://t.me/takatuf/1")  # another piece of the same post
    seeker = _held(con, "الاسم", "عم دور على فرصة عمل\nالوظيفة: محاسب", "https://t.me/takatuf/2")
    unsure = _held(con, "منصب", "الوظيفة: محاسب", "https://t.me/takatuf/3", confidence=0.2)
    told_on = _held(con, "منصب آخر", "الوظيفة: محاسب مستودع", "https://t.me/takatuf/4")
    con.execute("UPDATE jobs SET reports=2 WHERE id=?", (told_on,))
    con.commit()
    assert polish.revive(con) == 1
    rows = {r["id"]: r for r in con.execute("SELECT id, status, title, data FROM jobs")}
    good, twin = (good, twin) if rows[good]["status"] == "live" else (twin, good)  # either piece carries the whole ad
    assert rows[good]["status"] == "live"
    assert rows[good]["title"] == json.loads(rows[good]["data"])["title"] == "مسؤول المتابعة والتقييم"
    assert {rows[i]["status"] for i in (twin, seeker, unsure, told_on)} == {"review"}
    assert polish.revive(con) == 0


def test_fund_vacancy_page():
    page = (Path(__file__).parent / "fixtures" / "ssf_detail.html").read_text(encoding="utf-8")
    url = "https://recruitment.ssf.gov.sy/Jobs/Details/139"
    job = web_portals._parse_ssf_detail(url, page, "2026-12-28")
    assert (job.title, job.deadline, job.posted_at[:10]) == ("محاسب", "2027-01-31", "2026-12-20")
    assert {"دمشق", "حلب", "الرقة"} <= set(job.cities) and job.official and job.apply_url == url
    assert "تقدّم الآن" not in job.raw
    assert web_portals._parse_ssf_detail(url, page, "2027-02-01") is None
    assert web_portals._parse_ssf_detail(url, page.replace("/Applications/Apply/", "/x/"), "2026-12-28") is None


def test_old_channel_ads_for_the_fund_give_way_to_its_portal(con):
    today, week = date.today().isoformat(), (date.today() - timedelta(days=7)).isoformat()

    def add(title, link, posted, **kw):
        return db.upsert(con, Job(title=title, source=kw.pop("source", "ssf_gov"), post_url=link + "#" + title, posted_at=posted + "T09:00:00+00:00",
                                  cities=["دمشق"], country="sy", kind="formal", apply_url=link, confidence=1.0, raw=title, **kw), status="live")[0]
    old = add("مدقق داخلي", "https://recruitment.ssf.gov.sy/Jobs", week, source="takatuf")
    assert polish.drop_closed_fund_ads(con) == 0  # the portal was not read: nothing is known about what is open
    names = ["محاسب", "مصمم غرافيك", "مهندس معماري", "سائق شاحنة", "مدير مستودع"]
    kept = [add(t, f"https://recruitment.ssf.gov.sy/Jobs/Details/{i}", week, seen_open=today, deadline=SOON) for i, t in enumerate(names, 200)]
    called = add("حارس ليلي", "https://recruitment.ssf.gov.sy/Jobs", week, source="takatuf", phones=["+963944111222"])
    assert polish.drop_closed_fund_ads(con) == 1
    st = dict(con.execute("SELECT id, status FROM jobs").fetchall())
    assert st[old] == "expired" and st[called] == "live" and {st[i] for i in kept} == {"live"}


def test_channel_reader_takes_the_name_from_the_body():
    """A post that opens with a slogan still goes in under the job it offers."""
    from app import extract
    ad = "انضم إلى فريقنا المميز\nتعلن شركة الأمل في دمشق عن حاجتها إلى محاسب مستودعات\nخبرة سنتين\nللتواصل: 0933123456"
    jobs = extract.extract(ad, "x", "https://t.me/x/1", None, "local", [], country="sy")
    assert [j.title for j in jobs] == ["محاسب مستودعات"]


_PARTNERSHIPS = """#حلب
تعلن مؤسسة AVSI Foundation عن حاجتها لتعيين مسؤول شراكات سبل العيش، للعمل ضمن فريقها في مدينة حلب:
👜 المسمى الوظيفي: مسؤول شراكات سبل العيش (Livelihood Partnership Officer)
🔹 شهادة جامعية في الاقتصاد أو إدارة الأعمال.
🔹 خبرة مثبتة في مجالين على الأقل من المجالات التالية:
• برامج التدريب المهني.
• التوظيف وربط الباحثين عن عمل بفرص العمل (Job Placement).
• تأسيس الشراكات مع الشركات وأصحاب الأعمال المحليين.
🔹 معرفة جيدة بسوق العمل والقطاع الصناعي في مدينة حلب.
📍 مكان العمل: حلب.
للتقديم: hr@avsi.org"""


def test_requirements_under_one_named_job_are_not_jobs():
    from app import extract
    got = extract.extract(_PARTNERSHIPS, "x", "https://t.me/x/2", None, "formal", [], country="sy")
    assert [j.title for j in got] == ["مسؤول شراكات سبل العيش (Livelihood Partnership Officer)"]
    several = "المسمى الوظيفي: محاسب\nالشواغر التالية:\n• محاسب\n• ممرض\n• سائق\nدمشق\nللتقديم: hr@avsi.org"
    assert len(extract.extract(several, "x", "https://t.me/x/3", None, "formal", [], country="sy")) >= 3


def test_cv_advice_is_not_a_job():
    from app import extract
    tip = "سبب صامت يجعل سيرتك لا تصل للموظف أبداً\nالحل: بناء سيرة ذاتية بهيكل واضح\nلطلب إنشاء سيرة ذاتية احترافية:\nhttps://www.syrjob.net/p/create-ats-cv.html\n#التقديم_على_الوظائف"
    assert extract.extract(tip, "x", "https://t.me/x/4", None, "formal", [], country="sy") == []


def test_rows_made_from_requirements_become_the_one_job(con):
    ids = []
    for t in ("برامج التدريب المهني", "تأسيس الشراكات مع الشركات"):
        ids.append(db.upsert(con, Job(title=t, source="takatuf", post_url="https://t.me/takatuf/9", posted_at=db.now(), cities=["حلب"], country="sy",
                                      kind="formal", email="hr@avsi.org", confidence=1.0, raw=_PARTNERSHIPS), status="live")[0])
    assert len(set(ids)) == 2
    assert polish.join_requirement_rows(con) == 1
    live = con.execute("SELECT title FROM jobs WHERE status='live'").fetchall()
    assert [r["title"] for r in live] == ["مسؤول شراكات سبل العيش (Livelihood Partnership Officer)"]


def test_a_job_keeps_its_number_in_every_database(tmp_path):
    """The server and GitHub find the same job separately: its link must be the same in both, and no other job's."""
    def ad(title):
        return Job(title=title, source="takatuf", post_url=f"https://t.me/takatuf/{title}", posted_at="2026-12-28T09:00:00+00:00", cities=["حمص"],
                   country="sy", kind="formal", email="a@b.org", confidence=1.0, raw=title)
    one, two = db.connect(str(tmp_path / "1.db")), db.connect(str(tmp_path / "2.db"))
    first = db.upsert(one, ad("محاسب"))[0]
    db.upsert(two, ad("سائق شاحنة"))
    assert db.upsert(two, ad("محاسب"))[0] == first
    assert 10 ** 12 <= first < 2 ** 53 and db.upsert(two, ad("ممرض"))[0] != first
