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
