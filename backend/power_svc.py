"""委托算力：源减 / 目标加同事务双写，缺目标加计则整笔回滚。"""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list
from locks import release, try_acquire

router = APIRouter(prefix="/api/power", tags=["power"])

# 委托双边互斥争用键：以委托边为资源
EDGE_LOCK_PREFIX = "delegation-edge"


class DelegateIn(BaseModel):
    address: str
    display_name: str
    voting_power: float = Field(gt=0)
    note: str = ""


class DelegationIn(BaseModel):
    code: str
    from_address: str
    to_address: str
    amount: float = Field(gt=0)
    note: str = ""


class DelegationRejected(Exception):
    """缺目标加计：整笔回滚，委托正式零增。"""


class _EdgeBusy(Exception):
    def __init__(self, holder: str | None):
        self.holder = holder


class _EdgeConflict(Exception):
    """同一委托边已有活跃委托：双边互斥败方。"""

    def __init__(self, code: str):
        self.code = code


def edge_key(from_address: str, to_address: str) -> str:
    return f"{EDGE_LOCK_PREFIX}:{from_address}->{to_address}"


@contextmanager
def _write_txn(conn):
    """同事务双写：立即取写锁，异常整笔回滚。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _credit_target(conn, dst_id: int, amount: float) -> int:
    """目标加计边：必须恰好命中一行，否则返回 0 触发整笔回滚。"""
    cur = conn.execute(
        "UPDATE delegates SET voting_power=voting_power+? WHERE id=?", (amount, dst_id)
    )
    return cur.rowcount


def _record_reject(conn, actor: str, code: str, reason: str, gap: float) -> None:
    """败方路径只留痕：写审计，不落委托正式行、不写成功句。"""
    with _write_txn(conn):
        audit(
            conn,
            actor,
            "delegation.reject",
            code,
            f"status=rejected reason={reason} gap={gap}",
        )


def _release_edge(conn, key: str, holder: str) -> None:
    with _write_txn(conn):
        release(conn, key, holder)


@router.get("/delegates")
def list_delegates(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM delegates ORDER BY voting_power DESC").fetchall())


@router.post("/delegates")
def upsert_delegate(body: DelegateIn, user=Depends(require_roles("admin"))):
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM delegates WHERE address=?", (body.address,)
        ).fetchone()
        now = time.time()
        if existing:
            conn.execute(
                "UPDATE delegates SET display_name=?, voting_power=?, status='active', note=? WHERE id=?",
                (body.display_name, body.voting_power, body.note, existing["id"]),
            )
            audit(conn, user["username"], "delegate.update", body.address, str(body.voting_power))
        else:
            conn.execute(
                "INSERT INTO delegates(address,display_name,voting_power,status,joined_at,note) "
                "VALUES(?,?,?,?,?,?)",
                (body.address, body.display_name, body.voting_power, "active", now, body.note),
            )
            audit(conn, user["username"], "delegate.create", body.address, str(body.voting_power))
        conn.commit()
        return row_to_dict(
            conn.execute("SELECT * FROM delegates WHERE address=?", (body.address,)).fetchone()
        )


@router.get("/delegations")
def list_delegations(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM delegations ORDER BY id DESC").fetchall())


@router.post("/delegations")
def create_delegation(body: DelegationIn, user=Depends(require_roles("admin", "delegate"))):
    """甲路径：双边同事务双写；缺目标加计整笔回滚，正式零增。"""
    key = edge_key(body.from_address, body.to_address)
    # 每请求独立持锁人：同一账号并发两笔也不得同持
    holder = f"{user['username']}#{body.code}"
    with connect() as conn:
        acquired = False
        try:
            with _write_txn(conn):
                if conn.execute(
                    "SELECT 1 FROM delegations WHERE code=?", (body.code,)
                ).fetchone():
                    raise HTTPException(409, "委托单号已存在")
                if not try_acquire(conn, key, holder, "create-delegation"):
                    lock_row = conn.execute(
                        "SELECT holder FROM resource_locks WHERE resource_key=?", (key,)
                    ).fetchone()
                    raise _EdgeBusy(lock_row["holder"] if lock_row else None)

                src = conn.execute(
                    "SELECT * FROM delegates WHERE address=?", (body.from_address,)
                ).fetchone()
                if not src or src["status"] != "active":
                    raise HTTPException(404, "委托方不存在或已停用")
                dst = conn.execute(
                    "SELECT * FROM delegates WHERE address=?", (body.to_address,)
                ).fetchone()
                if not dst:
                    raise HTTPException(404, "接收方地址未登记")
                if body.from_address == body.to_address:
                    raise HTTPException(409, "不得自委托")
                if body.amount > src["voting_power"]:
                    raise HTTPException(409, "委托数量超过可用算力")
                if conn.execute(
                    "SELECT 1 FROM delegations "
                    "WHERE from_address=? AND to_address=? AND status='active'",
                    (body.from_address, body.to_address),
                ).fetchone():
                    raise _EdgeConflict(body.code)

                src_before = float(src["voting_power"])
                dst_before = float(dst["voting_power"])
                # 源减与目标加同一事务：缺任一边即整笔回滚
                cur_src = conn.execute(
                    "UPDATE delegates SET voting_power=voting_power-? WHERE id=?",
                    (body.amount, src["id"]),
                )
                if cur_src.rowcount != 1:
                    raise DelegationRejected("源扣减未命中")
                if _credit_target(conn, dst["id"], body.amount) != 1:
                    raise DelegationRejected("目标加计未命中")
                src_after = float(
                    conn.execute(
                        "SELECT voting_power FROM delegates WHERE id=?", (src["id"],)
                    ).fetchone()[0]
                )
                dst_after = float(
                    conn.execute(
                        "SELECT voting_power FROM delegates WHERE id=?", (dst["id"],)
                    ).fetchone()[0]
                )
                if src_after != src_before - body.amount or dst_after != dst_before + body.amount:
                    raise DelegationRejected("双边回读不一致")
                target_gap = 0.0
                try:
                    conn.execute(
                        "INSERT INTO delegations("
                        "code,from_address,to_address,amount,status,created_at,note,"
                        "src_before,src_after,dst_before,dst_after,target_gap) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            body.code,
                            body.from_address,
                            body.to_address,
                            body.amount,
                            "active",
                            time.time(),
                            body.note,
                            src_before,
                            src_after,
                            dst_before,
                            dst_after,
                            target_gap,
                        ),
                    )
                except sqlite3.IntegrityError:
                    # 唯一活跃边兜底：双路并发双成时败方整笔回滚并留痕
                    raise _EdgeConflict(body.code)
                audit(
                    conn,
                    user["username"],
                    "delegation.create",
                    body.code,
                    f"src={body.from_address}:{_fmt(src_after)} "
                    f"dst={body.to_address}:{_fmt(dst_after)} gap={_fmt(target_gap)}",
                )
            acquired = True
        except _EdgeBusy as busy:
            _record_reject(conn, user["username"], body.code, "edge-contended", body.amount)
            raise HTTPException(
                409,
                {
                    "status": "rejected",
                    "code": body.code,
                    "reason": "delegation edge contended",
                    "holder": busy.holder,
                },
            )
        except _EdgeConflict as conflict:
            _record_reject(conn, user["username"], conflict.code, "edge-active-conflict", body.amount)
            raise HTTPException(
                409,
                {
                    "status": "rejected",
                    "code": conflict.code,
                    "reason": "delegation edge already active",
                    "target_gap": body.amount,
                },
            )
        except DelegationRejected as rejected:
            _record_reject(conn, user["username"], body.code, str(rejected), body.amount)
            raise HTTPException(
                409,
                {
                    "status": "rejected",
                    "code": body.code,
                    "reason": "target credit missing; whole delegation rolled back",
                    "target_gap": body.amount,
                    "detail": str(rejected),
                },
            )
        finally:
            if acquired:
                _release_edge(conn, key, holder)

        row = conn.execute("SELECT * FROM delegations WHERE code=?", (body.code,)).fetchone()
        out = row_to_dict(row) or {"code": body.code, "status": "rolled_back"}
        out["target_gap"] = float(out.get("target_gap") or 0.0)
        out["settled"] = True
        out["verdict"] = "bilateral_settled"
        return out


@router.post("/delegations/{code}/revoke")
def revoke_delegation(code: str, user=Depends(require_roles("admin", "delegate"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM delegations WHERE code=?", (code,)).fetchone()
        if not row:
            raise HTTPException(404, "委托单不存在")
        if row["status"] != "active":
            raise HTTPException(409, "委托单不可撤销")
        src = conn.execute("SELECT * FROM delegates WHERE address=?", (row["from_address"],)).fetchone()
        dst = conn.execute("SELECT * FROM delegates WHERE address=?", (row["to_address"],)).fetchone()
        if not src or not dst:
            raise HTTPException(409, "委托地址缺失")
        if dst["voting_power"] < row["amount"]:
            raise HTTPException(409, "接收方算力不足以回退")
        conn.execute(
            "UPDATE delegates SET voting_power=voting_power-? WHERE id=?",
            (row["amount"], dst["id"]),
        )
        conn.execute(
            "UPDATE delegates SET voting_power=voting_power+? WHERE id=?",
            (row["amount"], src["id"]),
        )
        conn.execute("UPDATE delegations SET status='revoked' WHERE id=?", (row["id"],))
        audit(conn, user["username"], "delegation.revoke", code, "撤销委托")
        conn.commit()
        return row_to_dict(conn.execute("SELECT * FROM delegations WHERE code=?", (code,)).fetchone())


@router.get("/delegations/settlement")
def delegation_settlement(user=Depends(current_user)):
    """委托算力页复核：只认双边证据，单边扣减不得标已转交。"""
    with connect() as conn:
        rows = rows_to_list(
            conn.execute("SELECT * FROM delegations ORDER BY id DESC").fetchall()
        )
        items = []
        assumed_single_side = 0
        for r in rows:
            gap = r.get("target_gap")
            if gap is None:
                gap = 0.0 if r["status"] != "active" else float(r["amount"])
            gap = float(gap)
            settled = r["status"] != "active" or gap == 0.0
            if r["status"] == "active" and gap != 0.0:
                assumed_single_side += 1
            items.append(
                {
                    "code": r["code"],
                    "from_address": r["from_address"],
                    "to_address": r["to_address"],
                    "amount": r["amount"],
                    "status": r["status"],
                    "dst_gap": gap,
                    "settled": settled,
                    "verdict": "bilateral_settled" if settled else "target_gap",
                }
            )
        return {
            "items": items,
            "assumed_single_side": assumed_single_side,
            "verdict": "bilateral_ok" if assumed_single_side == 0 else "target_gap",
        }


def delegation_ledger(conn) -> dict:
    """活跃委托边的双边证据汇总：单边笔数与目标差额合计。"""
    gaps = []
    for r in conn.execute("SELECT amount,target_gap FROM delegations WHERE status='active'").fetchall():
        gap = r["target_gap"]
        gaps.append(float(r["amount"]) if gap is None else float(gap))
    return {
        "active_edges": len(gaps),
        "single_side": sum(1 for g in gaps if g > 0),
        "target_gap_total": sum(gaps),
    }


def snapshot_integrity(conn, snap, rows) -> dict:
    """快照双边证据：快照行合计 vs 声明总算力，叠加委托目标差额。

    草稿未封存时须与在册活跃算力对得上；冻结快照按块高封存，只对行内合计。
    """
    declared = float(snap["total_power"])
    rows_total = sum(float(x["power"]) for x in rows)
    ledger = delegation_ledger(conn)
    row_gap = declared - rows_total
    active_gap = 0.0
    if snap["status"] == "draft":
        active_total = sum(
            float(r["voting_power"])
            for r in conn.execute(
                "SELECT voting_power FROM delegates WHERE status='active'"
            ).fetchall()
        )
        active_gap = declared - active_total
    gap_total = abs(row_gap) + abs(active_gap) + ledger["target_gap_total"]
    consistent = gap_total == 0.0
    return {
        "declared_total": declared,
        "rows_total": rows_total,
        "row_gap": row_gap,
        "active_gap": active_gap,
        "delegation_gap_total": gap_total,
        "single_side_edges": ledger["single_side"],
        "consistent": consistent,
        "verdict": "consistent" if consistent else "target_gap",
        "label": "双边算力一致" if consistent else "目标差额待补",
    }
