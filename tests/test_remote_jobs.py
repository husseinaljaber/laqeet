from datetime import datetime, timedelta, timezone

from app import seo
from app.db import fingerprint
from app.sources.remote_jobs import himalayas_jobs, jobicy_jobs, readable

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
TS = int((NOW - timedelta(days=2)).timestamp())
EXP = int((NOW + timedelta(days=20)).timestamp())


def _him(title, places, excerpt="We are hiring a great person to join our team and work with the product."):
    slug = title.lower().replace(" ", "-")
    url = f"https://himalayas.app/companies/acme/jobs/{slug}"
    return {"title": title, "excerpt": excerpt, "companyName": "Acme", "employmentType": "Full Time",
            "locationRestrictions": places, "categories": ["Software-Engineer"], "pubDate": TS, "expiryDate": EXP,
            "applicationLink": url, "guid": url, "minSalary": 2000, "maxSalary": 3000, "currency": "USD",
            "salaryPeriod": "monthly"}


def test_worldwide_job_goes_to_both_countries_as_two_rows():
    jobs = himalayas_jobs([_him("Software Engineer", [])], now=NOW)
    assert sorted(j.country for j in jobs) == ["sy", "tr"]
    assert all(j.tags == ["عن بعد"] and not j.cities for j in jobs)
    assert jobs[0].salary == "2,000–3,000 USD بالشهر"
    assert fingerprint(jobs[0]) != fingerprint(jobs[1])


def test_turkey_only_and_foreign_only():
    assert [j.country for j in himalayas_jobs([_him("Sales Rep", ["Turkey"])], now=NOW)] == ["tr"]
    assert himalayas_jobs([_him("Sales Rep", ["United States"])], now=NOW) == []


def test_skips_other_languages_junk_and_us_only():
    de = _him("Sales Consultant (m/w/d)", ["Turkey"], "Wir suchen und bieten dir eine Stelle mit der Firma.")
    adult = _him("Fan Chat Specialist (18+)", [])
    us = _him("Therapist", [], "You must be licensed in Pennsylvania and we offer the best team.")
    assert himalayas_jobs([de, adult, us], now=NOW) == []
    assert readable("Data Analyst", "You will work with the team and our data")


def test_jobicy_geo():
    base = {"url": "https://jobicy.com/jobs/1-data-analyst", "jobTitle": "Data Analyst", "companyName": "Co",
            "jobExcerpt": "You will join our team and work with the data.", "jobType": ["Full-Time"],
            "pubDate": (NOW - timedelta(days=1)).isoformat(), "expiryDate": (NOW + timedelta(days=9)).isoformat()}
    assert sorted(j.country for j in jobicy_jobs([{**base, "jobGeo": "Anywhere"}], now=NOW)) == ["sy", "tr"]
    assert [j.country for j in jobicy_jobs([{**base, "jobGeo": "EMEA"}], now=NOW)] == ["tr"]
    assert jobicy_jobs([{**base, "jobGeo": "USA"}], now=NOW) == []


def test_kept_out_of_google():
    assert "himalayas" in seo.NOT_FOR_SEARCH_ENGINES and "jobicy" in seo.NOT_FOR_SEARCH_ENGINES
    j = {"source": "himalayas", "title": "x", "posted_at": "2026-12-13", "status": "live"}
    assert seo.job_posting(j, "u", "Acme", [], "") is None


def test_remote_tab_query_skips_the_turkey_copy(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    from app import db as dbm
    api = importlib.import_module("app.api")
    con = dbm.connect(str(tmp_path / "t.db"))
    for j in himalayas_jobs([_him("Data Analyst", []), _him("Sales Rep", ["Turkey"])], now=datetime.now(timezone.utc) - timedelta(days=1)):
        dbm.upsert(con, j)
    con.commit()
    monkeypatch.setattr(api, "con", con)
    rows = api._query(country="remote")
    assert sorted(r["title"] for r in rows) == ["Data Analyst", "Sales Rep"]


def test_feed_boards():
    from app.sources.remote_jobs import remotive_jobs, workingnomads_jobs, wwr_jobs, category_field
    rss = """<rss><channel><item><title>Acme: Customer Support Specialist</title><region>Anywhere in the World</region>
    <category>Customer Support</category><type>Full-Time</type>
    <description>&lt;p&gt;You will help our customers and work with the team.&lt;/p&gt;</description>
    <pubDate>Fri, 11 Dec 2026 10:00:00 +0000</pubDate><expires_at>Sun, 10 Jan 2027 10:00:00 +0000</expires_at>
    <guid>https://weworkremotely.com/remote-jobs/acme-customer-support-specialist</guid></item>
    <item><title>Beta: Nurse</title><region>USA Only</region><pubDate>Fri, 11 Dec 2026 10:00:00 +0000</pubDate>
    <guid>https://weworkremotely.com/remote-jobs/beta-nurse</guid></item></channel></rss>"""
    w = wwr_jobs(rss, now=NOW)
    assert sorted(j.country for j in w) == ["sy", "tr"] and w[0].employer == "Acme" and w[0].field == "sales"
    assert w[0].title == "Customer Support Specialist" and w[0].deadline == "2027-01-10"
    wn = workingnomads_jobs([
        {"url": "https://www.workingnomads.com/job/go/1/", "title": "Product Owner", "company_name": "Co",
         "description": "You will work with the team and our product.", "category_name": "Development",
         "location": "Time zone: CET (+/- 3 hours)", "pub_date": "2026-12-12T04:40:35-05:00"},
        {"url": "https://www.workingnomads.com/job/go/2/", "title": "Dev", "company_name": "Co",
         "description": "You will work with the team and our product.", "location": "USA only",
         "pub_date": "2026-12-12T04:40:35-05:00"}], now=NOW)
    assert sorted(j.country for j in wn) == ["sy", "tr"] and wn[0].field == "computer"
    rm = remotive_jobs([{"url": "https://remotive.com/remote-jobs/writing/editor-1", "title": "Editor",
                         "company_name": "Co", "description": "You will write for our readers and the team.",
                         "candidate_required_location": "Worldwide", "publication_date": "2026-12-12T20:18:13",
                         "category": "Writing", "job_type": "contract"}], now=NOW)
    assert len(rm) == 2 and rm[0].shift == "عقد / عمل حر"
    assert category_field("Back-End Programming") == "computer" and category_field("Design") == "media"


def test_remote_titles_are_cleaned_and_trading_junk_dropped():
    from app.sources.remote_jobs import clean_title, _JUNK_TITLE_RE
    assert clean_title("Video Editor (Full Time, Remote)") == "Video Editor"
    assert clean_title("Marketing Manager - Remote - Full Time") == "Marketing Manager"
    assert clean_title("AI Drama Video Editor - $2.5K–$3K/mo Base (Full-Time, Remote)") == "AI Drama Video Editor"
    assert clean_title("Remote Office Assistant") == "Office Assistant"
    assert clean_title("Senior Backend Developer (Python)") == "Senior Backend Developer (Python)"
    assert _JUNK_TITLE_RE.search("Remote Forex & Crypto Trader: Firm Capital + 1:1 Coaching (Profit Share)")
    assert _JUNK_TITLE_RE.search("Remote Product Manager (Ukraine only)")
    assert not _JUNK_TITLE_RE.search("DeFi Trader")


def test_remote_tag_only_for_remote_work():
    from app.taxonomy import job_tags
    assert job_tags("مطلوب مندوبة\n- عمل مستقل ومرن عن بُعد.") == ["عن بعد"]
    assert job_tags("مطلوب مدقق\nنوع العمل: [دوام كامل] — [عن بعد]") == ["عن بعد"]
    assert job_tags("مطلوب محرر فيديو\nنظام العمل: دوام كامل من مقر المؤسسة، وليس عن بُعد.") == []
    assert job_tags("مطلوب امين مخزن\nالمقابلة اونلاين") == []
    assert job_tags("مطلوب موظف سياحة\nمنصة حجوزات أونلاين") == []


def test_hashtag_job_announcement_gives_the_title():
    from app import extract
    raw = ("#اعلان_وظيفة: مدرب/ة صيانة الموبايل\n#من_نحن:\nمؤسسة بكرا أحلى للإغاثة والتنمية\n"
           "هي مؤسسة غير ربحية تعمل في سوريا.\nمكان العمل: حلب\nللتقديم: https://forms.gle/abc")
    found = extract.extract(raw, source="nahda", post_url="", posted_at="2026-12-10T00:00:00+00:00",
                            default_kind="formal", country="sy")
    assert found and found[0].title == "مدرب/ة صيانة الموبايل"


def test_remote_desk_schemes_dropped_and_mode_parens_trimmed():
    from app.sources.remote_jobs import clean_title, _JUNK_TITLE_RE
    assert _JUNK_TITLE_RE.search("Your own truck dispatch desk: monthly allowance from day one + profit share")
    assert clean_title("Short-Form Content Editor (Remote, Worldwide)") == "Short-Form Content Editor"
    assert clean_title("Partnerships Manager (EMEA, Remote)") == "Partnerships Manager (EMEA)"
    assert clean_title("Senior Fullstack Developer (React.js / Node.js)") == "Senior Fullstack Developer (React.js / Node.js)"


def test_online_income_pitch_is_spam():
    from app import spam
    pitch = ("#اونلاين\nفرصة عمل مميزة | مناسبة للطلاب والجميع\nهل تبحث عن فرصة لاستثمار وقت فراغك وتحقيق دخل إضافي؟\n"
             "طبيعة العمل: من 3 إلى 4 ساعات يوميا.\n✔️ لا يشترط وجود خبرة سابقة.\n✔️ شرح وتدريب على طبيعة العمل.\n"
             "للتقديم: https://forms.gle/abc")
    assert spam.is_spam(pitch)
    real = ("مطلوب مطور ويب للعمل عن بعد لدى شركة تقنية في دمشق\nخبرة سنتين في React\nالراتب 400$\n"
            "للتقديم: hr@example.com")
    assert not spam.is_spam(real)


def test_country_tabs_leave_out_remote_boards(tmp_path, monkeypatch):
    from app import api, db as dbm
    from app.models import Job
    con = dbm.connect(str(tmp_path / "t.db"))
    monkeypatch.setattr(api, "con", con)
    now = "2026-12-14T10:00:00+00:00"
    for src, title in (("weworkremotely", "Backend Engineer"), ("salamjobs", "محاسب")):
        dbm.upsert(con, Job(title=title, source=src, post_url=f"https://example.com/{src}", posted_at=now,
                            country="tr", cities=["إسطنبول"] if src == "salamjobs" else [],
                            tags=["عن بعد"] if src != "salamjobs" else [], apply_url="https://example.com/a"))
    con.commit()
    monkeypatch.setattr(api, "_since", lambda: "2026-01-01")
    monkeypatch.setattr(api, "_today", lambda: "2026-12-14")
    assert {r["source"] for r in api._query(country="tr")} == {"salamjobs"}


def test_real_work_from_anywhere_feed():
    from app.sources.remote_jobs import rwfa_jobs

    def item(title, slug):
        return (f"<item><title><![CDATA[{title} at Acme]]></title><description><![CDATA[<p>You will work with our team and the "
                f"customers.</p>]]></description><link>https://www.realworkfromanywhere.com/jobs/{slug}</link>"
                f"<pubDate>Fri, 11 Dec 2026 10:00:00 GMT</pubDate><author><![CDATA[Acme]]></author></item>")
    got = rwfa_jobs(item("Support Engineer", "a-1") + item("Senior Sales - US", "b-2") + item("Junior Crypto Trader", "c-3"), now=NOW)
    assert sorted(j.country for j in got) == ["sy", "tr"]
    assert got[0].title == "Support Engineer" and got[0].employer == "Acme" and got[0].deadline == "2027-01-10"


def test_jobs_tied_to_one_country_are_dropped():
    from app.sources.remote_jobs import _JUNK_TITLE_RE as rx
    for t in ("EMEA Commercial Account Executive - Germany", "Customer Support Representative (US-REMOTE)",
              "Channel Partner Sales Executive, UKI", "Native Australian English Speakers - Remote Freelance Audio Project"):
        assert rx.search(t), t
    for t in ("Regional HR Manager - EMEA", "Affiliate Business Development Manager - MENA", "Software Engineer (AI-native)",
              "Affiliate Manager (German Speaking)", "Acquisitions Manager, US Commercial Real Estate"):
        assert not rx.search(t), t
