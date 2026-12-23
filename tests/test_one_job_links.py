"""A page that holds one job is one ad, in whatever language it was read."""
from app import db
from app.models import Job


def _job(title, url, source):
    return Job(title=title, source=source, post_url=f"https://example.org/{source}", posted_at="2026-12-20T10:00:00+00:00",
               apply_url=url, employer="شركة HKN", cities=["الحسكة"], raw=title, country="sy")


def test_same_single_job_page_in_two_languages(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    page = "https://hknsyria.com/Careers/Details/141"
    a, new_a = db.upsert(con, _job("Welding Supervisor", page, "hknsyria"))
    b, new_b = db.upsert(con, _job("مشرف لحام", page, "tawzeefportal"))
    assert new_a and not new_b and a == b
    assert con.execute("SELECT title FROM jobs WHERE id=?", (a,)).fetchone()[0] == "مشرف لحام"


def test_a_shared_form_keeps_its_jobs_apart(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    form = "https://forms.gle/abcdefgh12345678"
    assert db.upsert(con, _job("محاسب", form, "a"))[1] and db.upsert(con, _job("سائق شاحنة", form, "b"))[1]


def test_pairs_stored_before_are_merged_and_stay_merged(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    page = "https://hknsyria.com/Careers/Details/141"
    en, ar = _job("Welding Supervisor", page, "hknsyria"), _job("مشرف لحام", page, "tawzeefportal")
    a = db.upsert(con, en)[0]
    con.execute("DELETE FROM job_keys WHERE k LIKE 'one:%'")  # stored before these keys existed
    b = db.upsert(con, ar)[0]
    assert a != b and db.merge_same_job_pages(con) == 1 and db.merge_same_job_pages(con) == 0
    db.upsert(con, en)  # read again in the next round: the hidden twin doesn't come back
    assert [r[0] for r in con.execute("SELECT title FROM jobs WHERE status='live'")] == ["مشرف لحام"]


def test_jobs_of_one_post_with_one_link_stay_apart(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    page = "https://hknsyria.com/Careers/Details/135"
    for t in ("مدير إنشاءات", "مهندس أجهزة وتحكم"):
        assert db.upsert(con, _job(t, page, "syria10102"))[1]
    assert db.merge_same_job_pages(con) == 0
