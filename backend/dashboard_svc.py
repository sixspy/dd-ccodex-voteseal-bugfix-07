"""总览。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import PRODUCT_META, connect
from power_svc import delegation_ledger

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(user=Depends(current_user)):
    with connect() as conn:
        def c(sql: str) -> int:
            return conn.execute(sql).fetchone()[0]

        by_status = {
            r["status"]: r["c"]
            for r in conn.execute(
                "SELECT status, COUNT(*) c FROM proposals GROUP BY status"
            ).fetchall()
        }
        queue_ready = c("SELECT COUNT(*) FROM timelock_queue WHERE status='ready'")
        queue_queued = c("SELECT COUNT(*) FROM timelock_queue WHERE status='queued'")
        frozen_snaps = c("SELECT COUNT(*) FROM power_snapshots WHERE status='frozen'")
        # BUGFIX-07：委托双边证据（异服务落点），单边扣减不得当已转交假绿
        ledger = delegation_ledger(conn)
        active_delegates = c("SELECT COUNT(*) FROM delegates WHERE status='active'")
        return {
            "product": PRODUCT_META["name"],
            "domain": PRODUCT_META["domain"],
            "sub": PRODUCT_META["sub"],
            "skeleton": PRODUCT_META["skeleton"],
            "councils": c("SELECT COUNT(*) FROM councils"),
            "active_delegates": active_delegates,
            "frozen_snapshots": frozen_snaps,
            "proposals_by_status": by_status,
            "timelock_queued": queue_queued,
            "timelock_ready": queue_ready,
            "receipts": c("SELECT COUNT(*) FROM execution_receipts"),
            "vetoes": c("SELECT COUNT(*) FROM veto_records"),
            "open_locks": c("SELECT COUNT(*) FROM resource_locks"),
            "delegation_integrity": {
                "active_edges": ledger["active_edges"],
                "single_side": ledger["single_side"],
                "target_gap_total": ledger["target_gap_total"],
                "verdict": "bilateral_ok" if ledger["single_side"] == 0 else "target_gap",
            },
        }
