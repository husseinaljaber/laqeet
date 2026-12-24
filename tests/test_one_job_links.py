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


def _add(con, title, url, source, city, **more):
    j = _job(title, url, source)
    j.cities, j.employer = [city] if city else [], more.get("employer")
    j.deadline = more.get("deadline")
    return db.upsert(con, j)[0]


def test_same_link_and_title_become_one_ad(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    url = "https://employ.example.org/index.php/positions/view/12581"
    con.execute("PRAGMA foreign_keys=OFF")
    a = _add(con, "Head of Base", url, "ngossyria", "")
    con.execute("DELETE FROM job_keys")
    con.execute("UPDATE jobs SET fp='x' WHERE id=?", (a,))
    b = _add(con, "Head of Base", url, "ngosquare", "الحسكة", employer="العمل ضد الجوع")
    assert a != b and db.merge_same_job_pages(con) == 1
    r = con.execute("SELECT id, cities FROM jobs WHERE status='live'").fetchall()
    assert [tuple(x) for x in r] == [(b, "|الحسكة|")]


def test_same_link_in_two_cities_stays_two_ads(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    url = "https://dca.career.emply.com/en/national-positions"
    a = _add(con, "Interpreter", url, "worklink", "الحسكة")
    con.execute("DELETE FROM job_keys")
    b = _add(con, "Interpreter", url, "worklink2", "الرقة")
    assert a != b and db.merge_same_job_pages(con) == 0


def test_a_hidden_twin_read_again_goes_to_the_open_ad(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    a = _add(con, "محاسب", "https://forms.gle/aaaaaaaa11111111", "a", "حلب")
    b = _add(con, "سائق شاحنة", "https://forms.gle/bbbbbbbb22222222", "b", "حلب")
    db.hide_twin(con, b, a)
    assert _add(con, "سائق شاحنة", "https://forms.gle/bbbbbbbb22222222", "b", "حلب") == a
    assert con.execute("SELECT status FROM jobs WHERE id=?", (b,)).fetchone()[0] == "rejected"


def test_guessed_damascus_is_removed(tmp_path):
    from app import polish
    con = db.connect(str(tmp_path / "t.db"))
    _add(con, "Head of Base", "https://employ.example.org/index.php/positions/view/1", "ngossyria", "دمشق")
    _add(con, "محاسب في دمشق", "https://employ.example.org/index.php/positions/view/2", "ngossyria", "دمشق")
    polish.run(con)
    assert sorted(r[0] or "" for r in con.execute("SELECT cities FROM jobs")) == ["", "|دمشق|"]


def test_titles_that_look_the_same_on_the_card_are_one_ad(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    url = "https://employ.example.org/index.php/positions/view/12581/Head-of-Base"
    _add(con, "Head of Base (Expat), Hassakah, Syria", url, "ngossyria", "")
    _add(con, "Head of Base - Hassakeh (Expat)", url, "ngosquare", "الحسكة")
    assert con.execute("SELECT count(*) FROM jobs WHERE status='live'").fetchone()[0] == 2
    assert db.merge_same_job_pages(con) == 1


def test_a_guessed_city_gives_way_to_the_one_in_the_title(tmp_path):
    from app import polish
    con = db.connect(str(tmp_path / "t.db"))
    j = _job("Cleaner, Hassakeh, Syria", "https://employ.example.org/index.php/positions/view/12506", "ngossyria")
    j.cities, j.education, j.education_from = ["دمشق"], "bachelor", "stated"
    j.summary = "شاغر Cleaner, Hassakeh, Syria في دمشق — التقديم عبر استمارة"
    db.upsert(con, j)
    polish.run(con)
    r = con.execute("SELECT cities, education, data FROM jobs").fetchone()
    assert r["cities"] == "|الحسكة|" and r["education"] is None and "في دمشق" not in r["data"]
