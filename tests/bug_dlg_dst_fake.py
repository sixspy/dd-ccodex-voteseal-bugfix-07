"""失败测乙：委托算力页把单边扣减当成已转交假绿。

锚点：委托算力页若以「源地址已扣」冒充「双边已转交」，页面呈现即假绿。
本测只认证据：目标加计边在、目标差额为零、页面复核行 bidirectionally settled。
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

_DB_PATH = ROOT / "data" / "test_bug_dlg_dst_fake.db"
dbmod.DB_PATH = _DB_PATH

from app import app  # noqa: E402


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


def test_fake_b_power_page_rejects_single_side_as_settled(client):
    """委托算力页复核：单边扣减不得标为已转交。"""
    h = _login(client)
    code = f"DLG-FAKE-B-{int(time.time() * 1000)}"
    r = client.post(
        "/api/power/delegations",
        headers=h,
        json={"code": code, "from_address": "0xDDD4", "to_address": "0xCCC3", "amount": 60},
    )
    assert r.status_code == 200, r.text

    page = client.get("/api/power/delegations/settlement", headers=h)
    assert page.status_code == 200, page.text
    data = page.json()
    row = next(x for x in data["items"] if x["code"] == code)
    assert row["settled"] is True, "双边补齐后应结算"
    assert row["verdict"] == "bilateral_settled", "页面不得以单边扣减冒充已转交"
    assert float(row["dst_gap"]) == 0.0
    assert data["assumed_single_side"] == 0, "不得存在把单边当已转交的假绿行"


def test_fake_b_dashboard_does_not_show_fake_green(client):
    """总览假灯须异服务落点：单边假绿不得在总览置绿。"""
    h = _login(client)
    d = client.get("/api/dashboard", headers=h).json()
    assert d["delegation_integrity"]["single_side"] == 0
    assert d["delegation_integrity"]["verdict"] == "bilateral_ok"
    assert d["delegation_integrity"]["target_gap_total"] == 0.0


def test_fake_b_snapshot_page_marks_gap_not_ok(client):
    """投票快照页：存在目标差额时不得出「已封存即一致」的假绿。"""
    h = _login(client)
    snap = client.post(
        "/api/snapshots",
        headers=h,
        json={
            "code": f"SNAP-FAKE-B-{int(time.time() * 1000)}",
            "council_id": 1,
            "block_label": "fake-b",
        },
    )
    assert snap.status_code == 200, snap.text
    detail = snap.json()
    # 造一笔「源减目标未加」的历史脏数据，页面必须报差额而不得报一致
    import db as dbmod2

    with dbmod2.connect() as conn:
        row = conn.execute("SELECT * FROM delegates WHERE address='0xAAA1'").fetchone()
        conn.execute(
            "UPDATE delegates SET voting_power=voting_power-? WHERE id=?", (10, row["id"])
        )
        conn.commit()
    detail = client.get(f"/api/snapshots/{detail['id']}", headers=h).json()
    integrity = detail["power_integrity"]
    assert integrity["consistent"] is False
    assert float(integrity["delegation_gap_total"]) == 10.0
    assert integrity["verdict"] == "target_gap"
    assert "已转交" not in str(integrity.get("label", "")), "不得出现单边成功话术"
