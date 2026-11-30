"""Accounts survive a restart on a host that wipes the disk: saved to (a fake) Turso, restored on boot."""
import json
import sqlite3
from datetime import datetime, timezone

import httpx
import pytest

from app import accounts as acc, alerts, db, persist
from app.models import Job

NOW = datetime.now(timezone.utc).isoformat(timespec="seconds")


class FakeTurso:
    """Speaks Turso's /v2/pipeline over an in-memory SQLite, like the real service."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.down = False
        self.writes = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("no route")
        assert request.headers["Authorization"] == "Bearer tok"
        stmt = json.loads(request.content)["requests"][0]["stmt"]
        args = [a.get("value") for a in stmt.get("args", [])]
        cur = self.db.execute(stmt["sql"], args)
        if not stmt["sql"].lstrip().upper().startswith("SELECT"):
            self.writes += 1
        rows = [[{"type": "text", "value": v} for v in row] for row in cur.fetchall()]
        return httpx.Response(200, json={"results": [{"type": "ok", "response": {"type": "execute", "result": {"rows": rows}}},
                                                     {"type": "ok", "response": {"type": "close"}}]})

    def client(self):
        return persist.Turso("libsql://laqeet-test.turso.io", "tok", client=httpx.Client(transport=httpx.MockTransport(self.handler)))


def fresh_db():
    con = db.connect(":memory:")
    acc.ensure_schema(con)
    for i, title in enumerate(["محاسب", "سائق", "ممرضة"]):
        db.upsert(con, Job(title=title, source="wazafne", post_url=f"https://t.me/p/{i}", posted_at=NOW, cities=["دمشق"]))
    con.commit()
    return con


def test_people_data_survives_a_wiped_disk():
    turso = FakeTurso()
    con = fresh_db()
    k = persist.Keeper(turso.client())
    assert k.restore(con) == "empty"
    # people use the app
    acc.register(con, first_name="ضحية", last_name="محذوفة", gender="male", email="gone@example.com",
                 password="Sham-2026-jobs", accepted_terms=True)
    con.execute("DELETE FROM users WHERE email='gone@example.com'")  # a gap in ids: ids must still be kept
    s = acc.register(con, first_name="سارة", last_name="علي", gender="female", email="sara@example.com",
                     password="Sham-2026-jobs", accepted_terms=True)
    uid = s["user"]["id"]
    acc.save_profile(con, uid, {"educations": ["secondary", "bachelor"], "cities": ["دمشق"]})
    driver = con.execute("SELECT id FROM jobs WHERE title='سائق'").fetchone()[0]
    acc.set_job_stage(con, uid, driver, "applied")
    alerts.save_settings(con, uid, mode="instant", daily_hour=8)
    alerts.register_device(con, uid, "phone-token-" + "x" * 30, "ios")
    con.commit()
    assert k.push(con) is True
    assert k.push(con) is False  # nothing changed: no write

    # the host restarts: new empty disk, jobs rebuilt from the seed in another order (ids change)
    con2 = db.connect(":memory:")
    acc.ensure_schema(con2)
    for i, title in reversed(list(enumerate(["محاسب", "سائق", "ممرضة"]))):
        db.upsert(con2, Job(title=title, source="wazafne", post_url=f"https://t.me/p/{i}", posted_at=NOW, cities=["دمشق"]))
    con2.commit()
    k2 = persist.Keeper(turso.client())
    assert k2.restore(con2) == "restored 1 accounts"
    u = con2.execute("SELECT * FROM users WHERE email='sara@example.com'").fetchone()
    assert u["id"] == uid and acc.verify_password("Sham-2026-jobs", u["password_hash"])
    assert acc.public_user(con2, u)["profile"]["educations"] == ["secondary", "bachelor"]
    saved = con2.execute("SELECT j.title, uj.stage FROM user_jobs uj JOIN jobs j ON j.id=uj.job_id WHERE uj.user_id=?", (uid,)).fetchall()
    assert [tuple(r) for r in saved] == [("سائق", "applied")]  # matched by fingerprint, not by the old id
    assert alerts.get_settings(con2, uid)["mode"] == "instant" and alerts.get_settings(con2, uid)["push_devices"] == 1
    # still logged in: the refresh token from before the restart works
    assert acc.refresh(con2, s["refresh_token"])["user"]["email"] == "sara@example.com"


def test_unreachable_turso_never_overwrites_good_data():
    turso = FakeTurso()
    con = fresh_db()
    k = persist.Keeper(turso.client())
    k.restore(con)
    acc.register(con, first_name="هبة", last_name="بكور", gender="female", email="heba@example.com",
                 password="Sham-2026-jobs", accepted_terms=True)
    k.push(con)
    writes = turso.writes
    # a new server boots while Turso is unreachable: it must not push its empty database
    turso.down = True
    empty = fresh_db()
    k2 = persist.Keeper(turso.client())
    assert k2.restore(empty) == "unreachable"
    assert k2.push(empty) is False
    turso.down = False
    # once Turso answers, the next attempt restores first, then pushes
    k2.push(empty)
    assert empty.execute("SELECT COUNT(*) FROM users WHERE email='heba@example.com'").fetchone()[0] == 1
    assert turso.writes >= writes


def test_snapshot_never_holds_signing_keys():
    con = fresh_db()
    db.set_meta(con, "dev_secret_key", "SUPER-SECRET")
    con.commit()
    text, _ = persist._encode(persist.collect(con))
    assert "SUPER-SECRET" not in json.dumps(persist._decode(text))


@pytest.mark.parametrize("url", ["libsql://laqeet-x.turso.io", "https://laqeet-x.turso.io/"])
def test_turso_url_forms(url):
    assert persist.Turso(url, "t").url == "https://laqeet-x.turso.io/v2/pipeline"


def test_health_shows_whether_the_saved_copy_works(monkeypatch):
    from fastapi.testclient import TestClient
    from app import api, config
    monkeypatch.setattr(config, "TURSO_DATABASE_URL", "libsql://x.turso.io")
    monkeypatch.setattr(config, "TURSO_AUTH_TOKEN", "secret-token-value")
    monkeypatch.setattr(persist, "_keeper", persist.Keeper(FakeTurso().client()))
    body = TestClient(api.app).get("/api/health").json()
    assert body["saved_copy"] == {"ready": False, "last_saved": None, "last_error": None}
    assert "secret-token-value" not in json.dumps(body)


def test_counters_alone_are_saved_rarely_but_people_changes_right_away():
    turso = FakeTurso()
    con = fresh_db()
    k = persist.Keeper(turso.client())
    k.restore(con)
    assert k.push(con) is True
    db.count_event(con, "view", "home")  # a visit: only a counter changes
    con.commit()
    assert k.push(con) is False           # not worth a write yet
    acc.register(con, first_name="ليلى", last_name="حداد", gender="female", email="layla@example.com",
                 password="Sham-2026-jobs", accepted_terms=True)
    assert k.push(con) is True            # someone signed up: saved now
    k.last_push_at -= persist.NOISE_EVERY_SECONDS + 1
    db.count_event(con, "view", "home")
    con.commit()
    assert k.push(con) is True            # counters are still saved, every 15 minutes
