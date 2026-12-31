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


# ---------------------------------------------------------------- a deploy: two servers at once
@pytest.fixture
def two_servers(monkeypatch):
    """The running server and the one replacing it, each with its own disk. `on(k)` picks which one answers."""
    from app import config
    monkeypatch.setattr(config, "TURSO_DATABASE_URL", "libsql://laqeet-test.turso.io")
    monkeypatch.setattr(config, "TURSO_AUTH_TOKEN", "tok")

    class Inline:  # codes are shared in the background; here, at once
        def __init__(self, target, **kw):
            self.target = target

        def start(self):
            self.target()
    monkeypatch.setattr(persist.threading, "Thread", Inline)
    turso = FakeTurso()
    old, new = fresh_db(), fresh_db()
    k_old, k_new = persist.Keeper(turso.client()), persist.Keeper(turso.client())
    k_old.restore(old)

    def on(k):
        monkeypatch.setattr(persist, "_keeper", k)
        k.checked_at = float("-inf")
    on(k_old)
    return old, new, k_old, k_new, on


def _join(con, email):
    return acc.register(con, first_name="سارة", last_name="علي", gender="female", email=email,
                        password="Sham-2026-jobs", accepted_terms=True)


def _mailed_code():
    import re
    from app import mailer
    return re.search(r"\b(\d{6})\b", mailer.OUTBOX[-1]["text"]).group(1)


def test_a_reset_code_still_works_after_the_server_is_replaced(two_servers):
    old, new, k_old, k_new, on = two_servers
    _join(old, "sara@example.com")
    k_old.push(old)
    k_new.restore(new)
    acc.forgot_password(old, "sara@example.com")  # asked on the old server, a moment before it stops
    code = _mailed_code()
    on(k_new)
    with pytest.raises(acc.AccountError) as e:
        acc.reset_password(new, "sara@example.com", "000000" if code != "000000" else "111111", "New-Pass-2026")
    assert e.value.code == "code_wrong"
    arabic = code.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))  # typed with an Arabic keyboard
    assert acc.reset_password(new, "sara@example.com", arabic, "New-Pass-2026")["user"]["email"] == "sara@example.com"
    with pytest.raises(acc.AccountError) as e:  # and only once
        acc.reset_password(new, "sara@example.com", code, "Other-Pass-2026")
    assert e.value.code == "code_expired"


def test_tries_on_a_shared_code_are_limited(two_servers):
    old, new, k_old, k_new, on = two_servers
    _join(old, "sara@example.com")
    k_old.push(old)
    k_new.restore(new)
    acc.forgot_password(old, "sara@example.com")
    code = _mailed_code()
    on(k_new)
    for _ in range(acc.CODE_MAX_ATTEMPTS):
        with pytest.raises(acc.AccountError):
            acc.reset_password(new, "sara@example.com", "000000" if code != "000000" else "111111", "New-Pass-2026")
    with pytest.raises(acc.AccountError) as e:
        acc.reset_password(new, "sara@example.com", code, "New-Pass-2026")
    assert e.value.code == "code_locked"


def test_what_happens_on_both_servers_during_a_deploy_is_kept(two_servers):
    old, new, k_old, k_new, on = two_servers
    s = _join(old, "sara@example.com")
    uid = s["user"]["id"]
    leaving = _join(old, "leaving@example.com")["user"]["id"]
    jobs = [r[0] for r in old.execute("SELECT id FROM jobs ORDER BY id")]
    acc.set_job_stage(old, uid, jobs[0], "saved")
    k_old.push(old)
    k_new.restore(new)
    # while both run: one joins on each, Sara saves on the old one, someone deletes the account, a job is taken off
    on(k_new)
    _join(new, "new@example.com")
    k_new.push(new)
    on(k_old)
    late = _join(old, "late@example.com")
    acc.set_job_stage(old, uid, jobs[1], "applied")
    acc.remove_job(old, uid, jobs[0])
    acc.delete_account(old, old.execute("SELECT * FROM users WHERE id=?", (leaving,)).fetchone(), "Sham-2026-jobs")
    old.commit()
    k_old.push(old)  # the last save before it stops
    on(k_new)
    # the person who joined a second ago is known at once, without waiting for the next round
    assert acc.user_from_access_token(new, late["access_token"])["email"] == "late@example.com"
    assert acc.refresh(new, late["refresh_token"])["user"]["email"] == "late@example.com"
    k_new.push(new)
    emails = {r[0] for r in new.execute("SELECT email FROM users")}
    assert emails == {"sara@example.com", "new@example.com", "late@example.com"}
    assert [tuple(r) for r in new.execute("SELECT job_id, stage FROM user_jobs WHERE user_id=?", (uid,))] == [(jobs[1], "applied")]
    # and the copy the next server starts from has it all
    third = fresh_db()
    persist.Keeper(k_new.turso).restore(third)
    assert {r[0] for r in third.execute("SELECT email FROM users")} == emails


def test_a_password_changed_on_one_server_ends_old_sessions_on_the_other(two_servers):
    old, new, k_old, k_new, on = two_servers
    s = _join(old, "sara@example.com")
    k_old.push(old)
    k_new.restore(new)
    acc.change_password(old, old.execute("SELECT * FROM users").fetchone(), "Sham-2026-jobs", "New-Pass-2026")
    k_old.push(old)
    on(k_new)
    with pytest.raises(acc.AccountError):
        acc.refresh(new, s["refresh_token"])
    on(k_new)
    assert acc.login(new, "sara@example.com", "New-Pass-2026")
    # the older copy coming back doesn't undo it
    k_new.push(new)
    assert acc.user_from_access_token(new, s["access_token"]) is None


def test_signing_up_while_turso_is_down_never_wipes_the_saved_accounts():
    turso = FakeTurso()
    con = fresh_db()
    k = persist.Keeper(turso.client())
    k.restore(con)
    _join(con, "sara@example.com")
    k.push(con)
    turso.down = True
    con2 = fresh_db()
    k2 = persist.Keeper(turso.client())
    assert k2.restore(con2) == "unreachable"
    _join(con2, "early@example.com")
    turso.down = False
    k2.push(con2)
    third = fresh_db()
    persist.Keeper(turso.client()).restore(third)
    assert {r[0] for r in third.execute("SELECT email FROM users")} == {"sara@example.com", "early@example.com"}
