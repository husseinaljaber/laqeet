import html
import json
from datetime import datetime, timezone

import httpx
import pytest

from app import db, direct_apply as da
from app.sources import jobs_sy as s

NOW = datetime(2027, 1, 2, 15, tzinfo=timezone.utc)
URL = "https://www.jobs.sy/offer/208-%D9%83%D9%88%D9%84"
TEXT = "مطلوب موظفين كول سنتر لشركة سياحة علاجية، الدوام من 11 صباحا حتى 7 مساء، السيرة الذاتية على الواتساب +963992683259"


def _page(title="كول سنتر", text=TEXT, day="2027-01-01T18:15:08+00:00", until="2027-01-31T18:15:08+00:00", region="حلب", company="", asks=""):
    ld = {"@context": "https://schema.org", "@graph": [{"@type": "Organization", "name": "Jobs.sy"}, {
        "@type": "JobPosting", "title": title, "description": text, "qualifications": asks, "datePosted": day, "validThrough": until,
        "hiringOrganization": {"@type": "Organization", "name": "Jobs.sy"},
        "jobLocation": {"@type": "Place", "address": {"addressLocality": f"{region} - كل المناطق", "addressRegion": region}}}]}
    who = f'<a href="https://www.jobs.sy/employer/12-x" class="a">{html.escape(company)}</a>' if company else ""
    return f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>{who}'


def test_ad_is_read_and_can_be_applied_to(tmp_path):
    j = s.parse(URL, _page(), NOW)
    assert (j.title, j.cities, j.employer, j.deadline) == ("كول سنتر", ["حلب"], None, None)  # the site's name is not the employer
    assert j.phones == ["0992683259"] and j.whatsapp and "site" in j.apply_types
    assert da.resolve_job_apply(j, client=None, cache={}) and da.requires_portal_account(URL)
    con = db.connect(tmp_path / "t.db")
    _, new = db.upsert(con, j)
    assert new and con.execute("SELECT status FROM jobs").fetchone()[0] == "live"


def test_other_pages_of_the_site_are_not_apply_links():
    assert not da.is_direct_form_or_ats("https://www.jobs.sy/search?term=x")


def test_company_and_chosen_closing_day():
    j = s.parse(URL, _page(company="نابلسي جروب", until="2027-01-12T23:59:59+00:00"), NOW)
    assert (j.employer, j.deadline) == ("نابلسي جروب", "2027-01-12")


@pytest.mark.parametrize("over", [
    {"title": "سائق توصيل", "text": "اعمل سائق و عندي خبرة في مجال المكانيك ديزل وكل انواع محركات المازوت والسيارات"},
    {"title": "محاسب أول", "text": "بدي أشتغل هذا الشغل لأنو عندي هواية بالمحاسبة وبحب الأرقام كتير وجاهز للعمل"},
    {"title": "مدرس لغة فرنسية", "text": "مدرس لغة فرنسية خبرة ١٠ سنوات لصفوف سابع ثامن تاسع تقوية الطلاب الضعفاء متابعة دائمة"},
    {"title": "مندوب مبيعات", "text": "نبحث عن مسوّقين للعمل الحر عن بُعد في مجال التسويق المباشر للمنتجات الصحية لشركة DXN العالمية"},
    {"title": "ادارة اعمال"}, {"title": "كاتبة", "text": "اي شي"},
    {"day": "2026-09-01T10:00:00+00:00"}, {"until": "2026-12-30T10:00:00+00:00"},
])
def test_what_is_not_a_vacancy_is_left_out(over):
    assert s.parse(URL, _page(**over), NOW) is None


def test_closed_ad_has_no_posting():
    assert s.parse(URL, "<html>انتهى موعد التقديم</html>", NOW) is None


def test_newest_ads_are_read_once_and_in_arabic():
    asked = []

    def handler(req):
        asked.append(str(req.url))
        if req.url.path.endswith(".xml"):
            locs = [f"https://www.jobs.sy/offer/{i}-x" for i in range(1, 61)] + ["https://www.jobs.sy/en/offer/60-x"]
            return httpx.Response(200, text="".join(f"<loc>{u}</loc>" for u in locs))
        return httpx.Response(200, text=_page())

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert len(s.scrape_jobs_sy(c, quick=True, now=NOW)) == 30
    assert asked[1].endswith("/offer/60-x") and asked[-1].endswith("/offer/31-x") and len(asked) == 31
