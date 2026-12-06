"""Telegram alert bot: people pick their education, specialty and cities with buttons, then get each new matching job once.

    TELEGRAM_BOT_TOKEN=... python -m app.bot          # answer people (long polling)
The scheduler (app/run.py) calls notify() after each collection run.
Only the choices people make with the buttons are stored (chat id, education, field, cities), nothing else.
"""
from __future__ import annotations

import json
import logging
import time

import httpx

from . import config, db
from . import taxonomy as tx

log = logging.getLogger("bot")
API = "https://api.telegram.org/bot{token}/{method}"
NEEDS_FIELD = {"institute", "bachelor", "master", "phd"}
FIELD_CHOICES = ["computer", "engineering", "health", "business", "education", "media", "law", "ngo", "sales"]
MAX_PER_RUN = 8


class Telegram:
    def __init__(self, token: str, client: httpx.Client | None = None):
        self.token, self.client = token, client or httpx.Client(timeout=70)

    def call(self, method: str, **params):
        r = self.client.post(API.format(token=self.token, method=method), json=params)
        data = r.json()
        if not data.get("ok"):
            log.warning("%s: %s", method, data.get("description"))
        return data.get("result")


def _kb(rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def _pairs(items):
    return [items[i:i + 2] for i in range(0, len(items), 2)]


def edu_keyboard():
    return _kb(_pairs([(label, f"edu:{code}") for code, label in reversed(tx.EDUCATION)]))


def field_keyboard():
    return _kb(_pairs([(tx.FIELD_LABEL[f], f"field:{f}") for f in FIELD_CHOICES]) + [[("كل الاختصاصات", "field:")]])


def city_keyboard(chosen: list[str]):
    btn = [(("✓ " if c in chosen else "") + c, f"city:{c}") for c in tx.CITIES]
    return _kb(_pairs(btn) + [[("كل سوريا", "city:*"), ("تم ✅", "done")]])


def _user(con, chat_id):
    row = con.execute("SELECT * FROM bot_users WHERE chat_id=?", (chat_id,)).fetchone()
    if not row:
        con.execute("INSERT INTO bot_users (chat_id, created, active) VALUES (?,?,0)", (chat_id, db.now()))
        row = con.execute("SELECT * FROM bot_users WHERE chat_id=?", (chat_id,)).fetchone()
    return row


def handle(con, tg: Telegram, update: dict) -> None:
    """One update from Telegram: a command or a button press."""
    if msg := update.get("message"):
        chat, text = msg["chat"]["id"], (msg.get("text") or "").strip()
        if text.startswith("/start link_"):
            from . import alerts
            name = alerts.link_telegram(con, text.split("link_", 1)[1].strip(), chat)
            tg.call("sendMessage", chat_id=chat, text=(
                f"أهلين {name} 👋 ربطنا حسابك بلقيت.\nرح يوصلك هون نفس تنبيهات التطبيق، حسب شهادتك ومدنك.\n"
                "لتغيّر الوقت أو توقفها: من التطبيق ← حسابي ← التنبيهات. أو ابعت /stop"
                if name is not None else "هالرابط انتهى. افتح التطبيق ← حسابي ← التنبيهات واكبس «اربط التلغرام» من جديد."))
            con.commit()
            return
        if text.startswith(("/post", "/start post", "/انشر")):
            db.set_meta(con, f"bot_post:{chat}", "await")
            tg.call("sendMessage", chat_id=chat, text=POST_PROMPT)
            con.commit()
            return
        if text and not text.startswith("/") and db.get_meta(con, f"bot_post:{chat}"):
            post_preview(con, tg, chat, text)
            con.commit()
            return
        if text.startswith("/stop"):
            from . import alerts
            db.set_meta(con, f"bot_post:{chat}", "")
            alerts.unlink_telegram(con, chat_id=chat)
            con.execute("UPDATE bot_users SET active=0 WHERE chat_id=?", (chat,))
            tg.call("sendMessage", chat_id=chat, text="وقّفنا التنبيهات. إذا بدك ترجع ابعت /start")
        elif text.startswith(("/start", "/settings")):
            _user(con, chat)
            tg.call("sendMessage", chat_id=chat, reply_markup=edu_keyboard(),
                    text=f"أهلا فيك بـ«{config.SITE_NAME}» 👋\nمنبعتلك كل شغل جديد بيناسبك، مرة وحدة بس.\n\nشو شهادتك؟")
        elif text.startswith("/jobs"):
            sent = notify_one(con, tg, chat, fresh_only=False)
            if not sent:
                tg.call("sendMessage", chat_id=chat, text="ما في شغل جديد بيناسبك هلأ. منبعتلك أول ما ينزل شي.")
        else:
            tg.call("sendMessage", chat_id=chat, text="الأوامر: /settings لتغيّر اختياراتك، /jobs لآخر الشغل، /stop لتوقف التنبيهات.\n"
                    "عندك شغل (ورشة، محل، مكتب، شركة، منظمة)؟ ابعت /post وانشر إعلانك ببلاش.")
        con.commit()
        return
    cb = update.get("callback_query")
    if not cb:
        return
    chat, data, mid = cb["message"]["chat"]["id"], cb.get("data", ""), cb["message"]["message_id"]
    user = _user(con, chat)
    tg.call("answerCallbackQuery", callback_query_id=cb["id"])
    if data in ("post:ok", "post:no"):
        post_confirm(con, tg, chat, mid, data == "post:ok", cb.get("from") or {})
        con.commit()
        return
    if data.startswith("edu:"):
        edu = data[4:]
        con.execute("UPDATE bot_users SET education=?, field=NULL, cities='' WHERE chat_id=?", (edu, chat))
        if edu in NEEDS_FIELD:
            tg.call("editMessageText", chat_id=chat, message_id=mid, text="شو اختصاصك؟", reply_markup=field_keyboard())
        else:
            tg.call("editMessageText", chat_id=chat, message_id=mid, text="وين بدك تشتغل؟ اختار مدينة أو أكتر، وبعدين «تم».",
                    reply_markup=city_keyboard([]))
    elif data.startswith("field:"):
        con.execute("UPDATE bot_users SET field=? WHERE chat_id=?", (data[6:] or None, chat))
        tg.call("editMessageText", chat_id=chat, message_id=mid, text="وين بدك تشتغل؟ اختار مدينة أو أكتر، وبعدين «تم».",
                reply_markup=city_keyboard([]))
    elif data.startswith("city:"):
        city = data[5:]
        chosen = [c for c in (user["cities"] or "").split("|") if c]
        chosen = [] if city == "*" else (sorted(set(chosen) ^ {city}))
        con.execute("UPDATE bot_users SET cities=? WHERE chat_id=?", ("|".join(chosen), chat))
        tg.call("editMessageReplyMarkup", chat_id=chat, message_id=mid, reply_markup=city_keyboard(chosen))
    elif data == "done":
        con.execute("UPDATE bot_users SET active=1 WHERE chat_id=?", (chat,))
        u = _user(con, chat)
        cities = (u["cities"] or "").replace("|", "، ") or "كل سوريا"
        what = " · ".join(x for x in [tx.EDU_LABEL.get(u["education"], ""), tx.FIELD_LABEL.get(u["field"] or "", ""), cities] if x)
        tg.call("editMessageText", chat_id=chat, message_id=mid,
                text=f"تمام ✅ ({what})\nمنبعتلك كل شغل جديد بيناسبك.\n/jobs آخر الشغل · /settings تغيير · /stop توقيف")
    con.commit()


POST_PROMPT = ("📝 ابعتلي نص إعلان الشغل برسالة وحدة، متل ما بتكتبه بأي قروب:\n"
               "• شو الشغل (مثلاً: مطلوب خياط، محاسب، عامل ورشة)\n"
               "• وين (المدينة، والمنطقة إذا بدك)\n"
               "• الراتب والدوام إذا في\n"
               "• رقم تلفون أو واتساب للتواصل\n\n"
               "النشر ببلاش، والإعلان بيطلع على لقيت بعد مراجعة سريعة. لتلغي ابعت /stop")
MAX_POSTS_PER_DAY = 5


def _post_jobs(text: str, chat: int):
    from .extract import extract
    country = "tr" if (tx.phones_tr(text) and not tx.phones(text)) or tx.tr_cities_from_text(text) else None
    jobs = [j for j in extract(text, "employer_bot", f"{config.PUBLIC_URL}/#tg-{chat}", db.now(), "quick", country=country)
            if not j.spam]
    for j in jobs:
        if not j.phones:
            j.phones = tx.phones_tr(text) if j.country == "tr" else tx.phones(text)
    return [j for j in jobs if j.phones or j.email or j.apply_url]


def _preview_line(j) -> str:
    where = "، ".join(j.cities) or ("تركيا" if j.country == "tr" else "سوريا")
    contact = " · ".join(filter(None, [", ".join(j.phones[:2]), j.email or "", j.apply_url or ""]))
    return f"• {j.title} — {where}\n  تواصل: {contact}" + (f"\n  راتب: {j.salary}" if j.salary else "")


def post_preview(con, tg: Telegram, chat: int, text: str) -> None:
    """Read an employer's ad, show what we understood and ask to confirm."""
    from . import spam
    text = text[:3000]
    if spam.is_spam(text):
        db.set_meta(con, f"bot_post:{chat}", "")
        tg.call("sendMessage", chat_id=chat, text="ما فينا ننشر هالإعلان، لأنه بيشبه إعلانات الاحتيال أو المتاجرة. إذا في غلط تواصل معنا من الموقع.")
        return
    jobs = _post_jobs(text, chat)
    if not jobs:
        tg.call("sendMessage", chat_id=chat, text=(
            "ما قدرت افهم الإعلان كامل 🙏 تأكد إنه فيه شو الشغل ورقم تلفون (يبدأ بـ 05 بتركيا أو 09 بسوريا) "
            "أو إيميل للتواصل، وابعته كمان مرة."))
        return
    db.set_meta(con, f"bot_post:{chat}", json.dumps({"text": text}, ensure_ascii=False))
    lines = "\n".join(_preview_line(j) for j in jobs[:6])
    tg.call("sendMessage", chat_id=chat, reply_markup=_kb([[("انشر ✅", "post:ok"), ("إلغاء", "post:no")]]),
            text=f"هيك فهمت الإعلان:\n{lines}\n\nإذا تمام اكبس «انشر». إذا في شي غلط ابعت النص مصحّح.")


def post_confirm(con, tg: Telegram, chat: int, mid: int, ok: bool, sender: dict) -> None:
    import secrets
    from . import direct_apply as da
    raw = db.get_meta(con, f"bot_post:{chat}") or ""
    db.set_meta(con, f"bot_post:{chat}", "")
    if not ok:
        tg.call("editMessageText", chat_id=chat, message_id=mid, text="ألغينا. وقت ما بدك ابعت /post")
        return
    try:
        text = json.loads(raw)["text"]
    except (ValueError, KeyError, TypeError):
        tg.call("editMessageText", chat_id=chat, message_id=mid, text="انتهت الجلسة، ابعت /post والإعلان من جديد.")
        return
    day = db.now()[:10]
    used = int(db.get_meta(con, f"bot_posts:{chat}:{day}", 0) or 0)
    if used >= MAX_POSTS_PER_DAY:
        tg.call("editMessageText", chat_id=chat, message_id=mid, text="وصلت للحد اليومي للنشر (5 إعلانات). جرّب بكرة.")
        return
    jobs = _post_jobs(text, chat)
    who = "@" + sender["username"] if sender.get("username") else None
    tokens = []
    for j in jobs[:6]:
        token = secrets.token_urlsafe(18)
        j.post_url = f"{config.PUBLIC_URL}/#tgpost-{token[:12]}"
        j.source = "employer"
        da.resolve_job_apply(j, client=None)
        jid, _ = db.upsert(con, j, status="review")
        con.execute("UPDATE job_sources SET post_url=? WHERE job_id=? AND source='employer'", (f"{config.PUBLIC_URL}/#job-{jid}", jid))
        con.execute("INSERT INTO employer_tokens (token, job_id, verified, contact_note, created_at) VALUES (?,?,?,?,?)",
                    (token, jid, 0, " | ".join(filter(None, ["telegram", who])), db.now()))
        tokens.append((j.title, token))
    db.set_meta(con, f"bot_posts:{chat}:{day}", used + 1)
    links = "\n".join(f"• {t}: {config.PUBLIC_URL}/employer.html?token={tok}" for t, tok in tokens)
    tg.call("editMessageText", chat_id=chat, message_id=mid, disable_web_page_preview=True, text=(
        "وصلنا إعلانك ✅ رح يطلع على لقيت بعد مراجعة سريعة.\n"
        f"من هالرابط بتشوف حالته والمتقدمين وبتسكّره لما تلاقي حدا (خليه عندك):\n{links}"))


def matches(user, job: dict) -> bool:
    """Same rules as the website: your level (a degree holder also sees lower-level formal jobs only if they ask)."""
    edu = user["education"]
    if edu:
        need = job.get("education")
        if job.get("kind") == "quick" or edu in ("none", "basic", "secondary"):
            if need and tx.EDU_RANK[need] > tx.EDU_RANK[edu]:
                return False
        elif need and need not in ({"phd": ["phd", "master", "bachelor"], "master": ["master", "bachelor"]}.get(edu, [edu])):
            return False
    if user["field"] and job.get("field") != user["field"]:
        return False
    cities = [c for c in (user["cities"] or "").split("|") if c]
    if cities and job.get("cities") and not set(cities) & set(job["cities"]):
        return False
    return True


def message(job: dict) -> str:
    lines = [("🏛 رسمي · " if job.get("official") else "") + f"<b>{_h(job['title'])}</b>"]
    where = " · ".join(x for x in [job.get("employer"), "، ".join(job.get("cities") or [])] if x)
    if where:
        lines.append(_h(where))
    bits = []
    if job.get("education"):
        bits.append(tx.EDU_LABEL[job["education"]])
    if job.get("experience") is not None:
        bits.append(f"خبرة {job['experience']} سنين")
    if job.get("deadline"):
        bits.append(f"آخر موعد {job['deadline']}")
    if bits:
        lines.append(" · ".join(bits))
    links = []
    if job.get("apply_url"):
        links.append(f'<a href="{_h(job["apply_url"])}">قدّم</a>')
    if job.get("country") == "tr":
        phones = [p for p in job.get("phones") or [] if p.startswith("05")]
        if phones:
            links.append(f'<a href="https://wa.me/90{phones[0][1:]}">واتساب</a>')
    else:
        phones = [p for p in job.get("phones") or [] if p.startswith("09")]
        if phones:
            links.append(f'<a href="https://wa.me/963{phones[0][1:]}">واتساب</a>')
    if job.get("email"):
        links.append(f'<a href="mailto:{_h(job["email"])}">إيميل</a>')
    for s in job.get("sources", [])[:2]:
        links.append(f'<a href="{_h(s["post_url"])}">الإعلان على {_h(s["label"])}</a>')
    links.append(f'<a href="{config.PUBLIC_URL}/#job-{job["id"]}">على الموقع</a>')
    lines.append(" · ".join(links))
    return "\n".join(lines)


def _h(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def notify_one(con, tg: Telegram, chat_id: int, fresh_only: bool = True) -> int:
    user = con.execute("SELECT * FROM bot_users WHERE chat_id=?", (chat_id,)).fetchone()
    if not user or not user["active"]:
        return 0
    since = user["created"] if fresh_only else "0"
    rows = con.execute(
        """SELECT * FROM jobs WHERE status='live' AND expires_on >= date('now') AND first_seen >= ?
           AND id NOT IN (SELECT job_id FROM bot_sent WHERE chat_id=?) ORDER BY posted_at DESC LIMIT 400""",
        (since, chat_id)).fetchall()
    sent = 0
    for row in rows:
        job = db.row_to_dict(con, row)
        if not matches(user, job):
            continue
        tg.call("sendMessage", chat_id=chat_id, text=message(job), parse_mode="HTML", disable_web_page_preview=True)
        con.execute("INSERT OR IGNORE INTO bot_sent VALUES (?,?,?)", (chat_id, row["id"], db.now()))
        sent += 1
        if sent >= MAX_PER_RUN:
            break
    con.commit()
    return sent


def notify(con, tg: Telegram) -> int:
    """Send every active user the new jobs that match them (each job once)."""
    total = 0
    for u in con.execute("SELECT chat_id FROM bot_users WHERE active=1").fetchall():
        total += notify_one(con, tg, u["chat_id"])
        time.sleep(0.05)  # Telegram allows ~30 messages a second
    return total


def poll(con, tg: Telegram) -> None:
    offset = int(db.get_meta(con, "bot_offset", 0))
    while True:
        try:
            updates = tg.call("getUpdates", offset=offset, timeout=50) or []
        except httpx.HTTPError as e:
            log.warning("getUpdates: %s", e)
            time.sleep(5)
            continue
        for u in updates:
            try:
                handle(con, tg, u)
            except Exception:
                log.exception("update %s", json.dumps(u)[:300])
            offset = u["update_id"] + 1
            db.set_meta(con, "bot_offset", offset)
            con.commit()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("حط TELEGRAM_BOT_TOKEN (من @BotFather) وجرّب كمان مرة")
    poll(db.connect(), Telegram(config.TELEGRAM_BOT_TOKEN))
