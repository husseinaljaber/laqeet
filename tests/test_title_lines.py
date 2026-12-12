"""A requirement line («وشخصية قوية», «خبرة من 2», «شهادة علمية») is never the job title."""
import json

import pytest

from app import db, extract
from app.models import Job

POSTED = "2026-12-11T10:00:00+00:00"


def _titles(text: str) -> list[str]:
    return [j.title for j in extract.extract(text, source="wazafne", post_url="https://t.me/x/1", posted_at=POSTED,
                                             default_kind="quick")]


@pytest.mark.parametrize("text,title", [
    ("في عندي شاغر مميز لمديرة أو مدير مشتريات\nخبرة في مجال شراء  المواد الأولية\nوشخصية قوية\n"
     "يفضل السكن من المناطق التالية :\nجرمانا\nزاهرة\n\nلمزيد من التفاصيل تواصل واتس\nمعي\n0958854622",
     "مديرة أو مدير مشتريات"),
    ("يوجد لدينا شاغر لمحاسب في شركة تجارية بدمشق\nخبرة سنتين\nللتواصل 0933123456", "محاسب في شركة تجارية"),
    ("وكيل مبيعات\nمطلوب للعمل في حلب\nللتواصل 0944123456", "وكيل مبيعات"),
    ("تعلن شركة الزاجل فيرست للنقل والتخليص الجمركي عن حاجتها لرفد كوادرها الإدارية ب: محاسب مالي  وفق ما يلي:\n\n"
     "المعايير المطلوبة:\n* خبرة لا تقل عن 3 سنوات في مجال المحاسبة المالية\n* إتقان العمل على برامج المحاسبة والاوفيس\n"
     "* شهادة علمية ذات صلة\n\nمكان العمل في (ادلب - باب الهوى)\nhttps://forms.gle/6DfbUQQrWQGURFNU7", "محاسب مالي"),
    ("فرصة عمل مميزة في دمشق\nمطلوب للعمل: مساعد أمين مستودع وتجهيز\nمكان العمل: دمشق – منطقة الميدان\n"
     "ساعات الدوام: 10 ساعات يوميا\nالراتب الشهري: 3,000,000 ليرة سورية\nللتواصل وتس اب على الرقم: 0984225599",
     "مساعد أمين مستودع وتجهيز"),
])
def test_title_is_the_job(text, title):
    assert _titles(text) == [title]


@pytest.mark.parametrize("t", ["وشخصية قوية", "خبرة من 2", "الخبرة مطلوبة", "دوام مسائي", "شهادة علمية", "للعمل", "للعمل في حلب"])
def test_requirement_lines_are_broken_titles(t):
    assert extract.is_broken_title(t)


@pytest.mark.parametrize("t", ["وكيل مبيعات", "وجه إعلاني", "خبير تسويق", "للعمل في مطعم", "محاسب", "مندوب مبيعات"])
def test_real_titles_are_not_broken(t):
    assert not extract.is_broken_title(t)


def test_stored_broken_title_is_read_again_once(tmp_path):
    con = db.connect(tmp_path / "t.db")
    raw = ("في عندي شاغر مميز لمديرة أو مدير مشتريات\nخبرة في مجال شراء  المواد الأولية\nوشخصية قوية\n"
           "لمزيد من التفاصيل تواصل واتس\n0958854622")
    jid, _ = db.upsert(con, Job(title="وشخصية قوية", source="wazafne", post_url="https://t.me/x/9", posted_at=POSTED,
                                raw=raw, phones=["0958854622"], cities=["دمشق"]))
    con.execute("DELETE FROM meta WHERE key='title_fix'")
    con.commit()
    assert db.repair_broken_titles(con) == 1
    row = con.execute("SELECT title, data FROM jobs WHERE id=?", (jid,)).fetchone()
    assert row["title"] == json.loads(row["data"])["title"] == "مديرة أو مدير مشتريات"
    assert db.repair_broken_titles(con) == 0  # once per fix version
    # reading the same post again lands on the same row, not a second one
    again = extract.extract(raw, source="wazafne", post_url="https://t.me/x/9", posted_at=POSTED, default_kind="quick")[0]
    assert db.upsert(con, again) == (jid, False)
