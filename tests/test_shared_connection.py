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
