"""Launch from existing inspection identities without mutating the pool or scanning on a timer."""

import os
from .cases import DELIVERY
from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint
from ..exception_pool import inspections


def enabled():
    return os.getenv("ACCOUNTING_KERNEL_INSPECTIONS") == "1"


def snapshot(conn, actor, book_id, notice_id):
    b = AccessControl().book(conn, actor, book_id, "edit")
    item = conn.execute(
        "SELECT id,version,source_id,dedup_key,status FROM exception_pool_items WHERE id=? AND firm_id=? AND book_id=? AND company_id=?",
        (notice_id, actor.firm_id, book_id, b["company_id"]),
    ).fetchone()
    if not item or item["status"] == "resolved" or item["source_id"] != item["dedup_key"]:
        return None
    parts = item["dedup_key"].split(":", 2)
    if len(parts) != 3 or parts[0] != "inspection" or parts[1] not in {"close", "materials"}:
        return None
    evidence = None
    if parts[1] == "materials":
        evidence = conn.execute(
            "SELECT version,state FROM material_request_actions WHERE request_id=? AND book_id=? ORDER BY version DESC LIMIT 1",
            (parts[2], book_id),
        ).fetchone()
        if evidence and evidence["state"] == "accepted":
            return None
    return fingerprint([dict(item), dict(evidence) if evidence else None, b["period"]])


def current(conn, actor, row):
    return (
        not row["notice_id"]
        or snapshot(conn, actor, row["book_id"], row["notice_id"]) == row["notice_version"]
    )


def launch(rt, actor, book_id, notice_id):
    from .store import Start

    rt.check(book_id)
    if not enabled():
        raise AccountingError("主动调查未开启", 404)
    with rt.db.transaction(actor=actor) as conn:
        b = AccessControl().book(conn, actor, book_id, "review")
        version = snapshot(conn, actor, book_id, notice_id)
        if not version:
            raise AccountingError("提醒已变化或不可见", 404)
        report = inspections._report(rt.db, conn, actor, b, inspections.now(), refresh=False)
        if not any(
            not c.get("summary_only")
            and c["code"] in {"close", "materials"}
            and notice_id in c["pool_ids"]
            for c in report["checks"]
        ):
            raise AccountingError("请刷新主动检查", 409)
        # An explicit relaunch may replace a stopped investigation, never a live one.
        # Link each retry to the last run so concurrent clicks resolve to the same key.
        last = conn.execute(
            "SELECT r.* FROM kernel_runs r WHERE r.actor_id=? AND r.firm_id=? AND r.book_id=? "
            "AND r.notice_id=? AND r.notice_version=? AND NOT EXISTS ("
            "SELECT 1 FROM kernel_runs n WHERE n.parent_run_id=r.id AND n.notice_id=r.notice_id "
            "AND n.notice_version=r.notice_version) ORDER BY r.created_ms DESC,r.id LIMIT 1",
            (actor.user_id, actor.firm_id, book_id, notice_id, version),
        ).fetchone()
        parent = None
        if last:
            prior = rt._view(conn, actor, rt.row(conn, actor, last["id"]))
            if prior["state"] not in {"cancelled", "failed", "stale"}:
                return prior
            parent = prior["id"]
    return rt.start(
        actor,
        Start(
            book_id=book_id,
            period=b["period"],
            goal=DELIVERY,
            parent_run_id=parent,
            idempotency_key="inspection-" + (fingerprint([version, parent]) if parent else version),
        ),
        notice=(notice_id, version),
    )
