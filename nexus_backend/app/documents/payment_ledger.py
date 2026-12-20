"""B2 付款台账：承接 OA 已付款清单/付款申请，查重、挂接科目并生成单据与付款指令。"""

import hashlib
import json
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, StrictStr, field_validator, model_validator

from ..accounting.domain import AccountingError
from ..accounting.database import PostgresConnection
from ..accounting.models import InputModel, cents_to_money, money_to_cents
from ..accounting.service import now
from ..treasury.funding import (
    apply_ledger_source,
    policy_mode,
    require_account,
    stable_source_key,
)
from .month_end import linked, mount_month_end, verify_paid
from .models import (
    DocumentCreate,
    DocumentLineInput,
    STATUS_LABELS,
    validate_document_date,
)

INVOICE_STATUSES = ("none", "pending", "received", "verified", "exception")
INVOICE_LABELS = {
    "none": "未提供发票",
    "pending": "待开票",
    "received": "已收票待核验",
    "verified": "已核验",
    "exception": "发票异常",
}
SOURCE_TYPES = ("oa_paid_list", "payment_request", "manual")
SOURCE_LABELS = {
    "oa_paid_list": "OA 已付款清单",
    "payment_request": "付款申请",
    "manual": "手工登记",
}
ENTRY_STATUS_LABELS = {
    "imported": "已导入",
    "exception": "异常待处理",
    "document_created": "已生成单据",
    "payment_created": "已生成付款指令",
    "closed": "已关闭",
}


def _nonnegative_money(value: str) -> str:
    try:
        cents = money_to_cents(value)
    except Exception:
        raise ValueError("金额格式无效") from None
    if cents < 0:
        raise ValueError("金额不能为负数")
    return cents_to_money(cents)


def _dedupe_key(source_type, source_ref, supplier_name, amount_cents, payment_date, invoice_no):
    raw = "|".join(
        [
            source_type,
            source_ref or "",
            supplier_name.strip(),
            str(int(amount_cents)),
            payment_date,
            (invoice_no or "").strip(),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class PaymentLedgerRow(InputModel):
    source_ref: StrictStr = Field(default="", max_length=160)
    oa_snapshot_id: StrictStr | None = Field(default=None, max_length=100)
    oa_event_id: StrictStr = Field(default="", max_length=120)
    oa_line_no: int | None = Field(default=None, ge=1)
    supplier_name: StrictStr = Field(min_length=1, max_length=160)
    supplier_code: StrictStr = Field(default="", max_length=80)
    payee_account: StrictStr = Field(default="", max_length=120)
    amount: StrictStr
    payment_date: StrictStr
    invoice_status: str = "none"
    invoice_no: StrictStr = Field(default="", max_length=80)
    invoice_amount: StrictStr | None = None
    budget_code: StrictStr = Field(default="", max_length=80)
    budget_amount: StrictStr | None = None
    account_code: StrictStr = Field(default="", max_length=40)
    counter_account_code: StrictStr = Field(default="", max_length=40)
    auxiliary: dict = Field(default_factory=dict)
    source_url: StrictStr = Field(default="", max_length=500)

    @field_validator("amount")
    @classmethod
    def amount_ok(cls, value):
        cents = money_to_cents(value)
        if cents <= 0:
            raise ValueError("付款金额必须大于零")
        return cents_to_money(cents)

    @field_validator("invoice_amount", "budget_amount")
    @classmethod
    def optional_money(cls, value):
        if value is None or value == "":
            return "0.00"
        return _nonnegative_money(value)

    @field_validator("payment_date")
    @classmethod
    def payment_date_ok(cls, value):
        return validate_document_date(value)

    @field_validator("invoice_status")
    @classmethod
    def invoice_status_ok(cls, value):
        if value not in INVOICE_STATUSES:
            raise ValueError("发票状态无效")
        return value

    @field_validator("auxiliary")
    @classmethod
    def auxiliary_size(cls, value):
        if len(json.dumps(value, ensure_ascii=False, sort_keys=True)) > 4000:
            raise ValueError("辅助核算不能超过 4000 字符")
        return value


class PaymentLedgerImport(InputModel):
    source_type: str
    rows: list[PaymentLedgerRow] = Field(min_length=1, max_length=200)
    source_url: StrictStr = Field(default="", max_length=500)

    @field_validator("source_type")
    @classmethod
    def source_type_ok(cls, value):
        if value not in SOURCE_TYPES:
            raise ValueError("来源类型无效")
        return value


class PaymentLedgerCheck(InputModel):
    source_type: str
    rows: list[PaymentLedgerRow] = Field(min_length=1, max_length=200)

    @field_validator("source_type")
    @classmethod
    def source_type_ok(cls, value):
        if value not in SOURCE_TYPES:
            raise ValueError("来源类型无效")
        return value


class PaymentLedgerUpdate(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    supplier_code: StrictStr | None = Field(default=None, max_length=80)
    payee_account: StrictStr | None = Field(default=None, max_length=120)
    invoice_status: str | None = None
    invoice_no: StrictStr | None = Field(default=None, max_length=80)
    invoice_amount: StrictStr | None = None
    budget_code: StrictStr | None = Field(default=None, max_length=80)
    budget_amount: StrictStr | None = None
    account_code: StrictStr | None = Field(default=None, max_length=40)
    counter_account_code: StrictStr | None = Field(default=None, max_length=40)
    auxiliary: dict | None = None

    @field_validator("invoice_status")
    @classmethod
    def invoice_status_ok(cls, value):
        if value is None:
            return value
        if value not in INVOICE_STATUSES:
            raise ValueError("发票状态无效")
        return value

    @field_validator("invoice_amount", "budget_amount")
    @classmethod
    def optional_money(cls, value):
        if value is None:
            return value
        return _nonnegative_money(value)

    @field_validator("auxiliary")
    @classmethod
    def auxiliary_size(cls, value):
        if value is not None and len(json.dumps(value, ensure_ascii=False, sort_keys=True)) > 4000:
            raise ValueError("辅助核算不能超过 4000 字符")
        return value

    @model_validator(mode="after")
    def has_change(self):
        editable = (
            "supplier_code",
            "payee_account",
            "invoice_status",
            "invoice_no",
            "invoice_amount",
            "budget_code",
            "budget_amount",
            "account_code",
            "counter_account_code",
            "auxiliary",
        )
        if not any(name in self.model_fields_set for name in editable):
            raise ValueError("至少需要提供一个可修改字段")
        for name in editable:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("修改字段不能为 null")
        return self


class PaymentLedgerDocumentRequest(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    document_date: StrictStr | None = None
    summary: StrictStr | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("document_date")
    @classmethod
    def date_ok(cls, value):
        if value is None:
            return value
        return validate_document_date(value)


class PaymentLedgerPaymentOrderRequest(InputModel):
    expected_version: int = Field(strict=True, ge=1)


class PaymentLedgerService:
    def __init__(self, db, documents, oa_snapshots, payments):
        self.db = db
        self.documents = documents
        self.oa_snapshots = oa_snapshots
        self.payments = payments

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _entry_row(conn, book, entry_id, *, for_update=False):
        sql = (
            "SELECT * FROM payment_ledger_entries WHERE id=? AND book_id=? "
            "AND firm_id=? AND company_id=?"
        )
        if for_update and isinstance(conn, PostgresConnection):
            sql += " FOR UPDATE"
        row = conn.execute(
            sql, (entry_id, book["id"], book["firm_id"], book["company_id"])
        ).fetchone()
        if row is None:
            raise AccountingError("付款台账记录不存在或无权访问", 404)
        return dict(row)

    @staticmethod
    def _audit(conn, book, entity_id, action, actor, details, at):
        conn.execute(
            "INSERT INTO ledger_audit_events "
            "(id, firm_id, company_id, book_id, entity_type, entity_id, action, "
            "actor_id, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                book["firm_id"],
                book["company_id"],
                book["id"],
                "payment_ledger_entry",
                entity_id,
                action,
                actor.user_id,
                json.dumps(details, ensure_ascii=False),
                at,
            ),
        )

    @staticmethod
    def _view(row):
        entry = dict(row)
        try:
            entry["auxiliary"] = json.loads(entry.pop("auxiliary_json", "{}") or "{}")
        except (TypeError, ValueError):
            entry["auxiliary"] = {}
        entry["amount"] = cents_to_money(int(entry["amount_cents"]))
        entry["invoice_amount"] = cents_to_money(int(entry["invoice_amount_cents"]))
        entry["budget_amount"] = cents_to_money(int(entry["budget_amount_cents"]))
        entry["status_label"] = ENTRY_STATUS_LABELS.get(entry["status"], entry["status"])
        entry["source_type_label"] = SOURCE_LABELS.get(entry["source_type"], entry["source_type"])
        entry["invoice_status_label"] = INVOICE_LABELS.get(
            entry.get("invoice_status"), entry.get("invoice_status")
        )
        entry["oa_link"] = {
            "snapshot_id": entry.get("oa_snapshot_id"),
            "oa_event_id": entry.get("oa_event_id"),
            "source_url": entry.get("source_url"),
        }
        return entry

    def _validate_snapshot(self, conn, book, snapshot_id):
        if not snapshot_id:
            return None
        row = conn.execute(
            "SELECT * FROM oa_approval_snapshots WHERE id=? AND book_id=? "
            "AND firm_id=? AND company_id=?",
            (snapshot_id, book["id"], book["firm_id"], book["company_id"]),
        ).fetchone()
        return dict(row) if row else None

    def _prepare_rows(self, conn, book, payload):
        prepared = []
        seen_keys = {}
        for index, row in enumerate(payload.rows):
            reasons = []
            snapshot = None
            snapshot_id = row.oa_snapshot_id or None
            if snapshot_id:
                snapshot = self._validate_snapshot(conn, book, snapshot_id)
                if snapshot is None:
                    reasons.append("OA 快照不存在或不属于当前账套")
                    snapshot_id = None
            oa_event_id = row.oa_event_id
            if snapshot and not oa_event_id:
                oa_event_id = snapshot["oa_event_id"]
            effective_ref = row.source_ref or oa_event_id
            if payload.source_type in ("oa_paid_list", "payment_request"):
                if not effective_ref:
                    reasons.append("缺少 OA 来源引用（事件号或快照）")
                    effective_ref = f"{payload.source_type}:row-{index + 1}"
            else:
                if not effective_ref:
                    effective_ref = f"manual:{row.payment_date}:{row.supplier_name}:{index + 1}"
            amount_cents = money_to_cents(row.amount)
            invoice_amount_cents = money_to_cents(row.invoice_amount or "0.00")
            budget_amount_cents = money_to_cents(row.budget_amount or "0.00")
            if row.invoice_status == "exception":
                reasons.append("发票状态异常")
            if row.invoice_status == "verified" and invoice_amount_cents not in (0, amount_cents):
                reasons.append("已核验发票金额与付款金额不一致")
            if not row.account_code or not row.counter_account_code:
                reasons.append("缺少核算科目映射")
            dedupe_key = _dedupe_key(
                payload.source_type,
                effective_ref,
                row.supplier_name,
                amount_cents,
                row.payment_date,
                row.invoice_no,
            )
            existing = conn.execute(
                "SELECT id, status FROM payment_ledger_entries "
                "WHERE book_id=? AND dedupe_key=? ORDER BY created_at LIMIT 1",
                (book["id"], dedupe_key),
            ).fetchone()
            if existing:
                duplicate_of = existing["id"]
                reasons.append(f"疑似重复，已关联台账记录 {duplicate_of}")
            elif dedupe_key in seen_keys:
                duplicate_of = seen_keys[dedupe_key]
                origin_row = duplicate_of.rsplit("-", 1)[-1]
                reasons.append(f"疑似重复：与本次导入第 {origin_row} 行相同")
            else:
                duplicate_of = None
                seen_keys[dedupe_key] = f"batch-row-{index + 1}"
            prepared.append(
                {
                    "source_ref": effective_ref,
                    "oa_snapshot_id": snapshot_id,
                    "oa_event_id": oa_event_id,
                    "oa_line_no": row.oa_line_no,
                    "supplier_name": row.supplier_name,
                    "supplier_code": row.supplier_code,
                    "payee_account": row.payee_account,
                    "amount_cents": amount_cents,
                    "payment_date": row.payment_date,
                    "period": row.payment_date[:7],
                    "invoice_status": row.invoice_status,
                    "invoice_no": row.invoice_no,
                    "invoice_amount_cents": invoice_amount_cents,
                    "budget_code": row.budget_code,
                    "budget_amount_cents": budget_amount_cents,
                    "account_code": row.account_code,
                    "counter_account_code": row.counter_account_code,
                    "auxiliary_json": json.dumps(row.auxiliary, ensure_ascii=False, sort_keys=True),
                    "source_url": row.source_url or payload.source_url,
                    "dedupe_key": dedupe_key,
                    "duplicate_of": duplicate_of,
                    "reasons": reasons,
                    "status": "exception" if reasons else "imported",
                    "exception_reason": "；".join(reasons),
                }
            )
        return prepared

    # ---------------------------------------------------------------- import
    def check_duplicates(self, actor, book_id, payload: PaymentLedgerCheck):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            prepared = self._prepare_rows(
                conn,
                book,
                PaymentLedgerImport(source_type=payload.source_type, rows=payload.rows),
            )
        return {
            "items": [
                {
                    "row": index + 1,
                    "supplier_name": row["supplier_name"],
                    "amount_cents": row["amount_cents"],
                    "payment_date": row["payment_date"],
                    "dedupe_key": row["dedupe_key"],
                    "duplicate": bool(row["duplicate_of"]),
                    "duplicate_of": (
                        row["duplicate_of"]
                        if row["duplicate_of"] and not row["duplicate_of"].startswith("batch-row-")
                        else None
                    ),
                    "duplicate_in_batch": bool(
                        row["duplicate_of"] and row["duplicate_of"].startswith("batch-row-")
                    ),
                    "reasons": row["reasons"],
                }
                for index, row in enumerate(prepared)
            ]
        }

    def import_rows(self, actor, book_id, payload: PaymentLedgerImport):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            prepared = self._prepare_rows(conn, book, payload)
            created_ids = []
            for row in prepared:
                entry_id = f"ple-{uuid4().hex[:16]}"
                source_key = stable_source_key(
                    payload.source_type,
                    source_ref=row["source_ref"],
                    oa_event_id=row["oa_event_id"],
                    oa_snapshot_id=row["oa_snapshot_id"],
                    supplier_name=row["supplier_name"],
                    amount_cents=row["amount_cents"],
                    payment_date=row["payment_date"],
                    invoice_no=row["invoice_no"],
                )
                reasons = list(row["reasons"])
                if payload.source_type == "oa_paid_list":
                    approval_status = "approved"
                    settlement_status = "paid"
                    paid_amount = row["amount_cents"]
                    source_status = "already_paid" if not reasons else "manual_review"
                elif payload.source_type == "payment_request":
                    if row["oa_snapshot_id"]:
                        approval_status = "approved"
                        source_status = "payable" if not reasons else "manual_review"
                        settlement_status = "unpaid"
                        paid_amount = 0
                    else:
                        approval_status = "unknown"
                        source_status = "manual_review"
                        settlement_status = "unpaid"
                        paid_amount = 0
                        reasons.append("缺少已核准的 OA 快照/审批状态")
                else:
                    approval_status = "unknown"
                    source_status = "manual_review"
                    settlement_status = "unpaid"
                    paid_amount = 0
                    reasons.append("手工补录来源缺少审批依据，须独立复核确认")
                funding_source_id = apply_ledger_source(
                    conn,
                    book,
                    actor,
                    source_key=source_key,
                    period=row["period"],
                    source_type=payload.source_type,
                    source_ref=row["source_ref"],
                    approval_status=approval_status,
                    source_status=source_status,
                    settlement_status=settlement_status,
                    approved_amount_cents=row["amount_cents"],
                    paid_amount_cents=paid_amount,
                    supplier_name=row["supplier_name"],
                    payee_account=row["payee_account"],
                    oa_event_id=row["oa_event_id"],
                    oa_snapshot_id=row["oa_snapshot_id"],
                    review_reason="；".join(reasons),
                )
                conn.execute(
                    "INSERT INTO payment_ledger_entries "
                    "(id, firm_id, company_id, book_id, period, source_type, source_ref, "
                    "oa_snapshot_id, oa_event_id, oa_line_no, supplier_name, supplier_code, "
                    "payee_account, amount_cents, payment_date, invoice_status, invoice_no, "
                    "invoice_amount_cents, budget_code, budget_amount_cents, account_code, "
                    "counter_account_code, auxiliary_json, status, exception_reason, "
                    "dedupe_key, duplicate_of, source_url, version, created_by, created_at, "
                    "updated_by, updated_at, funding_source_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                    "?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)",
                    (
                        entry_id,
                        book["firm_id"],
                        book["company_id"],
                        book_id,
                        row["period"],
                        payload.source_type,
                        row["source_ref"],
                        row["oa_snapshot_id"],
                        row["oa_event_id"],
                        row["oa_line_no"],
                        row["supplier_name"],
                        row["supplier_code"],
                        row["payee_account"],
                        row["amount_cents"],
                        row["payment_date"],
                        row["invoice_status"],
                        row["invoice_no"],
                        row["invoice_amount_cents"],
                        row["budget_code"],
                        row["budget_amount_cents"],
                        row["account_code"],
                        row["counter_account_code"],
                        row["auxiliary_json"],
                        row["status"],
                        row["exception_reason"],
                        row["dedupe_key"],
                        row["duplicate_of"]
                        if row["duplicate_of"] and not row["duplicate_of"].startswith("batch-row-")
                        else None,
                        row["source_url"],
                        actor.user_id,
                        at,
                        actor.user_id,
                        at,
                        funding_source_id,
                    ),
                )
                created_ids.append(entry_id)
                self._audit(
                    conn,
                    book,
                    entry_id,
                    "imported",
                    actor,
                    {
                        "source_type": payload.source_type,
                        "source_ref": row["source_ref"],
                        "status": row["status"],
                        "reasons": row["reasons"],
                        "funding_source_id": funding_source_id,
                    },
                    at,
                )
            rows = [
                conn.execute(
                    "SELECT * FROM payment_ledger_entries WHERE id=?", (entry_id,)
                ).fetchone()
                for entry_id in created_ids
            ]
            view = [self._view(row) for row in rows]
            return {
                "items": view,
                "imported": sum(1 for row in view if row["status"] == "imported"),
                "exception": sum(1 for row in view if row["status"] == "exception"),
                "duplicates": sum(1 for row in prepared if row["duplicate_of"]),
                "total_cents": sum(row["amount_cents"] for row in view),
                "source_type": payload.source_type,
            }

    # ---------------------------------------------------------------- list
    def _enrich(self, conn, row):
        entry = self._view(row)
        if entry.get("document_id"):
            document = conn.execute(
                "SELECT id, document_no, status, document_type, period, total_amount_cents "
                "FROM accounting_documents WHERE id=?",
                (entry["document_id"],),
            ).fetchone()
            if document:
                entry["document"] = {
                    **dict(document),
                    "status_label": STATUS_LABELS.get(document["status"], document["status"]),
                }
        if entry.get("payment_order_id"):
            order = conn.execute(
                "SELECT id, status, payee, amount_cents, maker_user_id, approver_user_id, "
                "created_at FROM payment_orders WHERE id=?",
                (entry["payment_order_id"],),
            ).fetchone()
            if order:
                entry["payment_order"] = dict(order)
        return entry

    def list(
        self,
        actor,
        book_id,
        *,
        period=None,
        supplier=None,
        status=None,
        invoice_status=None,
        source_type=None,
        exception_only=False,
        limit=20,
        offset=0,
    ):
        clauses = ["e.book_id=?"]
        params = [book_id]
        if period:
            clauses.append("e.period=?")
            params.append(period)
        if supplier:
            clauses.append("(e.supplier_name LIKE ? OR e.supplier_code LIKE ?)")
            params.extend([f"%{supplier}%", f"%{supplier}%"])
        if status:
            clauses.append("e.status=?")
            params.append(status)
        if invoice_status:
            clauses.append("e.invoice_status=?")
            params.append(invoice_status)
        if source_type:
            clauses.append("e.source_type=?")
            params.append(source_type)
        if exception_only:
            clauses.append("e.status='exception'")
        where = " AND ".join(clauses)
        with self.db.transaction(actor=actor) as conn:
            self.documents.access.book(conn, actor, book_id, "read")
            total = conn.execute(
                f"SELECT COUNT(*) FROM payment_ledger_entries e WHERE {where}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT e.* FROM payment_ledger_entries e WHERE {where} "
                "ORDER BY e.payment_date DESC, e.created_at DESC, e.id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            items = [self._enrich(conn, row) for row in rows]
            return {
                "items": items,
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(items) < int(total),
            }

    def list_firm(
        self,
        actor,
        *,
        company_id=None,
        period=None,
        supplier=None,
        status=None,
        limit=50,
        offset=0,
    ):
        items = []
        with self.db.transaction(actor=actor) as conn:
            sql = "SELECT id, company_id FROM books WHERE firm_id=?"
            params = [actor.firm_id]
            if company_id:
                sql += " AND company_id=?"
                params.append(company_id)
            books = conn.execute(sql + " ORDER BY period DESC, id", params).fetchall()
            for book in books:
                try:
                    self.documents.access.book(conn, actor, book["id"], "read")
                except AccountingError:
                    continue
                clauses = ["e.book_id=?", "e.firm_id=?"]
                qparams = [book["id"], actor.firm_id]
                if period:
                    clauses.append("e.period=?")
                    qparams.append(period)
                if supplier:
                    clauses.append("(e.supplier_name LIKE ? OR e.supplier_code LIKE ?)")
                    qparams.extend([f"%{supplier}%", f"%{supplier}%"])
                if status:
                    clauses.append("e.status=?")
                    qparams.append(status)
                rows = conn.execute(
                    "SELECT e.* FROM payment_ledger_entries e WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY e.payment_date DESC, e.created_at DESC, e.id DESC",
                    qparams,
                ).fetchall()
                company_name = conn.execute(
                    "SELECT c.name FROM companies c JOIN firm_clients fc "
                    "ON fc.company_id=c.id AND fc.firm_id=? WHERE c.id=?",
                    (actor.firm_id, book["company_id"]),
                ).fetchone()
                for row in rows:
                    entry = self._enrich(conn, row)
                    entry["company_name"] = company_name["name"] if company_name else ""
                    items.append(entry)
        items.sort(
            key=lambda item: (item["payment_date"], item["created_at"], item["id"]), reverse=True
        )
        total = len(items)
        page = items[offset : offset + limit]
        return {
            "items": page,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(page) < total,
        }

    def detail(self, actor, book_id, entry_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            row = self._entry_row(conn, book, entry_id)
            entry = self._enrich(conn, row)
            events = [
                dict(event)
                for event in conn.execute(
                    "SELECT action, actor_id, details_json, created_at FROM ledger_audit_events "
                    "WHERE entity_type='payment_ledger_entry' AND entity_id=? "
                    "ORDER BY created_at, id",
                    (entry_id,),
                ).fetchall()
            ]
        for event in events:
            event["details"] = json.loads(event.pop("details_json") or "{}")
        return {"entry": entry, "events": events}

    # ---------------------------------------------------------------- update
    def update(self, actor, book_id, entry_id, payload: PaymentLedgerUpdate):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            self.documents._require_open_period(conn, book_id, book["period"])
            row = self._entry_row(conn, book, entry_id, for_update=True)
            if row["source_type"] == "oa_paid_list" and row["id"] in linked(conn, book)[0]:
                raise AccountingError("已签认清单不可直接改写，请核查原件", 409)
            if int(row["version"]) != payload.expected_version:
                raise AccountingError("台账记录已被更新，请刷新后重试", 409)
            if row["status"] == "closed":
                raise AccountingError("已关闭的台账记录不可修改", 409)
            changed = payload.model_fields_set - {"expected_version"}
            frozen_before_document = {
                "supplier_code",
                "payee_account",
                "budget_code",
                "budget_amount",
                "account_code",
                "counter_account_code",
                "auxiliary",
            }
            if row["document_id"] and (changed & frozen_before_document):
                raise AccountingError("已生成单据的台账记录不可修改核算映射", 409)
            values = {
                "supplier_code": row["supplier_code"],
                "payee_account": row["payee_account"],
                "invoice_status": row["invoice_status"],
                "invoice_no": row["invoice_no"],
                "invoice_amount_cents": int(row["invoice_amount_cents"]),
                "budget_code": row["budget_code"],
                "budget_amount_cents": int(row["budget_amount_cents"]),
                "account_code": row["account_code"],
                "counter_account_code": row["counter_account_code"],
                "auxiliary_json": row["auxiliary_json"],
                "exception_reason": row["exception_reason"],
                "status": row["status"],
            }
            for name in changed:
                if name in ("invoice_amount", "budget_amount"):
                    values[f"{name}_cents"] = money_to_cents(getattr(payload, name))
                elif name == "auxiliary":
                    values["auxiliary_json"] = json.dumps(
                        payload.auxiliary, ensure_ascii=False, sort_keys=True
                    )
                else:
                    values[name] = getattr(payload, name)
            if row["status"] in ("imported", "exception") and row["duplicate_of"] is None:
                reasons = [
                    reason
                    for reason in (row["exception_reason"] or "").split("；")
                    if reason
                    and reason
                    not in ("缺少核算科目映射", "已核验发票金额与付款金额不一致", "发票状态异常")
                ]
                if not values["account_code"] or not values["counter_account_code"]:
                    reasons.append("缺少核算科目映射")
                if values["invoice_status"] == "exception":
                    reasons.append("发票状态异常")
                if values["invoice_status"] == "verified" and values[
                    "invoice_amount_cents"
                ] not in (
                    0,
                    int(row["amount_cents"]),
                ):
                    reasons.append("已核验发票金额与付款金额不一致")
                if reasons:
                    values["status"] = "exception"
                    values["exception_reason"] = "；".join(reasons)
                else:
                    values["status"] = "imported"
                    values["exception_reason"] = ""
            conn.execute(
                "UPDATE payment_ledger_entries SET supplier_code=?, payee_account=?, "
                "invoice_status=?, invoice_no=?, invoice_amount_cents=?, budget_code=?, "
                "budget_amount_cents=?, account_code=?, counter_account_code=?, "
                "auxiliary_json=?, status=?, exception_reason=?, version=version+1, "
                "updated_by=?, updated_at=? WHERE id=?",
                (
                    values["supplier_code"],
                    values["payee_account"],
                    values["invoice_status"],
                    values["invoice_no"],
                    values["invoice_amount_cents"],
                    values["budget_code"],
                    values["budget_amount_cents"],
                    values["account_code"],
                    values["counter_account_code"],
                    values["auxiliary_json"],
                    values["status"],
                    values["exception_reason"],
                    actor.user_id,
                    at,
                    entry_id,
                ),
            )
            self._audit(
                conn,
                book,
                entry_id,
                "updated",
                actor,
                {"fields": sorted(changed), "status": values["status"]},
                at,
            )
        return self.detail(actor, book_id, entry_id)

    # ---------------------------------------------------------------- document
    def create_document(self, actor, book_id, entry_id, payload: PaymentLedgerDocumentRequest):
        company_id = self.documents._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = self._entry_row(conn, book, entry_id, for_update=True)
            if int(row["version"]) != payload.expected_version:
                raise AccountingError("台账记录已被更新，请刷新后重试", 409)
            if row["duplicate_of"] is not None or "疑似重复" in (row["exception_reason"] or ""):
                raise AccountingError("查重标记为重复的台账行不能生成单据", 409)
            if row["status"] == "closed":
                raise AccountingError("已关闭的台账记录不能生成单据", 409)
            if row["document_id"]:
                raise AccountingError("该台账记录已生成单据", 409)
            if not row["account_code"] or not row["counter_account_code"]:
                raise AccountingError("请先补全核算科目映射后再生成单据", 422)
            if (
                row["status"] != "imported"
                or row["exception_reason"]
                or row["invoice_status"] == "exception"
            ):
                raise AccountingError("请先处理台账异常，再生成单据", 409)
            from ..invoices.service import check_payment_accrual

            check_payment_accrual(conn, book_id, row["invoice_no"])
            verify_paid(conn, book, row)
            document_date = payload.document_date or row["payment_date"]
            if document_date[:7] != row["period"]:
                raise AccountingError("请使用台账所属期间", 422)
            summary = payload.summary or f"付款 {row['supplier_name']}" + (
                f" {row['invoice_no']}" if row["invoice_no"] else ""
            )
            try:
                auxiliary = json.loads(row["auxiliary_json"] or "{}")
            except (TypeError, ValueError):
                auxiliary = {}
            amount = cents_to_money(int(row["amount_cents"]))
            lines = [
                DocumentLineInput(
                    summary=summary[:200],
                    account_code=row["account_code"],
                    direction="debit",
                    amount=amount,
                    payload={
                        "source": "payment_ledger",
                        "entry_id": entry_id,
                        "supplier_name": row["supplier_name"],
                        "invoice_no": row["invoice_no"],
                        "auxiliary": auxiliary,
                    },
                ),
                DocumentLineInput(
                    summary=summary[:200],
                    account_code=row["counter_account_code"],
                    direction="credit",
                    amount=amount,
                    payload={
                        "source": "payment_ledger",
                        "entry_id": entry_id,
                        "supplier_name": row["supplier_name"],
                        "invoice_no": row["invoice_no"],
                        "auxiliary": auxiliary,
                    },
                ),
            ]
            document = self.documents._insert_draft(
                conn,
                actor,
                book,
                DocumentCreate(
                    document_type="payment_ledger",
                    document_date=document_date,
                    summary=summary[:200],
                    counterparty=row["supplier_name"],
                    lines=lines,
                ),
            )
            at = now()
            conn.execute(
                "UPDATE payment_ledger_entries SET status='document_created', document_id=?, "
                "version=version+1, updated_by=?, updated_at=? WHERE id=?",
                (document["id"], actor.user_id, at, entry_id),
            )
            self._audit(
                conn,
                book,
                entry_id,
                "document_created",
                actor,
                {"document_id": document["id"], "document_no": document["document_no"]},
                at,
            )
        return self.detail(actor, book_id, entry_id) | {"document": document}

    # ---------------------------------------------------------- payment order
    def create_payment_order(
        self, actor, book_id, entry_id, payload: PaymentLedgerPaymentOrderRequest
    ):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]
        at = now()
        recovered = False
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=company_id,
            write_scope="company",
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "pay")
            row = self._entry_row(conn, book, entry_id, for_update=True)
            if row["payment_order_id"]:
                existing = conn.execute(
                    "SELECT * FROM payment_orders WHERE id=? AND book_id=?",
                    (row["payment_order_id"], book_id),
                ).fetchone()
                if existing is None:
                    raise AccountingError("台账已关联的付款指令不存在，请转人工核查", 409)
                order = dict(existing)
                recovered = True
            else:
                if int(row["version"]) != payload.expected_version:
                    raise AccountingError("台账记录已被更新，请刷新后重试", 409)
                if row["status"] != "document_created":
                    raise AccountingError("台账记录状态不允许生成付款指令", 409)
                if not row["document_id"]:
                    raise AccountingError("请先生成并复核付款单据", 409)
                document = conn.execute(
                    "SELECT id, status FROM accounting_documents WHERE id=? AND book_id=? "
                    "AND firm_id=? AND company_id=?",
                    (row["document_id"], book_id, book["firm_id"], company_id),
                ).fetchone()
                if document is None:
                    raise AccountingError("付款单据不存在或不属于当前账套", 409)
                if document["status"] != "approved":
                    raise AccountingError("付款单据须经独立复核批准后才能制单付款", 409)
                if row["source_type"] == "oa_paid_list":
                    raise AccountingError(
                        "该来源已付款，不得重新发起付款，只能关联回单、核销或记账", 409
                    )
                source_id = row.get("funding_source_id")
                mode = policy_mode(conn, book_id)
                source = None
                if source_id:
                    source = conn.execute(
                        "SELECT * FROM payment_sources WHERE id=? AND book_id=?",
                        (source_id, book_id),
                    ).fetchone()
                    if source is None:
                        raise AccountingError("台账关联的付款来源不存在", 409)
                    if source["source_status"] == "already_paid":
                        raise AccountingError(
                            "该来源已付款，不得重新发起付款，只能关联回单、核销或记账", 409
                        )
                    if source["source_status"] != "payable":
                        raise AccountingError("该来源当前不可付款（人工核查或已关闭）", 409)
                    if source["settlement_status"] not in ("unpaid", "partial"):
                        raise AccountingError("该来源结算状态不允许继续付款", 409)
                    if source["approval_status"] != "approved":
                        raise AccountingError("该来源尚未取得有效审批，不得发起付款", 409)
                elif mode == "explicit":
                    raise AccountingError("显式资金授权账套必须指定付款来源并取得显式资金授权", 409)
                payee_account = require_account(row["payee_account"])
                order = self.payments.create_in_tx(
                    conn,
                    actor,
                    book,
                    payee=row["supplier_name"],
                    payee_account=payee_account,
                    amount_cents=int(row["amount_cents"]),
                    idempotency_key=f"payment-ledger-{entry_id}",
                    period=row["period"],
                    funding_source_id=source_id,
                )
                order = self.payments.submit_in_tx(conn, actor, order)
                conn.execute(
                    "UPDATE payment_ledger_entries SET status='payment_created', "
                    "payment_order_id=?, version=version+1, updated_by=?, updated_at=? "
                    "WHERE id=?",
                    (order["id"], actor.user_id, at, entry_id),
                )
                self._audit(
                    conn,
                    book,
                    entry_id,
                    "payment_order_created",
                    actor,
                    {
                        "payment_order_id": order["id"],
                        "status": order["status"],
                        "funding_source_id": source_id,
                    },
                    at,
                )
        result = self.detail(actor, book_id, entry_id) | {"payment_order": order}
        if recovered:
            result["recovered"] = True
        return result


def build_payment_ledger_router(actor_dependency):
    router = APIRouter(tags=["付款台账"])
    mount_month_end(router, actor_dependency)

    def service(request: Request):
        return request.app.state.payment_ledger

    @router.get("/api/books/{book_id}/payment-ledger")
    def list_entries(
        book_id: str,
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
        supplier: str | None = Query(default=None, max_length=160),
        status: str | None = Query(default=None),
        invoice_status: str | None = Query(default=None),
        source_type: str | None = Query(default=None),
        exception_only: bool = Query(default=False),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.list(
            current,
            book_id,
            period=period,
            supplier=supplier,
            status=status,
            invoice_status=invoice_status,
            source_type=source_type,
            exception_only=exception_only,
            limit=limit,
            offset=offset,
        )

    @router.get("/api/payment-ledger")
    def list_firm_entries(
        company_id: str | None = Query(default=None, max_length=100),
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
        supplier: str | None = Query(default=None, max_length=160),
        status: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.list_firm(
            current,
            company_id=company_id,
            period=period,
            supplier=supplier,
            status=status,
            limit=limit,
            offset=offset,
        )

    @router.post("/api/books/{book_id}/payment-ledger/import", status_code=201)
    def import_entries(
        book_id: str,
        payload: PaymentLedgerImport,
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.import_rows(current, book_id, payload)

    @router.post("/api/books/{book_id}/payment-ledger/check-duplicates")
    def check_duplicates(
        book_id: str,
        payload: PaymentLedgerCheck,
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.check_duplicates(current, book_id, payload)

    @router.get("/api/books/{book_id}/payment-ledger/{entry_id}")
    def entry_detail(
        book_id: str,
        entry_id: str,
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.detail(current, book_id, entry_id)

    @router.patch("/api/books/{book_id}/payment-ledger/{entry_id}")
    def update_entry(
        book_id: str,
        entry_id: str,
        payload: PaymentLedgerUpdate,
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.update(current, book_id, entry_id, payload)

    @router.post("/api/books/{book_id}/payment-ledger/{entry_id}/document", status_code=201)
    def create_document(
        book_id: str,
        entry_id: str,
        payload: PaymentLedgerDocumentRequest,
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.create_document(current, book_id, entry_id, payload)

    @router.post("/api/books/{book_id}/payment-ledger/{entry_id}/payment-order", status_code=201)
    def create_payment_order(
        book_id: str,
        entry_id: str,
        payload: PaymentLedgerPaymentOrderRequest,
        current=Depends(actor_dependency),
        ledgers=Depends(service),
    ):
        return ledgers.create_payment_order(current, book_id, entry_id, payload)

    return router
