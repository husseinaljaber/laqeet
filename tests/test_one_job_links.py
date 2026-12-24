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


_AD = ("نبحث عن موظفة للعمل في شركة نقل ولوجستيك براتب ممتاز وحوافز إضافية الدوام من التاسعة حتى السادسة خمسة أيام "
       "بالأسبوع إجادة اللغة التركية وبرامج الأوفيس خبرة سابقة سنتين")


def _tr(con, title, source, phones=(), employer=None, raw=_AD, day="2026-12-20"):
    j = Job(title=title, source=source, post_url=f"https://example.org/{source}/{len(title)}{day}", posted_at=f"{day}T10:00:00+00:00",
            apply_url=None if phones else f"https://jobs-in-istanbul.com/ar/jobs/x-{len(title)}{day}", phones=list(phones),
            employer=employer, cities=["إسطنبول"], raw=raw, country="tr")
    return db.upsert(con, j)[0]


def test_an_ad_copied_between_turkish_boards_is_one(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    a = _tr(con, "موظفة مراسلات تجارية للعمل في شركة نقل", "jobsintr", phones=["05337193139"])
    _tr(con, "موظفة مراسلات تجارية", "jobs_in_istanbul", employer="Faruk Logistics", day="2026-12-21")
    assert db.merge_reposted_ads(con) == 1
    r = con.execute("SELECT id, data FROM jobs WHERE status='live'").fetchall()
    assert [x["id"] for x in r] == [a] and "Faruk Logistics" in r[0]["data"] and "7193139" in r[0]["data"]


def test_different_phone_title_or_text_stays_apart(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    _tr(con, "موظفة مراسلات تجارية", "jobsintr", phones=["05337193139"])
    _tr(con, "موظفة مراسلات تجارية وخدمة زبائن", "salamjobs", phones=["05445554433"])
    _tr(con, "سكرتيرة", "jobs_in_istanbul")
    _tr(con, "موظفة مراسلات تجارية", "wazifturk", day="2026-12-22", raw="مطلوب فورا لمصنع ألبسة جملة بمنطقة لالالي دوام صباحي فقط "
        "راتب أسبوعي سكن مؤمن مواصلات تأمين صحي كامل يفضل متزوجة مقيمة قرب المترو بدون تدخين")
    before = con.execute("SELECT count(*) FROM jobs WHERE status='live'").fetchone()[0]
    assert before >= 3 and db.merge_reposted_ads(con) == 0


def test_a_boards_prompt_is_not_a_company():
    from app.polish import settle_employer
    for bad in ("Exact name of the hiring company ONLY if explicitly stated in the ad; otherwise return empty string",
                "Company Name not specified", "No company name mentioned"):
        assert not db._clean_employer_val(bad) and settle_employer(bad, "jobs_in_istanbul", "") is None
    assert db._clean_employer_val("Faruk Logistics") == "Faruk Logistics"


def test_put_up_again_weeks_later_only_word_for_word(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    _tr(con, "موظفة مراسلات تجارية للعمل في شركة نقل", "jobsintr", phones=["05337193139"], day="2026-11-25",
        raw=_AD + " تأمين صحي مواصلات مؤمنة عطلة أسبوعية يومين")
    _tr(con, "موظفة مراسلات تجارية", "jobs_in_istanbul", raw=_AD + " تأمين صحي مواصلات مؤمنة عطلة أسبوعية يومين")
    assert db.merge_reposted_ads(con) == 1


def test_a_rewritten_ad_is_known_by_its_company(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    a = ("مطلوب موظفة لشركة طيران وسياحة Palmyra Tourism شهادة جامعية في التسويق أو إدارة الأعمال أو السياحة لغة عربية "
         "وإنجليزية وتركية خبرة حجوزات الطيران")
    b = ("نبحث عن موظفة لديها شهادة جامعية في مجال التسويق أو إدارة الأعمال أو السياحة وينبغي أن تكون على دراية جيدة "
         "باللغات عربية وإنجليزية وتركية ولديها معرفة ببرامج مكتبية")
    _tr(con, "موظفة طيران وسياحة", "jobsintr", raw=a)
    _tr(con, "موظفة طيران وسياحة في تركيا", "jobs_in_istanbul", raw=b, employer="Palmyra Tourism", day="2026-12-21")
    assert db.merge_reposted_ads(con) == 1
