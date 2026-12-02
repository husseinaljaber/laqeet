"""forsa-sy.com (Syria) and mahereen.com (Turkey): job boards where people apply with a free account on the board.
Kept (the user chose to include them) and always marked «التقديم بحساب على الموقع»."""
import json
from datetime import datetime, timedelta, timezone

import httpx

from app import db
from app import direct_apply as da
from app.sources import turkey_portals as tp
from app.sources import web_portals as wp

NOW = datetime.now(timezone.utc)
ISO = lambda d: (NOW + timedelta(days=d)).isoformat().replace("+00:00", "Z")  # noqa: E731


def _page(title, desc, valid, region, country="SY", org="شركة الأمل", months=None):
    jp = {"@context": "https://schema.org", "@type": "JobPosting", "title": title, "datePosted": ISO(-1),
          "validThrough": valid, "description": desc, "hiringOrganization": {"@type": "Organization", "name": org},
          "jobLocation": {"@type": "Place", "address": {"addressLocality": region, "addressRegion": region,
                                                        "addressCountry": country}}}
    if months:
        jp["experienceRequirements"] = {"@type": "OccupationalExperienceRequirements", "monthsOfExperience": months}
    return f'<html><head><script type="application/ld+json">{json.dumps(jp, ensure_ascii=False)}</script></head></html>'


def _serve(pages, seen):
    def handler(req):
        seen.append(req.url.path)
        body = pages.get(req.url.path)
        return httpx.Response(200 if body else 404, text=body or "", headers={"content-type": "text/html; charset=utf-8"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_forsa_reads_arabic_pages_newest_first_and_marks_account_apply():
    old_id, new_id, closed_id = ("01a05cc4-1553-750d-8525-3d57769c58c2", "01a23678-5fe1-7d12-86a1-e2df92308b42",
                                 "01a20000-0000-7000-8000-000000000000")
    sitemap = "<urlset>" + "".join(
        f"<url><loc>https://forsa-sy.com/{lang}/jobs/{slug}-{jid}</loc></url>"
        for jid, slug in ((old_id, "accountant"), (new_id, "it-help-desk"), (closed_id, "driver")) for lang in ("en", "ar")
    ) + "</urlset>"
    pages = {
        "/sitemap-jobs.xml": sitemap,
        f"/ar/jobs/it-help-desk-{new_id}": _page("IT Help Desk", "<p>نبحث عن موظف دعم فني لصيانة الحواسيب والطابعات في مكتبنا بدمشق. دوام كامل.</p>",
                                                 ISO(29), "دمشق", months=24),
        f"/ar/jobs/accountant-{old_id}": _page("محاسب", "<p>مطلوب محاسب بخبرة سنتين للعمل في حلب. دوام كامل.</p>",
                                               ISO(20), "حلب"),
        f"/ar/jobs/driver-{closed_id}": _page("سائق", "<p>مطلوب سائق في دمشق.</p>", ISO(-2), "دمشق"),
    }
    seen: list[str] = []
    with _serve(pages, seen) as c:
        jobs = wp.scrape_forsa_sy(c, max_items=2)
    # Arabic pages only; ids are time-ordered, so max_items=2 takes the two newest (the closed one is skipped)
    assert not any(p.startswith("/en/") for p in seen)
    assert f"/ar/jobs/accountant-{old_id}" not in seen
    assert [j.title for j in jobs] == ["IT Help Desk"]
    j = jobs[0]
    assert j.source == "forsa_sy" and j.country == "sy" and j.cities == ["دمشق"]
    assert j.apply_url == f"https://forsa-sy.com/ar/jobs/it-help-desk-{new_id}"
    assert da.resolve_job_apply(j, client=None)
    assert da.requires_portal_account(j.apply_url)


def test_mahereen_reads_turkey_jobs_only():
    sitemap = f"""<urlset>
      <url><loc>https://mahereen.com/jobs/turkey/istanbul/sales/123-sales-istanbul</loc><lastmod>{ISO(-1)}</lastmod></url>
      <url><loc>https://mahereen.com/jobs/united-arab-emirates/abu-dhabi/retail/456-sales</loc><lastmod>{ISO(-1)}</lastmod></url>
    </urlset>"""
    pages = {
        "/sitemap-jobs.xml": sitemap,
        "/jobs/turkey/istanbul/sales/123-sales-istanbul": _page(
            "موظفة مبيعات", "<p>مطلوب موظفة مبيعات تجيد العربية والتركية للعمل في متجر في إسطنبول. دوام كامل.</p>",
            ISO(25), "Istanbul", country="TR", org="Binaa Investment"),
    }
    seen: list[str] = []
    with _serve(pages, seen) as c:
        jobs = tp.scrape_mahereen(c)
    assert not any("emirates" in p for p in seen)   # Gulf/Egypt jobs on the board aren't even opened
    assert [j.title for j in jobs] == ["موظفة مبيعات"]
    j = jobs[0]
    assert j.source == "mahereen" and j.country == "tr" and j.cities == ["إسطنبول"] and j.employer == "Binaa Investment"
    assert da.resolve_job_apply(j, client=None)
    assert da.requires_portal_account(j.apply_url)


def test_board_listings_and_home_pages_stay_rejected():
    for url in ("https://forsa-sy.com/ar", "https://forsa-sy.com/ar/jobs", "https://mahereen.com/jobs/turkey/1",
                "https://mahereen.com/login"):
        assert not da.is_direct_form_or_ats(url), url
    assert da.is_direct_form_or_ats("https://mahereen.com/jobs/turkey/istanbul/sales/123-sales-istanbul")


def test_account_apply_shows_in_job_dict():
    d = {"apply_url": "https://forsa-sy.com/ar/jobs/x-01a23678-5fe1-7d12-86a1-e2df92308b42"}
    assert da.requires_portal_account(d["apply_url"])
    assert "forsa_sy" in db._SINGLE_POST_URL_SOURCES and "mahereen" in db._SINGLE_POST_URL_SOURCES
