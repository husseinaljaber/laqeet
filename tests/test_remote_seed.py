"""A sleeping free server boots from the newest snapshot GitHub published, not the one baked into the code."""
import gzip
import json

import httpx

from app import config, db, seed


def _write(path, stamp):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        head = {"jobs_cols": ["id"], "fts": True}
        if stamp:
            head["generated_at"] = stamp
        f.write(json.dumps(head) + "\n")


def _serve(monkeypatch, body):
    real = httpx.stream

    def fake(method, url, **kw):
        transport = httpx.MockTransport(lambda req: httpx.Response(200, content=body))
        client = httpx.Client(transport=transport)
        return client.stream(method, url)
    monkeypatch.setattr(httpx, "stream", fake)
    return real


def test_newer_remote_seed_is_used(tmp_path, monkeypatch):
    local, remote = tmp_path / "bundled.jsonl.gz", tmp_path / "r.jsonl.gz"
    _write(local, "2026-12-01T02:40:00+00:00")
    _write(remote, "2026-12-03T10:00:00+00:00")
    monkeypatch.setattr(config, "SEED_URL", "https://example.test/seed.jsonl.gz")
    _serve(monkeypatch, remote.read_bytes())
    got = db._newer_remote_seed(local, tmp_path)
    assert got and seed.seed_stamp(got) == "2026-12-03T10:00:00+00:00"


def test_older_or_broken_remote_seed_is_ignored(tmp_path, monkeypatch):
    local = tmp_path / "bundled.jsonl.gz"
    _write(local, "2026-12-03T10:00:00+00:00")
    monkeypatch.setattr(config, "SEED_URL", "https://example.test/seed.jsonl.gz")
    older = tmp_path / "o.jsonl.gz"
    _write(older, "2026-12-02T10:00:00+00:00")
    _serve(monkeypatch, older.read_bytes())
    assert db._newer_remote_seed(local, tmp_path) is None
    _serve(monkeypatch, b"<html>not found</html>")
    assert db._newer_remote_seed(local, tmp_path) is None
    assert not list(tmp_path.glob("seed_remote*"))


def test_old_bundled_seed_without_stamp_counts_as_older(tmp_path, monkeypatch):
    local, remote = tmp_path / "bundled.jsonl.gz", tmp_path / "r.jsonl.gz"
    _write(local, None)
    _write(remote, "2026-12-03T10:00:00+00:00")
    monkeypatch.setattr(config, "SEED_URL", "https://example.test/seed.jsonl.gz")
    _serve(monkeypatch, remote.read_bytes())
    assert db._newer_remote_seed(local, tmp_path)


def test_off_without_url(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SEED_URL", "")
    assert db._newer_remote_seed(tmp_path / "x", tmp_path) is None


def test_export_stamps_the_snapshot(tmp_path):
    con = db.connect(":memory:")
    out = tmp_path / "s.jsonl.gz"
    seed.export_seed(con, out)
    assert seed.seed_stamp(out).startswith("20")
