import base64

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def c(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    import importlib
    from app import api
    importlib.reload(api)
    with TestClient(api.app) as client:
        yield client, api


def _post(client, **extra):
    body = {"title": "بائع", "employer": "محل الأمين", "country": "sy", "city": "حلب", "laqeet_apply": True,
            "email": "boss@alamin-shop.sy", **extra}
    r = client.post("/api/employer/jobs", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_apply_flow(c):
    from app import mailer
    client, api = c
    posted = _post(client)
    jid, tok = posted["id"], posted["manage_token"]
    api.con.execute("UPDATE jobs SET status='live' WHERE id=?", (jid,))
    api.con.commit()
    assert client.get(f"/api/jobs/{jid}").json().get("laqeet_apply") is True
    mailer.OUTBOX.clear()
    cv = base64.b64encode(b"%PDF-1.4 test").decode()
    r = client.post(f"/api/jobs/{jid}/apply", json={"name": "أحمد علي", "phone": "0944123456", "note": "عندي خبرة سنتين",
                                                   "cv_b64": cv, "cv_name": "cv.pdf"})
    assert r.json() == {"ok": True}
    assert mailer.OUTBOX[-1]["to"] == "boss@alamin-shop.sy" and mailer.OUTBOX[-1]["attachments"] == ["CV - أحمد علي.pdf"]
    # the same person twice is one application
    assert client.post(f"/api/jobs/{jid}/apply", json={"name": "أحمد علي", "phone": "0944123456"}).json()["again"]
    m = client.get(f"/api/employer/manage/{tok}").json()
    assert [a["name"] for a in m["applications"]] == ["أحمد علي"]
    aid = m["applications"][0]["id"]
    assert client.post(f"/api/employer/manage/{tok}/applications/{aid}", json={"status": "shortlist"}).json()["ok"]
    assert client.get(f"/api/employer/manage/{tok}").json()["applications"][0]["status"] == "shortlist"
    assert client.post(f"/api/employer/manage/wrongtoken123/applications/{aid}", json={"status": "rejected"}).status_code == 404


def test_apply_checks(c):
    client, api = c
    jid = _post(client, laqeet_apply=False, phone="0944000000")["id"]
    api.con.execute("UPDATE jobs SET status='live' WHERE id=?", (jid,))
    api.con.commit()
    assert client.post(f"/api/jobs/{jid}/apply", json={"name": "أحمد علي", "phone": "0944123456"}).status_code == 400
    jid2 = _post(client, title="محاسب", employer="شركة النور للتجارة", city="دمشق")["id"]
    assert client.post(f"/api/jobs/{jid2}/apply", json={"name": "أحمد", "phone": "0944123456"}).status_code == 404  # in review
    api.con.execute("UPDATE jobs SET status='live' WHERE id=?", (jid2,))
    api.con.commit()
    assert client.post(f"/api/jobs/{jid2}/apply", json={"name": "أحمد علي", "phone": "123"}).status_code == 400
    bad = client.post(f"/api/jobs/{jid2}/apply", json={"name": "أحمد علي", "phone": "0944123456",
                                                      "cv_b64": base64.b64encode(b"x").decode(), "cv_name": "a.exe"})
    assert bad.status_code == 400


def test_employer_can_post_with_only_laqeet_apply(c):
    client, _ = c
    r = client.post("/api/employer/jobs", json={"title": "بائع", "employer": "محل", "laqeet_apply": True})
    assert r.status_code == 200


def test_employer_chips_remote_and_turkey(c):
    """The remote box puts the job in the «عن بعد» tab; Turkey jobs carry the employer's open-to-Arabs / permit chips."""
    client, api = c
    rem = _post(client, title="مصمم غرافيك", remote=True)
    tr = _post(client, title="محاسب", country="tr", city="إسطنبول", open_to_arabs=True, work_permit=True)
    sy = _post(client, open_to_arabs=True)  # Turkey-only chips are ignored for Syria
    api.con.execute("UPDATE jobs SET status='live'")
    api.con.commit()
    assert client.get(f"/api/jobs/{rem['id']}").json()["tags"] == ["عن بعد"]
    assert client.get(f"/api/jobs/{tr['id']}").json()["tags"] == ["يقبل سوريين وعرب", "دعم إذن العمل"]
    assert not client.get(f"/api/jobs/{sy['id']}").json().get("tags")
    ids = [j["id"] for j in client.get("/api/jobs", params={"country": "remote"}).json()["jobs"]]
    assert rem["id"] in ids
    again = _post(client, title="مصمم غرافيك", remote=True)  # the same ad posted twice merges instead of failing
    assert again["id"] == rem["id"]
    # tests/test_platform.py shares this reloaded api module, so leave no live rows behind
    api.con.execute("UPDATE jobs SET status='rejected' WHERE source='employer'")
    api.con.commit()
