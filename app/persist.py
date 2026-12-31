"""Keep what people put into Laqeet across restarts on hosts whose disk is wiped (free Render).

Everything the collector can't rebuild (accounts, profiles, saved jobs, alert settings, login sessions, phones
registered for notifications, Telegram links, employer posts, reports, bot subscribers…) is copied every minute,
when it changed, to one row in a free Turso database (SQLite in the cloud, reached over HTTPS). When the server
starts with an empty database it copies it back before answering anyone.

    TURSO_DATABASE_URL=libsql://laqeet-<you>.turso.io   TURSO_AUTH_TOKEN=…

Without those two variables nothing happens. Safety rules:
- nothing is pushed until the start-up restore has succeeded (or Turso confirmed it has nothing yet), so a server
  that couldn't reach Turso never overwrites good data with an empty database;
- user ids are kept as they were, so login tokens keep pointing at the right person;
- jobs are matched by fingerprint, because job ids change when the database is rebuilt from the seed;
- on a deploy the old and the new server run side by side for a few minutes, each with its own database: whoever
  finds a copy it didn't write itself merges it first (merge_into), so nothing done on either side is lost;
- the 6-digit email codes go to their own small table at once: a code asked for on one server works on the other.
The snapshot holds emails, password hashes (never passwords) and phone numbers of employers: Turso is private
storage, never a public place.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

from . import backup, config, db

log = logging.getLogger("persist")
VERSION = 1
KEY = "laqeet-snapshot"
EVERY_SECONDS = 60
NOISE_EVERY_SECONDS = 15 * 60
HANDOVER_SECONDS = 15 * 60   # after a start, the server we replace may still be answering people
HANDOVER_POLL_SECONDS = 10
_NOISE = ("events_daily", "source_health", "meta")  # change all the time and aren't anyone's data


# ---------------------------------------------------------------- Turso over HTTPS (no extra library)
class Turso:
    def __init__(self, url: str, token: str, client=None):
        import httpx
        base = url.strip().rstrip("/")
        if base.startswith("libsql://"):
            base = "https://" + base[len("libsql://"):]
        self.url, self.token = base + "/v2/pipeline", token
        self.client = client or httpx.Client(timeout=20)

    def execute(self, sql: str, args: list | None = None) -> list[list]:
        stmt: dict = {"sql": sql}
        if args:
            stmt["args"] = [{"type": "null"} if a is None else {"type": "text", "value": str(a)} for a in args]
        r = self.client.post(self.url, headers={"Authorization": f"Bearer {self.token}"},
                             json={"requests": [{"type": "execute", "stmt": stmt}, {"type": "close"}]})
        r.raise_for_status()
        res = r.json()["results"][0]
        if res.get("type") == "error":
            raise RuntimeError(res.get("error", {}).get("message", "turso error"))
        rows = res["response"]["result"].get("rows", [])
        return [[c.get("value") if isinstance(c, dict) else c for c in row] for row in rows]


def configured() -> bool:
    return bool(config.TURSO_DATABASE_URL and config.TURSO_AUTH_TOKEN)


def client() -> Turso:
    return Turso(config.TURSO_DATABASE_URL, config.TURSO_AUTH_TOKEN)


# ---------------------------------------------------------------- what is kept
def _rows(con, sql, args=()):
    return [dict(r) for r in con.execute(sql, args).fetchall()]


def _has(con, table: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _days_ago(n: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat(timespec="seconds")


def collect(con: sqlite3.Connection) -> dict:
    data = backup.export_data(con)
    data.pop("exported_at", None)
    data["meta"] = [m for m in data["meta"] if not any(w in m["key"].lower() for w in ("secret", "token", "password"))]
    fp_of = {r["id"]: r["fp"] for r in con.execute("SELECT id, fp FROM jobs")}
    extras = {
        "refresh_tokens": _rows(con, "SELECT * FROM refresh_tokens WHERE revoked_at IS NULL AND expires_at > ?",
                                (db.now(),)) if _has(con, "refresh_tokens") else [],
        "push_devices": _rows(con, "SELECT * FROM push_devices") if _has(con, "push_devices") else [],
        "telegram_links": _rows(con, "SELECT * FROM telegram_links") if _has(con, "telegram_links") else [],
        "user_alerts_full": _rows(con, "SELECT * FROM user_alerts") if _has(con, "user_alerts") else [],
        "alert_sent": [dict(r, fp=fp_of.get(r["job_id"])) for r in _rows(con, "SELECT * FROM alert_sent")]
        if _has(con, "alert_sent") else [],
        "channel_posts": [dict(r) for r in _rows(con, "SELECT p.channel, p.kind, p.at, j.fp FROM channel_posts p JOIN jobs j "
                                                      "ON j.id=p.item_id WHERE p.at >= ?", (_days_ago(7),))]
        if _has(con, "channel_posts") else [],
    }
    return {"version": VERSION, "backup": data, "extras": extras}


def _encode(snapshot: dict) -> tuple[str, str]:
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str).encode()
    return base64.b64encode(gzip.compress(raw, mtime=0)).decode(), hashlib.sha256(raw).hexdigest()


def _people_hash(snapshot: dict) -> str:
    """Hash of everything except counters and source health."""
    core = {"backup": {k: v for k, v in snapshot["backup"].items() if k not in _NOISE}, "extras": snapshot.get("extras")}
    return hashlib.sha256(json.dumps(core, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _decode(text: str) -> dict:
    return json.loads(gzip.decompress(base64.b64decode(text)))


def _put_sent(con: sqlite3.Connection, extras: dict, ids: dict[int, int]) -> None:
    """What was already sent (alerts, channel posts), so nobody gets it twice."""
    id_by_fp = {r["fp"]: r["id"] for r in con.execute("SELECT id, fp FROM jobs")}
    for r in extras.get("alert_sent", []):
        jid = id_by_fp.get(r.get("fp"))
        if jid is not None and r["user_id"] in ids:
            con.execute("INSERT OR IGNORE INTO alert_sent (user_id, job_id, channel, sent_at) VALUES (?,?,?,?)",
                        (ids[r["user_id"]], jid, r["channel"], r["sent_at"]))
    if posts := extras.get("channel_posts"):
        from .city_channels import SCHEMA
        con.executescript(SCHEMA)
        con.executemany("INSERT OR IGNORE INTO channel_posts VALUES (?,?,?,?)",
                        [(p["channel"], p["kind"], id_by_fp[p["fp"]], p["at"]) for p in posts if p["fp"] in id_by_fp])


def restore_into(con: sqlite3.Connection, snap: dict) -> dict:
    """Copy a snapshot into a database whose account tables are empty (a fresh boot)."""
    if snap.get("version") != VERSION:
        raise ValueError("unknown snapshot version")
    data, extras = snap["backup"], snap.get("extras", {})
    # Users first, with their original ids, so tokens and every user_id below stay right.
    for u in data.get("users", []):
        cols = list(u)
        con.execute(f"INSERT OR IGNORE INTO users ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [u[c] for c in cols])
    data = dict(data, version=backup.VERSION)
    stats = backup.import_data(con, data)  # profiles, saved jobs, employer posts, reports, bot… (users matched by email)
    known = {r[0] for r in con.execute("SELECT id FROM users")}

    def put(table, rows):
        for r in rows:
            if r.get("user_id") not in known:
                continue
            cols = list(r)
            con.execute(f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        [r[c] for c in cols])
    put("user_alerts", extras.get("user_alerts_full", []))
    put("refresh_tokens", extras.get("refresh_tokens", []))
    put("push_devices", extras.get("push_devices", []))
    put("telegram_links", extras.get("telegram_links", []))
    _put_sent(con, extras, {u: u for u in known})
    con.commit()
    stats["users"] = len(known)
    return stats


# ---------------------------------------------------------------- two servers during a deploy: merge, don't overwrite
def _keys(snap: dict | None) -> dict[str, set]:
    """What a copy holds, as keys: a key both servers started from and one no longer has was removed there."""
    if not snap:
        return {k: set() for k in ("users", "jobs", "tokens", "devices", "links")}
    data, extras = snap["backup"], snap.get("extras", {})
    return {
        "users": {u["id"] for u in data.get("users", [])},
        "jobs": {(r["user_id"], r["job_id"]) for r in data.get("user_jobs", [])},
        "tokens": {r["token_hash"] for r in extras.get("refresh_tokens", [])},
        "devices": {(r["user_id"], r["token"]) for r in extras.get("push_devices", [])},
        "links": {(r["user_id"], r["chat_id"]) for r in extras.get("telegram_links", [])},
    }


def _newer(row: dict, local: dict | None) -> bool:
    return local is None or (row.get("updated_at") or "") > (local.get("updated_at") or "")


def merge_into(con: sqlite3.Connection, snap: dict, base: dict[str, set]) -> None:
    """Bring in what another server wrote, keeping what happened here. `base`: the keys of the last copy both had.
    The newest version of a row wins; a row in `base` that one side no longer has was removed there and stays removed."""
    if snap.get("version") != VERSION:
        raise ValueError("unknown snapshot version")
    from . import accounts
    accounts.ensure_schema(con)
    data, extras = dict(snap["backup"], version=backup.VERSION), dict(snap.get("extras", {}))
    theirs = _keys(snap)

    here = {u["id"]: u for u in _rows(con, "SELECT * FROM users")}
    by_email = {u["email"]: u for u in here.values()}
    for uid in (base["users"] - theirs["users"]) & set(here):
        accounts.erase(con, uid)  # deleted their account on the other server
        by_email.pop(here.pop(uid)["email"], None)
    ids: dict[int, int] = {}      # their user id → ours
    ours_newer: set[int] = set()  # a password changed here: their old sessions stay ended
    kept = []
    for u in data.get("users", []):
        mine = by_email.get(u["email"])
        if mine is None and u["id"] in base["users"]:
            continue              # deleted here
        kept.append(u)
        if mine is None:
            row = u if u["id"] not in here else {k: v for k, v in u.items() if k != "id"}
            ids[u["id"]] = con.execute(f"INSERT INTO users ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                                       list(row.values())).lastrowid
            continue
        ids[u["id"]] = mine["id"]
        if u["token_version"] < mine["token_version"]:
            ours_newer.add(u["id"])
        elif _newer(u, mine) or u["token_version"] > mine["token_version"]:
            cols = [c for c in u if c != "id"]
            con.execute(f"UPDATE users SET {','.join(c + '=?' for c in cols)} WHERE id=?", [u[c] for c in cols] + [mine["id"]])
    data["users"] = kept

    profiles = {r["user_id"]: r for r in _rows(con, "SELECT * FROM user_profiles")}
    data["user_profiles"] = [r for r in data.get("user_profiles", []) if _newer(r, profiles.get(ids.get(r["user_id"])))]
    data["user_alerts"] = []  # the full rows below
    saved = {(r["user_id"], r["job_id"]): r for r in _rows(con, "SELECT * FROM user_jobs")}
    for uid, jid in (base["jobs"] - theirs["jobs"]) & set(saved):
        con.execute("DELETE FROM user_jobs WHERE user_id=? AND job_id=?", (uid, jid))
    fresh = []
    for r in data.get("user_jobs", []):
        mine = saved.get((ids.get(r["user_id"]), r["job_id"]))
        if mine is None and (r["user_id"], r["job_id"]) in base["jobs"]:
            continue              # taken off the list here
        if mine is not None and _newer(r, mine):
            con.execute("UPDATE user_jobs SET stage=?, note=?, updated_at=? WHERE user_id=? AND job_id=?",
                        (r["stage"], r["note"], r["updated_at"], mine["user_id"], mine["job_id"]))
        fresh.append(r)
    data["user_jobs"] = fresh

    posts = {r["fp"]: r for r in _rows(con, "SELECT fp, updated_at, status FROM jobs")}
    data["employer_jobs"] = [j for j in data.get("employer_jobs", []) if _newer(j, posts.get(j["fp"]))]
    closed = {r["token"] for r in _rows(con, "SELECT token FROM employer_tokens WHERE closed_at IS NOT NULL")}
    data["employer_tokens"] = [t for t in data.get("employer_tokens", []) if t["token"] not in closed]
    data["moderation"] = [m for m in data.get("moderation", []) if m["status"] == "rejected"
                          and posts.get(m["fp"], {}).get("status") == "review"]
    chats = {r["chat_id"] for r in _rows(con, "SELECT chat_id FROM bot_users")}
    data["bot_users"] = [b for b in data.get("bot_users", []) if b["chat_id"] not in chats]
    data["meta"] = []
    backup.import_data(con, data)

    def put(table, rows, drop=()):
        for r in rows:
            if r["user_id"] in ids:
                row = {k: v for k, v in r.items() if k not in drop} | {"user_id": ids[r["user_id"]]}
                con.execute(f"INSERT OR IGNORE INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                            list(row.values()))
    for r in extras.get("user_alerts_full", []):
        mine = con.execute("SELECT * FROM user_alerts WHERE user_id=?", (ids.get(r["user_id"]),)).fetchone()
        if mine and _newer(r, dict(mine)):
            con.execute("DELETE FROM user_alerts WHERE user_id=?", (mine["user_id"],))
    put("user_alerts", extras.get("user_alerts_full", []))
    now = db.now()
    con.executemany("UPDATE refresh_tokens SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                    [(now, h) for h in base["tokens"] - theirs["tokens"]])  # logged out or renewed there
    put("refresh_tokens", [r for r in extras.get("refresh_tokens", []) if r["user_id"] not in ours_newer], drop=("id",))
    con.executemany("DELETE FROM push_devices WHERE user_id=? AND token=?", list(base["devices"] - theirs["devices"]))
    con.executemany("DELETE FROM telegram_links WHERE user_id=? AND chat_id=?", list(base["links"] - theirs["links"]))
    put("push_devices", [r for r in extras.get("push_devices", []) if (r["user_id"], r["token"]) not in base["devices"]])
    put("telegram_links", [r for r in extras.get("telegram_links", []) if (r["user_id"], r["chat_id"]) not in base["links"]])
    _put_sent(con, extras, ids)
    con.commit()


# ---------------------------------------------------------------- the two jobs: restore at start, push on change
class Keeper:
    def __init__(self, turso: Turso | None = None):
        self.turso = turso
        self.ready = False          # True once restore succeeded or Turso said it has nothing: pushing is safe
        self.last_hash: str | None = None
        self.last_saved: str | None = None   # shown on /api/health
        self.last_people_hash: str | None = None
        self.last_push_at = float("-inf")
        self.last_error: str | None = None
        self.base = _keys(None)     # keys of the last copy this server and Turso agreed on
        self.started = time.monotonic()
        self.checked_at = float("-inf")
        self.wake = threading.Event()
        self._lock = threading.RLock()

    def _t(self) -> Turso:
        self.turso = self.turso or client()
        return self.turso

    def restore(self, con: sqlite3.Connection) -> str:
        """At start-up. Returns what happened, for the log."""
        try:
            self._t().execute("CREATE TABLE IF NOT EXISTS snapshots (name TEXT PRIMARY KEY, data TEXT NOT NULL, "
                              "hash TEXT, updated_at TEXT)")
            self._t().execute("CREATE TABLE IF NOT EXISTS email_codes (user_id TEXT, purpose TEXT, code_hash TEXT, "
                              "created_at TEXT, expires_at TEXT, PRIMARY KEY (user_id, purpose))")
            rows = self._t().execute("SELECT data, hash FROM snapshots WHERE name=?", [KEY])
        except Exception as e:
            self.last_error = f"restore: {type(e).__name__}"
            log.error("could not reach Turso, nothing restored (will retry; nothing is pushed meanwhile): %s", e)
            return "unreachable"
        self.last_error = None
        if not rows:
            self.ready = True
            return "empty"
        snap = _decode(rows[0][0])
        local_users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if local_users:
            # The disk survived, or people signed up while Turso was unreachable: keep both.
            merge_into(con, snap, self.base)
            self.ready, self.last_hash, self.base = True, rows[0][1], _keys(snap)
            return "local data kept, saved copy merged"
        stats = restore_into(con, snap)
        self.ready, self.last_hash, self.base = True, rows[0][1], _keys(snap)
        log.info("restored from Turso: %s", stats)
        return f"restored {stats.get('users', 0)} accounts"

    def pull(self, con: sqlite3.Connection) -> bool:
        """Merge the copy in Turso if another server wrote it since we last looked."""
        with self._lock:
            if not self.ready:
                return False
            self.checked_at = time.monotonic()
            rows = self._t().execute("SELECT hash FROM snapshots WHERE name=?", [KEY])
            if not rows or rows[0][0] == self.last_hash:
                return False
            rows = self._t().execute("SELECT data, hash FROM snapshots WHERE name=?", [KEY])
            snap = _decode(rows[0][0])
            try:
                merge_into(con, snap, self.base)
            except Exception:
                con.rollback()
                raise
            self.last_hash, self.base = rows[0][1], _keys(snap)
            self.last_people_hash = None  # what we have now isn't what Turso has: save it
            log.info("merged what another server saved")
            return True

    def handover(self) -> bool:
        """Just started: the server this one replaces may still be taking sign-ups."""
        return time.monotonic() - self.started < HANDOVER_SECONDS

    def push(self, con: sqlite3.Connection, force: bool = False) -> bool:
        """Copy to Turso if anything changed. Never before a successful restore."""
        with self._lock:
            if not self.ready:
                if self.restore(con) == "unreachable":
                    return False
            if self.handover():
                self.pull(con)
            snap = collect(con)
            text, h = _encode(snap)
            if h == self.last_hash and not force:
                return False
            # What people did is saved within a minute; counters and source health alone, at most every 15 minutes.
            people = _people_hash(snap)
            now = time.monotonic()
            if (not force and people == self.last_people_hash
                    and now - self.last_push_at < NOISE_EVERY_SECONDS):
                return False
            for _ in range(3):
                # Only over the copy we know: if another server wrote in between, take its changes in and try again.
                if self._t().execute(
                        "INSERT INTO snapshots (name, data, hash, updated_at) VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE "
                        "SET data=excluded.data, hash=excluded.hash, updated_at=excluded.updated_at "
                        "WHERE snapshots.hash IS ? RETURNING name", [KEY, text, h, db.now(), self.last_hash]):
                    break
                self.pull(con)
                snap = collect(con)
                text, h = _encode(snap)
                people = _people_hash(snap)
            else:
                raise RuntimeError("the saved copy keeps changing")
            self.base = _keys(snap)
            self.last_hash, self.last_saved, self.last_error = h, db.now(), None
            self.last_people_hash, self.last_push_at = people, now
            return True


_keeper: Keeper | None = None


def keeper() -> Keeper:
    global _keeper
    _keeper = _keeper or Keeper()
    return _keeper


def nudge() -> None:
    """Someone signed up, reset a password…: save now rather than at the next minute."""
    if configured():
        keeper().wake.set()


def catch_up(con: sqlite3.Connection) -> None:
    """Before answering about an account just after a start: it may have been made on the server we're replacing."""
    if not configured():
        return
    k = keeper()
    if not k.handover() or time.monotonic() - k.checked_at < 2:
        return
    try:
        k.pull(con)
    except Exception as e:
        log.warning("could not check the saved copy: %s", type(e).__name__)


def share_code(user_id: int, purpose: str, code_hash: str, created_at: str, expires_at: str) -> None:
    """An email code goes to Turso right away, so it works even if this server is replaced a second later."""
    if not configured():
        return

    def send():
        try:
            keeper()._t().execute("INSERT OR REPLACE INTO email_codes (user_id, purpose, code_hash, created_at, expires_at) "
                                  "VALUES (?,?,?,?,?)", [user_id, purpose, code_hash, created_at, expires_at])
        except Exception as e:
            log.warning("could not share an email code: %s", type(e).__name__)
    threading.Thread(target=send, daemon=True, name="share-code").start()


def shared_code(user_id: int, purpose: str) -> dict | None:
    if not configured():
        return None
    try:
        rows = keeper()._t().execute("SELECT code_hash, created_at, expires_at FROM email_codes WHERE user_id=? AND purpose=?",
                                     [user_id, purpose])
    except Exception as e:
        log.warning("could not read a shared email code: %s", type(e).__name__)
        return None
    return dict(zip(("code_hash", "created_at", "expires_at"), rows[0])) if rows else None


def run_loop(stop: threading.Event) -> None:
    """Background thread: push every minute when something changed, and once more on shutdown."""
    k = keeper()
    while True:
        waited = 0
        while not stop.wait(1):
            waited += 1
            if waited >= (HANDOVER_POLL_SECONDS if k.handover() else EVERY_SECONDS) or (k.wake.is_set() and waited >= 2):
                break
        if stop.is_set():
            break
        k.wake.clear()
        try:
            con = db.connect()
            try:
                if k.push(con):
                    log.info("saved to Turso")
            finally:
                con.close()
        except Exception as e:
            k.last_error = f"save: {type(e).__name__}"
            log.exception("saving to Turso failed; will retry")
    try:
        con = db.connect()
        try:
            k.push(con)
        finally:
            con.close()
    except Exception:
        log.exception("final save to Turso failed")
