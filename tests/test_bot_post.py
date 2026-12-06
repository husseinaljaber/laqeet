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
