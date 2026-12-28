"""Post new jobs to public «لقيت» Telegram channels, one per city.

Set CITY_CHANNELS to a JSON map from city to channel, plus optional catch-all keys:

    CITY_CHANNELS={"دمشق": "@laqeet_damascus", "حلب": "@laqeet_aleppo", "*sy": "@laqeet_syria",
                   "*tr": "@laqeet_turkey"}

- a job goes to the channel of each of its cities, and to "*sy" / "*tr" (its country's channel) if set
- only ads that arrived in the last day and a half are posted (no flood of old ones), each once per channel
- jobs from the worldwide remote boards go only to "*remote", if set
- the bot must be an admin of every channel:  python -m app.city_channels --check
The web process (app/api.py) or the scheduler (app/run.py) calls publish() after each collection run.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

import httpx

from . import config, db
from . import taxonomy as tx
from .bot import Telegram, _h, headline, state

log = logging.getLogger("city_channels")
MAX_PER_CHANNEL = 3         # per run; runs every hour in the daytime, so about 45 a day at most
FRESH_HOURS = 36            # an ad that found no place by then is no longer news
GAP_SECONDS = 3.1           # Telegram allows about 20 posts a minute in one channel

SCHEMA = """
CREATE TABLE IF NOT EXISTS channel_posts (
    channel TEXT NOT NULL,
    kind TEXT NOT NULL,          -- job
    item_id INTEGER NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (channel, kind, item_id)
);
"""


def load_map(raw: str | None = None) -> dict[str, str]:
    raw = config.CITY_CHANNELS if raw is None else raw
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("CITY_CHANNELS is not valid JSON; city channels are off")
        return {}
    return {str(k).strip(): str(v).strip() for k, v in data.items() if str(v).strip()}


def targets_for(cities: list[str], country: str, cmap: dict[str, str]) -> list[str]:
    """Channels a job goes to, without repeats."""
    out: list[str] = []
    for c in cities or []:
        if c in cmap and cmap[c] not in out:
            out.append(cmap[c])
    wide = cmap.get("*tr" if country == "tr" else "*sy")
    if wide and wide not in out:
        out.append(wide)
    return out


def _tag(s: str) -> str:
    return "#" + "_".join(str(s).replace("،", " ").split())


def job_post(job: dict) -> str:
    """What a channel shows: the job, a link to its page on the site (how to apply is there), hashtags people can tap to
    see more of the same, and the bot for those who want only what suits them."""
    tags = [_tag(c) for c in (job.get("cities") or []) if not c.startswith("عدة")][:3]
    if job.get("field") and job["field"] != "other":
        tags.append(_tag(re.split(r"[(/،]", tx.FIELD_LABEL.get(job["field"], ""))[0].strip()))
    lines = headline(job) + ["", f'<a href="{config.PUBLIC_URL}/j/{job["id"]}">👈 التفاصيل وطريقة التقديم</a>']
    if config.TELEGRAM_BOT_USERNAME:
        lines.append(f"🔔 تنبيهات على قدّ شهادتك ومدينتك: @{config.TELEGRAM_BOT_USERNAME}")
    if tags := " ".join(_h(t) for t in tags if len(t) > 1):
        lines += ["", tags]
    return "\n".join(lines)


def _strength(job: dict) -> int:
    """Ads that tell people more go first when there are more new ads than places."""
    return sum(bool(job.get(k)) for k in ("employer", "salary", "deadline", "education")) + 2 * bool(
        job.get("cities")) + bool(job.get("phones") or job.get("email"))


def publish(con, tg: Telegram, cmap: dict[str, str] | None = None, sleep=time.sleep) -> dict[str, int]:
    """Post the best of what arrived in the last day and a half, each ad once per channel, a few per run so that people
    don't mute the channel. Returns posts sent per channel."""
    cmap = load_map() if cmap is None else cmap
    if not cmap:
        return {}
    con.executescript(SCHEMA)
    today = date.today().isoformat()
    since = (datetime.now(timezone.utc) - timedelta(hours=FRESH_HOURS)).isoformat(timespec="seconds")
    done = {(r[0], r[1]) for r in con.execute("SELECT channel, item_id FROM channel_posts WHERE kind='job'")}
    queues: dict[str, list[tuple[int, str, dict]]] = {}
    for row in con.execute(
            "SELECT * FROM jobs WHERE status='live' AND first_seen >= ? AND posted_at >= ? AND expires_on >= ? "
            "AND (deadline IS NULL OR deadline='' OR deadline >= ?)",
            (since, (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(), today, today)).fetchall():
        job = db.row_to_dict(con, row)
        if row["source"] in db.REMOTE_SOURCES:  # worldwide boards: only where «عن بعد» was asked for, once
            chans = [cmap["*remote"]] if cmap.get("*remote") and row["country"] == "sy" else []
        else:
            chans = targets_for(job.get("cities") or [], job.get("country") or "sy", cmap)
        for ch in chans:
            if (ch, row["id"]) not in done:
                queues.setdefault(ch, []).append((_strength(job), row["posted_at"] or "", job))
    sent: dict[str, int] = {}
    broken: dict[str, str] = {}
    for ch, queue in queues.items():
        titles: set[str] = set()
        for _, _, job in sorted(queue, key=lambda x: x[:2], reverse=True):
            if sent.get(ch, 0) >= MAX_PER_CHANNEL:
                break
            if job["title"] in titles:  # five accountants in a row look like one ad repeated: the next run has room
                continue
            if sent:
                sleep(GAP_SECONDS)
            try:
                res = tg.call("sendMessage", chat_id=ch, text=job_post(job), parse_mode="HTML", disable_web_page_preview=True)
            except httpx.HTTPError as e:
                res = None
                broken[ch] = type(e).__name__
            if not res:  # not an admin, wrong name, or rate-limited: try this channel again next run
                broken.setdefault(ch, getattr(tg, "last_error", None) or "refused")
                break
            con.execute("INSERT OR IGNORE INTO channel_posts VALUES (?,?,?,?)", (ch, "job", job["id"], db.now()))
            con.commit()
            titles.add(job["title"])
            sent[ch] = sent.get(ch, 0) + 1
    if broken:
        log.warning("channels skipped this run (check the bot is admin): %s", ", ".join(sorted(broken)))
    state["channels"] = {ch: broken.get(ch, "ok") for ch in dict.fromkeys(cmap.values())}
    return sent


def check(tg: Telegram, cmap: dict[str, str]) -> list[tuple[str, str, str]]:
    """For each configured channel: can the bot post there?"""
    me = tg.call("getMe") or {}
    out = []
    for key, ch in cmap.items():
        chat = tg.call("getChat", chat_id=ch)
        if not chat:
            out.append((key, ch, "ما لقيت القناة (الاسم غلط أو خاصة)"))
            continue
        member = tg.call("getChatMember", chat_id=ch, user_id=me.get("id")) or {}
        ok = member.get("status") in ("administrator", "creator") and member.get("can_post_messages", True)
        out.append((key, ch, "تمام" if ok else "البوت مو أدمن أو ما معه صلاحية النشر"))
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("حط TELEGRAM_BOT_TOKEN أول")
    tg = Telegram(config.TELEGRAM_BOT_TOKEN)
    cmap = load_map()
    if not cmap:
        raise SystemExit('حط CITY_CHANNELS، مثلاً: {"دمشق": "@laqeet_damascus", "*sy": "@laqeet_syria"}')
    if "--check" in sys.argv:
        for key, ch, status in check(tg, cmap):
            print(f"{key:>12}  {ch:<28} {status}")
    else:
        print(publish(db.connect(), tg, cmap))
