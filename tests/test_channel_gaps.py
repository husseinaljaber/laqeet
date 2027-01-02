from app import collect, db
from app.extract import extract
from app.sources.telegram import Post

AD = """في إطار تنفيذ مشروع
"Force for Refugees"
تُعلن رابطة المراة السورية
عن فتح باب استقبال شاغر "مستشار مشروع" في تركيا، بعقد مدته أربعة أشهر بخصوص التوعية القانونية في هاتاي
رابط التقديم: https://docs.google.com/forms/d/e/1FAIpQLSch15/viewform
آخر موعد 29/12/2026"""
FORM = ["https://docs.google.com/forms/d/e/1FAIpQLSch15/viewform"]


def _jobs(tmp_path, text, links=FORM):
    post = Post(channel="JobsOutsideSyria", id=1, date="2026-12-26T10:00:00+00:00", text=text, links=links)
    return collect.post_jobs(post, None, db.connect(tmp_path / "t.db"))


def test_the_vacancy_in_quotes_is_the_title_and_not_the_project(tmp_path):
    jobs = _jobs(tmp_path, AD)
    assert [(j.title, j.country, j.cities, j.deadline) for j in jobs] == [("مستشار مشروع", "tr", ["هاتاي (أنطاكيا)"], "2026-12-29")]


def test_a_job_in_beirut_is_not_a_job_in_turkey(tmp_path):
    text = "فرصة عمل\nالوظيفة: مسؤول تقني الهجرة والحماية الاجتماعية\nمحطة الخدمة: مكتب ILO الإقليمي في بيروت\nhttps://jobs.ilo.org/job/13957"
    assert _jobs(tmp_path, text, ["https://jobs.ilo.org/job/13957"]) == []


def test_how_to_apply_is_not_a_title():
    text = "تعلن السفارة عن توفر شواغر للتعاقد المحلي.\nعلى السادة الراغبين بالترشح التقديم عبر الرابط\nhttps://jobs.mofa.gov.sy/contracts/local-service"
    assert not [j for j in extract(text, "x", "https://t.me/x/1", "2026-12-26T10:00:00+00:00", country="tr") if j.title.startswith("على ")]
