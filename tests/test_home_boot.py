"""The home page arrives with its first numbers and newest jobs inside it, so nothing waits for /api on first paint."""
import json
import re
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app import api, db
from app.models import Job

client = TestClient(api.app)
BLOCK = re.compile(r'<script type="application/json" id="laqeetBoot">(.*?)</script>', re.S)


def setup_module():
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for i, title in enumerate(["محاسب مبيعات", "مهندس مدني", "سائق توصيل"]):
        db.upsert(api.con, Job(title=title, source="wazafne", post_url=f"https://t.me/boot/{i}", posted_at=now, cities=["دمشق"]))
    api.con.commit()


def test_home_page_carries_numbers_and_newest_jobs():
    api._refresh_boot()
    r = client.get("/")
    assert r.status_code == 200
    assert "no-cache" in r.headers["cache-control"]
    blocks = BLOCK.findall(r.text)
    assert len(blocks) == 1
    boot = json.loads(blocks[0])
    assert boot["stats"]["open_sy"] >= 3
    assert len(boot["stats"]["by_country"]["sy"]["daily"]) == 14
    # the same newest jobs the page would otherwise ask for
    want = client.get("/api/jobs", params={"country": "sy", "sort": "recent", "limit": 8}).json()["jobs"]
    assert [j["id"] for j in boot["latest"]["sy"]["jobs"]] == [j["id"] for j in want]
    assert boot["meta"] and boot["sources"] >= 1


def test_data_block_cannot_end_the_script_early(monkeypatch):
    nasty = {"t": "</script><script>alert(1)</script>", "s": "a b c"}
    monkeypatch.setattr(api, "_boot_payload", lambda: nasty)
    script = api._boot_script()
    inner = BLOCK.fullmatch(script).group(1)
    assert "</" not in inner and " " not in inner and " " not in inner
    assert json.loads(inner) == nasty
