import pytest

from app.titles import tidy_title


@pytest.mark.parametrize("raw,source,title,emp", [
    ("عاملة جلي (دوام مسائي 4 عصراً 12 ليلاً) فندق ومطعم بيت الشرق، حي الجلاء، حماة", "jobinsyria", "عاملة جلي", "فندق ومطعم بيت الشرق"),
    ("عاملات تعبئة وتغليف (تدريب متاح) معمل أدوية، حلب", "jobinsyria", "عاملات تعبئة وتغليف (تدريب متاح)", "معمل أدوية"),
    ("عامل سوبر ماركت (دوام كامل) شارع بغداد", "", "عامل سوبر ماركت (دوام كامل)", ""),
    ("موظف أو موظفة للعمل في إسطنبول", "", "موظف أو موظفة", ""),
    ("مطلوب معلم حقن بلاستيك للعمل في مصنعنا في أرناؤوط كوي", "", "معلم حقن بلاستيك", ""),
    ("experienced Project Manager to join our team in Damascus (On site)", "", "Project Manager", ""),
    ("كاشير + موظف صالة + سائق دليفري مضمون ماركت، حلب الجديدة، حلب", "jobinsyria", "كاشير + موظف صالة + سائق دليفري مضمون ماركت", ""),
])
def test_tidy(raw, source, title, emp):
    assert tidy_title(raw, source) == (title, emp)


@pytest.mark.parametrize("raw", ["مدير مطعم", "محاسب في دمشق", "Closes: أكتوبر 6, 2026", "Senior Accountant", "",
                                 "experienced professionals who are ready to turn their expertise into a"])
def test_left_alone(raw):
    assert tidy_title(raw)[0] == raw


def test_known_employer_is_not_replaced():
    assert tidy_title("بائع (بخبرة) محل تجاري، حلب", "jobinsyria", "محلات الأمين")[1] == ""


def test_egyptian_ads_are_foreign():
    from app import taxonomy as tx
    assert tx.is_foreign_non_target("خدمة عملاء مرتب ثابت من 8,000 ل 8,500 جنيه، الشغل في مدينة نصر")
    assert not tx.is_foreign_non_target("تعلن نقابة المهندسين السوريين عن اختيار خبرات هندسية")
    assert not tx.is_foreign_non_target("محاسب، الراتب 300 دولار", has_local_city=True)


def test_repair_hides_foreign_live_ads(tmp_path, monkeypatch):
    import json
    from app import config, db
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    con = db.connect(tmp_path / "t.db")
    for i, (raw, cities) in enumerate([("مرتب 8000 جنيه، مدينة نصر", ""), ("محاسب في حلب", "|حلب|")]):
        con.execute("INSERT INTO jobs (id, fp, title, source, country, status, cities, posted_at, expires_on, data, first_seen, "
                    "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'2026-12-01','2026-12-01')",
                    (i + 1, f"fp{i}", "وظيفة", "x", "sy", "live", cities, "2026-12-01", "2026-12-30",
                     json.dumps({"title": "وظيفة", "raw": raw}, ensure_ascii=False)))
    con.execute("DELETE FROM meta WHERE key='foreign_fix'")
    assert db.repair_foreign_ads(con) == 1
    assert con.execute("SELECT status FROM jobs WHERE id=1").fetchone()[0] == "rejected"
    assert db.repair_foreign_ads(con) == 0  # once per version


def test_dropped_channel_jobs_are_hidden(tmp_path, monkeypatch):
    import json
    from app import config, db
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    con = db.connect(tmp_path / "t.db")
    con.execute("INSERT INTO jobs (id, fp, title, source, country, status, cities, posted_at, expires_on, data, first_seen, "
                "updated_at) VALUES (1,'f','خدمة عملاء','freejobs5','sy','live','','2026-12-01','2026-12-30',?,'x','x')",
                (json.dumps({"title": "خدمة عملاء", "raw": "خدمة عملاء"}, ensure_ascii=False),))
    con.execute("DELETE FROM meta WHERE key='foreign_fix'")
    assert db.repair_foreign_ads(con) == 1
