"""The collector: read the four channels, turn posts into jobs, store them. Run every 15–30 minutes.

    python -m app.collect                 # read new posts from Telegram (and new ministry PDFs)
    python -m app.collect --offline       # rebuild from saved posts in data/raw and PDFs in data/pdfs
    python -m app.collect --reprocess     # re-run extraction on every stored post (after an extractor fix)
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from . import polite

from . import config, db, direct_apply as da, llm
from . import taxonomy as tx
from .classify import classify as computer_subfield
from .download import download_pdf, resolve_drive_id
from .extract import extract
from .models import Job
from .sources import moad_announcement
from .sources.ingo_ats import fetch_all_ingo_ats_jobs
from .sources.moad_pdf import Card, fix_lost_tails, parse_pdf
from .sources.reliefweb import fetch_reliefweb_jobs
from .sources.turkey_portals import fetch_all_tr_portal_jobs
from .sources.baaeed import fetch_baaeed
from .sources.remote_jobs import fetch_remote_jobs
from .sources.company_ats import fetch_company_ats_jobs
from .sources import jooble
from .sources.jobrona import fetch_jobrona_jobs

from .sources.web_portals import fetch_all_web_portal_jobs
from .sources.telegram import USER_AGENT, MTProtoReader, Post, parse_page

log = logging.getLogger("collect")
# Jobs from APIs whose terms say to use the job link exactly as given (these boards also block link checkers)
LINK_AS_GIVEN = frozenset({"jooble", "himalayas", "jobicy", "weworkremotely", "workingnomads", "remotive", "rwfa", "baaeed", "jobrona"})


class PoliteClient(polite.Client):
    """An httpx client that waits at least REQUEST_GAP seconds between requests."""

    def __init__(self, **kw):
        super().__init__(headers={"User-Agent": USER_AGENT}, timeout=httpx.Timeout(15.0, connect=6.0), **kw)
        self._last = 0.0

    def send(self, request, **kw):
        wait = config.REQUEST_GAP - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        try:
            return super().send(request, **kw)
        finally:
            self._last = time.monotonic()


# ------------------------------------------------------------------ ministry
_PDF_NAME = re.compile(r"hiring[\w-]+")


def card_to_job(card: Card, ann: moad_announcement.Announcement) -> Job:
    edu = card.education or tx.MOAD_GRADE_EDU.get(card.grade or "")
    cities = card.governorates or tx.cities_from_text(ann.governorates_text)
    job = Job(
        title=fix_lost_tails(card.title), source="moad", post_url=ann.post_url, posted_at=ann.posted_at, employer=ann.entity,
        cities=cities, education=edu, education_from="grade" if card.grade else ("stated" if edu else "unknown"),
        grade=card.grade, specialty=" / ".join(x for x in (card.general, card.precise) if x) or None,
        experience=card.experience, age_min=card.age_min, age_max=card.age_max, deadline=ann.deadline,
        kind="formal", apply_url=ann.apply_url, details_url=ann.hiring_url, official=True,
        country="sy", sector="gov", apply_types=tx.infer_apply_types(ann.apply_url, [], False, None),
        tasks=card.tasks[:6], skills=card.skills[:6],
    )
    job.field = tx.field_from_text(card.title, f"{card.general} {card.precise}")
    sub = computer_subfield(card.title, f"{card.general} {card.precise}")
    if sub or job.field == "computer":
        job.field, job.subfield = "computer", sub or "DT"
    job.confidence = 0.9 if card.grade and cities else 0.6
    return job


def portal_job(ann: moad_announcement.Announcement) -> Job:
    """The newer announcements link to the ministry's jobs portal or a direct gov form instead of a PDF."""
    apply_target = ann.apply_url or ann.hiring_url
    details_target = ann.hiring_url or ann.apply_url
    return Job(title=f"شواغر متعددة لدى {ann.entity}", source="moad", post_url=ann.post_url, posted_at=ann.posted_at,
               employer=ann.entity, cities=tx.cities_from_text(ann.governorates_text or ann.text), deadline=ann.deadline,
               kind="formal", apply_url=apply_target, details_url=details_target, official=True,
               country="sy", sector="gov", apply_types=tx.infer_apply_types(apply_target, [], False, None), confidence=0.7)


def ministry_jobs(post: Post, client: httpx.Client | None, con) -> list[Job]:
    ann = moad_announcement.parse(post)
    if not ann:
        return []
    name = _PDF_NAME.search(ann.hiring_url or "")
    if "moad.gov.sy" in (ann.hiring_url or "") or not name:
        if ann.apply_url or ann.hiring_url:
            return [portal_job(ann)]
        return []
    path = config.PDF_DIR / f"{name.group(0)}.pdf"
    if not path.exists():
        if client is None:
            return []
        try:
            drive = resolve_drive_id(ann.hiring_url, client)
            if not drive:
                raise ValueError("no Drive id behind " + ann.hiring_url)
            download_pdf(drive, path, client)
        except Exception as e:  # a broken link must not stop the run
            log.warning("PDF %s: %s", ann.hiring_url, e)
            con.execute("INSERT OR REPLACE INTO pdfs VALUES (?,?,?,?)", (name.group(0), f"error: {e}", 0, db.now()))
            return []
    cache = config.PDF_DIR / f"{name.group(0)}.cards.json"
    if cache.exists():
        cards = [Card(**c) for c in json.loads(cache.read_text())]
    else:
        cards = parse_pdf(str(path))
        cache.write_text(json.dumps([c.to_dict() for c in cards], ensure_ascii=False))
    con.execute("INSERT OR REPLACE INTO pdfs VALUES (?,?,?,?)", (name.group(0), "ok", len(cards), db.now()))
    return [card_to_job(c, ann) for c in cards if c.title]


# ------------------------------------------------------------------ channels
def post_jobs(post: Post, client, con) -> list[Job]:
    ch = config.CHANNELS.get(post.channel)
    if not ch:
        return []
    if ch["source"] == "moad":
        return ministry_jobs(post, client, con)
    jobs = extract(post.text, ch["source"], post.url, post.date, ch["kind"], post.links,
                   country=ch.get("country"), sector=ch.get("sector"))
    if ch.get("names_country") and not re.search(r"ترك[يى]|t[uü]rki?ye|turkey", post.text, re.I) and not tx.tr_cities_from_text(post.text):
        return []  # a channel for «outside Syria»: Beirut or the Gulf is not Turkey
    for j in jobs:
        if len(j.title.split()) > 14 or len(j.title) > 95:
            j.confidence = min(j.confidence, 0.4)  # reads like a sentence: a person checks it before it shows
    if any(j.spam for j in jobs):
        return [j for j in jobs if not j.spam]
    # Optional: when ANTHROPIC_API_KEY is set, posts the rules were unsure about get a second reading by the AI.
    return llm.improve(con, post.text, jobs, source=ch["source"], post_url=post.url, posted_at=post.date,
                       default_kind=ch["kind"], links=post.links, country=ch.get("country"), sector=ch.get("sector"))


def store_post(
    con,
    post: Post,
    client,
    skip_expired: bool = True,
    resolve_client: httpx.Client | None = None,
    resolve_cache: dict | None = None,
) -> int:
    since = (datetime.now(timezone.utc) - timedelta(days=config.HISTORY_DAYS)).date().isoformat()
    today = date.today().isoformat()
    if post.date and post.date[:10] < since:
        return 0
    jobs = post_jobs(post, client, con)
    if skip_expired:
        jobs = [j for j in jobs if db.expires_on(j) >= today]
    # Strict direct-apply gate: unwrap wrapper portals/shorteners and keep ONLY jobs with a verified form, site, email, or phone
    resolver = resolve_client if resolve_client is not None else client
    jobs = [j for j in jobs if da.resolve_job_apply(j, client=resolver, cache=resolve_cache)]
    for j in jobs:
        u_low = (j.apply_url or "").lower()
        if j.country == "sy" and (".gov.sy" in u_low or "moi-sy.com" in u_low):
            j.official = True
            j.sector = "gov"
    con.execute("INSERT OR REPLACE INTO posts (channel, id, date, text, links, jobs) VALUES (?,?,?,?,?,?)",
                (post.channel, post.id, post.date, post.text, json.dumps(post.links), len(jobs)))
    new = 0
    for job in jobs:
        _, is_new = db.upsert(con, job)
        new += is_new
    return new


def read_channel(channel: str, client: httpx.Client, stop_id: int, since: str, max_pages: int = 20,
                 mtproto_reader: MTProtoReader | None = None):
    """Posts newer than stop_id (or posted after `since`), newest first.

    Falls back to MTProto (Telethon) on page 0 when Telegram web preview `t.me/s/` is disabled.
    """
    before = None
    for page_idx in range(max_pages):
        url = f"https://t.me/s/{channel}" + (f"?before={before}" if before else "")
        page = parse_page(client.get(url).text, channel)
        if not page:
            if page_idx == 0 and mtproto_reader is not None:
                yield from mtproto_reader.iter_channel(
                    channel,
                    stop_id=stop_id,
                    since_iso=since,
                    limit=80 if max_pages <= 5 else 400,
                )
            return
        for post in sorted(page, key=lambda p: -p.id):
            if post.id <= stop_id or (post.date and post.date[:10] < since):
                return
            yield post
        oldest = min(p.id for p in page)
        if before is not None and oldest >= before:
            return
        before = oldest


# One collection in steps, each its own short process on the free server (api._collect_apart): what a step used goes
# back to the system when it ends.
PARTS = ("channels", "jooble", "reliefweb", "ingo_ats", "web_portals:1/4", "web_portals:2/4", "web_portals:3/4", "web_portals:4/4",
         "turkey_portals", "remote_jobs", "company_ats", "jobrona", "finish")


def collect(offline: bool = False, quick: bool = False, verify_limit: int | None = None,
            part: str | None = None, started: str | None = None) -> dict:
    """`part`: only this step of PARTS. `started`: when the whole collection began, for the last step's cleaning."""
    if part and part not in PARTS:
        raise ValueError(f"unknown part {part!r}")
    group, _, piece = (part or "").partition(":")
    piece = tuple(int(x) for x in piece.split("/")) if piece else (1, 1)
    con = db.connect()
    started = started or db.now()
    since = (datetime.now(timezone.utc) - timedelta(days=config.HISTORY_DAYS)).date().isoformat()
    stats = {}
    client = None if offline else PoliteClient()
    mtproto_reader = None if offline or group not in ("", "channels") else MTProtoReader()
    resolve_client = (
        None
        if offline
        else polite.Client(timeout=httpx.Timeout(12.0, connect=6.0), follow_redirects=True)
    )
    cache_file = os.getenv("RESOLVE_CACHE_FILE")  # the daily GitHub run starts from the seed: bring yesterday's links
    if cache_file and not offline and os.path.exists(cache_file):
        log.info("resolve cache file: %d links", db.import_resolve_cache(con, cache_file))
    resolve_cache: dict = {} if offline else db.load_resolve_cache(con)
    remembered = set(resolve_cache)
    max_pages = 4 if quick else 20
    try:
        for channel in config.CHANNELS if group in ("", "channels") else ():
            new = posts = 0
            if offline:
                path = config.ROOT / "data" / "raw" / f"{channel}.json"
                feed = [Post(**p) for p in json.loads(path.read_text())] if path.exists() else []
            else:
                stop = int(db.get_meta(con, f"last:{channel}", 0))
                err = None
                try:
                    feed = list(read_channel(channel, client, stop, since, max_pages=max_pages, mtproto_reader=mtproto_reader))
                except httpx.HTTPError as e:
                    log.warning("%s: %s", channel, e)
                    feed, err = [], f"{type(e).__name__}: {e}"
                db.record_health(con, channel, "telegram", len(feed), err)
            for post in sorted(feed, key=lambda p: p.id):  # oldest first, so first_seen follows posting order
                posts += 1
                new += store_post(con, post, client, resolve_client=resolve_client, resolve_cache=resolve_cache)
                db.set_meta(con, f"last:{channel}", max(post.id, int(db.get_meta(con, f"last:{channel}", 0))))
                con.commit()
            stats[channel] = {"posts": posts, "new_jobs": new}
            log.info("%s: %d posts, %d new jobs", channel, posts, new)
        db.set_meta(con, "updated_at", db.now())
        con.commit()
        if not offline:
            today = date.today().isoformat()
            moad_read = json.loads(db.get_meta(con, "moad_read") or "{}")
            for key, fn in (
                ("jooble", lambda c, cache=None: jooble.fetch_jooble_jobs(c, pages=1 if quick else 2)),
                ("reliefweb", fetch_reliefweb_jobs),
                ("ingo_ats", lambda c, cache=None: fetch_all_ingo_ats_jobs(c, cache=cache, quick=quick)),
                ("web_portals", lambda c, cache=None: fetch_all_web_portal_jobs(
                    c, cache=cache, quick=quick, piece=piece, moad_read=moad_read,
                    stored={r[0] for r in con.execute("SELECT post_url FROM job_sources WHERE source IN ('tawzeefportal', 'moad_portal', 'sy_jobsintr')")})),
                ("turkey_portals", lambda c, cache=None: fetch_all_tr_portal_jobs(c, cache=cache, max_pages=2 if quick else 14, quick=quick)),
                ("remote_jobs", lambda c, cache=None: fetch_remote_jobs(c, quick=quick) + fetch_baaeed(c, quick=quick)),
                ("company_ats", lambda c, cache=None: fetch_company_ats_jobs(c)),
                ("jobrona", lambda c, cache=None: fetch_jobrona_jobs(c, quick=quick)),
            ):
                if group and group != key:
                    continue
                try:
                    batch = fn(resolve_client, cache=resolve_cache)
                    if key == "jooble":
                        db.set_meta(con, "jooble_report", json.dumps(jooble.last_report))
                    if key == "web_portals":
                        db.set_meta(con, "moad_read", json.dumps(moad_read))
                    db.record_batch_health(con, key, batch, whole=piece[1] == 1)
                    # Resolve external links BEFORE opening the SQLite write transaction so concurrent web requests never block.
                    ready = [
                        j
                        for j in batch
                        if db.expires_on(j) >= today and (
                            j.source in LINK_AS_GIVEN or da.resolve_job_apply(j, client=resolve_client, cache=resolve_cache))
                    ]
                    new_count = 0
                    for i, j in enumerate(ready, 1):
                        _, is_new = db.upsert(con, j)
                        new_count += is_new
                        if i % 20 == 0:
                            con.commit()  # short turns: a visitor's own write gets in between
                            time.sleep(0.02)
                    db.set_meta(con, "updated_at", db.now())
                    con.commit()
                    stats[key] = {"posts": len(batch), "new_jobs": new_count}
                    log.info("%s: %d jobs, %d new jobs", key, len(batch), new_count)
                except Exception as e:
                    log.warning("%s collect failed: %s", key, e)
                    db.record_health(con, key, "group", 0, f"{type(e).__name__}: {e}")
                    con.commit()
        if not offline:
            saved = db.save_resolve_cache(con, resolve_cache, remembered)
            log.info("resolve cache: %d remembered from earlier runs, %d new", len(remembered), saved)
            if cache_file:
                db.export_resolve_cache(con, cache_file)
        if group in ("", "finish"):
            from . import polish
            stats["polish"] = polish.run(con, since=started)
            stats["same_job_pages"] = db.merge_same_job_pages(con)
            stats["same_call"] = db.merge_same_call(con)
            stats["board_copies"] = db.merge_board_copies(con)
            stats["reposted"] = db.merge_reposted_ads(con)
            pruned = db.prune_old(con, config.HISTORY_DAYS)
            if pruned:
                log.info("pruned %d jobs older than %d days", pruned, config.HISTORY_DAYS)
        con.commit()
        # After the cleaning: these wait for other people's sites, and a step that takes too long is stopped
        checks = verify_limit if verify_limit is not None else (150 if quick else 350)
        if not offline and checks > 0 and group in ("", "finish"):
            try:
                stats["live_audit"] = verify_live_jobs(con, cache=resolve_cache, max_checks=checks)
            except Exception as e:
                log.warning("live_audit failed: %s", e)
            try:
                stats["board_links"] = check_board_links(con, max_checks=60 if quick else 150)
            except Exception as e:
                log.warning("board_links failed: %s", e)
        db.set_meta(con, "updated_at", db.now())
        con.commit()
    finally:
        if mtproto_reader:
            mtproto_reader.close()
        if resolve_client:
            resolve_client.close()
        if client:
            client.close()
        con.close()
        gc.collect()
    return stats


_LISTING_PATH_RE = re.compile(r"^/(?:(?:remote-)?jobs/?)?$")


CHECK_SECONDS = 120


def check_board_links(con, max_checks: int = 150) -> dict:
    """Open the job page of each remote-board job once a day: a page that is gone (404/410), or that now sends people
    to the board's job list, means the job closed, so it leaves the site instead of sending someone to a dead link.
    A refusal (403, 429) or no answer says nothing about the job and leaves it as it is."""
    now_dt = datetime.now(timezone.utc)
    stale = (now_dt - timedelta(hours=24)).isoformat(timespec="seconds")
    targets = []
    for r in con.execute("SELECT id, source, data FROM jobs WHERE status='live' AND source IN (%s)"
                         % ",".join("?" * len(db.REMOTE_SOURCES)), tuple(db.REMOTE_SOURCES)).fetchall():
        d = json.loads(r["data"])
        u = d.get("post_url") or ""
        if u.startswith("https://") and (d.get("link_checked_at") or "") < stale:
            targets.append((r["id"], u, d))
    targets = targets[:max_checks]
    if not targets:
        return {"checked": 0, "closed": 0}

    until = time.monotonic() + CHECK_SECONDS

    def _status(u: str) -> tuple[int, str]:
        if time.monotonic() > until:  # a site that keeps asking us to wait: the rest is checked next time
            return 0, ""
        try:
            with polite.Client(headers={"User-Agent": USER_AGENT}, timeout=12.0, follow_redirects=True) as c:
                with c.stream("GET", u) as resp:
                    return resp.status_code, str(resp.url)
        except Exception:  # noqa: BLE001 — no answer is not a closed job
            return 0, ""

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda t: _status(t[1]), targets))
    today = now_dt.date().isoformat()
    ver = now_dt.isoformat(timespec="seconds")
    closed = 0
    for (jid, u, d), (code, final) in zip(targets, results):
        gone = code in (404, 410) or (code == 200 and polite.host_of(final) == polite.host_of(u)
                                      and _LISTING_PATH_RE.match(urlsplit(final).path or "/") is not None)
        if gone:
            con.execute("UPDATE jobs SET status='expired', expires_on=min(coalesce(expires_on, ?), ?), updated_at=? WHERE id=?",
                        (today, today, db.now(), jid))
            closed += 1
        elif code:
            d["link_checked_at"] = ver
            con.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), jid))
    con.commit()
    log.info("board links: %d checked, %d closed", len(targets), closed)
    return {"checked": len(targets), "closed": closed}


def verify_live_jobs(con, cache: dict | None = None, max_checks: int = 120) -> dict:
    """Periodically re-check live job URLs to expire closed postings and unwrap any lingering wrappers."""
    cache = cache if cache is not None else {}
    now_dt = datetime.now(timezone.utc)
    today_str = now_dt.date().isoformat()
    stale_cutoff = (now_dt - timedelta(hours=24)).isoformat(timespec="seconds")

    rows = con.execute(
        "SELECT id, country, data, posted_at, expires_on, deadline FROM jobs WHERE status='live'"
    ).fetchall()
    priority: list[tuple[int, str, dict]] = []
    regular: list[tuple[int, str, dict]] = []
    for r in rows:
        try:
            d = json.loads(r["data"])
        except Exception:
            continue
        u = d.get("apply_url") or ""
        if d.get("source") in LINK_AS_GIVEN:
            continue  # the board's own job link, kept as their API terms ask; the row expires on its own date
        if not u or u.startswith("https://wa.me/") or u.startswith("http://wa.me/"):
            continue
        if da.is_shortener(u) or da.is_wrapper_portal(u) or da.is_disallowed_offline_url(u) or not da.is_direct_form_or_ats(u):
            priority.append((r["id"], r["country"] or "sy", d))
        else:
            ver_at = d.get("verified_at") or ""
            if not ver_at or ver_at < stale_cutoff:
                regular.append((r["id"], r["country"] or "sy", d))

    targets = (priority + regular)[:max_checks]
    if not targets:
        return {"checked": 0, "expired": 0, "rejected": 0, "unwrapped": 0}

    tl = threading.local()
    lock = threading.Lock()
    clients: list[httpx.Client] = []

    def _check_one(item: tuple[int, str, dict]) -> tuple[int, str, dict, dict]:
        jid, country, d = item
        u = d.get("apply_url") or ""
        c = getattr(tl, "client", None)
        if c is None:
            c = polite.Client(headers={"User-Agent": USER_AGENT}, timeout=10.0, follow_redirects=True)
            tl.client = c
            with lock:
                clients.append(c)
        res = da._resolve_url_live(u, c, {}, country=country)
        return jid, country, d, res

    checked_results: list[tuple[int, str, dict, dict]] = []
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            checked_results = list(pool.map(_check_one, targets))
    finally:
        for c in clients:
            c.close()

    expired = rejected = unwrapped = 0
    ver_iso = now_dt.isoformat(timespec="seconds")
    for jid, country, d, res in checked_results:
        orig_u = d.get("apply_url") or ""
        busy = res.get("status") in (0, 429, 503) or (res.get("status") == 403 and not res.get("apply_url"))
        if busy and not (res.get("dead") or res.get("closed")):
            continue  # the site was busy or blocked us: no answer is not «no way to apply»; check again next time
        if res.get("closed") or (res.get("dead") and not d.get("email") and not d.get("phones")):
            d["apply_url"] = None
            d["verified_at"] = ver_iso
            con.execute(
                "UPDATE jobs SET status='expired', expires_on=min(expires_on, ?), data=?, updated_at=? WHERE id=?",
                (today_str, json.dumps(d, ensure_ascii=False), db.now(), jid),
            )
            expired += 1
            continue

        new_u = orig_u
        changed = False
        if res.get("dead") or res.get("status") in (404, 410):
            new_u = None
            changed = True
        elif res.get("status") == 200:
            if res.get("email") and not d.get("email"):
                d["email"] = res["email"]
                changed = True
            if res.get("phones"):
                merged_p = sorted({p for p in (d.get("phones") or []) + res["phones"] if p})
                if merged_p != (d.get("phones") or []):
                    d["phones"] = merged_p
                    changed = True
            cand = res.get("apply_url")
            if cand and not da.is_strict_portal_wrapper(cand):
                if cand != orig_u:
                    unwrapped += 1
                    changed = True
                new_u = cand
            elif (res.get("has_internal_form") and not da.is_strict_portal_wrapper(res["final_url"])) or da.is_direct_form_or_ats(res["final_url"]):
                new_u = res["final_url"]
                if new_u != orig_u:
                    changed = True
            else:
                new_u = None
                changed = True
        elif res.get("status") in (401, 403) and res.get("apply_url") and da.is_direct_form_or_ats(res["apply_url"]):
            cand = res["apply_url"]
            if cand != orig_u:
                unwrapped += 1
                changed = True
            new_u = cand
        elif da.is_shortener(orig_u) or da.is_strict_portal_wrapper(orig_u):
            new_u = None
            changed = True

        if new_u and (da.is_disallowed_offline_url(new_u) or da.is_shortener(new_u) or da.is_strict_portal_wrapper(new_u)):
            new_u = None
            changed = True

        d["apply_url"] = new_u
        d["verified_at"] = ver_iso
        if not (d.get("apply_url") or d.get("phones") or d.get("email")):
            con.execute(
                "UPDATE jobs SET status='rejected', data=?, updated_at=? WHERE id=?",
                (json.dumps(d, ensure_ascii=False), db.now(), jid),
            )
            rejected += 1
            continue

        new_types = tx.infer_apply_types(d.get("apply_url"), d.get("phones") or [], bool(d.get("whatsapp")), d.get("email"))
        d["apply_types"] = new_types
        if changed:
            con.execute(
                "UPDATE jobs SET apply_types=?, data=?, updated_at=? WHERE id=?",
                ("|" + "|".join(new_types) + "|" if new_types else "", json.dumps(d, ensure_ascii=False), db.now(), jid),
            )
        else:
            con.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), jid))
    con.commit()
    return {"checked": len(targets), "expired": expired, "rejected": rejected, "unwrapped": unwrapped}


def reprocess() -> int:
    """Re-run extraction on stored posts (keeps ids of jobs that still exist)."""
    con = db.connect()
    n = 0
    for row in con.execute("SELECT * FROM posts ORDER BY date").fetchall():
        post = Post(channel=row["channel"], id=row["id"], date=row["date"], text=row["text"], links=json.loads(row["links"]))
        n += store_post(con, post, None, skip_expired=False)
    con.commit()
    return n


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--reprocess", action="store_true")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--verify", type=int, default=None, help="how many live ads to re-check")
    ap.add_argument("--nice", action="store_true", help="lowest priority: the web server on the same machine goes first")
    ap.add_argument("--part", choices=PARTS)
    ap.add_argument("--started", help="when the whole collection began (with --part)")
    a = ap.parse_args()
    if a.nice and hasattr(os, "nice"):
        os.nice(19)
    print(reprocess() if a.reprocess else collect(offline=a.offline, quick=a.quick, verify_limit=a.verify,
                                                       part=a.part, started=a.started))
