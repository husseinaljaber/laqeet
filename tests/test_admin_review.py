"""Admin review: fix an ad before approving it, reject with a reason the employer sees, and handle reported ads."""
from fastapi.testclient import TestClient

from app import api, config

client = TestClient(api.app)
ADM = {"X-Admin-Token": "test-token"}


_made: list[int] = []


def teardown_module():
    """Take our ads down again so other tests' alerts and counts don't see them."""
    for jid in _made:
        api.con.execute("UPDATE jobs SET status='rejected' WHERE id=?", (jid,))
    api.con.commit()
    api._stats_cache.clear()


def _post(title, phone="0933123456"):
    r = client.post("/api/employer/jobs", json={"title": title, "employer": "ورشة الأمل", "phone": phone, "city": "حلب",
                                                "details": "مطلوب عامل للعمل بورشة في حلب، دوام كامل"})
    assert r.status_code == 200, r.text
    _made.append(r.json()["id"])
    return r.json()


def test_edit_then_approve_and_reject_with_reason():
    a = _post("مطلوب عامل ورشه حداده للعمل فورا")
    r = client.post(f"/api/admin/jobs/{a['id']}", headers=ADM, json={
        "action": "approve", "edit": {"title": "عامل حدادة", "city": "دمشق", "salary": "1500000 ل.س"}})
    assert r.status_code == 200
    j = client.get(f"/api/jobs/{a['id']}").json()
    assert j["title"] == "عامل حدادة" and j["cities"] == ["دمشق"] and j["salary"] == "1500000 ل.س"
    assert client.get("/api/jobs", params={"q": "حدادة"}).json()["total"] >= 1

    b = _post("مطلوب موظف مبيعات")
    assert client.post(f"/api/admin/jobs/{b['id']}", headers=ADM, json={"action": "edit", "city": "مدينة وهمية"}).status_code == 400
    client.post(f"/api/admin/jobs/{b['id']}", headers=ADM, json={"action": "reject", "reason": "contact"})
    m = client.get(f"/api/employer/manage/{b['manage_token']}").json()
    assert m["status"] == "rejected" and "طريقة تواصل" in m["reject_reason"]
    assert "contact" in client.get("/api/admin/reasons", headers=ADM).json()["reasons"]


def test_reported_live_ads_listed_and_dismissed():
    a = _post("مطلوب محاسب لشركة تجارية")
    client.post(f"/api/admin/jobs/{a['id']}", headers=ADM, json={"action": "approve"})
    client.post(f"/api/jobs/{a['id']}/report", json={"reason": "scam"})
    rep = client.get("/api/admin/reported", headers=ADM).json()
    row = next(j for j in rep["jobs"] if j["id"] == a["id"])
    assert row["reports"] == 1 and row["report_reasons"] == ["scam"] and rep["hide_at"] == config.REPORTS_TO_HIDE
    client.post(f"/api/admin/jobs/{a['id']}", headers=ADM, json={"action": "dismiss_reports"})
    assert not any(j["id"] == a["id"] for j in client.get("/api/admin/reported", headers=ADM).json()["jobs"])
    assert client.get("/api/admin/reported").status_code in (401, 403)
