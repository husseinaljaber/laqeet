"""Posting new jobs to per-city Telegram channels."""
from datetime import datetime, timezone

from app import city_channels as cc
from app import db
from app.models import Job

NOW = datetime.now(timezone.utc).isoformat(timespec="seconds")
CMAP = {"دمشق": "@d", "حلب": "@a", "*sy": "@sy", "*tr": "@tr"}


class FakeTG:
    def __init__(self, fail=()):
        self.sent, self.fail = [], set(fail)

    def call(self, method, **kw):
        if kw.get("chat_id") in self.fail:
            return None
        self.sent.append((kw["chat_id"], kw["text"]))
        return {"message_id": len(self.sent)}


def _db():
    return db.connect(":memory:")


def _job(con, title, cities, country="sy", **kw):
    jid, _ = db.upsert(con, Job(title=title, source="syrianjobs", post_url=f"https://t.me/x/{abs(hash(title)) % 99999}",
                                posted_at=NOW, cities=cities, country=country, phones=["0944111222"], education="none", **kw))
    con.commit()
    return jid


def test_routing():
    assert cc.targets_for(["دمشق", "حلب"], "sy", CMAP) == ["@d", "@a", "@sy"]
    assert cc.targets_for(["عدة محافظات"], "sy", CMAP) == ["@sy"]
    assert cc.targets_for(["إسطنبول"], "tr", CMAP) == ["@tr"]
    assert cc.targets_for(["حمص"], "sy", {"دمشق": "@d"}) == []
    assert cc.load_map("not json") == {} and cc.load_map('{"دمشق": "@d"}') == {"دمشق": "@d"}


def test_only_fresh_ads_are_posted_each_once_with_a_link_to_the_site_and_no_source():
    con = _db()
    _job(con, "كاشير قديم", ["دمشق"])
    con.execute("UPDATE jobs SET first_seen='1999-01-01'")
    _job(con, "معلم شاورما", ["دمشق"])
    con.commit()
    tg = FakeTG()
    assert cc.publish(con, tg, CMAP, sleep=lambda s: None) == {"@d": 1, "@sy": 1}
    text = dict(tg.sent)["@d"]
    assert "معلم شاورما" in text and "/j/" in text and "#دمشق" in text
    assert "t.me/x" not in text and "0944" not in text      # how to apply is on the site
    assert "كاشير قديم" not in " ".join(t for _, t in tg.sent)
    assert cc.publish(con, tg, CMAP, sleep=lambda s: None) == {}  # nothing twice


def test_worldwide_remote_jobs_only_go_to_their_own_channel():
    con = _db()
    for c in ("sy", "tr"):
        db.upsert(con, Job(title="Python Developer", source="himalayas", post_url=f"https://himalayas.app/{c}", posted_at=NOW,
                           country=c, apply_url="https://himalayas.app/x", tags=["عن بعد"], employer="Acme"))
    con.commit()
    assert cc.publish(con, FakeTG(), CMAP, sleep=lambda s: None) == {}
    assert cc.publish(con, FakeTG(), {**CMAP, "*remote": "@r"}, sleep=lambda s: None) == {"@r": 1}


def test_what_was_posted_survives_a_wiped_disk():
    from app import accounts, persist
    con = _db()
    accounts.ensure_schema(con)
    _job(con, "معلم شاورما", ["دمشق"])
    cc.publish(con, FakeTG(), CMAP, sleep=lambda s: None)
    snap = persist._decode(persist._encode(persist.collect(con))[0])
    fresh = _db()
    accounts.ensure_schema(fresh)
    _job(fresh, "محاسب", ["حلب"])        # ids are different after a rebuild
    _job(fresh, "معلم شاورما", ["دمشق"])
    persist.restore_into(fresh, snap)
    assert cc.publish(fresh, FakeTG(), CMAP, sleep=lambda s: None) == {"@a": 1, "@sy": 1}


def test_broken_channel_is_retried_next_run_and_caps_hold(monkeypatch):
    con = _db()
    monkeypatch.setattr(cc, "MAX_PER_CHANNEL", 2)
    for title, phone in [("عامل مستودع", "0944111201"), ("كاشير", "0944111202"), ("سائق توصيل", "0944111203"), ("محاسب", "0944111204")]:
        db.upsert(con, Job(title=title, source="syrianjobs", post_url=f"https://t.me/x/{phone}", posted_at=NOW,
                           cities=["حلب"], phones=[phone], education="none"))
    con.commit()
    tg = FakeTG(fail={"@a"})
    assert cc.publish(con, tg, CMAP, sleep=lambda s: None) == {"@sy": 2}
    tg.fail.clear()
    assert cc.publish(con, tg, CMAP, sleep=lambda s: None) == {"@a": 2, "@sy": 2}
    assert cc.publish(con, tg, CMAP, sleep=lambda s: None) == {"@a": 2}
