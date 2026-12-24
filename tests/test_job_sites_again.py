"""Job In Syria read from its public job pages, and titles that were cut wrong in two new channels."""
import json
from datetime import datetime, timedelta, timezone

import httpx

from app.extract import extract
from app.sources import web_portals as w


def test_jobinsyria_reads_pages_not_the_closed_api():
    now = datetime.now(timezone.utc)
    new, old = now.isoformat(timespec="seconds"), (now - timedelta(days=50)).isoformat(timespec="seconds")
    ld = {"@type": "JobPosting", "title": "محاسبة (برنامج الأمين) — شركة مواد غذائية، حلب", "datePosted": new,
          "validThrough": (now + timedelta(days=30)).isoformat(),
          "description": "يلزمنا محاسبة للعمل على برنامج الأمينالتفاصيلللتواصل 0941518375قبل أن تتقدّمنصائح من الموقع",
          "jobLocation": {"address": {"addressLocality": "حلب"}}}
    seen = []

    def handler(req):
        u = str(req.url)
        seen.append(u)
        if u.endswith("sitemap_index.xml"):
            return httpx.Response(200, text="<loc>https://jobinsyria.com/post-sitemap1.xml</loc><loc>https://jobinsyria.com/job_listing-sitemap1.xml</loc>")
        if u.endswith("job_listing-sitemap1.xml"):
            return httpx.Response(200, text=f"<url><loc>https://jobinsyria.com/job/a/</loc>\n<lastmod>{new}</lastmod></url>"
                                            f"<url><loc>https://jobinsyria.com/job/old/</loc>\n<lastmod>{old}</lastmod></url>")
        return httpx.Response(200, text=f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>'
                                        '<a class="btn btn-apply" href="https://wa.me/963941518375?text=x">قدّم الآن</a>')

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = w.scrape_jobinsyria(c)
    assert len(jobs) == 1 and jobs[0].phones == ["0941518375"] and jobs[0].cities == ["حلب"] and jobs[0].deadline is None
    assert "نصائح" not in jobs[0].raw
    assert not any("wp-json" in u or "/old/" in u for u in seen)


def _titles(text):
    return [j.title for j in extract(text, "almatjr", "https://t.me/ALMATJR/1", datetime.now(timezone.utc).isoformat(), "formal", [])]


def test_titles_inside_the_sentence():
    t = _titles("تعلن منظمة إنسان الخيرية عن رغبتها برفد كوادرها في مكتب سوريا ضمن المسمى الوظيفي مدخل بيانات\n"
                "مكان العمل: إدلب وريفها\nالتقديم للشاغر: ذكور/إناث\nالتقديم: https://docs.google.com/forms/d/e/1FAIpQLScKU/viewform")
    assert t and "مدخل بيانات" in t[0] and not any("ذكور" in x for x in t)
    t = _titles("(محافظة حلب)\nتعلن شركة جيسي لتوزيع المواد الغذائية عن توفر شاغر في قسم المحاسبة\nشروط التقديم: العمر لا يتجاوز 35 سنة\nللتواصل 0987222083")
    assert t and "قسم المحاسبة" in t[0] and "توفر" not in t[0]
