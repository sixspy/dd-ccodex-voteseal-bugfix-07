"""争用失败测：双路并发抢「委托双边互斥」。

同一委托边（from → to）两路并发起笔：只允许一路成交，
败方只留痕，不得出现成功句；源/目标算力各只动一次。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import db as dbmod  # noqa: E402

_DB_PATH = ROOT / "data" / "test_bug_dlg_dst_race.db"
dbmod.DB_PATH = _DB_PATH

from app import app  # noqa: E402
from duel_dlg_skip_dst import duel_dlg_skip_dst  # noqa: E402


@pytest.fixture(scope="module")
def client():
    dbmod.DB_PATH = _DB_PATH
    if _DB_PATH.exists():
        _DB_PATH.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c
    if _DB_PATH.exists():
        _DB_PATH.unlink()


def _login(client, user="admin", password="admin123"):
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _power(client, h, address):
    rows = client.get("/api/power/delegates", headers=h).json()
    return float(next(x for x in rows if x["address"] == address)["voting_power"])


def test_race_dual_request_only_one_wins(client):
    h = _login(client)
    src, dst = "0xAAA1", "0xBBB2"
    before_src = _power(client, h, src)
    before_dst = _power(client, h, dst)
    before_total = sum(float(x["voting_power"]) for x in client.get("/api/power/delegates", headers=h).json())
    stamp = int(time.time() * 1000)

    bodies = [
        {
            "code": f"DLG-RACE-{stamp}-1",
            "from_address": src,
            "to_address": dst,
            "amount": 30,
        },
        {
            "code": f"DLG-RACE-{stamp}-2",
            "from_address": src,
            "to_address": dst,
            "amount": 30,
        },
    ]

    def send(body):
        r = client.post("/api/power/delegations", headers=h, json=body)
        return r.status_code, r.json()

    results = duel_dlg_skip_dst(send, bodies)
    ok = [r for r in results if r[0] == 200]
    losers = [r for r in results if r[0] != 200]

    assert len(ok) == 1, f"双边互斥：只允许一路成交，实际={[s for s, _ in results]}"
    assert len(losers) == 1
    status, payload = losers[0]
    assert status == 409, f"败方必须 409，实际={status}"
    assert "成功" not in str(payload), "败方只留痕，不得出现成功句"
    assert "code" in payload.get("detail", {})
    assert payload["detail"]["status"] == "rejected"

    # 源/目标各只动一次
    assert _power(client, h, src) == before_src - 30
    assert _power(client, h, dst) == before_dst + 30
    after_total = sum(float(x["voting_power"]) for x in client.get("/api/power/delegates", headers=h).json())
    assert after_total == before_total, "争用后总算力不得蒸发"

    # 败方留痕
    audits = client.get("/api/audit?limit=30", headers=h).json()
    rejected = [
        a for a in audits
        if a["action"] == "delegation.reject"
        and a["target"] in {bodies[0]["code"], bodies[1]["code"]}
    ]
    assert rejected, "败方路径必须只留痕"
    assert all("success" not in a["detail"].lower() for a in rejected)


def test_race_revoke_vs_delegation_conflict(client):
    """撤销与起笔同资源争用：败方不得写成功句。"""
    h = _login(client)
    stamp = int(time.time() * 1000)
    code = f"DLG-RACE-RV-{stamp}"
    r = client.post(
        "/api/power/delegations",
        headers=h,
        json={"code": code, "from_address": "0xCCC3", "to_address": "0xEEE5", "amount": 40},
    )
    assert r.status_code == 200, r.text
    before_total = sum(float(x["voting_power"]) for x in client.get("/api/power/delegates", headers=h).json())

    def send(body):
        if body["op"] == "revoke":
            rv = client.post(f"/api/power/delegations/{body['code']}/revoke", headers=h)
        else:
            rv = client.post("/api/power/delegations", headers=h, json=body["body"])
        try:
            payload = rv.json()
        except Exception:
            payload = {"raw": rv.text}
        return rv.status_code, payload

    results = duel_dlg_skip_dst(
        send,
        [
            {"op": "revoke", "code": code},
            {
                "op": "create",
                "body": {
                    "code": f"{code}-B",
                    "from_address": "0xCCC3",
                    "to_address": "0xEEE5",
                    "amount": 40,
                },
            },
        ],
    )
    assert any(s == 200 for s, _ in results), "至少一路应完成"
    after_total = sum(float(x["voting_power"]) for x in client.get("/api/power/delegates", headers=h).json())
    assert after_total == before_total, "争用后总算力不得蒸发"


def test_race_same_account_dual_request(client):
    """同一账号两笔并发同边委托：互斥必须仍成立（持锁人以请求为粒度）。"""
    h = _login(client)
    src, dst = "0xEEE5", "0xBBB2"
    for row in client.get("/api/power/delegations", headers=h).json():
        if row["status"] == "active" and {row["from_address"], row["to_address"]} == {src, dst}:
            client.post(f"/api/power/delegations/{row['code']}/revoke", headers=h)
    before_total = sum(float(x["voting_power"]) for x in client.get("/api/power/delegates", headers=h).json())
    stamp = int(time.time() * 1000)

    def send(body):
        r = client.post("/api/power/delegations", headers=h, json=body)
        return r.status_code, r.json()

    results = duel_dlg_skip_dst(
        send,
        [
            {"code": f"DLG-SAME-{stamp}-1", "from_address": src, "to_address": dst, "amount": 10},
            {"code": f"DLG-SAME-{stamp}-2", "from_address": src, "to_address": dst, "amount": 10},
        ],
    )
    assert sorted(s for s, _ in results) == [200, 409], f"同账号并发必须互斥，实际={[s for s, _ in results]}"
    after_total = sum(float(x["voting_power"]) for x in client.get("/api/power/delegates", headers=h).json())
    assert after_total == before_total, "争用后总算力不得蒸发"
    locks = client.get("/api/locks", headers=h).json()
    assert not [x for x in locks if x["resource_key"].startswith("delegation-edge:")], "委托边锁必须释放"
