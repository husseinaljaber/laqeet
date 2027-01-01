import json

from app import direct_apply as da, taxonomy as tx
from app.extract import extract
from app.sources import darmesek as d


def _page(**over):
    ld = {"@type": "JobPosting", "title": "صيدلاني / صيدلانية – مندوب مبيعات أدوية في حلب", "datePosted": "2026-12-01",
          "description": "مطلوب 3 صيادلة للعمل مندوبي مبيعات أدوية لدى شركة أدوية.\n- خبرة سابقة في مبيعات الأدوية.\n\nللتقديم:\nارفع سيرتك في الأسفل.",
          "jobLocation": {"address": {"addressRegion": "Aleppo"}},
          "baseSalary": {"currency": "USD", "value": {"maxValue": 200}}} | over
    return f'<script type="application/ld+json">{json.dumps([{"@type": "BreadcrumbList"}, ld])}</script>'


def test_reads_the_job_posting():
    j = d.parse("https://www.darmesek.com/ar/jobs/x", _page(), "2027-01-01")
    assert j.title == "صيدلاني / صيدلانية – مندوب مبيعات أدوية" and j.cities == ["حلب"]
    assert j.salary == "لحد 200 دولار" and j.posted_at.startswith("2026-12-01") and j.apply_url == j.post_url
    assert "ارفع سيرتك" not in j.raw


def test_closing_day_in_the_text():
    text = "وظيفة لدى جهة صحية.\nآخر موعد للتقديم: 15 كانون الثاني 2027."
    assert d.parse("u", _page(description=text), "2027-01-01").deadline == "2027-01-15"
    assert d.parse("u", _page(description=text), "2027-01-16") is None
    assert d.parse("u", "<html></html>", "2027-01-01") is None


def test_gulf_company_hiring_in_istanbul_stays():
    read = lambda t: extract(t, "jobsintr", "https://t.me/a/1", "2026-12-30T00:00:00+00:00", "formal", [], country="tr")
    assert read("مطلوب محاسب للعمل في اسطنبول\nالسيرة على hr@imtilak.sa")
    assert not read("مطلوب محاسب للعمل في الرياض\nالسيرة على hr@company.sa")
    assert tx.is_foreign_non_target("مطلوب محاسب", email="hr@company.sa")


def test_the_job_page_is_a_way_to_apply():
    j = d.parse("https://www.darmesek.com/ar/jobs/sales-aleppo", _page(), "2027-01-01")
    assert da.resolve_job_apply(j, client=_NoNetwork(), cache={}) and j.apply_url == j.post_url
    assert not da.is_direct_form_or_ats("https://www.darmesek.com/ar/jobs")


class _NoNetwork:
    def __getattr__(self, name):
        raise AssertionError("the page is known: nothing to open")
