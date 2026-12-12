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
    # the same newest jobs the page would otherwise ask for (varied: at most two per employer)
    newest = client.get("/api/jobs", params={"country": "sy", "sort": "recent", "limit": 30}).json()["jobs"]
    assert [j["id"] for j in boot["latest"]["sy"]["jobs"]] == [j["id"] for j in api.varied_latest(newest)]
    assert boot["meta"] and boot["sources"] >= 1


def test_newest_list_is_not_one_employer_eight_times():
    batch = [{"id": i, "employer": "وزارة الصحة", "source": "moh"} for i in range(1, 9)]
    others = [{"id": 20, "employer": "شركة الأمل", "source": "x"}, {"id": 21, "employer": None, "source": "salamjobs"},
              {"id": 22, "employer": "", "source": "salamjobs"}, {"id": 23, "employer": None, "source": "salamjobs"}]
    got = [r["id"] for r in api.varied_latest(batch + others)]
    assert got == [1, 2, 20, 21, 22, 3, 4, 5]  # two from the ministry, then the others, then the rest in order
    assert [r["id"] for r in api.varied_latest(batch[:3])] == [1, 2, 3]  # few ads: nothing is dropped


def test_data_block_cannot_end_the_script_early(monkeypatch):
    nasty = {"t": "</script><script>alert(1)</script>", "s": "a\u2028b\u2029c"}
    monkeypatch.setattr(api, "_boot_payload", lambda: nasty)
    script = api._boot_script()
    inner = BLOCK.fullmatch(script).group(1)
    assert "</" not in inner and "\u2028" not in inner and "\u2029" not in inner
    assert json.loads(inner) == nasty
