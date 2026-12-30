"""tawzeefportal.com reader: newest jobs from its public jobs page, details from each job's public page."""
import json
from datetime import datetime, timedelta, timezone

import httpx

from app.sources import web_portals as wp


def _wrap(key, result):
    return f'<html><script>self.__next_f=[{{"fallback":{{"{key}":{json.dumps({"result": result}, ensure_ascii=False)}}}}}]</script></html>'


def test_reads_list_then_each_job_page():
    now = datetime.now(timezone.utc)
    soon = (now + timedelta(days=10)).isoformat().replace("+00:00", "Z")
    past = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")
    posted = (now - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    listing = {"totalCount": 3, "items": [
        {"id": 1, "slug": "cook-1", "title": "مساعد طباخ", "expiresAt": soon},
        {"id": 2, "slug": "closed-2", "title": "محاسب", "expiresAt": past},
        {"id": 3, "slug": "portal-only-3", "title": "سائق", "expiresAt": soon},
    ]}
    details = {
        "cook-1": {"id": 1, "slug": "cook-1", "title": "مساعد طباخ", "publishedAt": posted, "expiresAt": soon,
                   "description": "<p>تعلن منظمة هالو ترست عن حاجتها إلى مساعد طباخ.</p><p>مكان العمل: إدلب</p>",
                   "state": {"id": 7, "name": "إدلب"}, "applyMethod": "2", "applyUrl": "https://ee.kobotoolbox.org/x/abc123",
                   "applyEmail": None, "applyPhone": None, "contactViaWhatsApp": False},
        "portal-only-3": {"id": 3, "slug": "portal-only-3", "title": "سائق", "publishedAt": posted, "expiresAt": soon,
                          "description": "<p>مطلوب سائق في دمشق</p>", "state": {"id": 1, "name": "دمشق"},
                          "applyMethod": "1", "applyUrl": None, "applyEmail": None, "applyPhone": None},
    }
    asked = []

    def handler(req):
        asked.append(req.url.path)
        if req.url.path == "/jobs":
            return httpx.Response(200, text=_wrap("LIST_JOBS/arpage=0&pageLength=12", listing))
        slug = req.url.path.rsplit("/", 1)[-1]
        if slug in details:
            return httpx.Response(200, text=_wrap(f"JOB_DETAILS/arslug={slug}", details[slug]))
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = wp.scrape_tawzeefportal(c)
    assert "/jobs/closed-2" not in asked          # expired: its page isn't even opened
    assert [j.title for j in jobs] == ["مساعد طباخ"]   # «portal-only» has no direct way to apply
    j = jobs[0]
    assert j.cities == ["إدلب"] and j.apply_url == "https://ee.kobotoolbox.org/x/abc123"
    assert j.source == "tawzeefportal" and j.details_url.endswith("/jobs/cook-1")
    assert j.deadline == soon[:10]


def test_jobs_are_found_on_employer_and_category_pages():
    now = datetime.now(timezone.utc)
    z = lambda d: (now + timedelta(days=d)).isoformat().replace("+00:00", "Z")  # noqa: E731
    co = {"id": 7001, "companyName": "وظائف منظمة شفق"}
    pages = {
        "/jobs": _wrap("LIST_JOBS/arpage=0", {"items": [{"slug": "a-1", "expiresAt": z(5), "company": co}]})
                 + '<i>{"slug":"altdryb","description":null,"tooltip":null,"parentId":17}</i>',
        "/companies/7001": _wrap("PUBLIC_COMPANY_JOBS/arcompanyId=7001", {"items": [
            {"slug": "b-2", "expiresAt": z(5), "company": co}, {"slug": "old-3", "expiresAt": None, "publishedAt": z(-200)}]}),
        "/categories/altdryb": _wrap("LIST_JOBS/arcategorySlug=altdryb", {"items": [{"slug": "c-4", "expiresAt": z(5)}]}),
    }
    for slug, title in (("a-1", "محاسب"), ("b-2", "سائق"), ("c-4", "مدرب خياطة"), ("old-3", "طباخ")):
        pages[f"/jobs/{slug}"] = _wrap(f"JOB_DETAILS/{slug}", {
            "slug": slug, "title": title, "publishedAt": z(-1), "expiresAt": z(5), "company": co,
            "description": f"<p>مطلوب {title} للعمل ضمن فريق.</p><p>مكان العمل: حلب</p>", "applyUrl": f"https://ee.kobotoolbox.org/x/{slug[0]}bc123"})
    c = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text=pages[r.url.path]) if r.url.path in pages else httpx.Response(404)))
    full = wp.scrape_tawzeefportal(c)
    assert sorted(j.title for j in full) == sorted(["محاسب", "سائق", "مدرب خياطة"])  # the old one without a date stays out
    assert {j.employer for j in full} == {"منظمة شفق"}
    assert len(wp.scrape_tawzeefportal(c, quick=True)) == 2  # quick rounds skip the category pages


def test_group_pages_are_not_employers():
    assert wp._tp_employer({"companyName": "وظائف منظمات"}) is None
    assert wp._tp_employer({"companyName": "خدمات التوظيف"}) is None
    assert wp._tp_employer({"companyName": "وظائف منظمة سامز "}) == "منظمة سامز"


def test_one_ministry_call_names_every_governorate(tmp_path):
    """The same post under a code for each governorate is one card that a person in any of them finds."""
    from app import db
    from app.models import Job
    con = db.connect(str(tmp_path / "m.db"))

    def ad(city, code, n):
        return Job(title="فني صحي (صيدلة)", source="tawzeefportal", post_url=f"https://tawzeefportal.com/jobs/{code}", posted_at=db.now(),
                   apply_url="https://moad.gov.sy/recruitment/jobs?group=26122701", employer="وزارة الصحة", cities=[city], country="sy", official=True,
                   raw=f"فني صحي (صيدلة)\nمكان العمل: المراكز الصحية في محافظة {city}\nرمز الشاغر: {code}. العدد المطلوب: {n}. الجهة: وزارة الصحة")
    calls = [("القنيطرة", "MD26002072", 6), ("درعا", "MD26002073", 13), ("حمص", "MD26002074", 9)]
    ids = {db.upsert(con, ad(*c))[0] for c in calls + calls}  # read twice: nothing doubles
    assert len(ids) == 1
    row = con.execute("SELECT cities, data FROM jobs").fetchone()
    assert row["cities"] == "|القنيطرة|درعا|حمص|"
    raw = __import__("json").loads(row["data"])["raw"]
    assert "درعا — رمز الشاغر: MD26002073، العدد المطلوب: 13" in raw and raw.count("MD26002074") == 1


def test_quick_rounds_open_the_pages_not_stored_first(monkeypatch):
    """Each round is a program of its own, so what was read comes from the database."""
    import app.sources.web_portals as wp
    monkeypatch.setattr(wp, "_tp_list", lambda c, q: [{"slug": f"job-{i}", "expiresAt": "2099-01-01"} for i in range(200)])
    opened = []

    class Page:
        status_code, text = 200, ""

    class Client:
        def get(self, url, **k):
            opened.append(url)
            return Page()
    stored: set[str] = set()
    for _ in range(5):
        opened.clear()
        wp.scrape_tawzeefportal(Client(), quick=True, stored=stored)
        assert len(opened) <= wp._TP_QUICK_NEWEST + wp._TP_QUICK_OLDER
        stored |= set(opened)
    assert len(stored) == 200
    opened.clear()
    wp.scrape_tawzeefportal(Client(), quick=True, stored=stored)
    assert opened[0].endswith("job-199")  # everything is in: the newest again, for changed dates


def test_one_ministry_call_stored_as_many_cards_becomes_one(tmp_path):
    from datetime import date
    from app import db
    from app.models import Job
    con = db.connect(str(tmp_path / "c.db"))
    until = (date.today() + timedelta(days=9)).isoformat()

    def add(title, city, code, body="وزارة الصحة – الرعاية الأولية"):
        return db.upsert(con, Job(title=title, source="tawzeefportal", post_url=f"https://tawzeefportal.com/jobs/{code}", kind="formal", official=True,
                                  apply_url=f"https://moad.gov.sy/recruitment/jobs/{code.lower()}/apply", cities=[city], country="sy", deadline=until,
                                  posted_at=db.now(), confidence=1.0, employer="وزارة التنمية الإدارية",
                                  raw=f"{title}\nرمز الشاغر: {code}. العدد المطلوب: 3. الجهة: {body}."), status="live")[0]
    ids = [add("حارس", c, f"MD2600220{i}") for i, c in enumerate(("إدلب", "درعا", "حماة"))]
    other = add("حارس", "حمص", "MD26009999", "وزارة التربية")
    assert len(set(ids)) == 3
    assert db.merge_same_call(con) == 2 and db.merge_same_call(con) == 0
    live = {r["id"]: json.loads(r["data"]) for r in con.execute("SELECT id, data FROM jobs WHERE status='live'")}
    card = next(d for i, d in live.items() if i != other)
    assert len(live) == 2 and other in live
    assert set(card["cities"]) == {"إدلب", "درعا", "حماة"} and all(f"MD2600220{i}" in card["raw"] for i in range(3))
    assert card["apply_url"] == "https://moad.gov.sy/recruitment/jobs"
    add("حارس", "درعا", "MD26002201")  # read again: it stays on the one card
    assert con.execute("SELECT count(*) FROM jobs WHERE status='live'").fetchone()[0] == 2
    assert json.loads(con.execute("SELECT data FROM jobs WHERE status='live' AND id != ?", (other,)).fetchone()[0])["cities"] == card["cities"]


def test_two_calls_for_the_same_job_stay_two_cards(tmp_path):
    from app import db
    from app.models import Job
    con = db.connect(str(tmp_path / "h.db"))

    def ad(code, group, body, city="ريف دمشق", slug="health-centre-vacancy"):
        return Job(title="حارس", source="tawzeefportal", post_url=f"https://tawzeefportal.com/jobs/moad-{code.lower()}-{slug}-1", posted_at=db.now(), kind="formal",
                   apply_url=f"https://moad.gov.sy/recruitment/jobs?group={group}", employer="وزارة التنمية الإدارية", cities=[city], country="sy",
                   official=True, deadline="2099-01-09", raw=f"حارس\nمكان العمل: {city}\nرمز الشاغر: {code}. {body}.")
    hospital = ad("MD26001545", "26120401", "جهة العمل: الهيئة العامة لمستشفى البيروني الجامعي", slug="guard")
    centres = [ad("MD26002205", "26122701", "الجهة: وزارة الصحة"), ad("MD26002206", "26122701", "الجهة: وزارة الصحة", "حمص")]
    first = db.upsert(con, hospital, status="live")[0]
    rest = {db.upsert(con, j, status="live")[0] for j in centres + centres}
    assert len(rest) == 1 and first not in rest
    rows = {r["id"]: json.loads(r["data"]) for r in con.execute("SELECT id, data FROM jobs")}
    assert rows[first]["cities"] == ["ريف دمشق"] and rows[rest.pop()]["cities"] == ["ريف دمشق", "حمص"]
    # a card mixed by an older version is taken apart
    d = rows[first]
    d["raw"] += "\nحمص — رمز الشاغر: MD26002206، العدد المطلوب: 41"
    d["raw"] = d["raw"].replace("جهة العمل", "آخر موعد للتقديم: 13/12/2026.\nجهة العمل")
    d["cities"].append("حمص")
    con.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), first))
    con.execute("INSERT INTO job_sources (job_id, source, post_url) VALUES (?, 'tawzeefportal', ?)", (first, centres[1].post_url))
    assert db.split_mixed_calls(con) == 1 and db.split_mixed_calls(con) == 0
    row = con.execute("SELECT status, deadline, data FROM jobs WHERE id=?", (first,)).fetchone()
    assert (row["status"], row["deadline"]) == ("expired", "2026-12-13")  # its own closing day, not the other call's
    d = json.loads(row["data"])
    assert d["cities"] == ["ريف دمشق"] and "MD26002206" not in d["raw"]


def test_a_call_read_from_other_sites_and_channels_is_joined_too(tmp_path):
    """worklink writes «الرمز الوظيفي» with the words run together; channels give the code only inside the link."""
    from app import db
    from app.models import Job
    con = db.connect(str(tmp_path / "w.db"))

    def add(src, city, code, raw):
        return db.upsert(con, Job(title="فني صحي (أشعة)", source=src, post_url=f"https://worklink.sy/jobs/x_md{code}", posted_at=db.now(), kind="formal",
                                  apply_url=f"https://moad.gov.sy/recruitment/jobs/MD{code}/apply", employer="وزارة الصحة", cities=[city], country="sy",
                                  official=True, deadline=(datetime.now() + timedelta(days=9)).date().isoformat(), raw=raw), status="live")[0]
    a = add("worklink", "حمص", "26002052", "فني صحي ( أشعة ) — وزارة الصحة\nالجهة: وزارة الصحةالفئة الوظيفية: الفئة الثانيةعدد الشواغر: 7الرمز الوظيفي: MD26002052المهام")
    b = add("sy_jobb", "حماة", "26002053", "فني صحي ( أشعة )\n🏢 الجهة: وزارة الصحة\nhttps://worklink.sy/jobs/x_md26002053")
    assert a != b and db.merge_same_call(con) == 1
    d = json.loads(con.execute("SELECT data FROM jobs WHERE status='live'").fetchone()[0])
    assert d["cities"] == ["حمص", "حماة"] and "حماة — رمز الشاغر: MD26002053" in d["raw"] and "عدد الشواغر: 7" in d["raw"]
    assert db.merge_same_call(con) == 0
