"""The last pass over the ads: titles that name a job, right field, real employer, real closing date, no copies."""
import json
from datetime import date, timedelta

import pytest

from app import db, polish
from app import jobtitle as jt
from app.models import Job


@pytest.mark.parametrize("t", [
    "محاسب", "محاسبين", "مسؤول مالي", "صبية للعمل في محل", "رئيس قسم", "أخصائي (الطب النفسي)", "كول سنتر", "Finance Officer",
    "شاب للعمل في محل ألبسة", "Accounts Payable HOS", "سائق توصيل", "عاملات أراكيل (صباحي)",
])
def test_names_a_job(t):
    assert jt.names_a_job(t)


@pytest.mark.parametrize("t", [
    "الاسم", "مكان السكن", "الجنس: كلاهما", "20,000 راتب مقطوع", "ما بيستسلم من أول لأ", "شاشات LCD", "بنك سورية الدولي الإسلامي",
    "for these roles", "دورة Power BI", "شباب عزيمة", "يمكن التقديم من خلال الضغط على الرابط التالي",
])
def test_not_a_job_title(t):
    assert not jt.names_a_job(t)


def test_vague_titles():
    assert jt.is_vague("موظفين") and jt.is_vague("أخصائي") and jt.is_vague("موظفات (إناث)")
    assert not jt.is_vague("أخصائي ( جراحة عظمية )") and not jt.is_vague("موظفين مبيعات")


def test_polish_title():
    assert polish.polish_title("رياضيات") == "مدرّس/ة رياضيات"
    assert polish.polish_title("الهندسة المدنية") == "مهندس/ة مدني"
    assert polish.polish_title("نبحث عن مسؤول مبيعات") == "مسؤول مبيعات"
    assert polish.polish_title("مسؤول/ة مشروع- العدد 1") == "مسؤول/ة مشروع"
    assert polish.polish_title("محاسب") == "محاسب"


@pytest.mark.parametrize("title,was,now", [
    ("Doctor", "computer", "health"), ("موظفين مبيعات بدوام كامل", "health", "sales"), ("Senior DevOps Engineer", "computer", "computer"),
    ("Storekeeper", "computer", "business"), ("WASH Officer", "ngo", "ngo"), ("Logistic Officer", "ngo", "ngo"),
    ("HSE Officer", "other", "engineering"), ("مسوق إلكتروني", "sales", "sales"), ("مشرف/ة مساحة صديقة للطفل", "ngo", "ngo"),
    ("صبية رموش", "other", "care"), ("شيء غير معروف", "media", "media"),
])
def test_settle_field(title, was, now):
    assert polish.settle_field(title, was) == now


def test_employer_names():
    u = "https://ngosquare.com/jobs/{}-807759/".format
    assert "UNHCR" in polish.settle_employer("منظمة إنسانية دولية / محلية", "ngosquare", u("field-assistant-unhcr"))
    assert polish.settle_employer("منظمة الأمل الإنسانية", "ngosquare", u("officer-al-mayadin-iyd")) == "منظمة IYD"
    assert polish.settle_employer("منظمة إنسانية دولية / محلية", "ngosquare", u("driver-job")) is None
    assert polish.settle_employer("Forsa", "forsa_sy", "") is None and polish.settle_employer("Confidential", "x", "") is None
    assert polish.settle_employer("Danish Refugee Council", "x", "") == polish.settle_employer("المجلس الدنماركي للاجئين (DRC)", "x", "")
    assert polish.settle_employer("شركة البراق", "x", "") == "شركة البراق"


def test_listing_end_is_not_a_deadline():
    assert polish.is_listing_end("worklink", "2026-12-21T09:00:00+00:00", "2027-12-21")
    assert not polish.is_listing_end("worklink", "2026-12-21T09:00:00+00:00", "2026-12-29")
    assert not polish.is_listing_end("tawzeefportal", "2026-12-01", "2026-12-31")


def test_trading_floor():
    assert polish.is_trading_floor("مدير/ة مبيعات", "أكاديمية FX Globals", "")
    assert polish.is_trading_floor("مندوبات سيلز + ريتنشن", None, "مع خبرة لشركة تداول")
    assert not polish.is_trading_floor("Linux Cryptography and Security Engineer", "Canonical", "")
    assert not polish.is_trading_floor("Growth Manager", "X", "improve customer retention")
    assert not polish.is_trading_floor("ممرض", "Immaculate for Trading and Contracting", "")


def _add(con, title, n, **kw):
    kw.setdefault("source", "chan")
    kw.setdefault("employer", "شركة النور")
    kw.setdefault("raw", title)
    ago = kw.pop("ago", 0)
    j = Job(title=title, post_url=kw.pop("post_url", f"https://t.me/x/{n}"), kind="formal", field=kw.pop("field", "other"),
            posted_at=(date.today() - timedelta(days=ago)).isoformat() + "T09:00:00+00:00", cities=["دمشق"], email=f"a{n}@example.com", **kw)
    return db.upsert(con, j, status="live")[0]


def test_run_cleans_once_and_settles(tmp_path):
    con = db.connect(tmp_path / "p.db")
    good = _add(con, "محاسب أول", 1, field="health")
    label = _add(con, "مكان السكن", 2, raw="مكان السكن")
    yearly = _add(con, "سائق شاحنة", 3, source="worklink", deadline=(date.today() + timedelta(days=360)).isoformat(), ago=5)
    old = _add(con, "حداد إفرنجي", 4, source="worklink", deadline=(date.today() + timedelta(days=325)).isoformat(), ago=40)
    fx = _add(con, "مدير مبيعات", 5, employer="FX Globals")
    boss = _add(con, "فرصة حلوة ومميزة", 6, source="employer")
    polish.run(con)

    def row(i):
        r = con.execute("SELECT * FROM jobs WHERE id=?", (i,)).fetchone()
        return r, json.loads(r["data"])

    assert row(good)[0]["status"] == "live" and row(good)[0]["field"] == row(good)[1]["field"] == "business"
    assert row(label)[0]["status"] in ("review", "rejected")
    r, d = row(yearly)
    assert r["status"] == "live" and not r["deadline"] and not d["deadline"] and r["expires_on"] < (date.today() + timedelta(days=60)).isoformat()
    assert row(old)[0]["status"] == "expired"
    assert row(fx)[0]["status"] == "rejected"
    assert row(boss)[0]["status"] == "live", "an employer's own post waits for people, not for rules"
    assert not any(polish.run(con).values()), "a second pass changes nothing"
    con.close()


def test_search_index_rows_follow_the_job_number(tmp_path):
    con = db.connect(tmp_path / "f.db")
    a, b = _add(con, "محاسب", 1), _add(con, "طباخ", 2)
    for _ in range(3):
        db.sync_fts(con, b)
    assert [tuple(r) for r in con.execute("SELECT rowid, job_id FROM jobs_fts ORDER BY rowid")] == sorted([(a, a), (b, b)])
    db.delete_jobs(con, [a])
    assert con.execute("SELECT count(*) FROM jobs_fts").fetchone()[0] == 1
    con.close()


def test_filing_codes_and_doubled_words_leave_the_title():
    assert polish.polish_title("20261222 Job Announcement Land Release Interpreter-Translator") == "Land Release Interpreter-Translator"
    assert polish.polish_title("VA26P203V01 Team Assistant (LS1)") == "Team Assistant (LS1)"
    assert polish.polish_title("مهندس مشروع وطني (National Project Engineer - 24719)") == "مهندس مشروع وطني (National Project Engineer)"
    assert polish.polish_title("عامل دعم دعم نفسي اجتماعي") == "عامل دعم نفسي اجتماعي"
    assert polish.polish_title("مُدرّب تأهيل وتخصص مهني ( نجارة )") == "مُدرّب تأهيل وتخصص مهني (نجارة)"
    assert polish.polish_title("مساعد إداري – مكتب حلب – 2612008") == "مساعد إداري – مكتب حلب"
    assert polish.polish_title("محاسب 2026") == "محاسب 2026"


def test_an_extended_closing_date_reaches_the_card(tmp_path):
    con = db.connect(tmp_path / "x.db")
    d = lambda n: (date.today() + timedelta(days=n)).isoformat()  # noqa: E731
    ad = dict(title="محاسب (Accountant)", source="unjobnet_sy", post_url="https://u.org/1", kind="formal", field="business",
              employer="War Child", cities=["دمشق"], posted_at=d(-3) + "T09:00:00+00:00", email="hr@example.org")
    jid, _ = db.upsert(con, Job(**ad, deadline=d(2)), status="live")
    db.upsert(con, Job(**ad, deadline=d(12)), status="live")
    r = con.execute("SELECT deadline, data FROM jobs WHERE id=?", (jid,)).fetchone()
    assert r["deadline"] == d(12) == json.loads(r["data"])["deadline"]
    # rows stored before this was fixed are put right by the pass
    con.execute("UPDATE jobs SET data=json_set(data, '$.deadline', ?) WHERE id=?", (d(2), jid))
    polish.run(con)
    r = con.execute("SELECT deadline, data FROM jobs WHERE id=?", (jid,)).fetchone()
    assert r["deadline"] == d(12) == json.loads(r["data"])["deadline"]


def test_an_ad_is_clean_the_moment_it_is_stored(tmp_path):
    con = db.connect(tmp_path / "n.db")
    posted = date.today().isoformat()
    year = (date.today() + timedelta(days=365)).isoformat()
    ad = dict(title="20261222 Job Announcement Paramedic", source="worklink", post_url="https://worklink.sy/jobs/1", kind="formal",
              employer="Forsa", cities=["دمشق"], posted_at=posted + "T09:00:00+00:00", email="hr@example.org", deadline=year)
    for _ in range(2):  # read again at every collection
        jid, _new = db.upsert(con, Job(**ad), status="live")
        d = json.loads(con.execute("SELECT data FROM jobs WHERE id=?", (jid,)).fetchone()["data"])
        assert (d["title"], d["deadline"], d["employer"]) == ("Paramedic", None, None)
    assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_pass_limited_to_new_rows_still_finds_twins(tmp_path):
    con = db.connect(tmp_path / "s.db")
    new = _add(con, "محاسب", 1)
    old = _add(con, "محاسب", 2, ago=9, raw="other text")
    con.execute("UPDATE jobs SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?", (old,))
    live = lambda: {r[0] for r in con.execute("SELECT id FROM jobs WHERE status='live'")}  # noqa: E731
    if new != old:
        polish.run(con, since="2021-01-01T00:00:00+00:00")
        assert live() == {new}


def test_a_closing_date_a_year_away_is_never_real():
    assert polish.is_listing_end("sy_jobb", "2026-12-21T18:08:35+00:00", "2027-12-21")
    assert not polish.is_listing_end("sy_jobb", "2026-12-21T18:08:35+00:00", "2027-03-21")


@pytest.mark.parametrize("title,emp,summary,left", [
    ("Cleaner/ مستخدم(ة)", "منظمة ACTED الدولية", "Cleaner/ مستخدم(ة) - منظمة ACTED الدولية", ""),
    ("موظف إعلام (Media Officer)", "جمعية عطاء للإغاثة الإنسانية", "Employment Ad – Media Officer - جمعية عطاء للإغاثة الإنسانية", ""),
    ("محاسب", "شركة النور", "مطلوب محاسب · خبرة سنتين على برنامج الأمين", "خبرة سنتين على برنامج الأمين"),
    ("محاسب", None, "فرصة عمل في دمشق · آخر موعد: 2027-01-08", ""),
    ("محاسب", None, "خبرة سنتين محاسبة · أرسل السيرة على [email protected]", "خبرة سنتين محاسبة"),
    ("سائق", None, "توصيل طلبات ضمن المزة، دوام مسائي", "توصيل طلبات ضمن المزة، دوام مسائي"),
])
def test_description_says_something_new(title, emp, summary, left):
    assert db.fresh_summary({"title": title, "employer": emp, "summary": summary, "cities": ["دمشق"]}) == left


def test_ticket_clerk_and_data_recorder_are_jobs():
    from app.jobtitle import names_a_job
    for t in ("قاطع تذاكر مركز خدمة المواطن", "قاطعة تذاكر", "مسجل/موثق بيانات", "موثق بيانات"):
        assert names_a_job(t), t
    for t in ("قاطع الطريق", "بيانات الشركة"):
        assert not names_a_job(t), t
