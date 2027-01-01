"""Posting made easy: paste the ad, the form fills itself; the owner and the employer hear about it by email."""
import pytest
from fastapi.testclient import TestClient

from app import adread, api, config, db, mailer
from app import taxonomy as tx

client = TestClient(api.app)


@pytest.mark.parametrize("text, want", [
    ("مطلوب محاسب لشركة النور بدمشق المزة\nخبرة سنتين\nدوام من 9 ل 5\nالراتب 3000000\nللتواصل واتساب 0933123456",
     {"title": "محاسب", "employer": "شركة النور", "city": "دمشق", "phone": "0933123456", "salary": "3000000", "experience": 2}),
    ("مطلوب شيف شاورما وعامل جلي لمطعم بحلب الفرقان راتب ممتاز 0944111222",
     {"titles": ["شيف شاورما", "عامل جلي"], "city": "حلب", "employer": "مطعم في حلب", "salary": None, "phone": "0944111222"}),
    ("بدي بنت تشتغل بمحل ألبسة بالشعلان من ال10 لل6 رقمي ٠٩٣٣١٢٣٤٥٦",
     {"title": "موظفة للعمل في محل ألبسة", "gender": "female", "city": "دمشق", "phone": "0933123456"}),
    ("شركة الأمل التجارية بحمص تعلن عن حاجتها لـ:\n- محاسبة\n- مندوب مبيعات\n- سائق\nالتواصل 0955123456",
     {"titles": ["محاسبة", "مندوب مبيعات", "سائق"], "employer": "شركة الأمل التجارية", "city": "حمص"}),
    ("مطلوب خياط لورشة خياطة في اسطنبول زيتون بورنو\nالراتب 25000 ليرة\nواتساب 05347826591",
     {"title": "خياط", "country": "tr", "city": "إسطنبول", "phone": "05347826591", "salary": "25000 ليرة"}),
    ("Graphic designer needed in Gaziantep, full time, send cv to hr@test.com",
     {"title": "Graphic designer", "country": "tr", "city": "غازي عنتاب", "email": "hr@test.com"}),
    ("مرحبا كيفكم شو الأخبار", {"title": None, "phone": None, "city": None}),
])
def test_reads_what_the_ad_says(text, want):
    got = adread.read(text)
    assert {k: got[k] for k in want} == want


def test_contact_is_not_repeated_in_the_details():
    d = adread.read("مطلوب سائق شاحنة\nخبرة بالطرق الطويلة\nللتواصل واتساب 0988123456")["details"]
    assert "خبرة بالطرق الطويلة" in d and "0988123456" not in d


def test_a_phone_is_never_the_pay():
    assert tx.salary("راتب ممتاز 0944111222") is None
    assert tx.salary("الراتب حسب الخبرة للتواصل: +963 944 111 222") is None
    assert tx.salary("راتب 30000 ليرة 05321234567") == "30000 ليرة"
    assert tx.salary("الراتب 3000000") == "3000000" and tx.salary("راتب من 400 إلى 600 دولار")


def test_read_endpoint_stores_nothing():
    before = api.con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    r = client.post("/api/employer/read", json={"text": "مطلوب كاشير لسوبرماركت الوادي بحماة 0933445566"})
    assert r.status_code == 200 and r.json()["title"] == "كاشير"
    assert client.post("/api/employer/read", json={"text": "هاي"}).status_code == 400
    assert api.con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == before


def test_owner_is_told_and_employer_hears_when_it_is_live(monkeypatch):
    monkeypatch.setattr(config, "OWNER_EMAIL", "owner@example.com")
    monkeypatch.setattr(mailer, "_owner_sent", {})
    mailer.OUTBOX.clear()
    r = client.post("/api/employer/jobs", json={"title": "فني تكييف وتبريد", "employer": "ورشة النسيم", "city": "السويداء",
                                                "phone": "0933778899", "email": "naseem@nasim-cool.sy", "kind": "quick"}).json()
    try:
        told = mailer.OUTBOX[-1]
        assert told["to"] == "owner@example.com" and "فني تكييف" in told["subject"] and "admin.html" in told["text"]
        assert "0933778899" not in told["text"] and "naseem@" not in told["text"]
        approve = lambda: client.post(f"/api/admin/jobs/{r['id']}", json={"action": "approve"}, headers={"X-Admin-Token": "test-token"})
        assert approve().status_code == 200
        live = mailer.OUTBOX[-1]
        assert live["to"] == "naseem@nasim-cool.sy" and r["manage_token"] in live["text"] and f"/j/{r['id']}" in live["text"]
        n = len(mailer.OUTBOX)
        approve()  # again: no second mail
        assert len(mailer.OUTBOX) == n
    finally:
        db.delete_jobs(api.con, [r["id"]])
        api.con.commit()


def test_owner_mails_are_capped(monkeypatch):
    monkeypatch.setattr(config, "OWNER_EMAIL", "owner@example.com")
    monkeypatch.setattr(mailer, "_owner_sent", {})
    mailer.OUTBOX.clear()
    for i in range(mailer.OWNER_MAILS_A_DAY + 5):
        mailer.tell_owner_new_ad(f"إعلان {i}", None, None)
    assert len(mailer.OUTBOX) == mailer.OWNER_MAILS_A_DAY


@pytest.mark.parametrize("country, phone", [("sy", "0933"), ("tr", "0933123456")])
def test_a_wrong_number_is_refused_not_dropped(country, phone):
    r = client.post("/api/employer/jobs", json={"title": "خياط", "employer": "ورشة", "country": country, "phone": phone, "laqeet_apply": True})
    assert r.status_code == 400 and r.json()["detail"].startswith("رقم التلفون")
