"""Employers post a job by sending its text to the Telegram bot."""
import json

from app import api, bot
from tests.test_platform import FakeTelegram, _press

AD = "مطلوب خياط ماكينة درزة لورشة خياطة في اسطنبول منطقة زيتون بورنو\nالراتب 25000 ليرة\nللتواصل واتساب 05347826591"


def _msg(chat, text):
    return {"message": {"chat": {"id": chat}, "text": text}}


def test_post_flow_preview_then_publish_to_review():
    tg, chat, con = FakeTelegram(), 9001, api.con
    bot.handle(con, tg, _msg(chat, "/post"))
    assert "ابعتلي نص إعلان" in tg.sent[-1][1]["text"]
    bot.handle(con, tg, _msg(chat, AD))
    prev = tg.sent[-1][1]
    assert "هيك فهمت" in prev["text"] and "خياط" in prev["text"] and "اسطنبول" in prev["text"]
    assert "post:ok" in json.dumps(prev["reply_markup"])
    cb = _press(chat, "post:ok")
    cb["callback_query"]["from"] = {"username": "atelier_x"}
    bot.handle(con, tg, cb)
    done = tg.sent[-1][1]["text"]
    assert "وصلنا إعلانك" in done and "employer.html?token=" in done
    row = con.execute("SELECT j.status, j.country, t.contact_note FROM employer_tokens t JOIN jobs j ON j.id=t.job_id "
                      "ORDER BY t.rowid DESC LIMIT 1").fetchone()
    assert row["status"] == "review" and row["country"] == "tr" and "@atelier_x" in row["contact_note"]
    # state cleared: a normal message now gets the help text, not another preview
    bot.handle(con, tg, _msg(chat, "مرحبا"))
    assert "/post" in tg.sent[-1][1]["text"] and "هيك فهمت" not in tg.sent[-1][1]["text"]


def test_post_without_contact_asks_again_and_cancel_works():
    tg, chat, con = FakeTelegram(), 9002, api.con
    bot.handle(con, tg, _msg(chat, "/post"))
    bot.handle(con, tg, _msg(chat, "مطلوب عامل لورشة نجارة في غازي عنتاب براتب ممتاز ودوام كامل"))
    assert "ما قدرت افهم" in tg.sent[-1][1]["text"]
    bot.handle(con, tg, _msg(chat, AD.replace("خياط ماكينة درزة", "حلاق رجالي")))
    assert "هيك فهمت" in tg.sent[-1][1]["text"]
    n = con.execute("SELECT COUNT(*) FROM employer_tokens").fetchone()[0]
    bot.handle(con, tg, _press(chat, "post:no"))
    assert "ألغينا" in tg.sent[-1][1]["text"]
    assert con.execute("SELECT COUNT(*) FROM employer_tokens").fetchone()[0] == n


def test_people_choose_syria_turkey_or_remote_first():
    from app import db
    tg, chat, con = FakeTelegram(), 9003, api.con
    bot.handle(con, tg, _msg(chat, "/start"))
    assert "place:tr" in json.dumps(tg.sent[-1][1]["reply_markup"])
    bot.handle(con, tg, _press(chat, "place:tr"))
    bot.handle(con, tg, _press(chat, "edu:none"))
    assert "إسطنبول" in json.dumps(tg.sent[-1][1]["reply_markup"], ensure_ascii=False)
    bot.handle(con, tg, _press(chat, "done"))
    assert "كل تركيا" in tg.sent[-1][1]["text"]
    u = con.execute("SELECT * FROM bot_users WHERE chat_id=?", (chat,)).fetchone()
    job = {"title": "x", "country": "tr", "cities": ["إسطنبول"], "source": "salamjobs"}
    assert bot.matches(u, job) and not bot.matches(u, {**job, "country": "sy"}) and not bot.matches(u, {**job, "source": "himalayas"})
    bot.handle(con, tg, _press(chat, "place:remote"))
    bot.handle(con, tg, _press(chat, "edu:none"))      # no city question for work from home
    assert "عن بعد" in tg.sent[-1][1]["text"] and "تمام" in tg.sent[-1][1]["text"]
    u = con.execute("SELECT * FROM bot_users WHERE chat_id=?", (chat,)).fetchone()
    assert bot.matches(u, {"title": "x", "country": "sy", "source": "himalayas"}) and not bot.matches(u, job)
    con.execute("UPDATE bot_users SET active=0 WHERE chat_id=?", (chat,)); con.commit()


def test_a_person_who_blocked_the_bot_is_left_alone():
    con, chat = api.con, 9004
    con.execute("INSERT OR REPLACE INTO bot_users (chat_id, created, active, cities, kind) VALUES (?, '2000', 1, '', '')", (chat,))

    class Blocked(FakeTelegram):
        last_error = "Forbidden: bot was blocked by the user"
    tg = Blocked()
    bot.notify_one(con, tg, chat, fresh_only=False)
    assert len(tg.sent) <= 1
    if tg.sent:
        assert con.execute("SELECT active FROM bot_users WHERE chat_id=?", (chat,)).fetchone()[0] == 0
    con.execute("DELETE FROM bot_users WHERE chat_id=?", (chat,)); con.commit()


def test_telegram_client_reports_why_it_was_refused():
    import httpx
    answers = iter([httpx.Response(409, json={"ok": False, "description": "Conflict"}), httpx.Response(502, text="<html>"),
                    httpx.Response(200, json={"ok": True, "result": {"username": "x"}})])
    tg = bot.Telegram(" 1:a\n", httpx.Client(transport=httpx.MockTransport(lambda r: next(answers))))
    assert tg.token == "1:a"
    assert tg.call("getUpdates") is None and tg.last_error == "Conflict"
    assert tg.call("getUpdates") is None and tg.last_error == "HTTP 502"
    assert tg.call("getMe") == {"username": "x"} and tg.last_error is None
