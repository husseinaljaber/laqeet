"""HTTP API and the website.  uvicorn app.api:app --port 8000"""
from __future__ import annotations

import functools
import gc
import hmac
import html
import ipaddress
import json
import re
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
from collections import Counter, OrderedDict
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import Body, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from . import city_pages, config, db, direct_apply as da, mem, nlsearch as nls, search as sq, seo, spam
from . import taxonomy as tx
from .arabic import soft_fold
from .classify import CATEGORIES

log = logging.getLogger("api")
# uvicorn only sets up its own loggers; without this our INFO lines (collect, alerts, Turso…) never reach the host's logs.
if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
con = db.connect(shared=True)
from . import accounts as _accounts  # noqa: E402

_accounts.ensure_schema(con)
if not os.getenv("PYTEST_CURRENT_TEST"):
    from . import persist as _persist
    if _persist.configured():  # bring back accounts etc. after a restart, before anyone is served
        log.info("Turso: %s", _persist.keeper().restore(con))


def _memory_back() -> bool:
    """False while what was already sent hasn't been read back after a restart: sending now would repeat it."""
    from . import persist
    return not persist.configured() or persist.keeper().ready


def _send_alerts() -> None:
    """App notifications (and Telegram digests for linked accounts). Runs after each round, and also between rounds so
    daily summaries go out on time."""
    from . import alerts, bot, city_channels
    try:
        c = db.connect()
        try:
            tg = bot.Telegram(config.TELEGRAM_BOT_TOKEN) if config.TELEGRAM_BOT_TOKEN else None
            res = alerts.run(c, tg=tg)
            if res["users"]:
                log.info("alerts: %s", res)
            hour = (datetime.now(timezone.utc) + timedelta(hours=3)).hour  # Damascus and Istanbul
            if tg and 8 <= hour < 23 and _memory_back():
                if sent := bot.notify(c, tg):  # people who set up alerts in the bot itself (no app account)
                    log.info("bot alerts: %d", sent)
                if posted := city_channels.publish(c, tg):
                    log.info("channels: %s", posted)
        finally:
            c.close()
    except Exception:
        log.exception("alerts failed")


COLLECT_MAX_SECONDS = 50 * 60
STEP_MAX_SECONDS = 10 * 60  # one slow site must not hold the others back


_last_round: dict[str, str] = {}  # each step of the running or last collection: how long it took, how it failed


def _collect_apart(stop: threading.Event, quick: bool) -> None:
    """One collection, each step in a process of its own at the lowest priority. Inside the web process it shared
    Python's lock with every visitor (a new search took up to 40 s on the free server); as one long process it filled
    the server's memory and the site went down with it. A step that fails doesn't take the others with it."""
    from .collect import PARTS
    until, started = time.monotonic() + COLLECT_MAX_SECONDS, db.now()
    _last_round.clear()
    for part in PARTS:
        began = time.monotonic()
        cmd = [sys.executable, "-m", "app.collect", "--nice", "--verify", "20", "--part", part, "--started", started]
        try:
            _run_apart(stop, cmd + (["--quick"] if quick else []),
                       min(until, time.monotonic() + STEP_MAX_SECONDS))
        except (RuntimeError, MemoryError, TimeoutError) as e:
            log.warning("collection, %s: %s", part, e)
            _last_round[part] = f"{time.monotonic() - began:.0f}s, {type(e).__name__}: {e}"[:120]
        else:
            _last_round[part] = f"{time.monotonic() - began:.0f}s"
        if stop.is_set() or time.monotonic() > until:
            return


def _run_apart(stop: threading.Event, cmd: list[str], until: float) -> None:
    p = subprocess.Popen(cmd, cwd=config.ROOT, env={**os.environ, "MALLOC_ARENA_MAX": "2"})
    try:
        while p.poll() is None:
            if stop.wait(0.5):
                return
            if time.monotonic() > until:
                raise TimeoutError("took too long and was stopped")
            if (used := mem.rss_mb() + mem.rss_mb(p.pid)) > mem.LIMIT_MB:
                raise MemoryError(f"stopped at {used} MB, before the server runs out")
    finally:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
    if p.returncode:
        raise RuntimeError(f"ended with code {p.returncode}")


def _auto_collect_loop(stop: threading.Event) -> None:
    """Keep the database fresh even when `uvicorn app.api:app` is run on its own without `app.run`."""
    gap = max(60, config.UPDATE_MINUTES * 60)
    # Yield on startup so low-RAM hosts finish booting and pass healthchecks before scraping begins.
    if stop.wait(90):
        return
    while not stop.is_set():
        wait = gap
        try:
            c = db.connect()
            try:
                last = db.get_meta(c, "updated_at")
                expired = db.expire_past(c)
                if expired:
                    c.commit()
                    _stats_cache.clear()
            finally:
                c.close()
            stale = True
            if last:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds()
                stale = age >= gap
                if not stale:
                    wait = max(30, int(gap - age))
            if stale:
                log.info("auto-collect starting...")
                _collecting.set()
                try:
                    _collect_apart(stop, quick=bool(last))
                finally:
                    _collecting.clear()
                _stats_cache.clear()
                gc.collect()
                mem.trim()
                log.info("auto-collect done")
                wait = gap
        except Exception:
            log.exception("auto-collect failed")
        _send_alerts()
        stop.wait(wait)


def _stay_awake(stop: threading.Event, url: str, every: float = 600) -> None:
    """Free Render stops a site after 15 minutes without a visit, and it wakes with the last published snapshot: what
    the hourly rounds found since is gone. One light visit to its own public address every ten minutes prevents that.
    GitHub's schedule was meant to do it but runs hours late; it still wakes the site if it ever stops."""
    import httpx
    while not stop.wait(every):
        try:
            httpx.get(url, timeout=30)
        except httpx.HTTPError as e:
            log.info("stay awake: %s", type(e).__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    stop = threading.Event()
    mem.few_arenas()
    if not os.getenv("PYTEST_CURRENT_TEST") and os.getenv("AUTO_COLLECT", "1") == "1":
        threading.Thread(target=_auto_collect_loop, args=(stop,), daemon=True, name="auto-collect").start()
    # The Telegram bot answers people from the web process too, so one free server is enough. Turn off with
    # BOT_IN_WEB=0 when `python -m app.run` (which starts its own) runs alongside: two pollers would clash.
    if (not os.getenv("PYTEST_CURRENT_TEST") and config.TELEGRAM_BOT_TOKEN
            and os.getenv("BOT_IN_WEB", "1") == "1"):
        from . import bot
        threading.Thread(target=bot.poll, args=(db.connect(), bot.Telegram(config.TELEGRAM_BOT_TOKEN)),
                         daemon=True, name="telegram-bot").start()
    # Render sets RENDER on its servers. KEEP_AWAKE=0 turns it off (a paid server doesn't sleep).
    if (os.getenv("RENDER") and os.getenv("KEEP_AWAKE", "1") == "1" and config.PUBLIC_URL.startswith("https://")
            and not os.getenv("PYTEST_CURRENT_TEST")):
        threading.Thread(target=_stay_awake, args=(stop, f"{config.PUBLIC_URL.rstrip('/')}/robots.txt"), daemon=True,
                         name="stay-awake").start()
    keeper_thread = None
    if not os.getenv("PYTEST_CURRENT_TEST"):
        from . import persist
        if persist.configured():
            keeper_thread = threading.Thread(target=persist.run_loop, args=(stop,), daemon=True, name="turso")
            keeper_thread.start()
    try:
        yield
    finally:
        stop.set()
        if keeper_thread:
            keeper_thread.join(timeout=20)  # last save before the host stops us


app = FastAPI(title=config.SITE_NAME_EN, docs_url="/api/docs", lifespan=_lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # slow connections: ~600KB first load shrinks to a fraction

# what each education level sees by default (a master's holder still applies to «إجازة جامعية» jobs)
_DEFAULT_LEVELS = {"phd": ["phd", "master", "bachelor"], "master": ["master", "bachelor"]}


def _today() -> str:
    return date.today().isoformat()


def _since() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=config.HISTORY_DAYS)).isoformat()


def _levels(edu: str | None, lower: bool) -> list[str] | None:
    if not edu:
        return None
    edus = [e.strip() for e in edu.split(",") if e.strip() in tx.EDU_RANK]
    if not edus:
        return None
    if len(edus) == 1:
        if lower:
            return [c for c, _ in tx.EDUCATION if tx.EDU_RANK[c] <= tx.EDU_RANK[edus[0]]]
        return _DEFAULT_LEVELS.get(edus[0], [edus[0]])
    out: list[str] = []
    for e in edus:
        if e not in out:
            out.append(e)
    return out


_LIGHT_COLS = (
    "id, fp, title, source, country, sector, apply_types, education, education_from, "
    "field, subfield, kind, official, cities, experience, deadline, posted_at, expires_on, "
    "status, reports, first_seen, updated_at, "
    "json_extract(data, '$.gender') AS j_gender, json_extract(data, '$.shift') AS j_shift, "
    "json_extract(data, '$.tags') AS j_tags, json_extract(data, '$.salary') AS j_salary, json_extract(data, '$.employer') AS j_employer"
)

# Quick options on the board («خيارات سريعة»): each is a yes/no question about an ad, counted on the current results
# so a chip only shows when it would find something. Codes go in ?quick=a,b (all must hold).
QUICK_OPTIONS = (
    ("week", "نزل هالأسبوع"),
    ("junior", "خبرة قليلة أو بلا خبرة"),
    ("women", "للصبايا"),
    ("flex", "دوام جزئي أو مسائي"),
    ("remote", "من البيت"),
    ("salary", "الراتب مذكور"),
    ("closing", "قرّب يسكّر"),
)
_QUICK_CODES = {c for c, _ in QUICK_OPTIONS}

# «الأكثر طلباً»: the jobs people look for most. (chip label, what the search box gets, title patterns). Counted on
# the current results, so the board only shows the ones that exist right now, biggest first.
POPULAR_ROLES = (
    ("محاسب", "محاسب", r"محاسب|accountant|accounting"),
    ("مبيعات", "مبيعات", r"مبيعات|بائع|sales|مندوب"),
    ("خدمة عملاء", "خدمة عملاء", r"خدمه العملاء|خدمه عملاء|خدمه الزبائن|خدمه زبائن|كول سنتر|call center|customer"),
    ("مهندس", "مهندس", r"مهندس|engineer"),
    ("تدريس", "مدرس", r"مدرس|مدرسة|معلمة|معلم صف|معلم مادة|معلمو|استاذ|teacher|مربية|تدريس"),
    ("سائق", "سائق", r"سائق|سايق|driver"),
    ("سكرتيرة وإداري", "سكرتيرة", r"سكرتيرة|سكرتير|استقبال|receptionist|secretary"),
    ("طب وتمريض", "ممرض", r"ممرض|طبيب|صيدلان|nurse|doctor|pharmac"),
    ("تصميم", "مصمم", r"مصمم|مصممة|تصميم|designer"),
    ("برمجة وتقنية", "مبرمج", r"مبرمج|مطور برمجيات|مطور ويب|developer|برمجة|شبكات|software|help desk"),
    ("مطاعم وكافيهات", "مطعم", r"شيف|طباخ|كومي|باريستا|نادل|جلي|مطعم|مطبخ|chef|barista"),
    ("عمال إنتاج", "عمال إنتاج", r"انتاج|تعبئه|تغليف|امبلاج|خياط"),
    ("تسويق وسوشال", "تسويق", r"تسويق|سوشال|marketing|social media"),
    ("مدخل بيانات", "مدخل بيانات", r"مدخل بيانات|ادخال بيانات|data entry"),
    ("ترجمة", "مترجم", r"مترجم|ترجمه|translator"),
    ("مستودعات", "أمين مستودع", r"مستودع|warehouse|store ?keeper"),
)
def _fold_alts(rx: str) -> str:
    from .arabic import fold
    out = []
    for a in rx.split("|"):
        if re.search(r"[ء-ي]", a):
            f = fold(a)
            # whole words only (with «ال/و/لل» in front): «جلي» must not match inside «تجليد»
            end = r"(?:ه|ين|ون|ات)?(?![ء-ي])" if len(f) <= 4 else ""  # «بائع/بائعة/بائعين»
            out.append(r"(?<![ء-ي])(?:ال|و|لل|ب)?" + f + end)
        else:
            out.append(r"\b" + a + r"\b")
    return "|".join(out)


_POPULAR_RX = [(lbl, q, re.compile(_fold_alts(rx), re.I)) for lbl, q, rx in POPULAR_ROLES]


@functools.lru_cache(maxsize=60000)
def _title_roles(title: str) -> tuple[str, ...]:
    """The «الأكثر طلباً» roles one title belongs to. Titles repeat a lot and never change, so this is remembered:
    running ~20 patterns over every open job on every request was most of the time a job list took."""
    from .arabic import fold
    t = fold(title or "")
    return tuple(lbl for lbl, _, rx in _POPULAR_RX if rx.search(t))


def _popular_roles(rows, limit: int = 10) -> list[dict]:
    counts = Counter(lbl for r in rows for lbl in _title_roles(r["title"] or ""))
    out = [{"label": lbl, "q": q, "count": counts[lbl]} for lbl, q, _ in _POPULAR_RX if counts[lbl] >= 3]
    return sorted(out, key=lambda x: -x["count"])[:limit]


_collecting = threading.Event()
_ver_seen: dict = {"n": -1, "t": 0.0}


def _jobs_version() -> int:
    """Moves whenever any job row changes (a trigger in db._migrate); -1 when it can't be read. While a collection is
    storing ads it changes many times a minute and no answer could be reused, so then it is looked at every 3 minutes."""
    if _collecting.is_set() and _ver_seen["n"] >= 0 and time.monotonic() - _ver_seen["t"] < 180:
        return _ver_seen["n"]
    n = _read_jobs_version()
    _ver_seen.update(n=n, t=time.monotonic())
    return n


def _read_jobs_version() -> int:
    try:
        row = con.execute("SELECT n FROM jobs_version WHERE k=1").fetchone()
        return int(row[0]) if row else -1
    except Exception:
        return -1


def _cached_answer(ttl: float, size: int):
    """Same question on the same jobs → the same answer, kept until a job changes, the day turns, or `ttl` passes.
    The free server is slow: a Syria job list took ~3s to build there, every time, for every visitor."""
    def deco(fn):
        store: OrderedDict = OrderedDict()
        lock = threading.Lock()

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            ver = _jobs_version()
            if ver < 0:
                return fn(*args, **kwargs)
            key = (args, tuple(sorted(kwargs.items())), ver, _today())
            now_t = time.monotonic()
            with lock:
                hit = store.get(key)
                if hit and now_t - hit[0] < ttl:
                    store.move_to_end(key)
                    return hit[1]
                if _collecting.is_set():  # the processor is busy storing ads: the last answer to this question will do
                    for k in reversed(store):
                        if k[:2] == key[:2] and k[3] == key[3] and now_t - store[k][0] < 1800:
                            return store[k][1]
            out = fn(*args, **kwargs)
            with lock:
                store[key] = (now_t, out)
                store.move_to_end(key)
                while len(store) > size:
                    store.popitem(last=False)
            return out

        wrapper.cache_clear = store.clear
        return wrapper
    return deco


def _quick_fields(r, cache: dict) -> dict:
    """gender / shift / tags / salary of a row, from the light columns or the full JSON."""
    if "j_gender" in r.keys():
        return {"gender": r["j_gender"], "shift": r["j_shift"], "tags": r["j_tags"], "salary": r["j_salary"]}
    got = cache.get(r["id"])
    if got is None:
        d = json.loads(r["data"] or "{}")
        got = cache[r["id"]] = {"gender": d.get("gender"), "shift": d.get("shift"), "tags": json.dumps(d.get("tags") or [], ensure_ascii=False),
                                "salary": d.get("salary")}
    return got


def _quick_match(r, code: str, cache: dict, today: str, week_ago: str, soon: str) -> bool:
    if code == "week":
        return (r["posted_at"] or "") >= week_ago
    if code == "nodegree":
        return r["education"] in ("none", "basic")
    if code == "junior":
        return r["experience"] is not None and r["experience"] <= 2
    if code == "closing":
        return bool(r["deadline"]) and today <= r["deadline"] <= soon
    f = _quick_fields(r, cache)
    if code == "women":
        return f["gender"] == "female"
    if code == "flex":
        return any(w in (f["shift"] or "") for w in ("جزئي", "مسائي", "ليلي"))
    if code == "remote":
        return "عن بعد" in (f["tags"] or "")
    if code == "salary":
        return bool(f["salary"])
    return False


# «دوام جزئي»، «من البيت»… from the plain-language search (app/nlsearch.py).
_SHIFT_SQL = {
    "part": "AND json_extract(data, '$.shift') LIKE '%جزئي%'",
    "full": "AND json_extract(data, '$.shift') LIKE '%كامل%'",
    "evening": "AND json_extract(data, '$.shift') LIKE '%مسائي%'",
    "morning": "AND json_extract(data, '$.shift') LIKE '%صباحي%'",
    "night": "AND json_extract(data, '$.shift') LIKE '%ليلي%'",
    "remote": "AND json_extract(data, '$.tags') LIKE '%عن بعد%'",
}


# «عن بعد» as its own tab beside Syria and Turkey: remote ads from both countries. A worldwide job from the remote
# boards is stored once per country (app/sources/remote_jobs.py), so its Turkey copy is left out here.
_REMOTE_SQL = (
    "AND json_extract(data, '$.tags') LIKE '%عن بعد%' AND NOT (country='tr' AND fp LIKE 'tr|remote|%' "
    "AND EXISTS (SELECT 1 FROM jobs twin WHERE twin.fp = 'sy' || substr(jobs.fp, 3) AND twin.status='live'))"
)


def _query(edu=None, lower=False, field=None, sub=None, city=None, kind=None, q=None, official=None,
           expired=False, status="live", since_days=None, gender=None, country=None, sector=None, apply=None,
           edu_group=None, source=None, exp=None, instant: bool = False, sort: str = "relevance", light: bool = False,
           shift: str | None = None):
    has_q = bool(q and q.strip())
    cols = "*" if (has_q or not light) else _LIGHT_COLS
    if expired and status == "live":
        sql = [f"SELECT {cols} FROM jobs WHERE status IN ('live', 'expired') AND posted_at >= ?"]
        args: list = [_since()]
    else:
        sql = [f"SELECT {cols} FROM jobs WHERE status=? AND posted_at >= ?"]
        args: list = [status, _since()]
    if not expired:
        today_s = _today()
        sql.append("AND expires_on >= ? AND (deadline IS NULL OR deadline='' OR deadline >= ?)")
        args.extend([today_s, today_s])
    found = sq.fts_matches(con, q) if has_q else None
    if found is not None:  # read only the ads the index finds: loading every ad's text took most of a search's time
        sql.append(f"AND id IN ({','.join(map(str, found))})")
    if country == "remote":
        sql.append(_REMOTE_SQL)
    else:
        # the Syria and Turkey tabs are jobs in that country; worldwide remote-board jobs live in the «عن بعد» tab
        sql.append("AND country=? AND source NOT IN (%s)" % ",".join("?" * len(db.REMOTE_SOURCES)))
        args.append("tr" if country == "tr" else "sy")
        args.extend(sorted(db.REMOTE_SOURCES))
    if sector in ("gov", "ngo", "private"):
        sql.append("AND sector=?")
        args.append(sector)
    if source:
        sql.append("AND (source=? OR id IN (SELECT job_id FROM job_sources WHERE source=?))")
        args.extend([source, source])
    applies_sel = [a.strip() for a in (apply or "").split(",") if a.strip() in tx.APPLY_LABEL]
    if applies_sel:
        sql.append("AND (" + " OR ".join(["apply_types LIKE ?"] * len(applies_sel)) + ")")
        args.extend([f"%|{a}|%" for a in applies_sel])
    if (levels := _levels(edu, lower)) is not None:
        if edu_group == "degree":
            levels = [c for c in levels if c in ("phd", "master", "bachelor", "institute", "secondary")]
        elif edu_group == "nodegree":
            levels = [c for c in levels if c in ("basic", "none")]
        if levels:
            # Ads that don't name a degree («الشهادة مو مذكورة») stay visible to everyone, same as in the bot.
            sql.append(f"AND (education IN ({','.join('?' * len(levels))}) OR education IS NULL)")
            args += levels
    elif edu_group == "degree":
        sql.append("AND (education IN ('phd', 'master', 'bachelor', 'institute', 'secondary') OR education IS NULL)")
    elif edu_group == "nodegree":
        sql.append("AND (education IN ('basic', 'none') OR education IS NULL)")
    exp_clauses: list[str] = []
    for e_code in [x.strip() for x in (exp or "").split(",") if x.strip()]:
        if e_code == "unk":
            exp_clauses.append("(experience IS NULL OR experience=0)")
        elif e_code == "low":
            exp_clauses.append("(experience IS NOT NULL AND experience <= 2)")
        elif e_code == "mid":
            exp_clauses.append("(experience >= 3 AND experience <= 4)")
        elif e_code == "high":
            exp_clauses.append("experience >= 5")
    if exp_clauses:
        sql.append("AND (" + " OR ".join(exp_clauses) + ")")
    if instant:
        portal_checks = " AND ".join(["LOWER(COALESCE(json_extract(data, '$.apply_url'), '')) NOT LIKE ?"] * len(da.ACCOUNT_PORTAL_HOST_SUBSTRS))
        sql.append(
            "AND (apply_types LIKE '%|whatsapp|%' OR apply_types LIKE '%|email|%' OR apply_types LIKE '%|call|%' "
            f"OR (COALESCE(json_extract(data, '$.apply_url'), '') != '' AND {portal_checks}))"
        )
        args.extend([f"%{sub}%" for sub in da.ACCOUNT_PORTAL_HOST_SUBSTRS])
    cs = [c.strip() for c in (city or "").split(",") if c.strip()]
    if cs:
        multi_city = "%|عدة ولايات في تركيا|%" if country == "tr" else "%|عدة محافظات|%"
        sql.append("AND (cities LIKE ? OR " + " OR ".join(["cities LIKE ?"] * len(cs)) + ")")
        args.append(multi_city)
        args += [f"%|{c}|%" for c in cs]
    if shift in _SHIFT_SQL:
        sql.append(_SHIFT_SQL[shift])
    if gender in ("male", "female"):  # hide ads that are only for the other gender
        sql.append("AND (json_extract(data, '$.gender') IS NULL OR json_extract(data, '$.gender')=?)")
        args.append(gender)
    if kind:
        sql.append("AND kind=?")
        args.append(kind)
    if official is not None:
        sql.append("AND official=?")
        args.append(int(official))
    if since_days:
        sql.append("AND posted_at >= ?")
        args.append((datetime.now(timezone.utc) - timedelta(days=since_days)).isoformat())
    fields_sel = [f.strip() for f in (field or "").split(",") if f.strip()]
    if fields_sel:
        sql.append(f"AND field IN ({','.join('?' * len(fields_sel))})")
        args.extend(fields_sel)
    subs_sel = [s.strip() for s in (sub or "").split(",") if s.strip()]
    if subs_sel:
        sql.append(f"AND subfield IN ({','.join('?' * len(subs_sel))})")
        args.extend(subs_sel)
    if len(cs) == 1:
        sql.append("ORDER BY CASE WHEN cities=? THEN 0 WHEN cities LIKE ? THEN 1 ELSE 2 END, posted_at DESC")
        args.extend([f"|{cs[0]}|", f"%|{cs[0]}|%"])
    elif len(cs) > 1:
        exact_ors = " OR ".join(["cities=?"] * len(cs))
        like_ors = " OR ".join(["cities LIKE ?"] * len(cs))
        sql.append(f"ORDER BY CASE WHEN ({exact_ors}) THEN 0 WHEN ({like_ors}) THEN 1 ELSE 2 END, posted_at DESC")
        args.extend([f"|{c}|" for c in cs] + [f"%|{c}|%" for c in cs])
    else:
        sql.append("ORDER BY posted_at DESC")
    rows = con.execute(" ".join(sql), args).fetchall()
    if q and q.strip():
        rows, _ = sq.search_and_rank(con, rows, q, sort=sort or "relevance", found=found)
    return rows


@app.get("/api/health")
def health():
    out = {"ok": True, "updated_at": db.get_meta(con, "updated_at"), "memory_mb": mem.rss_mb(),
           "last_round": dict(_last_round), "jooble": json.loads(db.get_meta(con, "jooble_report") or "null")}
    if config.TELEGRAM_BOT_TOKEN:
        from . import bot
        out["telegram"] = dict(bot.state)
    from . import persist
    if persist.configured():  # no secrets: only whether saving to Turso works and when it last saved
        k = persist.keeper()
        out["saved_copy"] = {"ready": k.ready, "last_saved": k.last_saved, "last_error": k.last_error}
    return out


@app.get("/api/meta")
def meta():
    today_s = _today()
    open_rows = con.execute(
        "SELECT education, sector FROM jobs WHERE status='live' AND country='sy' "
        "AND expires_on>=? AND (deadline IS NULL OR deadline='' OR deadline>=?) AND posted_at>=?",
        (today_s, today_s, _since())).fetchall()
    counts = Counter(r["education"] or "unknown" for r in open_rows)
    sy_sectors = Counter(r["sector"] for r in open_rows)
    return {
        "name": config.SITE_NAME, "name_en": config.SITE_NAME_EN,
        "education": [{"code": c, "label": l, "open": counts.get(c, 0), "open_sy": counts.get(c, 0)} for c, l in tx.EDUCATION],
        "fields": [{"code": c, "label": l} for c, l in tx.FIELDS],
        "subfields": [{"code": c, "label": l} for c, l in CATEGORIES.items()],
        "sectors": [{"code": c, "label": l, "open": sy_sectors.get(c, 0)} for c, l in tx.SECTORS],
        "apply_types": [{"code": c, "label": l} for c, l in tx.APPLY_TYPES],
        "cities": tx.CITIES,
        "countries": [
            {"code": "sy", "label": "سوريا", "open": len(open_rows)},
        ],
        "sources": [
            {"code": code, "label": label}
            for code, label in config.SOURCE_LABEL.items() if code != "employer"
        ],
        "updated_at": db.get_meta(con, "updated_at"),
        "update_minutes": config.UPDATE_MINUTES,
    }


@app.get("/api/suggest")
def suggest(q: str = "", limit: int = Query(8, le=15), short: bool = False):
    """Autocomplete. short=1 (the app): only short suggestions, the kind people type, not whole ad titles."""
    if not short:
        return {"suggestions": sq.suggest_queries(con, q, limit=limit)}
    items = [s for s in sq.suggest_queries(con, q, limit=limit * 6)
             if len(s["text"]) <= 32 and len(s["text"].split()) <= 4 and not re.search(r"[()\[\]،,:]", s["text"])]
    return {"suggestions": items[:limit]}


@app.get("/api/jobs")
@_cached_answer(ttl=300, size=48)
def jobs(edu: str | None = None, lower: bool = False, field: str | None = None, sub: str | None = None,
         city: str | None = None, kind: str | None = None, q: str | None = None, official: bool | None = None,
         new: bool = False, expired: bool = False, gender: str | None = None, country: str | None = None,
         sector: str | None = None, apply: str | None = None, edu_group: str | None = None, source: str | None = None,
         exp: str | None = None, instant: bool = False, sort: str = "relevance", limit: int = Query(40, le=200), offset: int = 0,
         smart: bool = False, shift: str | None = None, quick: str | None = None, role: str | None = None):
    """Job search. With smart=1 the query is read like speech («محاسب بدمشق دوام جزئي»): places, degree, shift,
    experience… become filters (returned as `understood` chips) and only the rest is searched as words. A query
    that finds nothing because of a typo is retried with the suggested spelling (`corrected`)."""
    understood: list[dict] = []
    if smart and q and q.strip():
        p = nls.parse(q)
        understood = [c.as_dict() for c in p.chips]
        q = p.text or None
        if c := p.first("country"):
            country = c
        if cities := p.get("city"):
            city = ",".join(cities)
        elif p.first("country"):
            city = None  # a country without a city: don't keep cities from the other country
        if e := p.first("edu"):
            edu, lower = e, True
        if v := p.first("sector"):
            sector = v
        if v := p.first("gender"):
            gender = v
        if v := p.first("shift"):
            shift = v
        if (v := p.first("exp")) is not None:
            exp = nls.exp_codes(v)
        if p.first("new"):
            new = True
    q_clean = (q or "").strip() or None
    sort_mode = "recent" if sort == "recent" else "relevance"
    base = _query(edu, lower, None, None, city, kind, q_clean, official, expired, since_days=1 if new else None,
                  gender=gender, country=country, sector=None, apply=apply, edu_group=edu_group, source=source,
                  exp=exp, instant=instant, sort=sort_mode, light=(q_clean is None), shift=shift)
    quick_sel = [c for c in (quick or "").split(",") if c in _QUICK_CODES]
    qcache: dict = {}
    now_dt = datetime.now(timezone.utc)
    qargs = (_today(), (now_dt - timedelta(days=7)).isoformat(), (now_dt + timedelta(days=7)).date().isoformat())
    if quick_sel:
        base = [r for r in base if all(_quick_match(r, c, qcache, *qargs) for c in quick_sel)]
    hl_terms: list[str] = []
    if q_clean:
        for g in sq.expand_query_groups(q_clean):
            for v in g["variants"][:6]:
                if len(v) >= 2 and v not in hl_terms:
                    hl_terms.append(v)
    fields_sel = {f.strip() for f in (field or "").split(",") if f.strip()}
    subs_sel = {s.strip() for s in (sub or "").split(",") if s.strip()}
    field_matched = [r for r in base if (not fields_sel or r["field"] in fields_sel) and (not subs_sel or r["subfield"] in subs_sel)]
    sectors = Counter(r["sector"] for r in field_matched)
    sectored = [r for r in base if not sector or r["sector"] == sector]
    rows = [r for r in sectored if (not fields_sel or r["field"] in fields_sel) and (not subs_sel or r["subfield"] in subs_sel)]
    popular = _popular_roles(rows)  # before the role filter, so the other roles keep their numbers
    role_lbl = (role or "").strip()
    if role_lbl and any(lbl == role_lbl for lbl, _, _ in _POPULAR_RX):
        rows = [r for r in rows if role_lbl in _title_roles(r["title"] or "")]
    suggestion = sq.fuzzy_suggestion(con, q_clean) if (q_clean and not rows) else None
    fields = Counter(r["field"] for r in sectored)
    subs = Counter(r["subfield"] for r in sectored if r["field"] == "computer" and r["subfield"])
    applies = Counter(a for r in rows for a in filter(None, (r["apply_types"] or "").split("|")))
    sources_cnt = Counter(r["source"] for r in rows)
    page_rows = rows[offset:offset + limit]
    if page_rows and "data" not in page_rows[0].keys():
        ids = [r["id"] for r in page_rows]
        full_map = {
            fr["id"]: fr
            for fr in con.execute(
                f"SELECT * FROM jobs WHERE id IN ({','.join('?' * len(ids))})",
                ids,
            ).fetchall()
        }
        page_rows = [full_map[jid] for jid in ids if jid in full_map]
    if smart and suggestion and not rows:
        retry = jobs(edu=edu, lower=lower, field=field, sub=sub, city=city, kind=kind, q=suggestion, official=official,
                     new=new, expired=expired, gender=gender, country=country, sector=sector, apply=apply,
                     edu_group=edu_group, source=source, exp=exp, instant=instant, sort=sort, limit=limit,
                     offset=offset, smart=False, shift=shift, quick=quick, role=role)
        if retry["total"]:
            return {**retry, "understood": understood, "corrected": suggestion}  # a copy: `retry` may be cached
    return {"total": len(rows), "jobs": [db.row_to_dict(con, r) for r in page_rows],
            "understood": understood, "corrected": None,
            "terms": hl_terms,
            "suggestion": suggestion,
            "facets": {"field": [{"code": f, "label": tx.FIELD_LABEL.get(f, f), "count": n} for f, n in fields.most_common()],
                       "sub": [{"code": f, "label": CATEGORIES.get(f, f), "count": n} for f, n in subs.most_common()],
                       "sector": [{"code": s, "label": tx.SECTOR_LABEL.get(s, s), "count": sectors.get(s, 0)} for s, _ in tx.SECTORS],
                       "apply": sorted(({"code": a, "label": tx.APPLY_LABEL.get(a, a), "count": applies.get(a, 0)}
                                        for a, _ in tx.APPLY_TYPES if applies.get(a, 0)), key=lambda x: -x["count"]),
                       "popular": popular,
                       "sources": [{"code": s, "label": config.SOURCE_LABEL.get(s, s), "count": n} for s, n in sources_cnt.most_common()],
                       "quick": sorted(({"code": c, "label": lbl, "count": sum(1 for r in rows if _quick_match(r, c, qcache, *qargs))}
                                        for c, lbl in QUICK_OPTIONS), key=lambda x: -x["count"])}}


# Only ads that passed review (or came straight from a trusted source) are public. «review» covers both employer
# posts waiting for approval and ads hidden after reports; «rejected» never comes back.
PUBLIC_STATUSES = ("live", "expired")


def _is_public(row) -> bool:
    return bool(row) and row["status"] in PUBLIC_STATUSES


@app.get("/api/jobs/{job_id}")
def job(job_id: int):
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not _is_public(row):
        raise HTTPException(404)
    return db.row_to_dict(con, row)


_SIMILAR_SKIP = {"مطلوب", "مطلوبه", "مطلوبين", "موظف", "موظفه", "عامل", "عامله", "شركه", "لدي", "للعمل", "عمل", "وظيفه",
                 "شاغر", "فرصه", "the", "and", "for", "with", "senior", "junior", "officer"}


def _title_words(title: str) -> set[str]:
    from .arabic import fold
    words = re.findall(r"[\w]+", fold((title or "").lower()))
    return {w for w in words if len(w) >= 3 and w not in _SIMILAR_SKIP and not w.isdigit()}


@app.get("/api/jobs/{job_id}/similar")
def similar_jobs(job_id: int, limit: int = Query(6, ge=1, le=12)):
    """«وظائف مشابهة»: open jobs in the same country, preferring the same field, title words and city, newest first."""
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not _is_public(row):
        raise HTTPException(404)
    today = _today()
    words = _title_words(row["title"])
    cities = {c for c in (row["cities"] or "").split("|") if c}
    same_field = row["field"] not in (None, "", "other")
    cands = con.execute(
        "SELECT id, title, cities, field, subfield, education, posted_at, json_extract(data, '$.employer') AS employer "
        "FROM jobs WHERE status='live' AND country=? AND id != ? AND expires_on >= ? "
        "AND (deadline IS NULL OR deadline='' OR deadline >= ?) "
        + ("AND field=? " if same_field else "") + "ORDER BY posted_at DESC LIMIT 600",
        (row["country"], job_id, today, today, *( [row["field"]] if same_field else [] ))).fetchall()
    me_key = ((row["title"] or "").strip(), (json.loads(row["data"]).get("employer") or ""))
    week = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    scored = []
    for c in cands:
        if ((c["title"] or "").strip(), c["employer"] or "") == me_key:
            continue  # the same ad posted again
        shared = len(words & _title_words(c["title"]))
        c_cities = {x for x in (c["cities"] or "").split("|") if x}
        score = 3 * min(shared, 3) + (3 if cities & c_cities else 0) + (2 if row["subfield"] and c["subfield"] == row["subfield"] else 0)
        score += (1 if c["education"] == row["education"] else 0) + (1 if (c["posted_at"] or "") >= week else 0)
        if not same_field and shared == 0:
            continue  # no field to go by: only jobs that share a word of the title
        scored.append((score, c["posted_at"] or "", c["id"]))
    scored.sort(reverse=True)
    ids = [i for _, _, i in scored[:limit]]
    rows = {r["id"]: r for r in con.execute(f"SELECT * FROM jobs WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    return {"jobs": [db.row_to_dict(con, rows[i]) for i in ids if i in rows]}


class _RateLimit:
    """At most `limit` hits per `window` seconds per key, in memory. Old keys are dropped so memory stays bounded."""

    def __init__(self, limit: int, window: float, max_keys: int = 50_000):
        self.limit, self.window, self.max_keys = limit, window, max_keys
        self.hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            recent = [t for t in self.hits.get(key, ()) if t > now - self.window]
            if len(recent) >= self.limit:
                self.hits[key] = recent
                return False
            recent.append(now)
            self.hits[key] = recent
            if len(self.hits) > self.max_keys:
                cutoff = now - self.window
                self.hits = {k: v for k, v in self.hits.items() if v and v[-1] > cutoff}
                while len(self.hits) > self.max_keys:  # still too many: drop the oldest half
                    for k in list(self.hits)[: len(self.hits) // 2]:
                        del self.hits[k]
            return True


_report_limit = _RateLimit(20, 3600)
_reported: dict[tuple[str, int], float] = {}  # (ip, job) → when; one person counts once per ad for a day
_REPORTED_MAX = 200_000


def _is_trusted_proxy(host: str) -> bool:
    if host in ("testclient", "localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def _client_ip(request: Request) -> str:
    host = request.client.host if request.client else "?"
    if _is_trusted_proxy(host):
        if cf := request.headers.get("cf-connecting-ip"):
            return cf.strip()[:64]
        if xff := request.headers.get("x-forwarded-for"):
            return xff.split(",")[0].strip()[:64]
    return host


@app.post("/api/jobs/{job_id}/report")
def report(job_id: int, request: Request, body: dict = Body(default={})):
    """«بلّغ عن إعلان». Nothing about the reporter is stored; the address is only used in memory to slow down floods
    and so that one person counts once per ad (otherwise anyone could hide any ad by pressing three times)."""
    ip = _client_ip(request)
    if not con.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
        raise HTTPException(404)
    if not _report_limit.allow(ip):
        raise HTTPException(429, "كتير بلاغات، جرّب بعد شوي")
    now = time.time()
    if now - _reported.get((ip, job_id), 0) < 86400:
        return {"ok": True}
    if len(_reported) > _REPORTED_MAX:
        for k in [k for k, t in _reported.items() if now - t >= 86400] or list(_reported)[: _REPORTED_MAX // 2]:
            _reported.pop(k, None)
    _reported[(ip, job_id)] = now
    reason = str(body.get("reason", ""))[:40]
    con.execute("INSERT INTO reports VALUES (?,?,?)", (job_id, reason, db.now()))
    con.execute("UPDATE jobs SET reports=reports+1 WHERE id=?", (job_id,))
    con.execute("UPDATE jobs SET status='review' WHERE id=? AND reports>=? AND status='live'", (job_id, config.REPORTS_TO_HIDE))
    con.commit()
    _stats_cache.clear()
    return {"ok": True}


_stats_cache: dict[str, tuple[float, dict]] = {}
_stats_lock = threading.Lock()


def _country_summary(country_code: str) -> dict:
    """Compute live/6-month metrics, sector breakdown, and city counts for one market ('sy' | 'tr')."""
    open_rows = _query(country=country_code, light=True)
    all_rows = _query(expired=True, country=country_code, light=True)
    # who is hiring now: the names on open ads (it used to count six months of ads: «314 employers» over 279 jobs)
    emp_count = len({r["j_employer"] for r in open_rows if r["j_employer"]})
    demand = Counter()
    city_counts = Counter()
    field_counts = Counter()
    no_degree = 0
    for r in open_rows:
        demand[r["field"]] += 1
        field_counts[r["field"]] += 1
        for c in filter(None, (r["cities"] or "").split("|")):
            city_counts[c] += 1
        if r["education"] in ("basic", "none") or r["education"] is None:
            no_degree += 1
    today_iso = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    # New ads per day over the last 14 full days (oldest first): the little line under each counter on the home page
    today_d = datetime.now(timezone.utc).date()
    days = [(today_d - timedelta(days=i)).isoformat() for i in range(14, 0, -1)]
    per_day = Counter((r["posted_at"] or "")[:10] for r in all_rows)
    return {
        "daily": [per_day.get(d, 0) for d in days],
        "daily_to": days[-1],
        "open": len(open_rows),
        "six_months": len(all_rows),
        "junior": sum(1 for r in open_rows if r["experience"] is not None and r["experience"] <= 2),
        "employers": emp_count,
        "today": sum(1 for r in open_rows if (r["posted_at"] or "") >= today_iso),
        "official": sum(1 for r in open_rows if r["official"]),
        "gov_count": sum(1 for r in open_rows if r["sector"] == "gov"),
        "ngo_count": sum(1 for r in open_rows if r["sector"] == "ngo"),
        "private_count": sum(1 for r in open_rows if r["sector"] == "private"),
        "no_degree_count": no_degree,
        "industry_count": field_counts.get("industry", 0),
        "city_counts": dict(city_counts),
        "demand": [
            {"field": f, "label": tx.FIELD_LABEL.get(f, f), "count": n}
            for f, n in ([x for x in demand.most_common() if x[0] != "other"][:8] or demand.most_common(8))
        ],
    }


@app.get("/api/stats")
def stats(country: str | None = None):
    """Numbers for the opening screen (cached briefly: they change every 30 minutes at most)."""
    key = f"{country or 'sy'}:{_today()}"
    updated = db.get_meta(con, "updated_at")
    if (hit := _stats_cache.get(key)) and time.time() - hit[0] < 300 and hit[1].get("updated_at") == updated:
        return hit[1]
    with _stats_lock:
        updated = db.get_meta(con, "updated_at")
        if (hit := _stats_cache.get(key)) and time.time() - hit[0] < 300 and hit[1].get("updated_at") == updated:
            return hit[1]
        sy_sum = _country_summary("sy")
        tr_sum = _country_summary("tr")
        active = tr_sum if country == "tr" else sy_sum
        out = {
            **active,
            "open_sy": sy_sum["open"],
            "open_tr": tr_sum["open"],
            "open_remote": con.execute(
                "SELECT COUNT(*) FROM jobs WHERE status='live' AND posted_at >= ? AND expires_on >= ? "
                "AND (deadline IS NULL OR deadline='' OR deadline >= ?) " + _REMOTE_SQL,
                (_since(), _today(), _today())).fetchone()[0],
            "city_counts_tr": tr_sum["city_counts"],
            "by_country": {"sy": sy_sum, "tr": tr_sum},
            "trust": db.trust_metrics(con),
            "updated_at": updated,
        }
        _stats_cache[key] = (time.time(), out)
        return out


# ------------------------------------------------------------------ Phase 3: employers, review queue, market pulse
_post_limit = _RateLimit(10, 86400)
_scam_limit = _RateLimit(30, 600)


_read_limit = _RateLimit(40, 600)


@app.post("/api/employer/read")
def employer_read(request: Request, body: dict = Body(...)):
    """The employer pastes the ad as they wrote it; we answer with the form's fields. Nothing is stored."""
    from . import adread
    if not _read_limit.allow(_client_ip(request)):
        raise HTTPException(429, "كتير طلبات، جرّب بعد شوي")
    text = str(body.get("text") or "").strip()
    if len(text) < 10:
        raise HTTPException(400, "الصق نص الإعلان كامل")
    if spam.is_spam(text):
        raise HTTPException(400, "هالنص بيشبه إعلانات الاحتيال أو المتاجرة، وما مننشره. إذا في غلط عبّي الفورم بإيدك.")
    return adread.read(text)


@app.post("/api/employer/jobs")
def employer_post(request: Request, body: dict = Body(...)):
    """An employer posts a job directly. It waits in the review queue until an admin approves it."""
    from . import mailer
    from .models import Job

    if body.get("website"):  # honeypot field, hidden from people
        return {"ok": True}
    if not _post_limit.allow(_client_ip(request)):
        raise HTTPException(429, "وصلت للحد اليومي")
    clip = lambda k, n=200: (str(body.get(k) or "").strip()[:n] or None)
    country = "tr" if clip("country", 4) == "tr" else "sy"
    title, employer, phone = clip("title", 120), clip("employer", 120), clip("phone", 24)
    apply_url = da.strip_tracking(clip("apply_url", 300) or "") or None
    email = clip("email", 120)
    parsed_phones = tx.phones_tr(phone or "") if country == "tr" else tx.phones(phone or "")
    laqeet_apply = bool(body.get("laqeet_apply"))
    if not title or not employer or not (phone or apply_url or email or laqeet_apply):
        raise HTTPException(400, "لازم المسمى واسم الجهة وطريقة تقديم (رقم تلفون أو رابط أو إيميل أو التقديم عبر لقيت)")
    if apply_url and (da.is_disallowed_offline_url(apply_url) or da.is_strict_portal_wrapper(apply_url) or da.is_shortener(apply_url)):
        raise HTTPException(400, "رابط التقديم لازم يكون فورم أو موقع توظيف مباشر، مو صفحة تواصل اجتماعي أو منصة تجميع")
    if email and "@" not in email:
        raise HTTPException(400, "صيغة الإيميل غير صحيحة")
    if phone and not parsed_phones:  # a mistyped number would be dropped and the employer would wait for calls
        msg = "رقم التلفون لازم يكون رقم تركي صحيح (يبدأ بـ 05)" if country == "tr" else "رقم التلفون لازم يكون رقم سوري صحيح (يبدأ بـ 09)"
        raise HTTPException(400, msg)
    deadline = clip("deadline", 10)
    if deadline:
        try:
            date.fromisoformat(deadline)
        except ValueError:
            raise HTTPException(400, "تاريخ الانتهاء لازم يكون YYYY-MM-DD")
    city = clip("city", 40)
    valid_cities = tx.TR_CITIES if country == "tr" else tx.CITIES
    edu = body.get("education") if body.get("education") in tx.EDU_RANK else None
    text = clip("details", 3000) or ""
    company_url = clip("company_url", 250)
    contact_note = clip("contact_note", 300)
    note_parts = [p for p in (company_url, contact_note) if p]
    sec_hint = clip("sector", 16)
    if country == "tr" and sec_hint == "gov":
        sec_hint = "private"
    # Chips the employer ticks: remote work (lands in the «عن بعد» tab) and, in Turkey, an open door for Syrians/Arabs —
    # Turkish ads rarely say so, so it is what tells a seeker the interview is real.
    tags = []
    if body.get("remote"):
        tags.append("عن بعد")
        if not tx.job_tags(text):
            text = (text + "\nطبيعة العمل: عن بعد").strip()  # so the remote-tag repair keeps the chip
    if country == "tr":
        if body.get("open_to_arabs"):
            tags.append("يقبل سوريين وعرب")
        if body.get("work_permit"):
            tags.append("دعم إذن العمل")
    manage_token = secrets.token_urlsafe(18)
    # A post_url of its own: with one shared URL every new post was taken for the employer's previous one and merged.
    job = Job(title=title, source="employer", post_url=f"{config.PUBLIC_URL}/#post-{manage_token[:12]}", posted_at=db.now(),
              employer=employer,
              cities=[city] if city in valid_cities else [], education=edu, education_from="stated" if edu else "unknown",
              kind="quick" if body.get("kind") == "quick" else "formal", deadline=deadline,
              salary=clip("salary", 60), shift=clip("shift", 60), apply_url=apply_url,
              phones=parsed_phones, whatsapp=bool(body.get("whatsapp")), email=email,
              experience=int(body["experience"]) if str(body.get("experience") or "").isdigit() else None,
              gender=body.get("gender") if body.get("gender") in ("male", "female") else None,
              country=country, laqeet_apply=laqeet_apply, tags=tags,
              tasks=[l.strip("-• ") for l in text.splitlines() if l.strip()][:8], raw=text)
    job.field = tx.field_from_text(title, text)
    job.sector = tx.infer_sector(False, job.field, job.employer, text, hint=sec_hint, country=country)
    da.resolve_job_apply(job, client=None)
    jid, _ = db.upsert(con, job, status="review")
    # A repost of the same ad merges into the first job, which already has the public #job- link: drop the temp row.
    con.execute("UPDATE OR IGNORE job_sources SET post_url=? WHERE job_id=? AND source='employer'", (f"{config.PUBLIC_URL}/#job-{jid}", jid))
    con.execute("DELETE FROM job_sources WHERE job_id=? AND post_url=?", (jid, job.post_url))
    con.execute(
        "INSERT INTO employer_tokens (token, job_id, verified, contact_note, created_at) VALUES (?,?,?,?,?)",
        (manage_token, jid, 0, " | ".join(note_parts) if note_parts else None, db.now()),
    )
    con.commit()
    mailer.tell_owner_new_ad(title, employer, city if city in valid_cities else None)
    return {"ok": True, "id": jid, "manage_token": manage_token, "status": "review"}


@app.get("/api/employer/telegram")
def employer_telegram():
    """Link to post a job by sending its text to our Telegram bot (none when the bot isn't set up)."""
    ok = config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_BOT_USERNAME
    return {"url": f"https://t.me/{config.TELEGRAM_BOT_USERNAME}?start=post" if ok else None}


@app.get("/api/employer/manage/{token}")
def employer_manage_status(token: str):
    """Self-service status check for an employer's submitted job using their private management code."""
    tok = (token or "").strip()
    if len(tok) < 12:
        raise HTTPException(404, "رمز المتابعة غير صحيح")
    row = con.execute(
        "SELECT t.job_id, t.verified, t.created_at, t.closed_at, j.title, j.country, j.sector, j.cities, j.deadline, j.posted_at, j.status, j.data "
        "FROM employer_tokens t JOIN jobs j ON j.id = t.job_id WHERE t.token=?",
        (tok,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "لم يتم العثور على شاغر بهذا الرمز")
    d = json.loads(row["data"])
    return {
        "ok": True,
        "id": row["job_id"],
        "title": row["title"],
        "employer": d.get("employer") or "",
        "country": row["country"],
        "sector": row["sector"],
        "cities": [c for c in (row["cities"] or "").split("|") if c],
        "deadline": row["deadline"],
        "posted_at": row["posted_at"],
        "status": row["status"],
        "verified": bool(row["verified"] or row["status"] == "live"),
        "closed_at": row["closed_at"],
        "public_url": f"/j/{row['job_id']}" if row["status"] == "live" else None,
        "laqeet_apply": bool(d.get("laqeet_apply")),
        "reject_reason": d.get("reject_reason") if row["status"] == "rejected" else None,
        "applications": [dict(a) for a in con.execute(
            "SELECT id, name, phone, email, city, note, cv_text, cv_file, status, created_at FROM applications "
            "WHERE job_id=? ORDER BY id DESC", (row["job_id"],))],
    }


_APP_STATUSES = ("new", "shortlist", "rejected")


@app.post("/api/employer/manage/{token}/applications/{app_id}")
def employer_mark_application(token: str, app_id: int, body: dict = Body(...)):
    """The employer marks an applicant: shortlist / rejected / new."""
    st = str(body.get("status") or "")
    if st not in _APP_STATUSES:
        raise HTTPException(400, "حالة غير معروفة")
    row = con.execute("SELECT job_id FROM employer_tokens WHERE token=?", ((token or "").strip(),)).fetchone()
    if not row:
        raise HTTPException(404, "رمز المتابعة غير صحيح")
    cur = con.execute("UPDATE applications SET status=? WHERE id=? AND job_id=?", (st, app_id, row["job_id"]))
    if not cur.rowcount:
        raise HTTPException(404, "الطلب مو موجود")
    con.commit()
    return {"ok": True}


_apply_limit = _RateLimit(20, 86400)
_CV_MAX = 2 * 1024 * 1024
_CV_TYPES = {"pdf": "application/pdf", "doc": "application/msword",
             "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}


@app.post("/api/jobs/{job_id}/apply")
def apply_through_laqeet(job_id: int, request: Request, body: dict = Body(...)):
    """«قدّم بلقيت»: the application goes to the employer who posted the job (their manage page, and email when they
    gave one). The CV file is sent on by email and never stored."""
    import base64

    from . import mailer

    if body.get("website"):  # honeypot
        return {"ok": True}
    row = con.execute("SELECT id, title, status, country, data FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row or row["status"] != "live":
        raise HTTPException(404, "هالشغل مو متاح للتقديم هلأ")
    d = json.loads(row["data"])
    if not d.get("laqeet_apply"):
        raise HTTPException(400, "هالشغل ما بيستقبل طلبات عبر لقيت، قدّم بالطريقة المكتوبة بالإعلان")
    clip = lambda k, n=200: (str(body.get(k) or "").strip()[:n] or None)
    name, phone, email = clip("name", 80), clip("phone", 24), clip("email", 120)
    phones = tx.phones_tr(phone or "") if row["country"] == "tr" else tx.phones(phone or "")
    if not phones and phone:
        phones = tx.phones_tr(phone) or tx.phones(phone)  # a Syrian in Turkey (or the other way round)
    if not name or len(name) < 3:
        raise HTTPException(400, "اكتب اسمك الكامل")
    if not phones:
        raise HTTPException(400, "اكتب رقم تلفون صحيح ليتواصلوا معك")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "صيغة الإيميل غير صحيحة")
    if con.execute("SELECT 1 FROM applications WHERE job_id=? AND phone=?", (job_id, phones[0])).fetchone():
        return {"ok": True, "again": True}
    if not _apply_limit.allow(_client_ip(request)):
        raise HTTPException(429, "قدّمت على كتير شغلات اليوم، جرّب بكرا")
    cv_bytes, cv_name = None, None
    if body.get("cv_b64"):
        ext = (clip("cv_name", 120) or "").rsplit(".", 1)[-1].lower()
        if ext not in _CV_TYPES:
            raise HTTPException(400, "السيرة لازم تكون PDF أو Word أو صورة")
        try:
            cv_bytes = base64.b64decode(str(body["cv_b64"]).split(",")[-1], validate=True)
        except (ValueError, TypeError):
            raise HTTPException(400, "ملف السيرة ما انقرى")
        if len(cv_bytes) > _CV_MAX:
            raise HTTPException(400, "ملف السيرة أكبر من 2 ميغا")
        safe = re.sub(r"[^\w\u0600-\u06FF -]+", "", name)[:40].strip() or "cv"
        cv_name = f"CV - {safe}.{ext}"
    cv_text = clip("cv_text", 4000)
    con.execute("INSERT INTO applications (job_id, name, phone, email, city, note, cv_text, cv_file, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, name, phones[0], email, clip("city", 40), clip("note", 600), cv_text, cv_name, db.now()))
    con.commit()
    if d.get("email"):
        lines = [f"وصلك طلب جديد على «{row['title']}» عن طريق لقيت.", "",
                 f"الاسم: {name}", f"التلفون: {phones[0]}"]
        if email:
            lines.append(f"الإيميل: {email}")
        if clip("city", 40):
            lines.append(f"المدينة: {clip('city', 40)}")
        if clip("note", 600):
            lines += ["", "رسالة منه:", clip("note", 600)]
        if cv_text:
            lines += ["", "السيرة:", cv_text]
        lines += ["", "كل الطلبات على هالشغل بصفحة الإدارة تبعك بلقيت (برمز المتابعة اللي أخدته وقت نشرت).",
                  "لا تطلب من المتقدم أي مبلغ: لقيت مجاني للكل."]
        mailer.send(d["email"], f"طلب جديد: {row['title']} — {name}", "\n".join(lines),
                    attachments=[(cv_name, cv_bytes, _CV_TYPES[cv_name.rsplit('.', 1)[-1]])] if cv_bytes else None,
                    reply_to=email)
    return {"ok": True}


@app.post("/api/employer/manage/{token}/close")
def employer_manage_close(token: str):
    """Allow the employer who posted a job to close/mark it filled immediately."""
    tok = (token or "").strip()
    if len(tok) < 12:
        raise HTTPException(404, "رمز المتابعة غير صحيح")
    row = con.execute(
        "SELECT t.job_id, j.status FROM employer_tokens t JOIN jobs j ON j.id = t.job_id WHERE t.token=?",
        (tok,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "لم يتم العثور على شاغر بهذا الرمز")
    closed_at = db.now()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    con.execute("UPDATE jobs SET status='expired', expires_on=?, updated_at=? WHERE id=?", (yesterday, closed_at, row["job_id"]))
    con.execute("UPDATE employer_tokens SET closed_at=? WHERE token=?", (closed_at, tok))
    db.sync_fts(con, row["job_id"])
    con.commit()
    _stats_cache.clear()
    return {"ok": True, "id": row["job_id"], "status": "expired", "closed_at": closed_at}


def _admin(token: str | None):
    if not config.ADMIN_TOKEN or not hmac.compare_digest(token or "", config.ADMIN_TOKEN):
        raise HTTPException(403, "admin token")


@app.get("/api/admin/reasons")
def admin_reasons(x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    return {"reasons": REJECT_REASONS, "cities_sy": tx.CITIES, "cities_tr": tx.TR_CITIES}


@app.get("/api/admin/queue")
def admin_queue(x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    rows = con.execute("SELECT * FROM jobs WHERE status='review' ORDER BY first_seen DESC LIMIT 200").fetchall()
    out = []
    for r in rows:
        d = db.row_to_dict(con, r)
        d["reports"] = r["reports"]
        d["report_reasons"] = _report_reasons(r["id"])
        d["raw"] = json.loads(r["data"]).get("raw", "")[:1500]
        out.append(d)
    return {"jobs": out}


def _report_reasons(job_id: int) -> list[str]:
    return [x["reason"] or "بدون سبب" for x in con.execute(
        "SELECT reason FROM reports WHERE job_id=? ORDER BY at DESC LIMIT 10", (job_id,))]


@app.get("/api/admin/reported")
def admin_reported(x_admin_token: str | None = Header(None)):
    """Live ads people reported but not (yet) enough to hide them: check them before they reach the limit."""
    _admin(x_admin_token)
    rows = con.execute("SELECT * FROM jobs WHERE status='live' AND reports>0 ORDER BY reports DESC, id DESC LIMIT 200").fetchall()
    out = []
    for r in rows:
        d = db.row_to_dict(con, r)
        d["reports"], d["report_reasons"] = r["reports"], _report_reasons(r["id"])
        out.append(d)
    return {"jobs": out, "hide_at": config.REPORTS_TO_HIDE}


REJECT_REASONS = {
    "scam": "الإعلان بيشبه الاحتيال أو بيطلب مصاري من المتقدم",
    "contact": "ما في طريقة تواصل واضحة أو الرقم غلط",
    "unclear": "الإعلان مو واضح: لازم شو الشغل ووين",
    "foreign": "الشغل برّا سوريا وتركيا",
    "duplicate": "الإعلان منشور قبل",
    "not_job": "مو إعلان شغل",
}


def _admin_edit(job_id: int, body: dict) -> None:
    """Fix an ad's title, employer, city or salary before (or after) approving it."""
    row = con.execute("SELECT data, country FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    d = json.loads(row["data"])
    title = str(body.get("title") or "").strip()[:120]
    if title:
        d["title"] = title
    if "employer" in body:
        d["employer"] = str(body.get("employer") or "").strip()[:120] or None
    if "salary" in body:
        d["salary"] = str(body.get("salary") or "").strip()[:60] or None
    if body.get("city"):
        city = str(body["city"]).strip()
        valid = tx.TR_CITIES if row["country"] == "tr" else tx.CITIES
        if city not in valid:
            raise HTTPException(400, "مدينة مو معروفة")
        d["cities"] = [city]
    con.execute("UPDATE jobs SET title=?, cities=?, data=?, updated_at=? WHERE id=?",
                (d.get("title") or "", "|".join(d.get("cities") or []), json.dumps(d, ensure_ascii=False), db.now(), job_id))


@app.post("/api/admin/jobs/{job_id}")
def admin_decide(job_id: int, body: dict = Body(...), x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    action = body.get("action")
    if action == "edit":
        _admin_edit(job_id, body)
        db.sync_fts(con, job_id)
        con.commit()
        _stats_cache.clear()
        return {"ok": True}
    if action == "dismiss_reports":  # the reports were wrong: keep the ad and clear its count
        con.execute("UPDATE jobs SET reports=0 WHERE id=?", (job_id,))
        con.execute("DELETE FROM reports WHERE job_id=?", (job_id,))
        con.commit()
        return {"ok": True}
    status = {"approve": "live", "reject": "rejected"}.get(action)
    if not status:
        raise HTTPException(400)
    if isinstance(body.get("edit"), dict):
        _admin_edit(job_id, body["edit"])
    if status == "rejected":
        reason = REJECT_REASONS.get(str(body.get("reason") or ""))
        row = con.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row and reason:
            d = json.loads(row["data"])
            d["reject_reason"] = reason
            con.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), job_id))
    before = con.execute("SELECT status, source, title, data FROM jobs WHERE id=?", (job_id,)).fetchone()
    con.execute("UPDATE jobs SET status=?, reports=CASE WHEN ?='live' THEN 0 ELSE reports END, first_seen=CASE WHEN source='employer' AND ?='live' THEN ? ELSE first_seen END, updated_at=CASE WHEN source='employer' THEN ? ELSE updated_at END WHERE id=?",
                (status, status, status, db.now(), db.now(), job_id))
    if status == "live":
        con.execute("UPDATE employer_tokens SET verified=1 WHERE job_id=?", (job_id,))
    db.sync_fts(con, job_id)
    con.commit()
    _stats_cache.clear()
    if status == "live" and before and before["status"] == "review" and before["source"] == "employer":
        _tell_employer_live(job_id, before["title"], json.loads(before["data"]).get("email"))
    return {"ok": True}


def _tell_employer_live(job_id: int, title: str, email: str | None) -> None:
    from . import mailer
    tok = con.execute("SELECT token FROM employer_tokens WHERE job_id=? AND closed_at IS NULL ORDER BY created_at DESC LIMIT 1",
                      (job_id,)).fetchone()
    if email and tok:
        base = config.PUBLIC_URL.rstrip("/")
        mailer.send(email, *mailer.ad_is_live_email(title, f"{base}/j/{job_id}", f"{base}/employer.html?token={tok['token']}"))


# ------------------------------------------------------------------ anonymous usage counters
_EVENT_PAGES = {"landing", "board", "job", "cv", "pulse", "scam", "employer", "sources"}
_EVENT_APPLY = {"whatsapp", "call", "site", "form", "email", "portal"}
_event_limit = _RateLimit(300, 600)
_BOT_UA = ("bot", "crawl", "spider", "slurp", "preview", "facebookexternalhit", "whatsapp", "telegram")


def _event_key_ok(event: str, key: str) -> bool:
    if event == "view":
        return key in _EVENT_PAGES
    if event == "onboard":
        return key in tx.EDU_RANK or key == ""
    if event == "apply":
        return key in _EVENT_APPLY
    if event in ("source", "apply_src"):
        return key in config.SOURCE_LABEL
    if event == "install":
        return key in ("accepted", "dismissed")
    return event in ("search", "share") and key == ""


def _is_bot(request: Request) -> bool:
    ua = (request.headers.get("user-agent") or "").lower()
    return not ua or any(b in ua for b in _BOT_UA)


@app.post("/api/e")
def track_event(request: Request, body: dict = Body(default={})):
    """Count one anonymous event (page view, «قدّم» click…). No cookie, no IP stored, no per-person data."""
    event, key = str(body.get("e") or "")[:20], str(body.get("k") or "")[:40]
    if _is_bot(request) or not _event_key_ok(event, key) or not _event_limit.allow(_client_ip(request)):
        return {"ok": True}  # silently ignored: counters are best-effort
    db.count_event(con, event, key)
    if event == "apply" and (src := str(body.get("s") or "")[:40]) in config.SOURCE_LABEL:
        db.count_event(con, "apply_src", src)
    con.commit()
    return {"ok": True}


@app.get("/api/admin/stats")
def admin_stats(days: int = Query(30, ge=1, le=365), x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    out = db.event_stats(con, days)
    out["source_labels"] = {k: config.SOURCE_LABEL.get(k, k) for k in
                            set(out["totals"].get("source", {})) | set(out["totals"].get("apply_src", {}))}
    return out


@app.get("/api/sources")
def sources():
    """Public credit list: every channel and site we read, with how many open jobs came from it."""
    key = f"sources:{_today()}"
    updated = db.get_meta(con, "updated_at")
    if (hit := _stats_cache.get(key)) and time.time() - hit[0] < 600 and hit[1].get("updated_at") == updated:
        return hit[1]
    rows = [{k: r[k] for k in ("source", "label", "kind", "url", "open", "recent")} for r in db.source_overview(con)]
    out = {"sources": rows, "updated_at": updated}
    _stats_cache[key] = (time.time(), out)
    return out


@app.get("/api/admin/partners")
def admin_partners(days: int = Query(30, ge=1, le=365), x_admin_token: str | None = Header(None)):
    """Per source: jobs we showed, visits and «قدّم» clicks we sent, for talking to channel admins."""
    _admin(x_admin_token)
    ev = db.event_stats(con, days)["totals"]
    rows = db.source_overview(con, days)
    for r in rows:
        r["apply_clicks"] = ev.get("apply_src", {}).get(r["source"], 0)
        r["visits_sent"] = ev.get("source", {}).get(r["source"], 0)
    return {"days": days, "site_name": config.SITE_NAME, "public_url": config.PUBLIC_URL, "sources": rows}


@app.get("/api/admin/backup")
def admin_backup(x_admin_token: str | None = Header(None)):
    """Download everything people put into the site (employer posts, reports, bot users, counters) as one file.
    Keep it private: it holds employers' phone numbers and bot chat ids."""
    import gzip
    from fastapi.responses import Response
    from . import backup

    _admin(x_admin_token)
    body = gzip.compress(json.dumps(backup.export_data(con), ensure_ascii=False).encode("utf-8"))
    name = f"laqeet-backup-{_today()}.json.gz"
    return Response(body, media_type="application/gzip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@app.get("/api/admin/health")
def admin_health(x_admin_token: str | None = Header(None)):
    """Which sources stopped bringing jobs, so a broken scraper is noticed in days, not months."""
    _admin(x_admin_token)
    rows = db.health_report(con)
    return {"summary": dict(Counter(r["status"] for r in rows)), "sources": rows,
            "updated_at": db.get_meta(con, "updated_at")}


@app.get("/api/pulse")
@_cached_answer(ttl=900, size=24)
def pulse(city: str | None = None, edu: str | None = None, country: str | None = None):
    """«نبض السوق»: what is asked for most, by month, field, city and education, over the last 6 months."""
    c_code = "tr" if country == "tr" else "sy"
    rows = _query(expired=True, country=c_code, light=True)
    if city:
        rows = [r for r in rows if f"|{city}|" in r["cities"]]
    if edu:
        rows = [r for r in rows if r["education"] == edu]
    months = sorted({r["posted_at"][:7] for r in rows if r["posted_at"]})
    by_month = {m: Counter() for m in months}
    titles, cities, edus, exp = Counter(), Counter(), Counter(), Counter()
    for r in rows:
        if r["posted_at"]:
            by_month[r["posted_at"][:7]][r["field"]] += 1
        titles[soft_fold(r["title"]).split("(")[0].strip()] += 1
        valid_cities = tx.TR_CITIES + ["عدة ولايات في تركيا"] if c_code == "tr" else tx.CITIES + ["عدة محافظات"]
        for c in filter(None, r["cities"].split("|")):
            if c in valid_cities:
                cities[c] += 1
        edus[r["education"] or "unknown"] += 1
        exp["unknown" if r["experience"] is None else "0-2" if r["experience"] <= 2 else "3-4" if r["experience"] < 5 else "5+"] += 1
    field_cnt = Counter(r["field"] for r in rows)
    top_fields = [f for f, _ in field_cnt.most_common() if f != "other"][:8] or [f for f, _ in field_cnt.most_common(8)]
    trend, pace_day = {}, None
    if len(months) >= 2:
        prev_m, cur_m = months[-2], months[-1]
        cur_days = [int(r["posted_at"][8:10]) for r in rows if (r["posted_at"] or "").startswith(cur_m)]
        max_day = max(cur_days, default=31)
        if max_day < 28:
            # Compare same day-of-month window so a partial month doesn't show every field dropping.
            pace_day = max_day
            a = Counter(r["field"] for r in rows if (r["posted_at"] or "").startswith(prev_m) and int(r["posted_at"][8:10]) <= max_day)
            b = by_month[cur_m]
        else:
            a, b = by_month[prev_m], by_month[cur_m]
        trend = {f: b[f] - a[f] for f in top_fields}
    today = _today()
    open_now = [r for r in rows if r["status"] == "live" and (r["expires_on"] or "") >= today and (not r["deadline"] or r["deadline"] >= today)]
    open_ids = [r["id"] for r in open_now]
    remote_open = 0
    if open_ids:
        # Count remote live jobs without materializing the full JSON blob for all 6-month rows.
        for i in range(0, len(open_ids), 800):
            chunk = open_ids[i:i + 800]
            remote_open += con.execute(
                f"SELECT COUNT(*) FROM jobs WHERE id IN ({','.join('?' * len(chunk))}) AND data LIKE '%عن بعد%'",
                chunk,
            ).fetchone()[0]
    names = {soft_fold(r["title"]).split("(")[0].strip(): r["title"].split("(")[0].strip() for r in rows}
    return {
        "total": len(rows), "open_now": len(open_now), "remote_open": remote_open,
        "months": months, "pace_day": pace_day,
        "fields": [{"code": f, "label": tx.FIELD_LABEL.get(f, f), "series": [by_month[m][f] for m in months], "change": trend.get(f)}
                   for f in top_fields],
        "titles": [{"title": names[t], "count": n} for t, n in titles.most_common(15)],
        "cities": [{"city": c, "count": n} for c, n in cities.most_common()],
        "education": [{"code": e, "label": tx.EDU_LABEL.get(e, "مو مذكورة"), "count": n} for e, n in edus.most_common()],
        "experience": dict(exp),
    }


@app.post("/api/scam-check")
def scam_check(request: Request, body: dict = Body(...)):
    """Paste any job ad from WhatsApp/Facebook/Telegram and check for scam signals and repeated phone numbers."""
    if not _scam_limit.allow(_client_ip(request)):
        raise HTTPException(429, "كتير طلبات، جرّب بعد شوي")
    text = str(body.get("text") or "").strip()[:6000]
    if len(text) < 10:
        raise HTTPException(400, "الصق نص الإعلان كامل لنفحصه")
    res = spam.analyze_ad(text)
    phones = tx.phones(text)
    phone_hits = []
    for p in phones[:5]:
        rows = con.execute("SELECT cities FROM jobs WHERE data LIKE ?", (f'%"{p}"%',)).fetchall()
        cities = {c for r in rows for c in filter(None, r["cities"].split("|"))}
        if len(rows) >= 12 and len(cities) >= 4:
            res["score"] += 2
            res["reasons"].append(f"الرقم {p} تكرر في {len(rows)} إعلان عبر {len(cities)} مدن مختلفة (احتمال سمسار أو إعلان وهمي)")
        phone_hits.append({"phone": p, "ads": len(rows), "cities": len(cities)})
    res["verdict"] = "danger" if res["score"] >= spam.THRESHOLD else ("caution" if res["score"] > 0 else "safe")
    res["phones"] = phone_hits
    return res


# ---------------------------------------------------------------- one page per city and trade, for search engines
@_cached_answer(ttl=900, size=2)
def _place_jobs(country: str) -> list[dict]:
    return city_pages.job_rows(_query(country=country, light=True), _title_roles)


@_cached_answer(ttl=900, size=40)
def _place_html(place: str | None, role: str | None, base: str) -> str | None:
    if place is None:
        return city_pages.render_all({"sy": _place_jobs("sy"), "tr": _place_jobs("tr")}, base)
    known = city_pages.place_of(place)
    return city_pages.render(place, role, _place_jobs(known[0]), base) if known else None


@app.api_route("/jobs", methods=["GET", "HEAD"], response_class=HTMLResponse)
@app.api_route("/jobs/{place}", methods=["GET", "HEAD"], response_class=HTMLResponse)
@app.api_route("/jobs/{place}/{role}", methods=["GET", "HEAD"], response_class=HTMLResponse)
def place_page(request: Request, place: str | None = None, role: str | None = None):
    """«وظائف في حلب», «وظائف محاسبين في حلب»: app/city_pages.py."""
    page = _place_html(place, role, seo.public_base(str(request.base_url)))
    if page is None:
        return HTMLResponse((config.FRONTEND_DIR / "404.html").read_text(encoding="utf-8"), status_code=404)
    if request.method == "GET" and not _is_bot(request):
        db.count_event(con, "view", "place")
        con.commit()
    return HTMLResponse(page, headers={"Cache-Control": "public, max-age=600"})


@app.get("/sitemap.xml")
def sitemap(request: Request):
    from fastapi.responses import Response
    places = ["/jobs", *(p for slug, (cc, _) in city_pages.COUNTRIES.items() for p in city_pages.paths(_place_jobs(cc), slug))]
    xml = seo.sitemap_xml(con, seo.public_base(str(request.base_url)), places)
    return Response(xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/.well-known/assetlinks.json")
def assetlinks():
    """Android App Links: proves the app is ours so /j/<id> links open it directly. 404 until a key is configured."""
    out = []
    if config.APP_SHA256:
        out.append({"relation": ["delegate_permission/common.handle_all_urls"],
                    "target": {"namespace": "android_app", "package_name": config.APP_ANDROID_PACKAGE,
                               "sha256_cert_fingerprints": config.APP_SHA256}})
    if config.TWA_PACKAGE and config.TWA_SHA256:
        out.append({"relation": ["delegate_permission/common.handle_all_urls"],
                    "target": {"namespace": "android_app", "package_name": config.TWA_PACKAGE,
                               "sha256_cert_fingerprints": config.TWA_SHA256}})
    if not out:
        raise HTTPException(404)
    return out


@app.get("/.well-known/apple-app-site-association")
@app.get("/apple-app-site-association")
def apple_app_site_association():
    """iOS Universal Links for /j/<id>. 404 until APP_IOS_TEAM_ID is set."""
    if not config.APP_IOS_TEAM_ID:
        raise HTTPException(404)
    app_id = f"{config.APP_IOS_TEAM_ID}.{config.APP_IOS_BUNDLE}"
    return JSONResponse({"applinks": {"details": [{"appIDs": [app_id], "components": [{"/": "/j/*"}]}]}})


@app.get("/j/{job_id}/card.png")
def job_card_image(job_id: int, request: Request):
    """The preview picture for a shared job (WhatsApp, Telegram, Facebook)."""
    from . import share_card
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not _is_public(row):
        raise HTTPException(404)
    host = seo.public_base(str(request.base_url)).split("://", 1)[-1]
    png = share_card.render(db.row_to_dict(con, row), host)
    if png is None:  # no Arabic text shaping on this machine: the plain logo is better than broken letters
        return RedirectResponse("/icons/icon-512.png", status_code=302)
    return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/robots.txt")
def robots(request: Request):
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(seo.robots_txt(seo.public_base(str(request.base_url))))


@app.get("/j/{job_id}", response_class=HTMLResponse)
def job_page(job_id: int, request: Request):
    """Shareable single-job page with Open Graph tags so WhatsApp/Telegram previews show the real title and city."""
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not _is_public(row):  # an old shared link: say so in words, with the open jobs one tap away
        return HTMLResponse((config.FRONTEND_DIR / "404.html").read_text(encoding="utf-8"), status_code=404)
    j = db.row_to_dict(con, row)
    if not _is_bot(request):
        db.count_event(con, "view", "job")
        con.commit()
    e = html.escape
    cities = "، ".join(j.get("cities") or []) or ("تركيا (عام)" if j.get("country") == "tr" else "سوريا (عام)")
    edu = tx.EDU_LABEL.get(j.get("education") or "", "غير مشترط / غير مذكور")
    emp_raw = (j.get("employer") or "").strip()
    emp = emp_raw if emp_raw not in db._PLACEHOLDER_EMP else ("جهة حكومية رسمية" if j.get("official") else "")
    posted_day = str(j.get("posted_at") or "")[:10]
    exp_day = str(j.get("deadline") or j.get("expires_on") or "")[:10]
    desc_parts = [emp or None, cities, f"النشر: {posted_day}" if posted_day else None,
                  f"الانتهاء: {exp_day}" if exp_day else None, f"المؤهل: {edu}",
                  f"الراتب: {j['salary']}" if j.get("salary") else None]
    desc = " · ".join(p for p in desc_parts if p)
    og_desc = (f"{desc} — {j['summary']}" if j.get("summary") else desc)[:260]
    share_url = f"{seo.public_base(str(request.base_url))}/j/{job_id}"
    job_ld = seo.ld_script(seo.job_posting(j, share_url, emp, j.get("cities") or [], edu))
    robots_meta = "" if seo.is_open(j) else '<meta name="robots" content="noindex">'

    ad_lines = [
        f"📢 فرصة عمل: {j['title']}",
    ]
    if emp:
        ad_lines.append(f"🏢 الجهة: {emp}")
    ad_lines.extend([
        f"📍 المدينة: {cities}",
        f"🎓 المؤهل العلمي: {edu}",
    ])
    if j.get("specialty"):
        ad_lines.append(f"🎯 التخصص: {j['specialty']}")
    if j.get("salary"):
        ad_lines.append(f"💰 الراتب / الأجر: {j['salary']}")
    if j.get("shift"):
        ad_lines.append(f"🕒 الدوام: {j['shift']}")
    if posted_day:
        ad_lines.append(f"🗓️ تاريخ النشر: {posted_day}")
    if exp_day:
        ad_lines.append(f"📅 تاريخ الانتهاء: {exp_day}")
    if j.get("summary"):
        ad_lines.append(f"\n📝 وصف وتفاصيل العمل:\n{j['summary']}")
    if j.get("tasks"):
        ad_lines.append("\n📌 المهام والمسؤوليات:\n" + "\n".join(f"• {t}" for t in (j.get("tasks") or [])[:5]))
    if j.get("skills"):
        ad_lines.append("\n✅ الشروط والمهارات:\n" + "\n".join(f"• {s}" for s in (j.get("skills") or [])[:5]))

    has_direct_link = bool(j.get("apply_url") and not j["apply_url"].lower().startswith("https://wa.me/"))
    apply_lines = []
    if j.get("email"):
        apply_lines.append(f"✉️ للتقديم (إرسال السيرة الذاتية CV عبر البريد الإلكتروني): {j['email']}")
    if has_direct_link:
        apply_lines.append(f"🔗 رابط التقديم المباشر: {j['apply_url']}")
    if j.get("phones"):
        apply_lines.append(f"📞 للتواصل والتقديم (هاتف / واتساب): {j['phones'][0]}")
    if apply_lines:
        ad_lines.append("\n" + "\n".join(apply_lines))

    share_text = "\n".join(ad_lines)
    primary_link = j["apply_url"] if has_direct_link else share_url
    wa_share = "https://wa.me/?text=" + quote(share_text)
    tg_share = f"https://t.me/share/url?url={quote(primary_link)}&text={quote(share_text)}"

    org_ar = f"لدى {emp}" if emp else "لديكم"
    wa_pitch_raw = (
        f"السلام عليكم ورحمة الله وبركاته،\n"
        f"أتواصل معكم للتقديم على شاغر «{j.get('title', '')}» {org_ar} ({cities}) المنشور عبر منصة {config.SITE_NAME}.\n"
        f"أرفق لكم السيرة الذاتية للتفضل بالاطلاع، ويسعدني تواصلكم لتحديد موعد مقابلة. شكراً لكم."
    )
    wa_text = quote(wa_pitch_raw)
    email_subj_ar = f"التقدم لشاغر: {j.get('title', '')} — {cities}"
    email_body_ar = (
        f"السادة في قسم الموارد البشرية {org_ar} المحترمين،\n"
        f"تحية طيبة وبعد،\n\n"
        f"أود التقدم بطلبي لشغل شاغر «{j.get('title', '')}» في {cities}.\n"
        f"أرفق لكم سيرتي الذاتية المحدثة للاطلاع على مؤهلاتي وخبراتي العملية، وأتطلع لفرصة إجراء مقابلة عمل.\n\n"
        f"مع خالص التقدير والاحترام،"
    )
    mailto_prefilled = (
        f"mailto:{quote(j['email'])}?subject={quote(email_subj_ar)}&body={quote(email_body_ar)}"
        if j.get("email") else ""
    )
    btns = []
    for p in (j.get("phones") or [])[:1]:
        if p.startswith("09"):
            btns.append(f'<a class="wa" target="_blank" rel="noopener" href="https://wa.me/963{p[1:]}?text={wa_text}">راسل واتساب ({e(p)})</a>')
        elif j.get("country") == "tr" and p.startswith("05"):
            btns.append(f'<a class="wa" target="_blank" rel="noopener" href="https://wa.me/90{p[1:]}?text={wa_text}">راسل واتساب ({e(p)})</a>')
        btns.append(f'<a class="call" href="tel:{e(p)}">اتصل {e(p)}</a>')
    if j.get("email"):
        btns.append(f'<a class="btn primary" href="{e(mailto_prefilled)}">إرسال CV بالإيميل ({e(j["email"])})</a>')
    if has_direct_link:
        btns.append(f'<a class="btn primary" target="_blank" rel="noopener" href="{e(j["apply_url"])}">قدّم عالوظيفة</a>')
    btns.append(f'<a class="btn ghost" href="/cv.html?job={job_id}"><i data-ico="file-text" data-ico-cls="ico-sm"></i><span>جهّز سيرة ذاتية إلها</span></a>')
    summary_html = f'<h3>نبذة ووصف الشاغر</h3><p style="line-height:1.7">{e(j["summary"])}</p>' if j.get("summary") else ""
    tasks_html = ("<h3>المهام</h3><ul>" + "".join(f"<li>{e(t)}</li>" for t in j.get("tasks") or []) + "</ul>") if j.get("tasks") else ""
    skills_html = ("<h3>المهارات المطلوبة</h3><ul>" + "".join(f"<li>{e(s)}</li>" for s in j.get("skills") or []) + "</ul>") if j.get("skills") else ""
    places_html = ("<h3>قدّم حسب محافظتك</h3><ul class=\"places\">" + "".join(
        f'<li><a target="_blank" rel="noopener" href="{e(p["url"])}">{e(p["place"])}</a>'
        + (f' <span>المطلوب: {p["count"]}</span>' if p["count"] else "") + f' <small dir="ltr">{e(p["code"])}</small></li>'
        for p in j.get("places") or []) + "</ul>") if len(j.get("places") or []) > 1 else ""
    official_srcs = [s for s in (j.get("sources") or []) if s.get("official_public")]
    srcs_html = " · ".join(f'<a target="_blank" rel="noopener" href="{e(s["post_url"])}">{e(s["label"])}</a>' for s in official_srcs)
    src_note_html = f'<p class="note" style="color:var(--muted)">المصدر: {srcs_html}</p>' if srcs_html else ""
    trust_map = {
        "gov": '<span class="trust-pill gov"><i data-ico="shield-check" data-ico-cls="ico-sm"></i><span>جهة حكومية رسمية موثّقة</span></span>',
        "ngo": '<span class="trust-pill ngo"><i data-ico="shield-check" data-ico-cls="ico-sm"></i><span>منظمة دولية / إنسانية موثّقة</span></span>',
        "verified_employer": '<span class="trust-pill verified"><i data-ico="badge-check" data-ico-cls="ico-sm"></i><span>صاحب عمل موثّق على لقيت</span></span>',
    }
    trust_badge_html = trust_map.get(j.get("trust_tier") or "", "")
    pitch_default = email_body_ar if j.get("email") else wa_pitch_raw
    # Once the app is on Google Play, phones without it are invited to install it (phones with it never see this
    # page: the link opens the app directly).
    app_banner = (f'<a class="app-banner" href="{e(config.APP_PLAY_URL)}" rel="noopener">'
                  '<b>تطبيق لقيت</b><span>تنبيهات بالوظائف الجديدة على قد شهادتك · نزّله مجاناً</span></a>'
                  if config.APP_PLAY_URL else "")
    return HTMLResponse(f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{e(j['title'])} · {e(config.SITE_NAME)}</title>
<meta name="description" content="{e(og_desc)}">
<meta name="theme-color" content="#0B1C16">
<meta property="og:type" content="website">
<meta property="og:title" content="{e(j['title'])} — {e(cities)}">
<meta property="og:description" content="{e(og_desc)}">
<meta property="og:url" content="{e(share_url)}">
<meta property="og:image" content="{e(share_url)}/card.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{e(j['title'])}">
<link rel="canonical" href="{e(share_url)}">
{robots_meta}
<meta name="twitter:card" content="summary_large_image">
{job_ld}
<link rel="icon" href="/icons/icon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Alexandria:wght@700;800&family=IBM+Plex+Sans+Arabic:wght@400;700&display=swap">
<link rel="stylesheet" href="/app.css?v=76"><link rel="stylesheet" href="/page.css?v=76">
<script src="/ui.js?v=70"></script>
<style>.app-banner{{display:flex;flex-direction:column;gap:2px;padding:10px 16px;background:var(--accent-soft);border-bottom:1px solid var(--line);color:var(--ink);text-decoration:none;font-size:.9rem}}.app-banner b{{color:var(--accent)}}</style>
</head><body>
{app_banner}
{city_pages.nav()}
<section class="hero slim"><div class="inner">
  <div class="eyebrow"><a class="link" href="/?view=jobs"><i data-ico="arrow-left" data-ico-cls="ico-sm"></i><span>كل الوظائف على {e(config.SITE_NAME)}</span></a>{trust_badge_html}</div>
  <h1>{e(j['title'])}</h1>
  <p class="sub">{e(desc)}</p>
</div></section>
<main class="inner page">
  <div class="box">
    <div class="badges">
      <span class="b">الشهادة: {e(edu)}</span>
      <span class="b">المدينة: {e(cities)}</span>
      {f'<span class="b">الجهة: {e(emp)}</span>' if emp else ''}
      {f'<span class="b">الراتب: {e(j["salary"])}</span>' if j.get("salary") else ''}
      {f'<span class="b">الدوام: {e(j["shift"])}</span>' if j.get("shift") else ''}
      {''.join(f'<span class="b">{e(t)}</span>' for t in (j.get("tags") or []) if t not in db._PLACEHOLDER_EMP)}
    </div>
    {places_html}{summary_html}{tasks_html}{skills_html}
    <div class="row" style="margin-top:8px">{''.join(btns)}</div>
    <div class="tpl-box" style="margin-top:16px">
      <div class="tpl-head">
        <span class="tpl-title"><i data-ico="message-square" data-ico-cls="ico-sm"></i><span>مُولّد رسالة التقديم الجاهزة لهذا الشاغر:</span></span>
      </div>
      <div class="tpl-subject-row">
        <span class="tpl-subject-lbl">عنوان الإيميل (Subject):</span>
        <input id="pitchSubjectText" type="text" class="tpl-subject-input" dir="rtl" aria-label="عنوان الإيميل" value="{e(email_subj_ar)}">
        <button type="button" class="btn ghost tpl-copy-subj-btn" onclick="navigator.clipboard.writeText(document.getElementById('pitchSubjectText').value).then(()=>this.textContent='تم نسخ العنوان')">نسخ العنوان</button>
      </div>
      <textarea id="pitchBodyText" class="tpl-textarea" dir="rtl" aria-label="نص رسالة التقديم">{e(pitch_default)}</textarea>
      <div class="tpl-actions">
        <button type="button" class="btn primary" onclick="navigator.clipboard.writeText(document.getElementById('pitchBodyText').value).then(()=>this.textContent='تم نسخ نص الرسالة')"><i data-ico="copy" data-ico-cls="ico-sm"></i><span>نسخ نص رسالة التقديم</span></button>
      </div>
    </div>
    <div class="share-box" style="margin-top:16px">
      <div class="share-box-title"><i data-ico="share" data-ico-cls="ico-sm"></i><span>مشاركة ونسخ الإعلان مع الوصف وطريقة التقديم:</span></div>
      <textarea id="shareAdText" class="share-preview" dir="rtl" aria-label="نص الإعلان للمشاركة">{e(share_text)}</textarea>
      <div class="share-actions">
        <button type="button" class="btn primary" onclick="navigator.clipboard.writeText(document.getElementById('shareAdText').value).then(()=>this.textContent='تم نسخ الإعلان مع الوصف')"><i data-ico="copy" data-ico-cls="ico-sm"></i><span>نسخ الإعلان مع الوصف</span></button>
        <button type="button" class="btn ghost" data-copy="{e(primary_link)}" onclick="navigator.clipboard.writeText(this.dataset.copy).then(()=>this.textContent='تم نسخ الرابط')"><i data-ico="link" data-ico-cls="ico-sm"></i><span>نسخ الرابط فقط</span></button>
        <a class="btn ghost" target="_blank" rel="noopener" href="{wa_share}"><i data-ico="whatsapp" data-ico-cls="ico-sm"></i><span>مشاركة عبر واتساب</span></a>
        <a class="btn ghost" target="_blank" rel="noopener" href="{tg_share}"><i data-ico="send" data-ico-cls="ico-sm"></i><span>مشاركة عبر تيليجرام</span></a>
      </div>
    </div>
    {src_note_html}
  </div>
  {city_pages.links_for_job(j)}
</main></body></html>""")


_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}


@app.middleware("http")
async def _cache_headers(request, call_next):
    """Ensure shell assets always revalidate and API responses are never HTTP-cached."""
    resp = await call_next(request)
    for k, v in _SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    p = request.url.path
    if p.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    elif p.startswith(("/app/canvaskit/", "/app/assets/", "/app/icons/")):
        pass  # the web app's engine and fonts: cached for a week (set by app_web)
    elif p == "/" or p.endswith((".html", ".js", ".css", ".webmanifest")):
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


# ------------------------------------------------------------------ mobile app API (/api/v1)
from . import api_v1  # noqa: E402

app.include_router(api_v1.router)
app.add_exception_handler(_accounts.AccountError, api_v1.account_error_handler)


@app.get("/api/admin/users")
def admin_users(x_admin_token: str | None = Header(None)):
    """App accounts in numbers only (no names, no emails): how many, verified, by education, city and gender."""
    _admin(x_admin_token)
    return _accounts.aggregate_stats(con)


# ---------------------------------------------------------------- the app on the web (iPhone / browsers) at /app
# Files are sent already compressed (webapp/*.br / *.gz, made by tools/build_webapp.sh) instead of being gzipped
# on every request by a slow free server, and the big ones (engine, fonts) are cached by the phone for a week.
_APP_LONG_CACHE = ("canvaskit/", "assets/", "icons/")
_APP_TYPES = {".wasm": "application/wasm", ".js": "text/javascript", ".json": "application/json", ".html": "text/html",
              ".ttf": "font/ttf", ".otf": "font/otf", ".png": "image/png"}


@app.get("/app", include_in_schema=False)
def app_web_root():
    return RedirectResponse("/app/", status_code=301)


@app.api_route("/app/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def app_web(path: str, request: Request):
    base = config.APP_WEB_DIR.resolve()
    f = (base / (path or "index.html")).resolve()
    if base not in f.parents or not base.is_dir():
        raise HTTPException(404)
    if f.is_dir():
        f = f / "index.html"
    if not f.is_file() or f.suffix in (".br", ".gz"):
        raise HTTPException(404)
    headers = {"Vary": "Accept-Encoding",
               "Cache-Control": "public, max-age=604800" if path.startswith(_APP_LONG_CACHE) else "no-cache"}
    send, accept = f, request.headers.get("accept-encoding", "")
    for enc, ext in (("br", ".br"), ("gzip", ".gz")):
        packed = f.with_name(f.name + ext)
        if enc in accept and packed.is_file():
            send, headers["Content-Encoding"] = packed, enc
            break
    st = send.stat()
    etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
    headers["ETag"] = etag
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return FileResponse(send, media_type=_APP_TYPES.get(f.suffix, "application/octet-stream"), headers=headers)


# ---------------------------------------------------------------- the home page, with its numbers already inside
# The page used to arrive empty and then ask for /api/meta, /api/stats and the newest jobs: on a slow phone or a
# slow free server that meant seconds of «…». Now the same answers travel inside the page (a JSON block the script
# reads), so the counters start counting and the newest jobs show at first paint.
_index_cache: dict[str, tuple[float, str]] = {}


def _index_template() -> str:
    path = config.FRONTEND_DIR / "index.html"
    mtime = path.stat().st_mtime
    hit = _index_cache.get("index")
    if not hit or hit[0] != mtime:
        hit = _index_cache["index"] = (mtime, path.read_text(encoding="utf-8"))
    return hit[1]


def varied_latest(rows: list[dict], n: int = 8, per: int = 2) -> list[dict]:
    """The newest ads, but not eight from one employer in a row (a ministry often posts a batch at once): at most
    `per` from each employer (or source when there is none) first, then the rest in order. Same rule as app.js."""
    seen: Counter = Counter()
    pick, rest = [], []
    for r in rows:
        k = (r.get("employer") or r.get("source") or str(r.get("id"))).strip()
        if seen[k] < per and len(pick) < n:
            pick.append(r)
            seen[k] += 1
        else:
            rest.append(r)
    return (pick + rest)[:n]


def _boot_payload() -> dict:
    latest = jobs(country="sy", sort="recent", limit=30)
    return {
        "v": 1,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "meta": meta(),
        "stats": stats(),
        "latest": {"sy": {"jobs": varied_latest(latest["jobs"]), "popular": latest["facets"]["popular"]}},
        "sources": sum(1 for s in sources()["sources"] if s.get("open")),
    }


def _boot_script() -> str:
    data = json.dumps(_boot_payload(), ensure_ascii=False, separators=(",", ":"))
    # Safe inside <script>: no «</script>» and no line separators that end a JS string
    data = data.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return f'<script type="application/json" id="laqeetBoot">{data}</script>'


_boot_state: dict = {"key": None, "t": 0.0, "script": ""}
_boot_lock = threading.Lock()
_boot_busy = threading.Event()


def _refresh_boot() -> None:
    try:
        key = (_jobs_version(), _today())
        script = _boot_script()
        with _boot_lock:
            _boot_state.update(key=key, t=time.monotonic(), script=script)
    except Exception:
        log.exception("home: boot data failed")
    finally:
        _boot_busy.clear()


def _home_boot_script() -> str:
    """The data block for the page, never making the page wait for it: when the jobs changed, the last block goes
    out now (numbers a few minutes old at most) and a fresh one is built in the background for the next visitor."""
    key = (_jobs_version(), _today())
    with _boot_lock:
        cur = dict(_boot_state)
        if cur["key"] == key and time.monotonic() - cur["t"] < 120:
            return cur["script"]
        start = not _boot_busy.is_set()
        if start:
            _boot_busy.set()
    if start:
        th = threading.Thread(target=_refresh_boot, daemon=True, name="home-boot")
        th.start()
        if not cur["script"]:
            th.join(0.6)  # the very first page after a start: worth a short wait
            with _boot_lock:
                return _boot_state["script"]
    return cur["script"]


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def home_page():
    page = _index_template()
    if script := _home_boot_script():
        page = page.replace("</body>", script + "\n</body>", 1)
    return HTMLResponse(page)


class _Site(StaticFiles):
    """The pages also open without «.html» (/cv, /employer), as people type and share them; anything else unknown gets
    404.html, except under /api/, where programs expect JSON."""

    def lookup_path(self, path: str):
        full, stat = super().lookup_path(path)
        if stat is None and path and "." not in path and "/" not in path:
            return super().lookup_path(f"{path}.html")
        return full, stat

    async def get_response(self, path: str, scope):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        return await super().get_response(path, scope)


app.mount("/", _Site(directory=config.FRONTEND_DIR, html=True), name="site")
