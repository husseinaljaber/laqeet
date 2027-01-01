from datetime import datetime, timezone

from app import db, direct_apply as da
from app.sources import baaeed as b

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
URL = "https://baaeed.com/remote-jobs/acme-%D9%85%D8%B7%D9%88%D8%B1"


def _card(url=URL, title="مطور واجهات", day="2026-12-28", countries=""):
    where = f'<li class="is-countries"><svg><path/></svg>\n{countries}</li>' if countries else ""
    return (f'<article class="list-card" id="job-1"><h3 class="list-card-title"><a href="{url}"><bdi>{title}</bdi></a></h3>'
            f'<a href="https://baaeed.com/companies/acme">أكمي</a><a href="https://baaeed.com/categories/remote-programming-jobs">برمجة</a>'
            f'<time datetime="{day}T10:00:00+00:00">منذ أيام</time><ul>{where}<li><svg></svg>\n500 - 1000 دولار</li>'
            '<li class="is-languages"><svg></svg><span>العربية · متقدم</span></li><li><svg></svg>\nدوام كامل</li>'
            '<li><svg></svg>\n3 - 5 سنوات</li></ul></article>')


def _jobs(text="<p>نبحث عن مطور</p><ul><li>خبرة في Vue</li></ul>", **card):
    it = next(iter(b.read_list(_card(**card)).values()))
    return b.make_jobs(URL, {**it, "text": b._lines(text)}, NOW)


def test_list_card_and_both_countries():
    jobs = _jobs()
    assert [j.country for j in jobs] == ["sy", "tr"]
    j = jobs[0]
    assert (j.title, j.employer, j.field, j.shift) == ("مطور واجهات", "أكمي", "computer", "دوام كامل")
    assert j.salary == "500 - 1000 دولار بالشهر" and j.deadline == "2027-01-27" and "خبرة في Vue" in j.raw
    assert j.source in db.REMOTE_SOURCES and not da.is_aggregator_or_wall(j.apply_url)
    assert da.is_aggregator_or_wall("https://baaeed.com/companies/acme")


def test_ads_for_people_elsewhere_are_skipped():
    assert not _jobs(countries="مصر فقط")
    assert _jobs(countries="مصر، سوريا")
    assert not _jobs("للعمل عن بُعد من مصر، لقيادة الفريق")
    assert not _jobs("يشترط أن يكون سعودي الجنسية")
    assert _jobs("للعمل لدى مؤسسة في المملكة العربية السعودية، ولا يشترط الحضور في الرياض")
    assert not _jobs(day="2026-11-20")


def test_feed_and_page_text():
    feed = b.read_feed(f"<rss><item><title>أكمي : مطور</title><link>{URL}</link><description><![CDATA[<h2>وصف</h2><p>نص</p>]]>"
                       "</description><pubDate>\n Mon, 28 Dec 2026 14:18:39 +0000 </pubDate></item></rss>")
    assert feed[URL]["company"] == "أكمي" and feed[URL]["text"] == "وصف\nنص"
    assert b.read_page('<script type="application/ld+json">{"@type":"JobPosting","description":"<p>نص</p>"}</script>') == "نص"
    assert b.read_page("<html></html>") == ""
