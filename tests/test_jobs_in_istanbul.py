"""jobs-in-istanbul.com reader: jobs sitemap → each Arabic page's JobPosting → a Turkey job you apply to on that page."""
import json
from datetime import datetime, timedelta, timezone

import httpx

from app import direct_apply as da
from app.sources import turkey_portals as tp


def _page(title, posted, valid, desc, org="جهة عمل في إسطنبول", salary=None):
    jp = {"@context": "https://schema.org", "@type": "JobPosting", "title": title, "datePosted": posted,
          "validThrough": valid, "description": desc, "hiringOrganization": {"@type": "Organization", "name": org},
          "jobLocation": {"@type": "Place", "address": {"addressLocality": "إسطنبول", "addressRegion": "Istanbul", "addressCountry": "TR"}}}
    if salary:
        jp["baseSalary"] = {"@type": "MonetaryAmount", "currency": "TRY", "value": {"@type": "QuantitativeValue", "value": salary}}
    return f'<html><head><script type="application/ld+json">{json.dumps(jp, ensure_ascii=False)}</script></head><body></body></html>'


def test_reads_arabic_pages_and_skips_closed_ones():
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    iso = lambda d: (now + timedelta(days=d)).isoformat().replace("+00:00", "Z")
    sitemap = f"""<urlset>
      <url><loc>https://jobs-in-istanbul.com/ar/jobs/sales-1</loc><lastmod>{today}</lastmod></url>
      <url><loc>https://jobs-in-istanbul.com/en/jobs/sales-1</loc><lastmod>{today}</lastmod></url>
      <url><loc>https://jobs-in-istanbul.com/ar/jobs/closed-2</loc><lastmod>{today}</lastmod></url>
      <url><loc>https://jobs-in-istanbul.com/ar/jobs/old-3</loc><lastmod>2020-01-01</lastmod></url>
    </urlset>"""
    pages = {
        "/sitemap-jobs.xml": sitemap,
        "/ar/jobs/sales-1": _page("موظفة مبيعات", iso(-1), iso(29),
                                  "<p>مطلوب موظفة مبيعات تجيد العربية والتركية للعمل في متجر عطور في إسطنبول. دوام كامل.</p>",
                                  org="THE FRAGRANCE", salary=30000),
        "/ar/jobs/closed-2": _page("محاسب", iso(-40), iso(-2), "<p>مطلوب محاسب للعمل في شركة في إسطنبول.</p>"),
    }
    seen = []

    def handler(req):
        seen.append(req.url.path)
        body = pages.get(req.url.path)
        return httpx.Response(200 if body else 404, text=body or "", headers={"content-type": "text/html; charset=utf-8"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = tp.scrape_jobs_in_istanbul(c)
    assert "/en/jobs/sales-1" not in seen and "/ar/jobs/old-3" not in seen   # Arabic pages only, recent only
    assert [j.title for j in jobs] == ["موظفة مبيعات"]
    j = jobs[0]
    assert j.country == "tr" and j.cities == ["إسطنبول"] and j.source == "jobs_in_istanbul"
    assert j.employer == "THE FRAGRANCE"
    assert j.apply_url == "https://jobs-in-istanbul.com/ar/jobs/sales-1"
    assert "30000" in (j.salary or "")
    # its quick-apply form needs no account: kept as the way to apply, never treated as a middle page
    assert da.is_direct_form_or_ats(j.apply_url)
    assert da.resolve_job_apply(j, client=None)
