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
- jobs are matched by fingerprint, because job ids change when the database is rebuilt from the seed.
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
    id_by_fp = {r["fp"]: r["id"] for r in con.execute("SELECT id, fp FROM jobs")}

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
    for r in extras.get("alert_sent", []):
        jid = id_by_fp.get(r.get("fp"))
        if jid is not None and r["user_id"] in known:
            con.execute("INSERT OR IGNORE INTO alert_sent (user_id, job_id, channel, sent_at) VALUES (?,?,?,?)",
                        (r["user_id"], jid, r["channel"], r["sent_at"]))
    if posts := extras.get("channel_posts"):
        from .city_channels import SCHEMA
        con.executescript(SCHEMA)
        con.executemany("INSERT OR IGNORE INTO channel_posts VALUES (?,?,?,?)",
                        [(p["channel"], p["kind"], id_by_fp[p["fp"]], p["at"]) for p in posts if p["fp"] in id_by_fp])
    con.commit()
    stats["users"] = len(known)
    return stats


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
        self._lock = threading.Lock()

    def _t(self) -> Turso:
        self.turso = self.turso or client()
        return self.turso

    def restore(self, con: sqlite3.Connection) -> str:
        """At start-up. Returns what happened, for the log."""
        try:
            self._t().execute("CREATE TABLE IF NOT EXISTS snapshots (name TEXT PRIMARY KEY, data TEXT NOT NULL, "
                              "hash TEXT, updated_at TEXT)")
            rows = self._t().execute("SELECT data, hash FROM snapshots WHERE name=?", [KEY])
        except Exception as e:
            self.last_error = f"restore: {type(e).__name__}"
            log.error("could not reach Turso, nothing restored (will retry; nothing is pushed meanwhile): %s", e)
            return "unreachable"
        self.last_error = None
        if not rows:
            self.ready = True
            return "empty"
        local_users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if local_users:
            # The disk survived (paid host, or a quick restart): local is newer than the snapshot.
            self.ready, self.last_hash = True, None
            return "local data kept"
        stats = restore_into(con, _decode(rows[0][0]))
        self.ready, self.last_hash = True, rows[0][1]
        log.info("restored from Turso: %s", stats)
        return f"restored {stats.get('users', 0)} accounts"

    def push(self, con: sqlite3.Connection, force: bool = False) -> bool:
        """Copy to Turso if anything changed. Never before a successful restore."""
        with self._lock:
            if not self.ready:
                if self.restore(con) == "unreachable":
                    return False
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
            self._t().execute("INSERT OR REPLACE INTO snapshots (name, data, hash, updated_at) VALUES (?,?,?,?)",
                              [KEY, text, h, db.now()])
            self.last_hash, self.last_saved, self.last_error = h, db.now(), None
            self.last_people_hash, self.last_push_at = people, now
            return True


_keeper: Keeper | None = None


def keeper() -> Keeper:
    global _keeper
    _keeper = _keeper or Keeper()
    return _keeper


def run_loop(stop: threading.Event) -> None:
    """Background thread: push every minute when something changed, and once more on shutdown."""
    k = keeper()
    while not stop.wait(EVERY_SECONDS):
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
