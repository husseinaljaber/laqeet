"""The web server's one connection is used by many threads at once: no visitor may get another one's half-read answer."""
from concurrent.futures import ThreadPoolExecutor

from app import db


def test_same_query_from_many_threads(tmp_path):
    con = db.connect(tmp_path / "s.db", shared=True)
    con.execute("CREATE TABLE t (a INTEGER, b TEXT)")
    con.executemany("INSERT INTO t VALUES (?,?)", [(i, str(i)) for i in range(300)])
    con.commit()

    def ask(_):
        rows = con.execute("SELECT a, b FROM t WHERE a>=? ORDER BY a", (0,)).fetchall()
        one = con.execute("SELECT count(*) AS n FROM t").fetchone()
        return len(rows) == 300 and all(str(r["a"]) == r["b"] for r in rows) and one["n"] == 300

    with ThreadPoolExecutor(12) as ex:
        assert all(ex.map(ask, range(400)))


def test_answers_behave_like_a_cursor(tmp_path):
    con = db.connect(tmp_path / "s.db", shared=True)
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, a TEXT)")
    cur = con.execute("INSERT INTO t (a) VALUES ('x')")
    assert (cur.lastrowid, cur.rowcount, cur.fetchone()) == (1, 1, None)
    con.execute("INSERT INTO t (a) VALUES ('y')")
    cur = con.execute("SELECT a FROM t ORDER BY id")
    assert cur.fetchone()["a"] == "x" and [r["a"] for r in cur] == ["y"] and cur.fetchone() is None


def test_short_links_and_not_found_page():
    from fastapi.testclient import TestClient
    from app import api
    c = TestClient(api.app)
    assert c.get("/employer").status_code == 200 and "انشر" in c.get("/employer").text
    for path in ("/no-such-page", "/a/b", "/j/999999999"):
        r = c.get(path)
        assert r.status_code == 404 and "هالصفحة مو موجودة" in r.text
    r = c.get("/api/no-such")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")


def test_a_waiting_write_does_not_stop_readers(tmp_path):
    import sqlite3
    import threading
    import time
    con = db.connect(tmp_path / "w.db", shared=True)
    con.execute("CREATE TABLE t (a INTEGER)")
    con.commit()
    collector = sqlite3.connect(tmp_path / "w.db", isolation_level=None, check_same_thread=False)
    collector.execute("BEGIN IMMEDIATE")
    collector.execute("INSERT INTO t VALUES (1)")
    done = []

    def visit():
        con.execute("INSERT INTO t VALUES (2)")
        con.commit()
        done.append(1)

    th = threading.Thread(target=visit)
    th.start()
    time.sleep(0.2)
    t0 = time.monotonic()
    for _ in range(5):
        assert con.execute("SELECT count(*) FROM t").fetchone()[0] == 0
    assert time.monotonic() - t0 < 1 and not done
    collector.execute("COMMIT")
    th.join(5)
    assert done and con.execute("SELECT count(*) FROM t").fetchone()[0] == 2
