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
