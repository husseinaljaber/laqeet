"""adwhit.com: funded ads are open (apply by their contact, or on the job page with a free adwhit account);
unfunded ones show «انتهت صلاحية فرصة العمل» and are skipped. UI strings inside <script> never count as «closed»."""
import json
import time

import httpx

from app import direct_apply as da
from app.models import Job
from app.sources import turkey_portals as tp

NOW = int(time.time())
I18N = '<script>self.__i18n={"jobExpired":"انتهت صلاحية فرصة العمل"}</script>'


def _next(data):
    return '<html><body>' + I18N + '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
        {"props": {"pageProps": {"data": data}}}, ensure_ascii=False) + '</script><main><h1>وظيفة</h1></main></body></html>'


def _item(jid, title, paid):
    return {"id": jid, "url": f"{title}-{jid}", "title": title, "added": str(NOW - 3600), "isPaid": paid, "active": 1,
            "summary": "", "city": {"name": "İstanbul"}, "area": {"name": "Fatih"}, "jobType": "fulltime"}


def test_adwhit_funded_ads_without_contact_apply_on_page_and_unfunded_skipped():
    listing = _next({"jobs": [_item("501", "مصمم-داخلي", True), _item("502", "موظف-استقبال", False)]})
    detail = _next({"job": {"title": "أخصائي الرسم الفني - مصمم داخلي", "isPaid": True,
                            "dsc": "<p>مطلوب مصمم داخلي لمكتب هندسي في إسطنبول الفاتح، خبرة سنتين، دوام كامل.</p>",
                            "city": {"name": "İstanbul"}, "area": {"name": "Fatih"}}})
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path == "/ar/jobs" and not req.url.params.get("page") and not req.url.params.get("city"):
            return httpx.Response(200, text=listing, headers={"content-type": "text/html; charset=utf-8"})
        if req.url.path.endswith("-501"):
            return httpx.Response(200, text=detail, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404, text="")

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = tp.scrape_adwhit_web(c, max_pages=1)
        assert not any(p.endswith("-502") for p in seen)
        assert [j.title for j in jobs] == ["أخصائي الرسم الفني - مصمم داخلي"]
        j = jobs[0]
        assert j.apply_url.endswith("-501") and j.cities == ["إسطنبول"]
        assert da.resolve_job_apply(j, client=c, cache={})  # the i18n «انتهت صلاحية» string in <script> is not a closed banner
        assert j.apply_types == ["site"] and da.requires_portal_account(j.apply_url)


def test_visible_closed_banner_still_closes():
    page = '<html><body><main><div>انتهت صلاحية فرصة العمل</div></main></body></html>'
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page, headers={"content-type": "text/html"}))) as c:
        u = "https://www.adwhit.com/ar/x-77"
        j = Job(title="محاسب", source="adwhit_web", post_url=u, apply_url=u, country="tr")
        assert not da.resolve_job_apply(j, client=c, cache={})
