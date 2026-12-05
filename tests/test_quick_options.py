"""Board quick options («كمان»): yes/no questions about the ads, counted on the current results and combinable."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import api, db
from app.models import Job


def _job(n, **kw):
    now = datetime.now(timezone.utc)
    base = dict(source="test", post_url=f"https://t.me/test/{n}", posted_at=(now - timedelta(days=1)).isoformat(timespec="seconds"),
                country="sy", cities=["دمشق"], phones=["0932158719"], whatsapp=True)
    base.update(kw)
    return Job(**base)


def test_quick_options_filter_and_count(tmp_path):
    con = db.connect(tmp_path / "q.db")
    old = api.con
    api.con = con
    api._stats_cache.clear()
    soon = (datetime.now(timezone.utc) + timedelta(days=3)).date().isoformat()
    old_post = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat(timespec="seconds")
    try:
        for i, j in enumerate([
            _job(1, title="مطلوب موظفة استقبال", gender="female", shift="مسائي"),
            _job(2, title="مطلوب سائق توصيل", salary="2,000,000 ل.س", experience=1),
            _job(3, title="مطلوب مصمم جرافيك", tags=["عن بعد"], deadline=soon),
            _job(4, title="مطلوب عامل مستودع", posted_at=old_post),
        ]):
            db.upsert(con, j)
        con.commit()
        c = TestClient(api.app)
        res = c.get("/api/jobs", params={"country": "sy", "limit": 10}).json()
        counts = {f["code"]: f["count"] for f in res["facets"]["quick"]}
        assert res["total"] == 4
        assert counts == {"week": 3, "junior": 1, "women": 1, "flex": 1, "remote": 1, "salary": 1, "closing": 1}
        assert c.get("/api/jobs", params={"country": "sy", "quick": "women"}).json()["total"] == 1
        assert c.get("/api/jobs", params={"country": "sy", "quick": "women,flex"}).json()["total"] == 1
        assert c.get("/api/jobs", params={"country": "sy", "quick": "women,remote"}).json()["total"] == 0
        assert c.get("/api/jobs", params={"country": "sy", "quick": "remote,bogus"}).json()["total"] == 1
        # with a search the rows are full JSON rows, not the light columns: same answers
        hit = c.get("/api/jobs", params={"country": "sy", "q": "مطلوب", "quick": "salary"}).json()
        assert [j["title"] for j in hit["jobs"]] == ["سائق توصيل"]  # «مطلوب» is dropped from the shown title
    finally:
        api._stats_cache.clear()
        api.con = old
        con.close()


def test_popular_roles_facet_and_filter():
    from app import api

    rows = [{"title": t} for t in ["محاسب", "محاسبة مالية", "Accountant", "موظف مبيعات", "مندوب مبيعات", "بائعة",
                                   "معلم مشاوي", "عاملة جلي", "مجلد كتب"]]
    pop = {p["label"]: p["count"] for p in api._popular_roles(rows)}
    assert pop["محاسب"] == 3 and pop["مبيعات"] == 3
    assert "تدريس" not in pop  # «معلم مشاوي» is a craftsman, not a teacher
    rx = dict((lbl, rx) for lbl, _, rx in api._POPULAR_RX)
    from app.arabic import fold
    assert rx["مطاعم وكافيهات"].search(fold("عاملة جلي")) and not rx["مطاعم وكافيهات"].search(fold("مجلد كتب"))
