"""OPT02 付款来源与资金授权：来源/结算状态、在途占用、显式授权与影响盘点。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.database import Database
from ..accounting.domain import AccountingError, Actor

ACTIVE_ORDER_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "queued_for_bank",
    "submitted",
    "bank_unknown",
)
FUNDING_ROLES = ("payment_maker", "payment_approver")
FUNDING_ROLE_LABELS = {
    "payment_maker": "付款制单人（显式资金授权）",
    "payment_approver": "付款审批人（显式资金授权）",
}
POLICY_MODES = ("legacy", "explicit")
SOURCE_STATUSES = ("payable", "already_paid", "manual_review", "closed")
SETTLEMENT_STATUSES = ("unpaid", "partial", "paid", "refunded", "unknown")
PLACEHOLDER_ACCOUNTS = {"", "-", "未提供", "未知", "无"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_reason(reason: str, message: str = "必须写明理由") -> str:
    text = (reason or "").strip()
    if len(text) < 3 or len(text) > 1000:
        raise AccountingError(message, status=422)
    return text


def require_account(payee_account: str) -> str:
    account = (payee_account or "").strip()
    if account in PLACEHOLDER_ACCOUNTS:
        raise AccountingError("缺少收款账号，禁止用占位内容发起付款", status=422)
    return account


def stable_source_key(
    source_type: str,
    *,
    source_ref: str = "",
    oa_event_id: str = "",
    oa_snapshot_id: str | None = None,
    approval_no: str = "",
    payment_no: str = "",
    supplier_name: str = "",
    amount_cents: int = 0,
    payment_date: str = "",
    invoice_no: str = "",
) -> str:
    """稳定业务来源键：来自业务事件/申请/快照，不使用单次导入行号。"""
    ref = (source_ref or "").strip()
    if ref and not ref.startswith(f"{source_type}:row-") and not ref.startswith("manual:"):
        if ref.startswith(("oa_approval:", "oa_event:", "oa_snapshot:", "oa_payment:", "ref:")):
            return ref[:200]
        return f"ref:{ref}"[:200]
    if approval_no.strip():
        return f"oa_approval:{approval_no.strip()}"[:200]
    if (oa_event_id or "").strip():
        return f"oa_event:{oa_event_id.strip()}"[:200]
    if oa_snapshot_id:
        return f"oa_snapshot:{oa_snapshot_id}"[:200]
    if payment_no.strip():
        return f"oa_payment:{payment_no.strip()}"[:200]
    if source_type == "manual":
        return f"manual:{payment_date}:{supplier_name}:{invoice_no}"[:200]
    return f"request:{supplier_name}:{amount_cents}:{payment_date}:{invoice_no}"[:200]


def policy_mode(conn, book_id: str) -> str:
    row = conn.execute(
        "SELECT mode FROM book_funding_policies WHERE book_id=?", (book_id,)
    ).fetchone()
    return row["mode"] if row else "legacy"


def active_funding_roles(conn, actor: Actor, book_id: str) -> frozenset:
    rows = conn.execute(
        "SELECT auth_role FROM book_funding_authorizations "
        "WHERE book_id=? AND firm_id=? AND user_id=? AND state='active'",
        (book_id, actor.firm_id, actor.user_id),
    ).fetchall()
    return frozenset(row["auth_role"] for row in rows)


def reserved_cents(conn, source_id: str, exclude_order_id: str = "") -> int:
    placeholders = ",".join("?" for _ in ACTIVE_ORDER_STATUSES)
    params: list = [source_id, *ACTIVE_ORDER_STATUSES]
    sql = (
        "SELECT COALESCE(SUM(amount_cents),0) AS total FROM payment_orders "
        f"WHERE funding_source_id=? AND status IN ({placeholders})"
    )
    if exclude_order_id:
        sql += " AND id<>?"
        params.append(exclude_order_id)
    row = conn.execute(sql, params).fetchone()
    return int(row["total"] or 0)


def source_view(conn, row) -> dict:
    data = dict(row)
    reserved = reserved_cents(conn, data["id"])
    available = max(
        0,
        int(data["approved_amount_cents"]) - int(data["paid_amount_cents"]) - reserved,
    )
    return {
        "id": data["id"],
        "book_id": data["book_id"],
        "source_key": data["source_key"],
        "source_type": data["source_type"],
        "source_ref": data["source_ref"],
        "approval_status": data["approval_status"],
        "source_status": data["source_status"],
        "settlement_status": data["settlement_status"],
        "approved_amount_cents": int(data["approved_amount_cents"]),
        "paid_amount_cents": int(data["paid_amount_cents"]),
        "approved_period": data.get("approved_period") or "",
        "reserved_cents": reserved,
        "available_cents": available,
        "supplier_name": data["supplier_name"],
        "payee_account": data["payee_account"],
        "oa_event_id": data["oa_event_id"],
        "oa_snapshot_id": data["oa_snapshot_id"],
        "review_reason": data["review_reason"],
        "version": int(data["version"]),
        "created_at": data["created_at"],
        "updated_at": data["updated_at"],
        "payable": (
            data["source_status"] == "payable"
            and data["settlement_status"] in ("unpaid", "partial")
            and available > 0
        ),
    }


def mask_payee_account(account: str) -> str:
    """展示用脱敏收款账号：只保留首尾少量字符，不改变原始存储值。"""
    cleaned = "".join(ch for ch in str(account or "") if ch.isalnum())
    if not cleaned:
        return ""
    if len(cleaned) >= 8:
        return f"{cleaned[:4]} **** **** {cleaned[-4:]}"
    if len(cleaned) >= 4:
        return f"{cleaned[:2]}****{cleaned[-2:]}"
    return "****"


def source_block_reason(view: dict) -> str:
    """当前来源为何不可继续付款（给收银台脱敏展示，不泄露内部凭证细节）。"""
    if view.get("approval_status") != "approved":
        return "付款来源尚未取得原审批核准或核准已撤回，禁止付款。"
    if view.get("source_status") == "already_paid":
        return "该来源已付款，不得重新发起付款，只能关联回单、核销或记账。"
    if view.get("source_status") == "manual_review":
        return view.get("review_reason") or "该来源处于人工核查状态，核实前禁止付款。"
    if view.get("source_status") == "closed":
        return "该来源已关闭，不得付款。"
    if view.get("settlement_status") not in ("unpaid", "partial"):
        return "该来源结算状态不允许继续付款。"
    if not (view.get("payee_account") or "").strip():
        return "核准来源未登记收款账号，不得在付款指令中补入账号，请先重新核准来源。"
    if int(view.get("available_cents") or 0) <= 0:
        return "该来源已无可付余额。"
    return ""


def audit_funding(
    conn, actor: Actor, book: dict, action: str, object_id: str, details: dict
) -> None:
    conn.execute(
        "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            actor.firm_id,
            book["id"],
            actor.user_id,
            action,
            object_id,
            json.dumps(details, ensure_ascii=False),
            _now(),
        ),
    )


def _append_reason(existing: str, addition: str) -> str:
    if not addition:
        return existing
    if addition in (existing or ""):
        return existing
    return f"{existing}；{addition}" if existing else addition


def source_approval_fingerprint(row) -> str:
    """来源核准信息指纹：核准状态、金额、收款方、账号、期间任一变化即失效。"""
    data = dict(row)
    payload = {
        "approval_status": data.get("approval_status") or "",
        "approved_amount_cents": int(data.get("approved_amount_cents") or 0),
        "supplier_name": (data.get("supplier_name") or "").strip(),
        "payee_account": (data.get("payee_account") or "").strip(),
        "approved_period": (data.get("approved_period") or "").strip(),
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def apply_settlement_receipt(
    conn,
    book: dict,
    actor: Actor,
    source_row,
    *,
    kind: str,
    amount_cents: int,
    request_key: str,
    receipt_key: str,
    order_id: str = "",
    note: str = "",
    audit_action: str = "funding.settlement_recorded",
) -> dict:
    """人工登记与自动回写共用的唯一入账判据：回执幂等、请求键防覆盖、原子累计。"""
    source_id = source_row["id"]
    request_hash = hashlib.sha256(
        json.dumps(
            {
                "source_id": source_id,
                "kind": kind,
                "amount_cents": int(amount_cents),
                "order_id": order_id or "",
                "receipt_key": receipt_key,
                "note": note or "",
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    existing_request = conn.execute(
        "SELECT * FROM payment_settlement_receipts WHERE book_id=? AND request_key=?",
        (book["id"], request_key),
    ).fetchone()
    if existing_request is not None:
        if existing_request["request_hash"] != request_hash:
            raise AccountingError(
                "结算请求键已用于另一笔不同载荷的结算，禁止覆盖原回执", status=409
            )
        result = json.loads(existing_request["result_json"])
        result["replayed"] = True
        return result
    existing_receipt = conn.execute(
        "SELECT * FROM payment_settlement_receipts WHERE book_id=? AND kind=? AND receipt_key=?",
        (book["id"], kind, receipt_key),
    ).fetchone()
    if existing_receipt is not None:
        same = (
            existing_receipt["source_id"] == source_id
            and existing_receipt["kind"] == kind
            and int(existing_receipt["amount_cents"]) == int(amount_cents)
            and (existing_receipt["order_id"] or "") == (order_id or "")
        )
        if not same:
            raise AccountingError("同一业务回执不可变更为不同金额或付款方向", status=409)
        result = json.loads(existing_receipt["result_json"])
        result["replayed"] = True
        return result
    row = conn.execute(
        "SELECT * FROM payment_sources WHERE id=? AND book_id=?", (source_id, book["id"])
    ).fetchone()
    if row is None:
        raise AccountingError("付款来源不存在，无法回写结算", status=409)
    approved = int(row["approved_amount_cents"])
    paid = int(row["paid_amount_cents"])
    now = _now()
    if kind == "paid":
        if row["source_status"] in {"already_paid", "closed"}:
            raise AccountingError("已付清/已关闭来源不能重复登记付款", status=409)
        if paid + amount_cents > approved:
            if order_id:
                raise AccountingError("回写已付金额超过来源核准金额，转人工核查", status=409)
            raise AccountingError("登记已付金额超过来源核准金额", status=422)
        if not order_id:
            if conn.execute(
                "SELECT id FROM payment_orders WHERE funding_source_id=? "
                "AND status IN ('queued_for_bank','submitted','bank_unknown') LIMIT 1",
                (source_id,),
            ).fetchone():
                raise AccountingError("银行在途或结果未知，先核查原指令再登记付款", 409)
            if paid + amount_cents + reserved_cents(conn, source_id) > approved:
                raise AccountingError("手工登记不能占用未完成付款指令的预留金额", 409)
        new_paid = paid + amount_cents
        settlement = "paid" if new_paid >= approved else "partial"
        source_status = row["source_status"]
        if settlement == "paid" and source_status == "payable":
            source_status = "closed"
        conn.execute(
            "UPDATE payment_sources SET paid_amount_cents=?, settlement_status=?, "
            "source_status=?, version=version+1, updated_by=?, updated_at=? WHERE id=?",
            (new_paid, settlement, source_status, actor.user_id, now, source_id),
        )
    else:
        if amount_cents > paid:
            raise AccountingError("退款金额超过已登记付款金额", status=422)
        new_paid = paid - amount_cents
        settlement = "refunded" if new_paid == 0 else "partial"
        source_status = (
            "manual_review"
            if row["source_status"] in {"payable", "closed", "already_paid"}
            else row["source_status"]
        )
        review_reason = _append_reason(
            row["review_reason"], "发生退款，须人工复核后再决定是否重新付款"
        )
        conn.execute(
            "UPDATE payment_sources SET paid_amount_cents=?, settlement_status=?, "
            "source_status=?, review_reason=?, version=version+1, updated_by=?, "
            "updated_at=? WHERE id=?",
            (
                new_paid,
                settlement,
                source_status,
                review_reason,
                actor.user_id,
                now,
                source_id,
            ),
        )
    audit_funding(
        conn,
        actor,
        book,
        audit_action,
        source_id,
        {
            "kind": kind,
            "amount_cents": int(amount_cents),
            "order_id": order_id or "",
            "note": note,
            "request_key": request_key,
            "receipt_key": receipt_key,
            "paid_amount_cents": new_paid,
            "settlement_status": settlement,
            "source_status": source_status,
        },
    )
    fresh = conn.execute("SELECT * FROM payment_sources WHERE id=?", (source_id,)).fetchone()
    result = source_view(conn, fresh)
    conn.execute(
        "INSERT INTO payment_settlement_receipts(id,firm_id,company_id,book_id,source_id,"
        "order_id,kind,request_key,receipt_key,request_hash,amount_cents,result_json,"
        "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            f"pr-{uuid4().hex[:12]}",
            book["firm_id"],
            book["company_id"],
            book["id"],
            source_id,
            order_id or None,
            kind,
            request_key,
            receipt_key,
            request_hash,
            int(amount_cents),
            json.dumps(result, ensure_ascii=False),
            actor.user_id,
            now,
        ),
    )
    result["replayed"] = False
    return result


def apply_ledger_source(
    conn,
    book: dict,
    actor: Actor,
    *,
    source_key: str,
    source_type: str,
    source_ref: str,
    approval_status: str,
    source_status: str,
    settlement_status: str,
    approved_amount_cents: int,
    paid_amount_cents: int,
    supplier_name: str,
    payee_account: str,
    oa_event_id: str = "",
    oa_snapshot_id: str | None = None,
    review_reason: str = "",
    period: str = "",
) -> str:
    """按稳定来源键登记/归并付款来源，矛盾或缺失状态转人工，不静默放行。"""
    now = _now()
    existing = conn.execute(
        "SELECT * FROM payment_sources WHERE book_id=? AND source_key=?",
        (book["id"], source_key),
    ).fetchone()
    if existing is not None:
        source_id = existing["id"]
        updates: dict = {}
        conflict_reason = ""
        if existing["source_status"] == "already_paid":
            if source_status == "already_paid":
                if not existing["payee_account"] and payee_account:
                    updates["payee_account"] = payee_account
            else:
                updates["source_status"] = "manual_review"
                conflict_reason = "已付来源又出现未付申请，转人工核查（不得再次付款）"
        elif source_status == "already_paid":
            updates["settlement_status"] = "paid"
            updates["source_status"] = "manual_review"
            updates["paid_amount_cents"] = max(
                int(existing["paid_amount_cents"]), int(paid_amount_cents)
            )
            conflict_reason = (
                f"已付与未付申请交叉（原来源状态 {existing['source_status']}），转人工核查"
            )
        elif existing["source_status"] == "manual_review":
            if review_reason and review_reason not in (existing["review_reason"] or ""):
                updates["review_reason"] = _append_reason(existing["review_reason"], review_reason)
        elif existing["source_status"] == "closed":
            if source_status != "closed":
                updates["source_status"] = "manual_review"
                updates["review_reason"] = _append_reason(
                    existing["review_reason"], "已关闭来源又出现新的记录，转人工核查"
                )
        elif existing["source_status"] == "payable":
            if source_status != "payable":
                updates["source_status"] = "manual_review"
                updates["review_reason"] = _append_reason(
                    existing["review_reason"], "同一来源出现未核准/异常记录，转人工核查"
                )
            elif int(existing["approved_amount_cents"]) != int(approved_amount_cents):
                updates["source_status"] = "manual_review"
                updates["review_reason"] = _append_reason(
                    existing["review_reason"], "同一来源金额矛盾，转人工核查"
                )
            elif (
                period
                and (existing["approved_period"] or "")
                and existing["approved_period"] != period
            ):
                updates["source_status"] = "manual_review"
                updates["review_reason"] = _append_reason(
                    existing["review_reason"], "同一来源业务期间矛盾，转人工核查"
                )
            else:
                if payee_account and not existing["payee_account"]:
                    updates["payee_account"] = payee_account
                if oa_snapshot_id and not existing["oa_snapshot_id"]:
                    updates["oa_snapshot_id"] = oa_snapshot_id
                if period and not (existing["approved_period"] or ""):
                    updates["approved_period"] = period
        if conflict_reason:
            updates["review_reason"] = _append_reason(
                updates.get("review_reason", existing["review_reason"]), conflict_reason
            )
        if review_reason and "review_reason" not in updates:
            new_reason = _append_reason(
                updates.get("review_reason", existing["review_reason"]), review_reason
            )
            if new_reason != (existing["review_reason"] or ""):
                updates["review_reason"] = new_reason
        if updates:
            assignments = ", ".join(f"{column}=?" for column in updates)
            conn.execute(
                f"UPDATE payment_sources SET {assignments}, version=version+1, updated_by=?, updated_at=? "
                "WHERE id=?",
                (*updates.values(), actor.user_id, now, source_id),
            )
            audit_funding(
                conn,
                actor,
                book,
                "funding.source_updated",
                source_id,
                {"source_key": source_key, **updates},
            )
        return source_id

    # 新来源：与同账套已付/待核查来源做业务键冲突检查（供应商 + 金额，或发票号一致）。
    cross_reason = ""
    if source_status == "payable":
        matches = conn.execute(
            "SELECT id, source_key, source_status FROM payment_sources "
            "WHERE book_id=? AND source_status IN ('already_paid','manual_review') "
            "AND supplier_name=? AND approved_amount_cents=? "
            "AND (payee_account='' OR ?='' OR payee_account=?)",
            (book["id"], supplier_name, approved_amount_cents, payee_account, payee_account),
        ).fetchall()
        if matches:
            cross_reason = (
                "疑似与已付/待核查来源重复（"
                + ",".join(row["source_key"] for row in matches[:3])
                + "），转人工核查"
            )
            source_status = "manual_review"
    source_id = f"fs-{uuid4().hex[:12]}"
    conn.execute(
        "INSERT INTO payment_sources(id,firm_id,company_id,book_id,source_key,source_type,source_ref,"
        "approval_status,source_status,settlement_status,approved_amount_cents,paid_amount_cents,"
        "supplier_name,payee_account,oa_event_id,oa_snapshot_id,review_reason,version,created_by,"
        "created_at,updated_by,updated_at,approved_period) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?)",
        (
            source_id,
            book["firm_id"],
            book["company_id"],
            book["id"],
            source_key,
            source_type,
            source_ref or "",
            approval_status,
            source_status,
            settlement_status,
            int(approved_amount_cents),
            int(paid_amount_cents),
            supplier_name or "",
            payee_account or "",
            oa_event_id or "",
            oa_snapshot_id,
            _append_reason(review_reason, cross_reason),
            actor.user_id,
            now,
            actor.user_id,
            now,
            period or "",
        ),
    )
    audit_funding(
        conn,
        actor,
        book,
        "funding.source_registered",
        source_id,
        {
            "source_key": source_key,
            "source_type": source_type,
            "source_status": source_status,
            "settlement_status": settlement_status,
            "approved_amount_cents": int(approved_amount_cents),
            "paid_amount_cents": int(paid_amount_cents),
            "review_reason": _append_reason(review_reason, cross_reason),
        },
    )
    if source_status == "already_paid":
        # 早到的未付申请若与新到的已付来源金额/供应商一致，转人工，不再允许付款。
        peers = conn.execute(
            "SELECT id, source_key, review_reason FROM payment_sources "
            "WHERE book_id=? AND id<>? AND source_status='payable' AND supplier_name=? "
            "AND approved_amount_cents=?",
            (book["id"], source_id, supplier_name, int(approved_amount_cents)),
        ).fetchall()
        for peer in peers:
            conn.execute(
                "UPDATE payment_sources SET source_status='manual_review', review_reason=?, "
                "version=version+1, updated_by=?, updated_at=? WHERE id=?",
                (
                    _append_reason(
                        peer["review_reason"],
                        f"已付来源 {source_key} 到达，与未付申请交叉，转人工核查",
                    ),
                    actor.user_id,
                    now,
                    peer["id"],
                ),
            )
            audit_funding(
                conn,
                actor,
                book,
                "funding.source_conflict",
                peer["id"],
                {"source_key": peer["source_key"], "conflict_with": source_key},
            )
    return source_id


class FundingService:
    """账套资金策略、显式资金授权、来源登记/结算与历史影响盘点。"""

    def __init__(self, db: Database, access: AccessControl | None = None):
        self.db = db
        self.access = access or AccessControl()

    # -- policy ----------------------------------------------------------
    def get_policy(self, actor: Actor, book_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT * FROM book_funding_policies WHERE book_id=? AND firm_id=?",
                (book_id, book["firm_id"]),
            ).fetchone()
            return {
                "book_id": book_id,
                "mode": row["mode"] if row else "legacy",
                "reason": row["reason"] if row else "",
                "updated_by": row["updated_by"] if row else None,
                "updated_at": row["updated_at"] if row else None,
                "explicit": bool(row and row["mode"] == "explicit"),
            }

    def set_policy(self, actor: Actor, book_id: str, *, mode: str, reason: str) -> dict:
        if mode not in POLICY_MODES:
            raise AccountingError("资金策略只能为 legacy 或 explicit", status=422)
        reason = _clean_reason(reason, "变更资金策略必须写明理由（3-1000 字）")
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "manage")
            previous = conn.execute(
                "SELECT mode FROM book_funding_policies WHERE book_id=?", (book_id,)
            ).fetchone()
            old_mode = previous["mode"] if previous else "legacy"
            now = _now()
            conn.execute(
                "INSERT INTO book_funding_policies(book_id,firm_id,company_id,mode,reason,"
                "updated_by,updated_at) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(book_id) DO UPDATE SET mode=excluded.mode, reason=excluded.reason, "
                "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                (book_id, book["firm_id"], company_id, mode, reason, actor.user_id, now),
            )
            audit_funding(
                conn,
                actor,
                book,
                "funding.policy_changed",
                book_id,
                {"from": old_mode, "to": mode, "reason": reason},
            )
            return {
                "book_id": book_id,
                "mode": mode,
                "reason": reason,
                "updated_by": actor.user_id,
                "updated_at": now,
                "explicit": mode == "explicit",
            }

    # -- explicit authorizations ----------------------------------------
    def list_authorizations(self, actor: Actor, book_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            mode = policy_mode(conn, book_id)
            rows = conn.execute(
                "SELECT a.*,u.name AS user_name,g.name AS granted_by_name,"
                "rv.name AS revoked_by_name FROM book_funding_authorizations a "
                "JOIN users u ON u.id=a.user_id "
                "LEFT JOIN users g ON g.id=a.granted_by "
                "LEFT JOIN users rv ON rv.id=a.revoked_by "
                "WHERE a.book_id=? AND a.firm_id=? ORDER BY a.granted_at, a.id",
                (book_id, book["firm_id"]),
            ).fetchall()
            return {
                "book_id": book_id,
                "mode": mode,
                "authorizations": [self._auth_view(row) for row in rows],
                "roles": [
                    {"role": role, "label": FUNDING_ROLE_LABELS[role]} for role in FUNDING_ROLES
                ],
            }

    @staticmethod
    def _auth_view(row) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "user_id": row["user_id"],
            "user_name": row["user_name"],
            "auth_role": row["auth_role"],
            "role_label": FUNDING_ROLE_LABELS.get(row["auth_role"], row["auth_role"]),
            "state": row["state"],
            "reason": row["reason"],
            "granted_by": row["granted_by"],
            "granted_by_name": row["granted_by_name"],
            "granted_at": row["granted_at"],
            "revoked_by": row["revoked_by"],
            "revoked_by_name": row["revoked_by_name"],
            "revoked_at": row["revoked_at"],
        }

    def _auth_row(self, conn, book_id: str, auth_id: str):
        row = conn.execute(
            "SELECT a.*,u.name AS user_name,g.name AS granted_by_name,"
            "rv.name AS revoked_by_name FROM book_funding_authorizations a "
            "JOIN users u ON u.id=a.user_id "
            "LEFT JOIN users g ON g.id=a.granted_by "
            "LEFT JOIN users rv ON rv.id=a.revoked_by "
            "WHERE a.id=? AND a.book_id=?",
            (auth_id, book_id),
        ).fetchone()
        if row is None:
            raise AccountingError("资金授权记录不存在或无权访问", status=404)
        return row

    def grant_authorization(
        self,
        actor: Actor,
        book_id: str,
        user_id: str,
        *,
        auth_role: str,
        reason: str,
    ) -> dict:
        if auth_role not in FUNDING_ROLES:
            raise AccountingError(
                "资金授权角色只能为 payment_maker 或 payment_approver", status=422
            )
        reason = _clean_reason(reason, "授予资金授权必须写明理由（3-1000 字）")
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "manage")
            if policy_mode(conn, book_id) != "explicit":
                raise AccountingError(
                    "仅显式资金授权账套可以授予资金权限，请先将该账套设为 explicit 并留存理由",
                    status=409,
                )
            target = conn.execute(
                "SELECT id, name, active FROM users WHERE id=?", (user_id,)
            ).fetchone()
            if target is None or not target["active"]:
                raise AccountingError("目标账号不存在或已停用", status=404)
            try:
                self.access.book(conn, Actor(user_id, book["firm_id"]), book_id, "read")
            except AccountingError as error:
                raise AccountingError(
                    "目标账号没有该账套的有效访问授权，不能授予资金权限", status=409
                ) from error
            opposite = "payment_approver" if auth_role == "payment_maker" else "payment_maker"
            conflict = conn.execute(
                "SELECT id FROM book_funding_authorizations "
                "WHERE book_id=? AND user_id=? AND auth_role=? AND state='active'",
                (book_id, user_id, opposite),
            ).fetchone()
            if conflict is not None:
                raise AccountingError("同一账号不能同时担任付款制单人与资金审批人", status=409)
            existing = conn.execute(
                "SELECT id, state FROM book_funding_authorizations "
                "WHERE book_id=? AND user_id=? AND auth_role=?",
                (book_id, user_id, auth_role),
            ).fetchone()
            now = _now()
            if existing is not None:
                conn.execute(
                    "UPDATE book_funding_authorizations SET state='active', reason=?, "
                    "granted_by=?, granted_at=?, revoked_by=NULL, revoked_at=NULL WHERE id=?",
                    (reason, actor.user_id, now, existing["id"]),
                )
                auth_id = existing["id"]
                action = "funding.authorization_regranted"
            else:
                auth_id = f"bfa-{uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO book_funding_authorizations(id,firm_id,company_id,book_id,"
                    "user_id,auth_role,state,reason,granted_by,granted_at,revoked_by,revoked_at) "
                    "VALUES(?,?,?,?,?,?,'active',?,?,?,NULL,NULL)",
                    (
                        auth_id,
                        book["firm_id"],
                        company_id,
                        book_id,
                        user_id,
                        auth_role,
                        reason,
                        actor.user_id,
                        now,
                    ),
                )
                action = "funding.authorization_granted"
            audit_funding(
                conn,
                actor,
                book,
                action,
                auth_id,
                {"user_id": user_id, "auth_role": auth_role, "reason": reason},
            )
            return self._auth_view(self._auth_row(conn, book_id, auth_id))

    def revoke_authorization(
        self, actor: Actor, book_id: str, auth_id: str, *, reason: str
    ) -> dict:
        reason = _clean_reason(reason, "撤销资金授权必须写明理由（3-1000 字）")
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "manage")
            row = self._auth_row(conn, book_id, auth_id)
            if row["state"] == "revoked":
                return self._auth_view(row)
            now = _now()
            conn.execute(
                "UPDATE book_funding_authorizations SET state='revoked', revoked_by=?, "
                "revoked_at=? WHERE id=?",
                (actor.user_id, now, auth_id),
            )
            audit_funding(
                conn,
                actor,
                book,
                "funding.authorization_revoked",
                auth_id,
                {
                    "user_id": row["user_id"],
                    "auth_role": row["auth_role"],
                    "reason": reason,
                },
            )
            return self._auth_view(self._auth_row(conn, book_id, auth_id))

    # -- sources / settlements ------------------------------------------
    def _source_row(self, conn, book: dict, source_id: str):
        row = conn.execute(
            "SELECT * FROM payment_sources WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
            (source_id, book["id"], book["firm_id"], book["company_id"]),
        ).fetchone()
        if row is None:
            raise AccountingError("付款来源不存在或无权访问", status=404)
        return row

    def list_sources(
        self,
        actor: Actor,
        book_id: str,
        *,
        source_status: str | None = None,
        settlement_status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict:
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            where = ["book_id=?", "firm_id=?", "company_id=?"]
            params: list = [book_id, book["firm_id"], book["company_id"]]
            if source_status:
                where.append("source_status=?")
                params.append(source_status)
            if settlement_status:
                where.append("settlement_status=?")
                params.append(settlement_status)
            clause = " AND ".join(where)
            total = conn.execute(
                f"SELECT COUNT(*) AS n FROM payment_sources WHERE {clause}", params
            ).fetchone()["n"]
            rows = conn.execute(
                f"SELECT * FROM payment_sources WHERE {clause} "
                "ORDER BY created_at, id LIMIT ? OFFSET ?",
                (*params, max(1, min(int(limit), 200)), max(0, int(offset))),
            ).fetchall()
            return {
                "book_id": book_id,
                "mode": policy_mode(conn, book_id),
                "items": [source_view(conn, row) for row in rows],
                "total": int(total),
            }

    def _require_source_reviewer(self, book: dict) -> None:
        permissions = book["permissions"]
        if not (permissions.get("review") or permissions.get("manage")):
            raise AccountingError("需要独立复核或账套管理权限才能处理人工核查来源", status=403)

    def review_source(
        self, actor: Actor, book_id: str, source_id: str, *, action: str, reason: str
    ) -> dict:
        if action not in {"payable", "closed"}:
            raise AccountingError("人工核查处理只能为 payable 或 closed", status=422)
        reason = _clean_reason(reason, "处理人工核查来源必须写明理由（3-1000 字）")
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            self._require_source_reviewer(book)
            row = self._source_row(conn, book, source_id)
            if row["source_status"] == "already_paid":
                raise AccountingError(
                    "已付款来源不可重新开放付款，只可关联回单/核销/记账", status=409
                )
            if row["source_status"] != "manual_review":
                raise AccountingError("只有人工核查状态的付款来源可以处理", status=409)
            now = _now()
            if action == "payable":
                if row["approval_status"] != "approved":
                    raise AccountingError(
                        "付款来源尚未取得原审批核准，人工核查不能替代原审批，禁止开放付款",
                        status=409,
                    )
                if int(row["approved_amount_cents"]) <= 0:
                    raise AccountingError("核准金额必须大于零才能开放付款", status=409)
                if int(row["paid_amount_cents"]) >= int(row["approved_amount_cents"]):
                    raise AccountingError("来源已无剩余可付金额", status=409)
                settlement = "partial" if int(row["paid_amount_cents"]) > 0 else "unpaid"
                conn.execute(
                    "UPDATE payment_sources SET source_status='payable', settlement_status=?, "
                    "review_reason='', version=version+1, updated_by=?, updated_at=? WHERE id=?",
                    (settlement, actor.user_id, now, source_id),
                )
            else:
                conn.execute(
                    "UPDATE payment_sources SET source_status='closed', version=version+1, "
                    "updated_by=?, updated_at=? WHERE id=?",
                    (actor.user_id, now, source_id),
                )
            audit_funding(
                conn,
                actor,
                book,
                "funding.source_reviewed",
                source_id,
                {"action": action, "reason": reason, "source_key": row["source_key"]},
            )
            return source_view(conn, self._source_row(conn, book, source_id))

    def record_settlement(
        self,
        actor: Actor,
        book_id: str,
        source_id: str,
        *,
        kind: str,
        amount_cents: int,
        note: str = "",
        request_key: str = "",
        receipt_key: str = "",
    ) -> dict:
        if kind not in {"paid", "refund"}:
            raise AccountingError("结算登记类型只能为 paid 或 refund", status=422)
        if amount_cents <= 0:
            raise AccountingError("结算金额必须大于零", status=422)
        note = (note or "").strip()
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            permissions = book["permissions"]
            if not (permissions.get("pay") or permissions.get("edit")):
                raise AccountingError("需要付款制单或台账编辑权限才能登记结算", status=403)
            row = self._source_row(conn, book, source_id)
            request_key = request_key.strip()
            receipt_key = receipt_key.strip()
            if not request_key or not receipt_key:
                raise AccountingError("登记结算必须提供请求标识和业务回单号", status=422)
            return apply_settlement_receipt(
                conn,
                book,
                actor,
                row,
                kind=kind,
                amount_cents=amount_cents,
                request_key=request_key,
                receipt_key=receipt_key,
                note=note,
                audit_action="funding.settlement_recorded",
            )

    # -- impact inventory (read only) -----------------------------------
    def impact(
        self,
        actor: Actor,
        *,
        company_id: str | None = None,
        book_id: str | None = None,
    ) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_manager(conn, actor)
            book_where = ["b.firm_id=?"]
            book_params: list = [actor.firm_id]
            if company_id:
                book_where.append("b.company_id=?")
                book_params.append(company_id)
            if book_id:
                book_where.append("b.id=?")
                book_params.append(book_id)
            clause = " AND ".join(book_where)
            book_rows = conn.execute(
                "SELECT b.id, b.company_id, b.name, COALESCE(p.mode,'legacy') AS mode "
                "FROM books b LEFT JOIN book_funding_policies p ON p.book_id=b.id "
                f"WHERE {clause} ORDER BY b.id",
                book_params,
            ).fetchall()
            books = [
                {
                    "book_id": row["id"],
                    "company_id": row["company_id"],
                    "name": row["name"],
                    "mode": row["mode"],
                }
                for row in book_rows
            ]
            book_ids = [row["book_id"] for row in books]
            scope_books = "('" + "','".join(book_ids) + "')" if book_ids else "('')"
            counts = {
                "books_total": len(books),
                "books_legacy": sum(1 for row in books if row["mode"] == "legacy"),
                "books_explicit": sum(1 for row in books if row["mode"] == "explicit"),
                "historical_ledger_entries_without_source": conn.execute(
                    "SELECT COUNT(*) AS n FROM payment_ledger_entries "
                    f"WHERE book_id IN {scope_books} AND funding_source_id IS NULL"
                ).fetchone()["n"],
                "historical_payment_orders_without_source": conn.execute(
                    "SELECT COUNT(*) AS n FROM payment_orders "
                    f"WHERE book_id IN {scope_books} AND funding_source_id IS NULL"
                ).fetchone()["n"],
                "legacy_payment_roles_active": conn.execute(
                    "SELECT COUNT(*) AS n FROM book_payment_roles "
                    f"WHERE book_id IN {scope_books} AND state='active'"
                ).fetchone()["n"],
                "explicit_authorizations_active": conn.execute(
                    "SELECT COUNT(*) AS n FROM book_funding_authorizations "
                    f"WHERE book_id IN {scope_books} AND state='active'"
                ).fetchone()["n"],
                "funding_sources_total": conn.execute(
                    f"SELECT COUNT(*) AS n FROM payment_sources WHERE book_id IN {scope_books}"
                ).fetchone()["n"],
            }
            authorizations = [
                {
                    "id": row["id"],
                    "book_id": row["book_id"],
                    "user_id": row["user_id"],
                    "user_name": row["user_name"],
                    "auth_role": row["auth_role"],
                    "state": row["state"],
                    "granted_at": row["granted_at"],
                }
                for row in conn.execute(
                    "SELECT a.*,u.name AS user_name FROM book_funding_authorizations a "
                    "JOIN users u ON u.id=a.user_id "
                    f"WHERE a.book_id IN {scope_books} ORDER BY a.book_id, a.id"
                ).fetchall()
            ]
            suspected_orders = [
                dict(row)
                for row in conn.execute(
                    "SELECT o.id AS order_id, o.book_id, o.payee, o.amount_cents, o.status, "
                    "o.created_at, s.source_key, s.id AS source_id "
                    "FROM payment_orders o JOIN payment_sources s ON s.book_id=o.book_id "
                    "AND s.source_status='already_paid' AND s.supplier_name=o.payee "
                    "AND s.approved_amount_cents=o.amount_cents "
                    f"WHERE o.book_id IN {scope_books} AND o.funding_source_id IS NULL "
                    "ORDER BY o.created_at, o.id LIMIT 100"
                ).fetchall()
            ]
            duplicate_entries = [
                {
                    "entry_id": row["id"],
                    "book_id": row["book_id"],
                    "source_type": row["source_type"],
                    "source_ref": row["source_ref"],
                    "supplier_name": row["supplier_name"],
                    "amount_cents": row["amount_cents"],
                    "duplicate_of": row["duplicate_of"],
                    "status": row["status"],
                }
                for row in conn.execute(
                    "SELECT id, book_id, source_type, source_ref, supplier_name, amount_cents, "
                    "duplicate_of, status FROM payment_ledger_entries "
                    f"WHERE book_id IN {scope_books} AND duplicate_of IS NOT NULL "
                    "ORDER BY created_at, id LIMIT 100"
                ).fetchall()
            ]
            paid_entries_with_orders = [
                {
                    "entry_id": row["id"],
                    "book_id": row["book_id"],
                    "supplier_name": row["supplier_name"],
                    "amount_cents": row["amount_cents"],
                    "payment_order_id": row["payment_order_id"],
                    "source_key": row["source_key"],
                }
                for row in conn.execute(
                    "SELECT e.id, e.book_id, e.supplier_name, e.amount_cents, "
                    "e.payment_order_id, s.source_key FROM payment_ledger_entries e "
                    "JOIN payment_sources s ON s.id=e.funding_source_id "
                    f"WHERE e.book_id IN {scope_books} AND s.source_status='already_paid' "
                    "AND e.payment_order_id IS NOT NULL ORDER BY e.created_at, e.id LIMIT 100"
                ).fetchall()
            ]
            return {
                "firm_id": actor.firm_id,
                "read_only": True,
                "generated_at": _now(),
                "history_policy": "历史数据仅盘点列示，不自动撤销、改写或批量提权；疑似重复项需人工逐笔核查。",
                "books": books,
                "counts": counts,
                "authorizations": authorizations,
                "roles": [
                    {"role": role, "label": FUNDING_ROLE_LABELS[role]} for role in FUNDING_ROLES
                ],
                "suspected_duplicates": {
                    "legacy_orders_matching_paid_sources": suspected_orders,
                    "ledger_entries_flagged_duplicate": duplicate_entries,
                    "paid_source_entries_with_payment_order": paid_entries_with_orders,
                },
            }
