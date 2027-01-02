"""moad.gov.sy: the ministry's own vacancy pages, and the card that joins the governorates of one call."""
import json
from datetime import date, timedelta

import httpx

from app import db
from app.models import Job
from app.sources import moad_portal as mp

TODAY = date.today()
_NAMES = {n: m for m, n in mp._MONTHS.items()}


def _page(code, city, n="8 شواغر متاحة", title="حارس", days=9, who="وزارة الصحة، إدارة الرعاية الصحية الأولية", apply="قدّم الآن"):
    d = TODAY + timedelta(days=days)
    due = f"ينتهي التقديم في {d.day:02d} {_NAMES[d.month]} {d.year} الساعة 12 ليلاً (بتوقيت دمشق)"
    rows = ["تفاصيل الوظيفة", title, due, "الرمز الوظيفيّ", ":", code, who, "الفئة الوظيفيّة", "الفئة الأولى", "عدد الشواغر", n,
            "اسم الإعلان", "شواغر المراكز الصحية", "سنوات الخبرة المفضّلة", "سنة واحدة", "العمر المفضّل", "25 - 50 عام",
            "المحافظة", city, "المنطقة", "الحفة", "المستوى التعليمي", "ماجستير، دكتوراه، إجازة جامعية", "الاختصاصات الدقيقة", "طب أسنان", "-",
            "المهام الوظيفيّة", "تشخيص الحالات", "المهارات المطلوبة", "دقة في العمل", apply, "وظائف ذات صلة", "محاسب", "المحافظة", "حلب"]
    return "<html><script>var x='<p>المحافظة</p>'</script>" + "".join(f"<p>{x}</p>" for x in rows) + "</html>"


def _url(i):
    return f"{mp.BASE}/recruitment/jobs/{i:08x}-0000-4000-8000-000000000000"


def test_one_page_gives_the_whole_vacancy():
    j = mp.parse(_url(1), _page("MD26001939", "اللاذقية", title="طبيب مركز صحي ( أسنان )"), TODAY.isoformat())
    assert (j.title, j.employer, j.cities) == ("طبيب مركز صحي (أسنان)", "وزارة الصحة", ["اللاذقية"])
    assert (j.education, j.experience, j.age_min, j.age_max) == ("bachelor", 1, 25, 50)   # not a doctorate: a degree is enough
    assert j.deadline == (TODAY + timedelta(days=9)).isoformat() and j.apply_url.endswith("/MD26001939/apply")
    assert j.tasks == ["تشخيص الحالات"] and j.skills == ["دقة في العمل"] and "العدد المطلوب: 8." in j.raw
    one = mp.parse(_url(1), _page("MD26001939", "حمص", n="شاغران اثنان متاحان", who="وزارة الإدارة المحلية والبيئة، مديرية الخدمات الفنية في محافظة حمص"), TODAY.isoformat())
    assert one.employer == "مديرية الخدمات الفنية في محافظة حمص" and "العدد المطلوب: 2." in one.raw


def test_closed_pages_are_left_out():
    today = TODAY.isoformat()
    assert mp.parse(_url(1), _page("MD26001939", "حلب", days=-1), today) is None
    assert mp.parse(_url(1), _page("MD26001939", "حلب", apply="انتهى التقديم"), today) is None
    assert mp.parse(_url(1), "<html><p>غير موجود</p></html>", today) is None


def test_pages_not_stored_yet_are_read_first(monkeypatch):
    urls, asked = [_url(i) for i in range(100)], []

    def handler(req):
        if req.url.path == "/sitemap.xml":
            return httpx.Response(200, text="".join(f"<loc>{u}</loc>" for u in urls + [mp.BASE + "/en/recruitment/jobs/x"]))
        asked.append(str(req.url))
        return httpx.Response(200, text=_page("MD26001939", "حلب"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = mp.scrape_moad_portal(c, quick=True, stored=set(urls[:80]))
    assert asked[:20] == urls[80:] and asked[20:] == urls[:80] and len(jobs) == 100


def test_every_page_is_read_before_any_is_read_again(monkeypatch):
    """Vacancies we have from another board are never stored under this site's links, so they must not hold up the rest,
    and neither may a list that grows or shrinks between rounds."""
    urls, asked, read = [_url(i) for i in range(479)], [], {_url(9999): "2027-01-01"}

    def handler(req):
        if req.url.path == "/sitemap.xml":
            return httpx.Response(200, text="".join(f"<loc>{u}</loc>" for u in urls))
        asked.append(str(req.url))
        return httpx.Response(404)

    class Clock(mp.datetime):
        hour_no = 0

        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(1_798_900_000 + cls.hour_no * 3600, tz)

    monkeypatch.setattr(mp, "datetime", Clock)
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        for Clock.hour_no in (0, 2, 3):
            mp.scrape_moad_portal(c, quick=True, stored={urls[0]}, read=read)
            urls.insert(0, _url(1000 + Clock.hour_no))
        assert set(asked) >= {_url(i) for i in range(479)} and len(asked) - len(set(asked)) < 60
        assert _url(9999) not in read and urls[1] in asked[360:] and asked.index(_url(0)) > 179
        again = len(asked)
        Clock.hour_no = 4
        mp.scrape_moad_portal(c, quick=True, stored=set(), read=read)
        assert asked[again] == urls[0] and asked[again + 1] not in asked[360:again]  # the new one, then the oldest read


def _live(con):
    return [json.loads(r["data"]) for r in con.execute("SELECT data FROM jobs WHERE status='live'")]


def test_the_governorates_of_a_call_are_one_card_with_a_form_for_each(tmp_path):
    con = db.connect(tmp_path / "t.db")
    for i, (code, city, n) in enumerate([("MD26002207", "حماة", "33 شاغراً متاحاً"), ("MD26002205", "ريف دمشق", "شاغر واحد متاح"), ("MD26002206", "حمص", "شواغر متعددة")]):
        db.upsert(con, mp.parse(_url(i), _page(code, city, n), TODAY.isoformat()))
    db.merge_same_call(con)
    cards = con.execute("SELECT * FROM jobs WHERE status='live'").fetchall()
    assert len(cards) == 1
    d = db.row_to_dict(con, cards[0])
    assert {(p["place"], p["code"], p["count"]) for p in d["places"]} == {("حماة", "MD26002207", 33), ("ريف دمشق", "MD26002205", 1), ("حمص", "MD26002206", None)}
    assert set(d["cities"]) == {"حماة", "ريف دمشق", "حمص"} and d["apply_url"] == f"{mp.BASE}/recruitment/jobs"
    assert "raw" not in d and "by_ministry" not in d


def test_the_ministry_corrects_what_a_channel_copied(tmp_path):
    """A channel wrote the old closing day and a shorter title; both link to the same form."""
    con = db.connect(tmp_path / "t.db")
    db.upsert(con, Job(title="سائق آلية خفيفة", source="jobsintrsy", post_url="https://t.me/x/1", posted_at=TODAY.isoformat() + "T09:00:00+00:00",
                       cities=["حمص"], deadline=(TODAY + timedelta(days=2)).isoformat(), apply_url=f"{mp.BASE}/recruitment/jobs/MD26001805/apply",
                       employer="وزارة التنمية الإدارية", official=True, raw="سائق آلية خفيفة في حمص"))
    db.upsert(con, mp.parse(_url(5), _page("MD26001805", "حمص", title="سائق آلية خفيفة فئة ( د1 )", days=6), TODAY.isoformat()))
    db.merge_same_job_pages(con)
    [d] = _live(con)
    assert d["deadline"] == (TODAY + timedelta(days=6)).isoformat() and d["employer"] == "وزارة الصحة" and d["tasks"]


def test_no_code_is_lost_when_a_card_names_two_offices(tmp_path):
    con = db.connect(tmp_path / "t.db")
    day = (TODAY + timedelta(days=5)).isoformat()
    db.upsert(con, Job(title="عامل عادي (خدمة ميدانية)", source="tawzeefportal", post_url="https://tawzeefportal.com/jobs/a-1", cities=["حمص"], deadline=day,
                       posted_at=TODAY.isoformat() + "T09:00:00+00:00", official=True, apply_url=f"{mp.BASE}/recruitment/jobs?group=26092303",
                       raw="الجهة: مجلس مدينة حمص. رمز الشاغر: MD26001815، MD26001782. العدد المطلوب: 85.\nالخدمات الفنية (MD26001815): 10. المجلس (MD26001782): 75."))
    for i, (code, title) in enumerate([("MD26001782", "عامل عادي (خدمة ميدانية)"), ("MD26001815", "عامل عادي (خدمات ميدانية)")]):
        db.upsert(con, mp.parse(_url(i), _page(code, "حمص", title=title), TODAY.isoformat()))
    db.merge_same_call(con)
    [d] = _live(con)
    assert "MD26001782" in d["raw"] and "MD26001815" in d["raw"]
