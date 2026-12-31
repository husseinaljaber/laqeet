"""syria.jobsintr.net: one page for each ad, sometimes with several jobs in it."""
import httpx

from app import db
from app.models import Job
from app.sources import sy_jobsintr as s

TODAY = "2026-12-31"


def _page(title="مطلوب ممرضة", who="مشفى الشفاء", due="10 كانون الثاني 2027", roles=(), ways='<a href="tel:0944111222"><span>اتصال</span></a>', kind="health"):
    facts = "<div><dt>الموقع</dt><dd>حلب - الباب</dd></div>" + (f"<div><dt>آخر موعد للتقديم</dt><dd>{due} <em>باقي أيام</em></dd></div>" if due else "")
    named = f"<section><h2>المسميات الوظيفية</h2><ul>{''.join(f'<li><span>{r}</span></li>' for r in roles)}</ul></section>" if roles else ""
    return (f'<main><nav class="crumbs"><a href="/jobs/aleppo/{kind}">x</a></nav><h1>{title}</h1><p class="lead">{who}</p>'
            f'<p class="when"><time datetime="2026-12-30T22:26:35+03:00">أمس</time></p><article><dl class="facts">{facts}</dl>{named}'
            f'<section><h2>الشروط والمتطلبات</h2><ul><li><span>خبرة لا تقل عن سنتين</span></li></ul></section></article>'
            f'<aside class="apply"><div class="ways">{ways}</div></aside></main><section>وظائف أخرى في حلب: 0999999999</section>')


def test_one_ad_one_job():
    (j,) = s.parse(s.BASE + "/1", _page(), TODAY)
    assert (j.title, j.employer, j.cities, j.deadline) == ("ممرضة", "مشفى الشفاء", ["حلب"], "2027-01-10")
    assert j.phones == ["0944111222"] and j.experience == 2 and j.gender == "female" and j.posted_at.startswith("2026-12-30T19:26")


def test_each_named_job_has_its_own_link():
    ways = ('<a href="https://forms.gle/a"><span>افتح<small>محاسب</small></span></a><a href="https://forms.gle/b"><span>افتح<small>سائق</small></span></a>')
    jobs = s.parse(s.BASE + "/2", _page("فرص عمل لدى منظمة بهار", "منظمة بهار", roles=["محاسب", "سائق (عدد 2)", ], ways=ways, kind="ngo"), TODAY)
    assert [(j.title, j.apply_url) for j in jobs] == [("محاسب", "https://forms.gle/a"), ("سائق", "https://forms.gle/b")]
    assert all(j.sector == "ngo" for j in jobs)
    cook, nurse = s.parse(s.BASE + "/3", _page("فرص عمل", "جهة لم يذكر الإعلان اسمها", roles=["طباخ: تحضير الوجبات اليومية للزبائن والإشراف", "ممرض (العدد المطلوب: 4، الجنس: ذكر، نوع الدوام: مناوبات)"]), TODAY)
    assert cook.title == "طباخ" and cook.employer is None
    assert nurse.title == "ممرض" and nurse.gender == "male"


def test_ads_left_out():
    assert s.parse(s.BASE + "/4", _page(due="30 كانون الأول 2026"), TODAY) == []                      # closed
    assert s.parse(s.BASE + "/4", _page("فرص عمل لدى شركة"), TODAY) == []                              # names no job
    assert s.parse(s.BASE + "/4", _page(ways='<a href="https://moad.gov.sy/recruitment/jobs/x">x</a>'), TODAY) == []
    assert s.parse(s.BASE + "/4", _page(ways='<a href="https://www.facebook.com/share/x">x</a>'), TODAY) == []


def test_new_ads_are_read_first():
    asked = []

    def handler(req):
        if req.url.path == "/sitemap.xml":
            return httpx.Response(200, text="".join(f"<loc>{s.BASE}/{i}</loc>" for i in range(1, 101)) + f"<loc>{s.BASE}/jobs</loc>")
        asked.append(int(req.url.path[1:]))
        return httpx.Response(200, text=_page(due=None))

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        jobs = s.scrape_sy_jobsintr(c, quick=True, stored={f"{s.BASE}/{i}" for i in range(91, 101)})
    assert asked[:20] == list(range(90, 70, -1)) and len(set(asked)) == len(asked) == len(jobs) == 60


def test_a_copy_of_an_ad_we_have_is_not_shown_twice(tmp_path):
    con = db.connect(tmp_path / "t.db")

    def add(title, source, n, url="https://forms.gle/abc", city="حلب"):
        return db.upsert(con, Job(title=title, source=source, post_url=f"https://x/{source}/{n}", posted_at="2026-12-30T09:00:00+00:00", cities=[city], apply_url=url))[0]
    full = add("مساعد جراح للعمليات (أنثى)", "jobsportal1", 1)
    copy = add("مساعد جراح", "sy_jobsintr", 1)
    other = add("محاسب مستودعات", "sy_jobsintr", 2)
    away = add("مساعد جراح للعمليات", "sy_jobsintr", 3, city="حمص")
    assert db.merge_board_copies(con) == 1 and db.merge_board_copies(con) == 0
    live = {r["id"] for r in con.execute("SELECT id FROM jobs WHERE status='live'")}
    assert live == {full, other, away} and copy not in live
