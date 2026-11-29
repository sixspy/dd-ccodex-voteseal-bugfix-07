"""失败测甲：起笔委托后目标算力未增加（正式路径）。

锚点：委托正式记录在，而目标投票算力正式未加 —— 必须整笔回滚，
委托正式零增；源减 / 目标加同事务双边双写。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

_DB_PATH = ROOT / "data" / "test_bug_dlg_dst_red.db"
dbmod.DB_PATH = _DB_PATH

from app import app  # noqa: E402
import power_svc  # noqa: E402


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


def _delegate_power(client, h, address):
    rows = client.get("/api/power/delegates", headers=h).json()
    row = next(x for x in rows if x["address"] == address)
    return float(row["voting_power"])


def _total_power(client, h):
    rows = client.get("/api/power/delegates", headers=h).json()
    return sum(float(x["voting_power"]) for x in rows)


def _delegation_count(client, h, code):
    rows = client.get("/api/power/delegations", headers=h).json()
    return sum(1 for x in rows if x["code"] == code)


def _free_edge(client, h, src, dst):
    """测试隔离：释放该委托边上的活跃委托，避免与夹具用例互相踩踏。"""
    for row in client.get("/api/power/delegations", headers=h).json():
        if row["status"] == "active" and {row["from_address"], row["to_address"]} == {src, dst}:
            client.post(f"/api/power/delegations/{row['code']}/revoke", headers=h)


def _load_repro_fixture() -> dict:
    import json

    return json.loads(
        (ROOT / "fixtures" / "dlg_dst_repro.json").read_text(encoding="utf-8")
    )


def test_red_a_fixture_bilateral_repro(client):
    """点名夹具：起笔委托后目标算力未增加 —— 按 fixture 断言的期望值复现。"""
    fx = _load_repro_fixture()
    assert fx["name"] == "双边消缺复现夹具起笔委托后目标算力未增加"
    h = _login(client)
    src, dst, amount = fx["from_address"], fx["to_address"], fx["amount"]

    # 把委托边两端置为夹具口径
    for addr, name, power in (
        (src, "西岭金库", fx["before"]["from_power"]),
        (dst, "中庭金库", fx["before"]["to_power"]),
    ):
        r = client.post(
            "/api/power/delegates",
            headers=h,
            json={"address": addr, "display_name": name, "voting_power": power},
        )
        assert r.status_code == 200, r.text
    # 夹具锚定的边不得已有活跃委托
    _free_edge(client, h, src, dst)

    code = f"DLG-FX-{int(time.time() * 1000)}"
    r = client.post(
        "/api/power/delegations",
        headers=h,
        json={"code": code, "from_address": src, "to_address": dst, "amount": amount},
    )
    assert r.status_code == 200, r.text
    body = r.json()

    exp = fx["expected"]
    assert _delegate_power(client, h, src) == exp["from_power"], "夹具期望：源侧扣减后算力"
    assert _delegate_power(client, h, dst) == exp["to_power"], "夹具期望：目标必须加计（不得蒸发）"
    assert _delegate_power(client, h, src) + _delegate_power(client, h, dst) == exp["total_power"]
    assert float(body["target_gap"]) == exp["target_gap"]
    assert body["settled"] is True
    assert body["verdict"] == "bilateral_settled"


def test_red_a_formal_delegation_without_target_credit(client):
    """委托正式在而目标算力正式未加：整笔回滚口径的直接复现。"""
    h = _login(client)
    src, dst = "0xDDD4", "0xEEE5"
    _free_edge(client, h, src, dst)
    before_src = _delegate_power(client, h, src)
    before_dst = _delegate_power(client, h, dst)
    before_total = _total_power(client, h)
    code = f"DLG-RED-A-{int(time.time() * 1000)}"

    r = client.post(
        "/api/power/delegations",
        headers=h,
        json={"code": code, "from_address": src, "to_address": dst, "amount": 100},
    )
    assert r.status_code == 200, r.text

    after_src = _delegate_power(client, h, src)
    after_dst = _delegate_power(client, h, dst)
    after_total = _total_power(client, h)

    assert after_src == before_src - 100, "源地址应同事务扣减 100"
    assert after_dst == before_dst + 100, "目标地址必须同事务加计 100（不得只减源不加目标）"
    assert after_total == before_total, "总算力不得蒸发"

    body = r.json()
    assert "target_gap" in body, "委托回执必须给出目标差额"
    assert float(body["target_gap"]) == 0.0
    assert float(body["dst_before"]) == before_dst
    assert float(body["dst_after"]) == before_dst + 100


def test_red_a_missing_target_credit_rolls_back_whole(client, monkeypatch):
    """缺目标加计则整笔回滚：源扣减也撤销，委托正式零增。"""
    h = _login(client)
    src, dst = "0xAAA1", "0xBBB2"
    _free_edge(client, h, src, dst)
    before_src = _delegate_power(client, h, src)
    before_total = _total_power(client, h)
    code = f"DLG-RED-A-RB-{int(time.time() * 1000)}"

    # 注入：目标加计边失效
    monkeypatch.setattr(power_svc, "_credit_target", lambda conn, dst_id, amount: 0)

    r = client.post(
        "/api/power/delegations",
        headers=h,
        json={"code": code, "from_address": src, "to_address": dst, "amount": 50},
    )
    assert r.status_code == 409, f"缺目标加计必须拒绝，实际={r.status_code} {r.text}"
    assert _delegate_power(client, h, src) == before_src, "整笔回滚后源算力不得减少"
    assert _total_power(client, h) == before_total, "整笔回滚后总算力不得蒸发"
    assert _delegation_count(client, h, code) == 0, "委托正式零增"


def test_red_a_snapshot_keeps_bilateral_total(client):
    """投票快照页：委托双边后快照总算力不蒸发，目标行随之加计。"""
    h = _login(client)
    src, dst = "0xBBB2", "0xCCC3"
    _free_edge(client, h, src, dst)
    before_dst = _delegate_power(client, h, dst)
    before_active_total = sum(
        float(x["voting_power"])
        for x in client.get("/api/power/delegates", headers=h).json()
        if x["status"] == "active"
    )
    code = f"DLG-RED-A-SNAP-{int(time.time() * 1000)}"
    r = client.post(
        "/api/power/delegations",
        headers=h,
        json={"code": code, "from_address": src, "to_address": dst, "amount": 50},
    )
    assert r.status_code == 200, r.text

    snap = client.post(
        "/api/snapshots",
        headers=h,
        json={
            "code": f"SNAP-RED-A-{int(time.time() * 1000)}",
            "council_id": 1,
            "block_label": "red-a",
        },
    )
    assert snap.status_code == 200, snap.text
    detail = snap.json()
    rows = {x["address"]: float(x["power"]) for x in detail["rows"]}
    assert rows[dst] == before_dst + 50, "快照目标行必须体现加计"
    assert float(detail["total_power"]) == before_active_total, "快照总算力不得蒸发"
    assert detail["power_integrity"]["consistent"] is True
    assert float(detail["power_integrity"]["delegation_gap_total"]) == 0.0


def test_red_a_audit_and_timeline_record_code_and_gap(client):
    """审计 / 时间线：委托留痕必须写清委托号与目标差额。"""
    h = _login(client)
    _free_edge(client, h, "0xEEE5", "0xDDD4")
    code = f"DLG-RED-A-AUD-{int(time.time() * 1000)}"
    r = client.post(
        "/api/power/delegations",
        headers=h,
        json={"code": code, "from_address": "0xEEE5", "to_address": "0xDDD4", "amount": 20},
    )
    assert r.status_code == 200, r.text

    audits = client.get("/api/audit?limit=20", headers=h).json()
    entry = next(x for x in audits if x["action"] == "delegation.create" and x["target"] == code)
    assert "gap=0" in entry["detail"], "审计留痕必须写目标差额"
    assert "src=0xEEE5:" in entry["detail"]
    assert "dst=0xDDD4:" in entry["detail"]

    timeline = client.get("/api/history/timeline", headers=h).json()
    tl = next(x for x in timeline if x.get("action") == "delegation.create" and x.get("target") == code)
    assert "gap=0" in tl["detail"]
