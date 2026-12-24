"""Unit tests for Turkey job ingestion, filtering, normalization, and direct-apply gates."""
from app import bot, direct_apply as da, spam, taxonomy as tx
from app.extract import extract
from app.models import Job


def test_tr_cities_and_hashtag_filtering():
    assert tx.tr_cities_from_text("عمل في باشاك شهير - اسطنبول") == ["إسطنبول"]
    assert tx.tr_cities_from_text("مصنع في المنطقة الصناعية باشبينار غازي عنتاب") == ["غازي عنتاب"]
    assert tx.tr_cities_from_text("مكتب الريحانية هاتاي") == ["هاتاي (أنطاكيا)"]
    noisy = "مطلوب محاسب في مرسين\n#اسطنبول #مرسين #انقرة #بورصة #ازمير #قونيا"
    assert tx.tr_cities_from_text(noisy) == ["مرسين"]


def test_tr_phones_and_placeholder_filtering():
    txt = "للتواصل +90 534 380 60 11 أو واتساب 0538-584-44-84 أو تجريبي +90 555 123 4567"
    assert tx.phones_tr(txt) == ["05343806011", "05385844484"]
    assert tx.phones(txt) == []  # Syrian extractor does not pick up Turkish numbers
    assert da.extract_phone_from_wa("https://api.whatsapp.com/send/?phone=905385844484", country="tr") == ["05385844484"]
    assert da.extract_phone_from_wa("https://wa.me/905551234567", country="tr") == []


def test_tr_salary_extraction():
    assert "50,000 - 60,000 TL" in (tx.salary("الراتب التقريبي 50,000.00 - 60,000.00 TL") or "")
    assert "28,000 ليرة تركية" in (tx.salary("معامل أغذية راتب 28,000 ليرة تركية") or "")
    assert "1,000 - 1,500 $" in (tx.salary("1,000 - 1,500 $ دوام كامل") or "")
    assert tx.salary("الدولار الامريكي 50.3716 الليرة السورية 0.4129") is None
    assert tx.salary("راتب ثابت بعد تجربة 14 يوم) للتواصل") is None


def test_tr_citizenship_scam_and_nonjob_filters():
    assert spam.is_tr_citizenship_only("شروط التقديم: - أنثى وتحمل الجنسية التركية. تجيد الإنجليزية")
    assert spam.is_tr_citizenship_only("مطلوب محاسب يحمل الجنسية التركية للعمل في شيشلي")
    assert spam.is_tr_citizenship_only("Kamu İhale Kurumu Uzman Yardımcısı Alımı (KPSS)")
    assert spam.is_tr_citizenship_only("Hazine ve Maliye Bakanlığı Stajyer Alımı")

    # Non-citizen accepted or mere preference should NOT be blocked
    assert not spam.is_tr_citizenship_only("مطلوب موظف مبيعات في غازي عنتاب يقبل الكيملك أو الإقامة")
    assert not spam.is_tr_citizenship_only("مطلوب محاسب في إسطنبول ويفضل من يحمل الجنسية التركية")

    # Forex / XAUUSD / tenders / weather / courses
    assert spam.is_spam("فرصة مبيعات فوركس وتداول الذهب XAUUSD بعمولة عالية")
    assert not spam.is_job_post("دعوة لتقديم عروض أسعار ITB ضيافة مشروع عزم")
    assert not spam.is_job_post("حالة الطقس المتوقعة في مدينة غازي عنتاب")
    assert not spam.is_job_post("TÜBİTAK Bursları eğitimlerine kayıtlar başladı")


def test_extract_tr_and_mixed_routing():
    # Gelbasla format
    g = extract(
        "💼 Sevgi ve Kardeşlik Vakfı (SEVKAR): Yaygın Eğitim Sorumlusu (NFE Officer)\n📍 İstanbul ⏰ ❗ 13.11.2026\nhttps://ab-ilan.com/is-ilani/test-1/",
        "gelbaslacom", "https://t.me/gelbaslacom/100", posted_at="2026-11-10T10:00:00+00:00",
        links=["https://ab-ilan.com/is-ilani/test-1/"], country="tr", sector="ngo",
    )
    assert len(g) == 1
    assert g[0].country == "tr" and g[0].cities == ["إسطنبول"]
    assert g[0].deadline == "2026-11-13" and "SEVKAR" in (g[0].employer or "")

    # Mixed channel routing: Syria stays sy, Turkey routes tr
    sy = extract(
        "مطلوب ميسر حماية\nالمكان: حلب - سوريا\nللتواصل 0933445566",
        "takaful", "https://t.me/takafulalsham/50", posted_at="2026-11-10T10:00:00+00:00", country="mixed",
    )
    assert len(sy) == 1 and sy[0].country == "sy" and sy[0].cities == ["حلب"]

    tr = extract(
        "تعلن الشركة في غازي عنتاب باشبينار عن حاجتها إلى محاسب برنامج الأمين براتب 30,000 ليرة تركية\nواتساب +90 532 444 55 66",
        "gaziantepis", "https://t.me/gaziantepis/51", posted_at="2026-11-10T10:00:00+00:00", country="tr",
    )
    assert len(tr) == 1 and tr[0].country == "tr" and tr[0].cities == ["غازي عنتاب"]
    assert tr[0].phones == ["05324445566"] and "30,000 ليرة تركية" in (tr[0].salary or "")

    # Bare URL-only post is skipped
    assert extract("https://www.adwhit.com/ar/مطلوب-موظف-49635", "adwhit_jobs", "https://t.me/adwhit_jobs/10", country="tr") == []


def test_tr_direct_apply_isolates_similar_cards_and_blocks_login_walls():
    html = """
    <main>
      <article class="min-w-0">
        <h1>مدرس رياضيات</h1>
        <div class="job-description">دوام جزئي <a href="tel:+905343806011">اتصل</a></div>
        <ul class="similar"><li><article class="sj-card"><a href="tel:+905537757474">noise</a></article></li></ul>
      </article>
    </main>
    """
    info = da.extract_apply_from_html(html, "https://salamjobs.com/jobs/1", country="tr")
    assert info["phones"] == ["05343806011"]

    wall_job = Job(title="محاسب", source="salamjobs", post_url="https://x", apply_url="https://mahereen.com/jobs/turkey/1", country="tr")
    assert da.resolve_job_apply(wall_job, client=None) is False

    msg = bot.message({"id": 2, "country": "tr", "title": "محاسب", "phones": ["05343806011"], "sources": []})
    assert "wa.me/905343806011" in msg


def test_turkey_portals_parsers():
    from app.sources import turkey_portals as tp

    _, ok1 = tp._parse_relative_ar_date("منذ 5 أيام")
    _, ok2 = tp._parse_relative_ar_date("منذ شهرين")
    _, old = tp._parse_relative_ar_date("منذ 8 أشهر")
    _, yr = tp._parse_relative_ar_date("منذ سنة")
    assert ok1 and ok2 and not old and not yr

    assert tp._clean_tr_title("مطلوب سكرتيرة في شيشلي - فرص عمل في تركيا") == "مطلوب سكرتيرة في شيشلي"

    job = tp._build_tr_job(
        title="مطلوب مدراء مطاعم لشركة في اسطنبول - أدويت",
        source="adwhit_web",
        post_url="https://www.adwhit.com/ar/test-1",
        posted_at="2026-11-14T13:00:00+00:00",
        body_text="نبحث عن مدير فرع\nالراتب: 55,000 TL\nالشروط المطلوبة:\n- خبرة 5 سنوات\nالمهام:\n- إدارة الفريق",
        city_hint="Başakşehir İstanbul",
        phones=["05391112233"],
        email="hr@example-tr.org",
    )
    assert job is not None
    assert job.country == "tr" and job.cities == ["إسطنبول"]
    assert "55,000 TL" in (job.salary or "")
    assert "خبرة 5 سنوات" in job.skills and "إدارة الفريق" in job.tasks
    assert "email" in job.apply_types and "whatsapp" in job.apply_types

    # Adwhit site-wide floating WhatsApp support phone must NOT pass alone as an employer contact
    assert tp._build_tr_job(
        title="مطلوب محاسب في إسطنبول",
        source="adwhit_web",
        post_url="https://www.adwhit.com/ar/test-2",
        posted_at="2026-11-14T13:00:00+00:00",
        body_text="محاسب بدوام كامل",
        phones=["05385844484"],
    ) is None


def test_stats_by_country_returns_isolated_turkey_and_syria_sector_counts(tmp_path):
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient
    from app import api, db

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp_db = db.connect(tmp_path / "stats_isolated.db")
    old_con = api.con
    api.con = tmp_db
    api._stats_cache.clear()
    try:
        db.upsert(tmp_db, Job(title="وظيفة حكومية دمشق", source="moad", post_url="https://t.me/s/moad/1", posted_at=now_iso, country="sy", sector="gov", official=True, cities=["دمشق"], education="bachelor"))
        db.upsert(tmp_db, Job(title="منظمة حلب", source="wazafne", post_url="https://t.me/s/w/1", posted_at=now_iso, country="sy", sector="ngo", cities=["حلب"], education="bachelor"))
        db.upsert(tmp_db, Job(title="منظمة غازي عنتاب", source="gelbaslacom", post_url="https://t.me/s/g/1", posted_at=now_iso, country="tr", sector="ngo", cities=["غازي عنتاب"], employer="SEVKAR", education="bachelor"))
        db.upsert(tmp_db, Job(title="خياط إسطنبول", source="salamjobs", post_url="https://salamjobs.com/j/1", posted_at=now_iso, country="tr", sector="private", field="industry", cities=["إسطنبول"], employer="معمل النور", phones=["05343806011"], whatsapp=True, education="none"))
        db.upsert(tmp_db, Job(title="بائع مرسين", source="adwhit_web", post_url="https://www.adwhit.com/ar/j/2", posted_at=now_iso, country="tr", sector="private", cities=["مرسين"], phones=["05385844484"], whatsapp=True, education=None))
        tmp_db.commit()

        c = TestClient(api.app)
        st = c.get("/api/stats").json()
        assert st["open_sy"] == 2 and st["open_tr"] == 3
        sy_s = st["by_country"]["sy"]
        tr_s = st["by_country"]["tr"]
        assert (sy_s["gov_count"], sy_s["ngo_count"], sy_s["private_count"]) == (1, 1, 0)
        assert (tr_s["gov_count"], tr_s["ngo_count"], tr_s["private_count"]) == (0, 1, 2)
        assert tr_s["no_degree_count"] == 2
        assert tr_s["industry_count"] == 1
        assert tr_s["employers"] == 2
        assert tr_s["city_counts"]["غازي عنتاب"] == 1

        st_tr = c.get("/api/stats", params={"country": "tr"}).json()
        assert st_tr["open"] == 3 and st_tr["ngo_count"] == 1 and st_tr["private_count"] == 2 and st_tr["gov_count"] == 0
    finally:
        api._stats_cache.clear()
        api.con = old_con
        tmp_db.close()


def test_deadline_expiry_and_turkey_multi_province_city_filter(tmp_path):
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient
    from app import api, db

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp_db = db.connect(tmp_path / "expiry_city.db")
    old_con = api.con
    api.con = tmp_db
    api._stats_cache.clear()
    try:
        j_past_dl = Job(
            title="منتهي الموعد", source="wazafne", post_url="https://t.me/s/w/901",
            posted_at=now_iso, country="sy", cities=["دمشق"],
            deadline="2020-01-01", email="hr@old.sy",
        )
        jid_past, _ = db.upsert(tmp_db, j_past_dl)
        # Simulate a stale seed row whose expires_on had previously drifted past deadline
        tmp_db.execute("UPDATE jobs SET expires_on='2099-01-01', status='live' WHERE id=?", (jid_past,))
        db.upsert(tmp_db, Job(
            title="محاسب إسطنبول فقط", source="salamjobs", post_url="https://salamjobs.com/j/902",
            posted_at=now_iso, country="tr", cities=["إسطنبول"], phones=["05343806011"], whatsapp=True,
        ))
        db.upsert(tmp_db, Job(
            title="منسق عمليات عدة ولايات", source="jobsintr", post_url="https://t.me/s/jobsintr/903",
            posted_at=now_iso, country="tr", cities=["عدة ولايات في تركيا"], phones=["05385844484"], whatsapp=True,
        ))
        tmp_db.commit()

        c = TestClient(api.app)
        # Query excludes past-deadline row even before expire_past runs
        sy_jobs = c.get("/api/jobs", params={"country": "sy"}).json()
        assert sy_jobs["total"] == 0

        # City filter in Turkey returns nationwide TR jobs alongside province matches
        tr_ant = c.get("/api/jobs", params={"country": "tr", "city": "غازي عنتاب"}).json()
        assert [j["title"] for j in tr_ant["jobs"]] == ["منسق عمليات عدة ولايات"]

        # db.expire_past marks stale past-deadline row expired
        assert db.expire_past(tmp_db) == 1
        assert tmp_db.execute("SELECT status FROM jobs WHERE id=?", (jid_past,)).fetchone()["status"] == "expired"
    finally:
        api._stats_cache.clear()
        api.con = old_con
        tmp_db.close()


def test_extract_rejects_section_headings_and_preserves_clean_jobs():
    # Heading ordinal post must extract only the actual title, never section headings
    post_text = (
        "📢 إعلان شاغر وظيفي\n"
        "يعلن مركز التعليم عن توفر شاغر وظيفي بمسمى:\n"
        "🔹 أخصائي إعداد المناهج والبرامج التعليمية\n"
        "أولا: المهام والمسؤوليات\n"
        "• إعداد المناهج\n"
        "ثانيا: الشروط المطلوبة\n"
        "• خبرة سنتين\n"
        "ثالثا: المهارات المطلوبة\n"
        "• العمل الجماعي\n"
        "للتقديم: hr@example.org"
    )
    res = extract(post_text, "wazafne", "https://t.me/wazafne/999", posted_at="2026-11-14T10:00:00+00:00")
    titles = [j.title for j in res]
    assert "أخصائي إعداد المناهج والبرامج التعليمية" in titles
    assert not any(bad in t for t in titles for bad in ("المهام والمسؤوليات", "الشروط المطلوبة", "المهارات المطلوبة"))

    cta_post = (
        "Job Vacancy Announcement\n"
        "Position Title: Finance Coordinator\n"
        "Duty Station: Gaziantep, Türkiye\n"
        "Olive Branch Organization is hiring a Finance Coordinator.\n"
        "To review the job responsibilities and requirements\n"
        "https://docs.google.com/forms/d/e/1FAIpQLSfTest/viewform"
    )
    cta_res = extract(cta_post, "trsy_jobs", "https://t.me/trsy_jobs/1", country="tr")
    assert [j.title for j in cta_res] == ["Finance Coordinator"]

    # Anti-false-positive spam checks vs real scam detection
    assert not spam.is_spam("مطلوب مراسل لدى وزارة التنمية لضمان سرعة التداول وسلامة المحتوى الرسمي التقديم مباشر")
    assert not spam.is_spam("مطلوب موظفة تنظيف مكتب في صحنايا واعتذري عن أي طلب لدفع مبلغ مقابل التوظيف للتواصل 0933112233")
    assert not spam.is_spam("مطلوب مدرب حلاقة رجالية لتقديم تدريب عملي في القص والتسريح والعناية بالبشرة منظمة شفق hr@shafak.org")
    assert spam.is_spam("مطلوب مسوقين لتداول العملات الرقمية والفوركس على بينانس بربح يومي بدون رأس مال")
    assert spam.is_spam("فرصة ربح يومي بدون ايداع مع شجرة الأعضاء وبونص شهري وتسويق شبكي")


def test_expanded_turkey_feeds_dedup_and_direct_apply_only():
    """Expanded Turkey category/city feeds dedup repeated URLs and wazifturk drops login-walled listings."""
    from datetime import datetime, timezone
    import json
    import httpx
    from app.sources import turkey_portals as tp

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    fut_ms = now_ms + 15 * 86400 * 1000

    jobsintr_list_main = '<a href="https://jobsintr.net/jobs/main1">Job 1</a>'
    jobsintr_list_gaz = (
        '<a href="https://jobsintr.net/jobs/main1">Job 1 Dup</a>'
        '<a href="https://jobsintr.net/jobs/gaz1">Job Gaz</a>'
    )
    jobsintr_detail = (
        '<div class="job-header-content"><h1>فني تشغيل خطوط في غازي عنتاب</h1>منذ يومين</div>'
        '<div class="job-overview">غازي عنتاب</div>'
        '<div class="ck-content">مطلوب فني للعمل في معمل تواصل 05317166420</div>'
    )

    def wazif_page(contact: str, text: str = "تبحث شركة في إسطنبول عن مترجم فرنسي بدوام كامل") -> str:
        ld = {"@type": "JobPosting", "title": "مترجم فرنسي", "description": text,
              "datePosted": datetime.fromtimestamp(now_ms / 1000, timezone.utc).isoformat(),
              "validThrough": datetime.fromtimestamp(fut_ms / 1000, timezone.utc).isoformat(),
              "hiringOrganization": {"name": "Confidential"}, "jobLocation": {"address": {"addressLocality": "İstanbul"}}}
        return (f'<main><script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script><h1>مترجم فرنسي</h1>{contact}'
                '<a href="https://wa.me/?text=share">WhatsApp</a>'
                '<a class="PromoBanner-module__x" href="https://wa.me/905321112233">إعلان الموقع</a></main>')

    wazif_list = "".join(f"<url><loc>https://wazifturk.com/job/{x}</loc></url>" for x in
                         ("101-direct-role", "102-login-wall", "103-linkedin", "104-riyadh"))
    wazif_pages = {
        "101-direct-role": wazif_page('<a href="mailto:hr@company.tr">راسل</a>'),
        "102-login-wall": wazif_page(""),
        "103-linkedin": wazif_page('<a href="https://www.linkedin.com/jobs/view/4312345678">قدّم</a>'),
        "104-riyadh": wazif_page('<a href="mailto:x@gmail.com">راسل</a>', "مطلوب مترجم للعمل في الرياض السعودية"),
    }

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u == "https://jobsintr.net/jobs":
            return httpx.Response(200, text=jobsintr_list_main)
        if "jobsintr.net/jobs/state/" in u:
            return httpx.Response(200, text=jobsintr_list_gaz)
        if u in ("https://jobsintr.net/jobs/main1", "https://jobsintr.net/jobs/gaz1"):
            return httpx.Response(200, text=jobsintr_detail)
        if u == "https://wazifturk.com/sitemap.xml":
            return httpx.Response(200, text=wazif_list)
        if u.rsplit("/", 1)[-1] in wazif_pages:
            return httpx.Response(200, text=wazif_pages[u.rsplit("/", 1)[-1]])
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        ji_jobs = tp.scrape_jobsintr_web(c, max_pages=1)
        assert [j.post_url for j in ji_jobs] == [
            "https://jobsintr.net/jobs/main1",
            "https://jobsintr.net/jobs/gaz1",
        ]
        wt_jobs = tp.scrape_wazifturk_tr(c)
        assert len(wt_jobs) == 1
        assert wt_jobs[0].source == "wazifturk"
        assert wt_jobs[0].email == "hr@company.tr"
        assert wt_jobs[0].apply_url is None and wt_jobs[0].phones == [] and wt_jobs[0].employer is None


def test_scrape_abilan_tr_extracts_ngo_email_apply_url_and_filters_expired():
    from datetime import datetime, timedelta, timezone
    import httpx
    from app.sources import turkey_portals as tp

    now_dt = datetime.now(timezone.utc)
    posted_recent = now_dt.isoformat(timespec="seconds")
    fut_d = (now_dt + timedelta(days=12)).strftime("%d/%m/%Y")
    fut_iso = (now_dt + timedelta(days=12)).date().isoformat()
    past_d = (now_dt - timedelta(days=3)).strftime("%d/%m/%Y")

    k = 0x51
    encoded_hr = f"{k:02x}" + "".join(f"{ord(ch) ^ k:02x}" for ch in "hr@i4d.org.tr")

    wp_items = [
        {
            "id": 1001,
            "date_gmt": posted_recent,
            "link": "https://ab-ilan.com/is-ilani/field-coordinator-gaziantep/",
            "title": {"rendered": "Field Coordinator"},
            "content": {"rendered": "<p>Humanitarian programme coordination role in Gaziantep.</p>"},
        },
        {
            "id": 1002,
            "date_gmt": posted_recent,
            "link": "https://ab-ilan.com/is-ilani/expired-officer/",
            "title": {"rendered": "Project Officer"},
            "content": {"rendered": "<p>Expired NGO vacancy in Ankara.</p>"},
        },
        {
            "id": 1003,
            "date_gmt": posted_recent,
            "link": "https://ab-ilan.com/is-ilani/ihale-duyurusu/",
            "title": {"rendered": "Satın Alma İhale Duyurusu (RFQ)"},
            "content": {"rendered": "<p>Hizmet alımı ihale teklif çağrısı.</p>"},
        },
    ]

    detail_live = f"""
    <html><body>
      <div class="tdb_single_custom_field tdb-sacff-type-text"><span class="tdb-sacff-txt">Referans Numarası: REF-99</span></div>
      <div class="tdb_single_custom_field tdb-sacff-type-text"><span class="tdb-sacff-txt">Innovation for Development (I4D)</span></div>
      <div class="tdb_single_custom_field tdb-sacff-type-date_picker"><span class="tdb-sacff-txt">Son Başvuru Tarihi: {fut_d}</span></div>
      <div class="tdb_single_custom_field tdb-sacff-type-select"><span class="tdb-sacff-txt">Gaziantep</span></div>
      <div class="tdb_single_custom_field tdb-sacff-type-email"><a href="/cdn-cgi/l/email-protection#{encoded_hr}">Email</a></div>
      <div class="tdb_single_custom_field tdb-sacff-type-url"><a href="https://cv.inoportal.com/I4D/ilan?utm_source=ab">Başvur</a></div>
    </body></html>
    """
    detail_expired = f"""
    <html><body>
      <div class="tdb_single_custom_field tdb-sacff-type-text"><span class="tdb-sacff-txt">Example NGO</span></div>
      <div class="tdb_single_custom_field tdb-sacff-type-date_picker"><span class="tdb-sacff-txt">{past_d}</span></div>
      <div class="tdb_single_custom_field tdb-sacff-type-select"><span class="tdb-sacff-txt">Ankara</span></div>
      <div class="tdb_single_custom_field tdb-sacff-type-url"><a href="https://cv.inoportal.com/Example/ilan">Başvur</a></div>
    </body></html>
    """

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "wp-json/wp/v2/job" in u:
            return httpx.Response(200, json=wp_items)
        if "field-coordinator-gaziantep" in u:
            return httpx.Response(200, text=detail_live)
        if "expired-officer" in u:
            return httpx.Response(200, text=detail_expired)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        res = tp.scrape_abilan_tr(c, max_items=10)
        assert len(res) == 1
        job = res[0]
        assert job.source == "abilan_tr"
        assert job.sector == "ngo"
        assert job.country == "tr"
        assert job.employer == "Innovation for Development (I4D)"
        assert job.cities == ["غازي عنتاب"]
        assert job.deadline == fut_iso
        assert job.email == "hr@i4d.org.tr"
        assert job.apply_url == "https://cv.inoportal.com/I4D/ilan"


def test_salamjobs_unwraps_adwhit_out_links_and_skips_login_only():
    from datetime import datetime, timedelta, timezone
    import json
    import httpx
    from app.sources import turkey_portals as tp

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    fut_iso = (datetime.now(timezone.utc) + timedelta(days=20)).date().isoformat()

    list_html = '<a href="/jobs/sales-adwhit-16582">A</a><a href="/jobs/login-adwhit-16583">B</a>'
    detail_tmpl = (
        '<script type="application/ld+json">'
        + json.dumps({
            "@type": "JobPosting",
            "title": "{title}",
            "datePosted": now_iso,
            "validThrough": fut_iso,
            "jobLocation": {"name": "إسطنبول"},
        }, ensure_ascii=False)
        + '</script>'
        + '<article class="min-w-0"><div class="job-description">مطلوب موظف مبيعات للعمل في إسطنبول</div>'
        + '<a href="/out/jobs/{jid}">تقديم</a></article>'
    )
    detail_a = detail_tmpl.replace("{title}", "موظف مبيعات 1").replace("{jid}", "16582")
    detail_b = detail_tmpl.replace("{title}", "موظف مبيعات 2").replace("{jid}", "16583")

    adwhit_with_phone = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({
        "props": {"pageProps": {"data": {"job": {
            "contactPhone": "+90 534 222 33 44",
            "dsc": "<p>التواصل عبر الواتساب</p>",
        }}}}
    }, ensure_ascii=False) + "</script>"

    adwhit_login_only = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({
        "props": {"pageProps": {"data": {"job": {
            "contactPhone": "",
            "contactEmail": "",
            "dsc": "<p>يرجى التقديم عبر الحساب</p>",
        }}}}
    }, ensure_ascii=False) + "</script>"

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "salamjobs.com/search" in u:
            return httpx.Response(200, text=list_html if "page=1&" in u or u.endswith("page=1") else "")
        if "adwhit.com/ar/sales-16582" in u:
            return httpx.Response(200, text=adwhit_with_phone)
        if "adwhit.com/ar/sales-16583" in u:
            return httpx.Response(200, text=adwhit_login_only)
        if "salamjobs.com/jobs/" in u and "16582" in u:
            return httpx.Response(200, text=detail_a)
        if "salamjobs.com/jobs/" in u and "16583" in u:
            return httpx.Response(200, text=detail_b)
        if u.endswith("/out/jobs/16582"):
            return httpx.Response(302, headers={"location": "https://www.adwhit.com/ar/sales-16582"})
        if u.endswith("/out/jobs/16583"):
            return httpx.Response(302, headers={"location": "https://www.adwhit.com/ar/sales-16583"})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as c:
        jobs = tp.scrape_salamjobs_tr(c, max_pages=1)
        assert len(jobs) == 1
        assert jobs[0].phones == ["05342223344"]
        assert jobs[0].apply_url is None
