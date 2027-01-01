"""doushesh.com: real jobs from a classifieds section where half the ads are network selling or people offering their own work."""
import json

import httpx

from app import taxonomy as tx
from app.sources import doushesh as d

TODAY = "2027-01-01"
URL = "https://doushesh.com/listing/x-1"


def _page(name, text, seller="طارق محمد", phone="+963956331256", until="2027-01-19", place="حلب، جبل سمعان، الشهباء"):
    ad = {"@type": "Product", "name": name, "description": text, "offers": {
        "validFrom": "2026-12-20T12:00:00+03:00", "priceValidUntil": until, "availableAtOrFrom": {"name": place}, "seller": {"name": seller, "telephone": phone}}}
    return f'<script type="application/ld+json">{json.dumps({"@type": "WebSite"})}</script><script type="application/ld+json">{json.dumps(ad)}</script>'


def test_a_real_job():
    j = d.parse(URL, _page("وظيفة شيف بيتزا متميز براتب 250$ شهرياً", "نبحث عن شيف بيتزا خبرة لا تقل عن 3 سنوات، خريج مدرسة ابتدائية على الأقل. تواصل معنا عبر الواتساب"), TODAY)
    assert j.title.startswith("شيف بيتزا") and "250" not in j.title
    assert (j.cities, j.phones, j.whatsapp, j.experience, j.gender, j.employer) == (["حلب"], ["0956331256"], True, 3, None, None)
    assert j.posted_at == "2026-12-20T09:00:00+00:00"
    assert d.parse(URL, _page("مطلوب محاسب", "تعلن مجموعة النابلسي عن حاجتها إلى محاسب", seller="نابلسي جروب"), TODAY).employer == "نابلسي جروب"
    assert d.parse(URL, _page("وظيفة متابعة عملاء في دمشق - دوام جزئي", "نبحث عن شخص لمتابعة العملاء"), TODAY).title == "موظف متابعة عملاء في دمشق"


def test_a_token_price_is_not_a_wage():
    assert d.parse(URL, _page("مطلوب ممرض منزلي", "نبحث عن ممرض. الراتب 500 ل.س جديدة. تواصل معنا"), TODAY).salary is None


def test_not_jobs():
    for name, text in (
        ("فرصة عمل لذوي الطموح", "أبحث عن 7 أشخاص للانضمام إلى فريق في مجال البيع المباشر"),
        ("فرصة عمل مرنة", "مطلوب أشخاص لفريق المبيعات عن بعد من المنزل"),
        ("خدمات تقليم وبستنة", "نقدم خدمات التقليم، فرصة عمل حر"),
        ("مطلوب محاسب", ""),
    ):
        expired = name == "مطلوب محاسب"
        assert d.parse(URL, _page(name, text, until="2026-12-30" if expired else "2027-01-19"), TODAY) is None
    assert d.parse(URL, "<html></html>", TODAY) is None


def test_reads_every_page_of_the_list():
    def handler(req):
        n = int(req.url.params.get("page", 1))
        if req.url.path == "/job-vacancies":
            return httpx.Response(200, text="".join(f'<a href="https://doushesh.com/listing/a-{n}{i}">' for i in range(10)) if n < 4 else "")
        return httpx.Response(200, text=_page("مطلوب محاسب", "مطلوب محاسب لشركة", until="2099-01-01"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert len(d.scrape_doushesh(c)) == 30 and len(d.scrape_doushesh(c, quick=True)) == 20


def test_either_is_not_women_only():
    for text in ("نبحث عن موظف أو موظفة كول سنتر", "صيدلاني أو صيدلانية", "عاملة او عامل مبيعات", "خريج مدرسة ابتدائية على الأقل", "ممرض/ة"):
        assert tx.gender(text) is None
    for text in ("مطلوب موظفة استقبال", "مطلوب مدرسة لغة عربية", "مطلوب معلمة صف في مدرسة خاصة"):
        assert tx.gender(text) == "female"
