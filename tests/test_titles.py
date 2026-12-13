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


@pytest.mark.parametrize("raw,title", [
    ("CONSORTIUM MANAGER (INT11988)", "Consortium Manager"),
    ("Associate Projects Officer - Daily Paid Opportunity - Grade 14 - Syria Field Office", "Associate Projects Officer"),
    ("Electrical Engineer, Aleppo, Damascus, Homs, Syria", "Electrical Engineer"),
    ("VA057-2026 Finance Assistant (UNHAS) (SC5) - Damascus (Readvertised)", "Finance Assistant (UNHAS)"),
    ("Project Assistant - Al-Rastan - Talbiseh", "Project Assistant"),
    ("Property Executive - Real Estate", "Property Executive - Real Estate"),  # a specialisation, not a place
    ("CDDU - SYRIA", "CDDU - Syria"),  # no job in it: not cut down to «Syria»
    ("Legal Assistant (Damascus) مساعد قانوني", "Legal Assistant"),
    ("قابلة قانونية محافظة دير الزور", "قابلة قانونية"),
    ("معلم لحام أرغون دمشق", "معلم لحام أرغون"),
    ("حلاق رجالي ركن الدين", "حلاق رجالي"),
    ("مسؤول الأمن والاتصال، الرقة، سوريا", "مسؤول الأمن والاتصال"),
    ("مدير الاتصال المجتمعي سوريا", "مدير الاتصال المجتمعي"),
    ("مسؤول الشؤون المالية (دمشق)", "مسؤول الشؤون المالية"),
    ("منسق مشروع (مركز نوى)", "منسق مشروع (مركز نوى)"),
    ("معلم حمص", "معلم حمص"),  # a cook (chickpeas), not the city
    ("معلم عربي للعمل في مطعم", "معلم عربي للعمل في مطعم"),  # without «مطعم» it reads «Arabic teacher»
    ("للعمل في مطعم", "للعمل في مطعم"),
    ("موظف مؤهل لشغل وظيفة منسق مبيعات", "منسق مبيعات"),
    ("أبحث عن مستشار تسويق يمتلك", "مستشار تسويق"),
    ("Some Officer (CALL CENTER) موظف", "Some Officer (Call Center)"),
])
def test_tidy_cleanup(raw, title):
    assert tidy_title(raw, "x")[0] == title


def test_business_moves_to_employer_line():
    assert tidy_title("معلم ملحمة في مطعم بمساكن برزة", "x") == ("معلم ملحمة", "مطعم بمساكن برزة")
    assert tidy_title("موظف مبيعات هاتفية (إنكليزي بطلاقة، دوام كامل) شركة في حلب", "jobinsyria") == ("موظف مبيعات هاتفية", "")
    assert tidy_title("فرص وظيفية في مصرف خاص(موظف تيلر / امين صندوق • موظف خدمة الزبائن)", "x") == (
        "موظف تيلر / امين صندوق • موظف خدمة الزبائن", "مصرف خاص")


@pytest.mark.parametrize("title,text,want", [
    ("وظائف شاغرة", "سيكون شاغل المنصب مسؤولاً…\nتعلن المنظمة عن حاجتها لمنصب حارس (Guard) للعمل في مكتب دمشق", "حارس (Guard)"),
    ("فرصة استشارية", "فرصة استشارية | منسق/ة أنشطة (Activity Coordinator) مكان العمل: حلب", "منسق/ة أنشطة (Activity Coordinator)"),
    ("Job Code: HR-26-20-BA182-BARD", "#اعلان_وظيفة: مدرب/ة تصنيع المونة\nوتدعو للتقدم لشغل الوظيفة التالية:\n#المسمى_الوظيفي: مدرب/ة تصنيع المونة",
     "مدرب/ة تصنيع المونة"),
    ("تعلن شركتنا المتخصصة في الرخام عن فتح باب التوظيف لاستقطاب موظفة مبيعات",
     "لاستقطاب موظفة مبيعات متميزة للانضمام إلى فريقنا", "موظفة مبيعات"),
])
def test_job_from_ad_text(title, text, want):
    assert tidy_title(title, "x", "", text=text)[0] == want


def test_list_post_keeps_its_title():
    text = "يعلن معمل دوائي عن رفد كوادره للعمل ضمن الشواغر التالية:\n\nسكرتاريا\n• خبرة\n\nمسؤول مشتريات\n• خبرة"
    assert tidy_title("شواغر متعددة", "x", "", text=text)[0] == "شواغر متعددة"


def test_broken_one_word_title_uses_the_ad_opening():
    assert tidy_title("يصل", "x", "", text="فرصه عمل للشباب والبنات · يصل الراتب إلى 8,000 ليرة")[0] == "فرصه عمل للشباب والبنات"
    assert tidy_title("محاسب", "x", "", text="شركة كبرى تطلب · محاسب")[0] == "محاسب"


def test_extractor_skips_cut_off_title_lines():
    from app import extract as ex
    assert ex.is_broken_title("يصل") and ex.is_broken_title("سائقين ذوي") and ex.is_broken_title("مطعم بحلب يحتاج الى")
    assert not ex.is_broken_title("سائق شاحنة") and not ex.is_broken_title("محاسب في دمشق")
    post = "سائقين ذوي\nخبرة\nمطلوب سائق شاحنة من النوع فولفو للعمل في حلب\nللتواصل 0944123456"
    assert [j.title for j in ex.extract(post, "wazafne", "https://t.me/x/1")][0] != "سائقين ذوي"
