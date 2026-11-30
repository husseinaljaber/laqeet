"""Plain-language search: «محاسب بدمشق دوام جزئي» becomes keywords + filters."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import api, db, nlsearch as nls
from app.models import Job

client = TestClient(api.app)
NOW = datetime.now(timezone.utc).isoformat(timespec="seconds")


def chips(q):
    p = nls.parse(q)
    return p.text, {(c.kind, c.value) for c in p.chips}


@pytest.mark.parametrize("q, text, expected", [
    ("بدي شغل محاسبة بدمشق دوام جزئي بلا خبرة", "محاسبة", {("city", "دمشق"), ("shift", "part"), ("exp", "none")}),
    ("ممرضة بحلب للبنات", "ممرضة", {("city", "حلب"), ("gender", "female")}),
    ("مهندس مدني بالمنظمات", "مهندس مدني", {("sector", "ngo")}),
    ("شغل من البيت", "", {("shift", "remote")}),
    ("سائق باستنبول", "سائق", {("city", "إسطنبول"), ("country", "tr")}),
    ("معي بكالوريا بدي شغل بحمص", "", {("edu", "secondary"), ("city", "حمص")}),
    ("خبرتي 3 سنين مبرمج", "مبرمج", {("exp", "3")}),
    ("عندي خبرة سنتين", "", {("exp", "2")}),
    ("ريف دمشق كاشير", "كاشير", {("city", "ريف دمشق")}),
    ("طبيب اسنان بالمزة", "طبيب اسنان", {("city", "دمشق")}),
    ("وظائف حكومية جديدة", "", {("sector", "gov"), ("new", "1")}),
    ("بدي شغل بتركيا", "", {("country", "tr")}),
    ("خريج معهد", "", {("edu", "institute")}),
])
def test_understands_common_phrases(q, text, expected):
    assert chips(q) == (text, expected)


@pytest.mark.parametrize("q", ["محاسب", "مدرس معهد", "مدرس خاص", "Accountant", "مندوب مبيعات"])
def test_job_titles_are_left_alone(q):
    """Words that are part of a job title must not turn into filters."""
    assert chips(q) == (q, set())


def test_chip_span_is_the_text_to_remove():
    p = nls.parse("محاسب بدمشق دوام جزئي")
    spans = {c.kind: c.span for c in p.chips}
    assert spans == {"city": "بدمشق", "shift": "دوام جزئي"}
    # removing a chip's span and searching again drops exactly that filter
    again = nls.parse("محاسب بدمشق دوام جزئي".replace(spans["city"], ""))
    assert {c.kind for c in again.chips} == {"shift"}


def test_experience_buckets():
    assert nls.exp_codes("none") == "unk"
    assert nls.exp_codes("2") == "unk,low"
    assert nls.exp_codes("3") == "unk,low,mid"
    assert nls.exp_codes("7") is None
    assert nls.exp_codes(None) is None


_IDS: list[int] = []


def teardown_module():
    """The test database is shared between files: leave it as we found it."""
    for jid in _IDS:
        api.con.execute("DELETE FROM job_sources WHERE job_id=?", (jid,))
        api.con.execute("DELETE FROM jobs_fts WHERE job_id=?", (jid,))
        api.con.execute("DELETE FROM jobs WHERE id=?", (jid,))
    api.con.commit()


def setup_module():
    for title, kw in [
        ("مترجم دوام جزئي", dict(cities=["دمشق"], shift="دوام جزئي", education="bachelor")),
        ("مترجم", dict(cities=["حلب"], shift="دوام كامل", education="bachelor")),
        ("مدخل بيانات", dict(cities=["دمشق"], tags=["عن بعد"], education="secondary")),
        ("سكرتيرة", dict(cities=["دمشق"], gender="female", education="secondary")),
    ]:
        jid, _ = db.upsert(api.con, Job(title=title, source="wazafne", post_url=f"https://t.me/nl/{abs(hash(title)) % 10**6}",
                                        posted_at=NOW, **kw))
        _IDS.append(jid)
    api.con.commit()


def _search(q, **p):
    return client.get("/api/jobs", params={"q": q, "smart": 1, **p}).json()


def test_api_applies_understood_filters():
    d = _search("مترجم بدمشق دوام جزئي")
    assert [j["title"] for j in d["jobs"]] == ["مترجم دوام جزئي"]
    assert {c["label"] for c in d["understood"]} == {"دمشق", "دوام جزئي"}
    assert {j["title"] for j in _search("شغل من البيت")["jobs"]} == {"مدخل بيانات"}


def test_query_city_wins_over_the_city_filter_sent_by_the_app():
    d = _search("مترجم بحلب", city="دمشق")
    assert [j["title"] for j in d["jobs"]] == ["مترجم"]


def test_typo_is_corrected_when_nothing_matches():
    d = _search("مترحم")
    assert d["corrected"] and d["total"] >= 1


def test_plain_search_unchanged_without_smart():
    d = client.get("/api/jobs", params={"q": "مترجم بدمشق"}).json()
    assert d["understood"] == []


# ---------------------------------------------------------------- sharing (preview picture + app links)
def test_shared_job_page_has_a_preview_picture():
    jid = _IDS[0]
    page = client.get(f"/j/{jid}").text
    assert f'/j/{jid}/card.png"' in page and "summary_large_image" in page
    r = client.get(f"/j/{jid}/card.png", follow_redirects=False)
    if r.status_code == 200:
        assert r.headers["content-type"] == "image/png" and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    else:  # no Arabic shaping on this machine: falls back to the logo
        assert r.status_code == 302 and r.headers["location"].endswith("icon-512.png")
    assert client.get("/j/999999999/card.png").status_code == 404


def test_app_link_files_only_when_configured(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "APP_SHA256", [])
    monkeypatch.setattr(config, "TWA_PACKAGE", "")
    monkeypatch.setattr(config, "APP_IOS_TEAM_ID", "")
    assert client.get("/.well-known/assetlinks.json").status_code == 404
    assert client.get("/.well-known/apple-app-site-association").status_code == 404
    monkeypatch.setattr(config, "APP_SHA256", ["AA:BB"])
    monkeypatch.setattr(config, "APP_IOS_TEAM_ID", "TEAM123")
    links = client.get("/.well-known/assetlinks.json").json()
    assert links[0]["target"] == {"namespace": "android_app", "package_name": "com.laqeet.app", "sha256_cert_fingerprints": ["AA:BB"]}
    aasa = client.get("/.well-known/apple-app-site-association").json()
    assert aasa["applinks"]["details"][0]["appIDs"] == ["TEAM123.com.laqeet.app"]


# ---------------------------------------------------------------- the web app at /app (iPhone)
def test_web_app_is_sent_precompressed_and_cached(tmp_path, monkeypatch):
    import brotli
    from app import config
    (tmp_path / "canvaskit").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "main.dart.js").write_text("console.log(1)" * 1000)
    (tmp_path / "main.dart.js.br").write_bytes(brotli.compress(("console.log(1)" * 1000).encode()))
    (tmp_path / "canvaskit" / "canvaskit.wasm").write_bytes(b"\0asm" * 2000)
    monkeypatch.setattr(config, "APP_WEB_DIR", tmp_path)
    r = client.get("/app/main.dart.js", headers={"Accept-Encoding": "br"})
    assert r.headers["content-encoding"] == "br" and r.text == "console.log(1)" * 1000
    assert r.headers["cache-control"].startswith("no-cache")   # changes with every build: revalidated
    again = client.get("/app/main.dart.js", headers={"Accept-Encoding": "br", "If-None-Match": r.headers["etag"]})
    assert again.status_code == 304
    plain = client.get("/app/main.dart.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.text == "console.log(1)" * 1000
    (tmp_path / "canvaskit" / "canvaskit.js").write_text("var x=1;" * 600)
    assert "max-age=604800" in client.get("/app/canvaskit/canvaskit.js").headers["cache-control"]
    wasm = client.get("/app/canvaskit/canvaskit.wasm")
    assert wasm.headers["content-type"] == "application/wasm" and "max-age=604800" in wasm.headers["cache-control"]
    assert client.get("/app/").text == "<html>app</html>"
    assert client.get("/app", follow_redirects=False).status_code == 301
    assert client.get("/app/main.dart.js.br").status_code == 404
    assert client.get("/app/..%2f..%2fapp%2fconfig.py").status_code == 404
    assert client.head("/app/main.dart.js").status_code == 200


def test_similar_jobs_same_field_and_city_first_never_itself_or_its_repost():
    base = dict(source="wazafne", posted_at=NOW, education="bachelor", field="business")
    ids = {}
    for key, title, city in [("me", "محاسب مالي", "حمص"), ("repost", "محاسب مالي", "حمص"), ("near", "محاسب تكاليف", "حمص"),
                             ("far", "محاسب", "درعا"), ("other_field", "ممرض", "حمص")]:
        extra = dict(field="health") if key == "other_field" else {}
        jid, _ = db.upsert(api.con, Job(title=title, post_url=f"https://t.me/sim/{key}", cities=[city],
                                        employer="مؤسسة النور" if key in ("me", "repost") else None, **{**base, **extra}))
        ids[key] = jid
        _IDS.append(jid)
    api.con.commit()
    got = [j["id"] for j in client.get(f"/api/jobs/{ids['me']}/similar").json()["jobs"]]
    assert ids["me"] not in got and ids["other_field"] not in got
    assert got.index(ids["near"]) < got.index(ids["far"])  # same city and shared title word first
    assert client.get("/api/jobs/999999999/similar").status_code == 404


def test_short_suggestions_for_the_app():
    long = "مترجم لغة إنكليزية (دوام جزئي، خبرة سنتين) شركة كبيرة، دمشق"
    jid, _ = db.upsert(api.con, Job(title=long, source="wazafne", post_url="https://t.me/sug/1", posted_at=NOW, cities=["دمشق"]))
    _IDS.append(jid)
    api.con.commit()
    every = [s["text"] for s in client.get("/api/suggest", params={"q": "مترج"}).json()["suggestions"]]
    short = [s["text"] for s in client.get("/api/suggest", params={"q": "مترج", "short": 1}).json()["suggestions"]]
    assert long in every and long not in short
    assert short and all(len(t) <= 32 for t in short)
