"""B1 欠费结算单：基于既有子账账龄与费用应收形成结算单据，不重算账龄。"""

import json
from datetime import date
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, StrictStr, field_validator

from . import fleet
from ..accounting.domain import AccountingError
from ..accounting.models import InputModel, cents_to_money, money_to_cents
from ..accounting.service import now
from .models import (
    DocumentApprove,
    DocumentCancel,
    DocumentCreate,
    DocumentLineInput,
    DocumentReject,
    DocumentSubmit,
    DocumentUpdate,
    STATUS_LABELS,
    validate_document_date,
)

AGING_BUCKETS = ("current", "1_30", "31_60", "61_90", "over_90")
BUCKET_LABELS = {
    "current": "未到期",
    "1_30": "逾期1-30天",
    "31_60": "逾期31-60天",
    "61_90": "逾期61-90天",
    "over_90": "逾期90天以上",
}


def _period(value: str, name: str) -> str:
    try:
        parsed = date.fromisoformat(f"{value}-01")
    except (TypeError, ValueError):
        raise ValueError(f"{name}必须是 YYYY-MM") from None
    if parsed.isoformat()[:7] != value or not 2000 <= parsed.year <= 2999:
        raise ValueError(f"{name}必须是 YYYY-MM")
    return value


class CollectionRecord(InputModel):
    record_date: StrictStr
    channel: StrictStr = Field(min_length=1, max_length=20)
    contact: StrictStr = Field(default="", max_length=80)
    note: StrictStr = Field(default="", max_length=500)
    promise_date: StrictStr | None = None
    promise_amount: StrictStr | None = None

    @field_validator("record_date")
    @classmethod
    def date_ok(cls, value):
        return validate_document_date(value)

    @field_validator("promise_date")
    @classmethod
    def promise_ok(cls, value):
        if value is None:
            return value
        return validate_document_date(value)

    @field_validator("promise_amount")
    @classmethod
    def promise_amount_ok(cls, value):
        if value is None:
            return value
        try:
            cents = money_to_cents(value)
        except Exception:
            raise ValueError("承诺金额格式无效") from None
        if cents <= 0:
            raise ValueError("承诺金额必须大于零")
        return cents_to_money(cents)

    @field_validator("channel")
    @classmethod
    def channel_ok(cls, value):
        if value not in (
            "phone",
            "letter",
            "visit",
            "message",
            "legal",
            "other",
            "signed",
            "pending_signature",
        ):
            raise ValueError("催收渠道无效")
        return value


class ArrearsCreate(InputModel):
    as_of_date: StrictStr
    customer_external_id: StrictStr = Field(default="", max_length=120)
    customer_name: StrictStr = Field(min_length=1, max_length=120)
    contract_ref: StrictStr = Field(default="", max_length=120)
    subledger_item_ids: list[StrictStr] = Field(default_factory=list, max_length=200)
    fee_receivable_ids: list[StrictStr] = Field(default_factory=list, max_length=200)
    collection_records: list[CollectionRecord] = Field(default_factory=list, max_length=200)
    debit_account_code: StrictStr = Field(min_length=1, max_length=40)
    credit_account_code: StrictStr = Field(min_length=1, max_length=40)
    summary: StrictStr | None = Field(default=None, min_length=1, max_length=200)
    document_date: StrictStr | None = None

    @field_validator("as_of_date", "document_date")
    @classmethod
    def date_ok(cls, value):
        if value is None:
            return value
        return validate_document_date(value)

    @field_validator("subledger_item_ids", "fee_receivable_ids")
    @classmethod
    def unique_ids(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("选中事项不能重复")
        return value


class ArrearsUpdate(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    summary: StrictStr | None = Field(default=None, min_length=1, max_length=200)
    collection_records: list[CollectionRecord] | None = Field(default=None, max_length=200)


class ArrearsService:
    def __init__(self, db, documents, subledger, fees):
        self.db = db
        self.documents = documents
        self.subledger = subledger
        self.fees = fees

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _profile(conn, document_id):
        row = conn.execute(
            "SELECT * FROM arrears_settlement_profiles WHERE document_id=?",
            (document_id,),
        ).fetchone()
        if row is None:
            raise AccountingError("欠费结算单档案不存在", 404)
        return dict(row)

    @staticmethod
    def _profile_view(row):
        profile = dict(row)
        for key in (
            "fee_receivable_ids_json",
            "subledger_item_ids_json",
            "aging_snapshot_json",
            "collection_records_json",
        ):
            raw = profile.pop(key, "[]")
            try:
                profile[key.removesuffix("_json")] = json.loads(raw)
            except (TypeError, ValueError):
                profile[key.removesuffix("_json")] = [] if key != "aging_snapshot_json" else {}
        profile["bucket_labels"] = BUCKET_LABELS
        return profile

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
                "arrears_profile",
                entity_id,
                action,
                actor.user_id,
                json.dumps(details, ensure_ascii=False),
                at,
            ),
        )

    @staticmethod
    def _summary(row):
        return {
            "document_id": row["document_id"],
            "document_type": row["document_type"],
            "document_type_label": "欠费结算单",
            "document_no": row["document_no"],
            "period": row["period"],
            "document_date": row["document_date"],
            "status": row["status"],
            "status_label": STATUS_LABELS.get(row["status"], row["status"]),
            "summary": row["summary"],
            "total_amount_cents": int(row["total_amount_cents"]),
            "total_amount": cents_to_money(int(row["total_amount_cents"])),
            "customer_name": row["customer_name"],
            "customer_external_id": row["customer_external_id"],
            "contract_ref": row["contract_ref"],
            "as_of_date": row["as_of_date"],
            "total_outstanding_cents": int(row["total_outstanding_cents"]),
            "total_outstanding": cents_to_money(int(row["total_outstanding_cents"])),
            "buckets": {bucket: int(row[f"bucket_{bucket}_cents"]) for bucket in AGING_BUCKETS},
            "collection_count": len(json.loads(row["collection_records_json"] or "[]")),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "version": int(row["version"]),
        }

    # ---------------------------------------------------------------- sources
    def aging(self, actor, book_id, as_of, *, customer=None, bucket=None):
        if bucket is not None and bucket not in AGING_BUCKETS:
            raise AccountingError("账龄区间无效", 422)
        result = self.subledger.aging(actor, book_id, as_of)
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            entities = {
                row["id"]: dict(row)
                for row in conn.execute(
                    "SELECT id, code, name FROM company_master_entities "
                    "WHERE firm_id=? AND company_id=? AND kind='counterparty'",
                    (book["firm_id"], book["company_id"]),
                ).fetchall()
            }
        items = []
        buckets = dict.fromkeys(AGING_BUCKETS, 0)
        for item in result["items"]:
            if item.get("kind") != "receivable":
                continue
            entity = entities.get(item.get("counterparty_id"), {})
            name = item.get("counterparty_name") or entity.get("name") or ""
            code = entity.get("code") or ""
            if customer and customer not in (name, code):
                continue
            if bucket and item["bucket"] != bucket:
                continue
            buckets[item["bucket"]] += int(item["remaining_cents"])
            items.append(
                {
                    "item_id": item["id"],
                    "kind": item["kind"],
                    "counterparty_id": item["counterparty_id"],
                    "customer_name": name,
                    "customer_external_id": code,
                    "original_date": item["original_date"],
                    "due_date": item["due_date"],
                    "amount_cents": int(item["amount_cents"]),
                    "remaining_cents": int(item["remaining_cents"]),
                    "remaining": cents_to_money(int(item["remaining_cents"])),
                    "age_days": int(item["age_days"]),
                    "bucket": item["bucket"],
                    "bucket_label": BUCKET_LABELS[item["bucket"]],
                }
            )
        return {
            "as_of": as_of,
            "buckets": buckets,
            "items": items,
            "total_cents": sum(item["remaining_cents"] for item in items),
        }

    def _outstanding_fees(self, actor, book_id):
        items = self.fees.list_receivables(actor, book_id)["items"]
        if not items:
            return []
        with self.db.transaction(actor=actor) as conn:
            self.documents.access.book(conn, actor, book_id, "read")
            totals = conn.execute(
                "SELECT receivable_id, SUM(delta) AS paid FROM ("
                "SELECT receivable_id, amount_cents AS delta FROM fee_receivable_allocations "
                "WHERE book_id=? AND reversed_at IS NULL UNION ALL "
                "SELECT receivable_id, -amount_cents AS delta FROM fee_receivable_refunds "
                "WHERE book_id=?) net GROUP BY receivable_id",
                (book_id, book_id),
            ).fetchall()
        paid = {row["receivable_id"]: int(row["paid"]) for row in totals}
        result = []
        for item in items:
            collected = paid.get(item["receivable_id"], 0)
            original = int(item["amount_cents"])
            if collected < 0 or collected > original:
                raise AccountingError("驾驶员应收与收退款不符，请核对原始分配", 409)
            if collected < original and item["settlement_status"] != "settled":
                result.append(
                    dict(
                        item,
                        original_cents=original,
                        paid_cents=collected,
                        amount_cents=original - collected,
                    )
                )
        return result

    def sources(self, actor, book_id, as_of, *, customer=None):
        aging = self.aging(actor, book_id, as_of, customer=customer)
        grouped = {}
        for item in aging["items"]:
            key = (item["customer_external_id"], item["customer_name"])
            entry = grouped.setdefault(
                key,
                {
                    "customer_external_id": item["customer_external_id"],
                    "customer_name": item["customer_name"],
                    "subledger_total_cents": 0,
                    "buckets": dict.fromkeys(AGING_BUCKETS, 0),
                    "items": [],
                },
            )
            entry["subledger_total_cents"] += item["remaining_cents"]
            entry["buckets"][item["bucket"]] += item["remaining_cents"]
            entry["items"].append(item)
        fee_items = []
        for item in self._outstanding_fees(actor, book_id):
            if customer and customer not in (item["driver_name"],):
                continue
            fee_items.append(
                {
                    **item,
                    "amount": cents_to_money(int(item["amount_cents"])),
                    "note": "费用应收按所属期间列示，不推断账龄区间。",
                }
            )
        return {
            "as_of": as_of,
            "customers": list(grouped.values()),
            "fee_receivables": fee_items,
            "fee_total_cents": sum(int(item["amount_cents"]) for item in fee_items),
        }

    # ---------------------------------------------------------------- create
    def create(self, actor, book_id, payload: ArrearsCreate):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
        if not payload.subledger_item_ids and not payload.fee_receivable_ids:
            raise AccountingError("至少选择一笔子账欠费事项或费用应收", 422)
        document_date = payload.document_date or payload.as_of_date
        if document_date[:7] != payload.as_of_date[:7]:
            raise AccountingError("单据日期必须与账龄截止日属于同一会计期间", 422)
        aging = self.subledger.aging(actor, book_id, payload.as_of_date)
        selected = []
        by_id = {item["id"]: item for item in aging["items"] if item["kind"] == "receivable"}
        with self.db.transaction(actor=actor) as conn:
            entities = {
                row["id"]: dict(row)
                for row in conn.execute(
                    "SELECT id, code, name FROM company_master_entities "
                    "WHERE firm_id=? AND company_id=? AND kind='counterparty'",
                    (book["firm_id"], book["company_id"]),
                ).fetchall()
            }
        for item_id in payload.subledger_item_ids:
            item = by_id.get(item_id)
            if item is None:
                raise AccountingError(f"子账事项 {item_id} 不存在、非应收或已结清", 422)
            entity = entities.get(item["counterparty_id"], {})
            code = entity.get("code") or ""
            name = item.get("counterparty_name") or entity.get("name") or ""
            if payload.customer_external_id:
                matched = code == payload.customer_external_id
            else:
                matched = name == payload.customer_name
            if not matched:
                raise AccountingError("所选子账事项不属于该客户", 422)
            selected.append(
                {
                    "item_id": item["id"],
                    "counterparty_id": item["counterparty_id"],
                    "counterparty_name": name,
                    "original_date": item["original_date"],
                    "due_date": item["due_date"],
                    "remaining_cents": int(item["remaining_cents"]),
                    "age_days": int(item["age_days"]),
                    "bucket": item["bucket"],
                }
            )
        fee_items = []
        if payload.fee_receivable_ids:
            available = {
                item["receivable_id"]: item for item in self._outstanding_fees(actor, book_id)
            }
            for receivable_id in payload.fee_receivable_ids:
                item = available.get(receivable_id)
                if item is None:
                    raise AccountingError(f"费用应收 {receivable_id} 不存在或未复核", 422)
                if item["driver_name"].strip() != payload.customer_name.strip():
                    raise AccountingError("费用应收不属于所选驾驶员", 422)
                fee_items.append(
                    {
                        "receivable_id": item["receivable_id"],
                        "driver_id": item["driver_id"],
                        "batch_id": item["batch_id"],
                        "original_cents": item["original_cents"],
                        "paid_cents": item["paid_cents"],
                        "period": item["period"],
                        "driver_name": item["driver_name"],
                        "vehicle_name": item["vehicle_name"],
                        "amount_cents": int(item["amount_cents"]),
                        "settlement_status": item["settlement_status"],
                    }
                )
        bucket_totals = dict.fromkeys(AGING_BUCKETS, 0)
        for item in selected:
            bucket_totals[item["bucket"]] += item["remaining_cents"]
        subledger_total = sum(item["remaining_cents"] for item in selected)
        fee_total = sum(item["amount_cents"] for item in fee_items)
        total = subledger_total + fee_total
        if total <= 0:
            raise AccountingError("欠费结算金额必须大于零", 422)
        summary = payload.summary or f"欠费结算 {payload.customer_name} {payload.as_of_date}"
        lines = []
        for bucket in AGING_BUCKETS:
            amount = bucket_totals[bucket]
            if amount <= 0:
                continue
            lines.append(
                DocumentLineInput(
                    summary=f"{summary[:160]} {BUCKET_LABELS[bucket]}",
                    account_code=payload.debit_account_code,
                    direction="debit",
                    amount=cents_to_money(amount),
                    payload={
                        "source": "subledger_aging",
                        "bucket": bucket,
                        "as_of": payload.as_of_date,
                    },
                )
            )
        if fee_total > 0:
            lines.append(
                DocumentLineInput(
                    summary=f"{summary[:160]} 费用应收",
                    account_code=payload.debit_account_code,
                    direction="debit",
                    amount=cents_to_money(fee_total),
                    payload={
                        "source": "fee_receivables",
                        "fee_receivable_ids": payload.fee_receivable_ids,
                    },
                )
            )
        lines.append(
            DocumentLineInput(
                summary=f"{summary[:160]} 结算对方科目",
                account_code=payload.credit_account_code,
                direction="credit",
                amount=cents_to_money(total),
                payload={"source": "arrears_settlement"},
            )
        )
        draft = DocumentCreate(
            document_type="arrears_settlement",
            document_date=document_date,
            summary=summary,
            counterparty=payload.customer_name,
            lines=lines,
        )
        snapshot = {
            "as_of_date": payload.as_of_date,
            "subledger_items": selected,
            "fee_items": fee_items,
            "buckets": bucket_totals,
            "subledger_total_cents": subledger_total,
            "fee_total_cents": fee_total,
            "total_outstanding_cents": total,
        }
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            if fee_items:
                fleet.check_new(conn, book, snapshot, payload.contract_ref)
            document = self.documents._insert_draft(conn, actor, book, draft)
            conn.execute(
                "INSERT INTO arrears_settlement_profiles "
                "(document_id, firm_id, company_id, book_id, as_of_date, "
                "customer_external_id, customer_name, contract_ref, source_kind, "
                "fee_receivable_ids_json, subledger_item_ids_json, aging_snapshot_json, "
                "collection_records_json, bucket_current_cents, bucket_1_30_cents, "
                "bucket_31_60_cents, bucket_61_90_cents, bucket_over_90_cents, "
                "total_outstanding_cents, created_by, created_at, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    document["id"],
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    payload.as_of_date,
                    payload.customer_external_id,
                    payload.customer_name,
                    payload.contract_ref,
                    "mixed" if selected and fee_items else ("fee" if fee_items else "subledger"),
                    json.dumps(payload.fee_receivable_ids, ensure_ascii=False),
                    json.dumps(payload.subledger_item_ids, ensure_ascii=False),
                    json.dumps(snapshot, ensure_ascii=False),
                    json.dumps(
                        [record.model_dump() for record in payload.collection_records],
                        ensure_ascii=False,
                    ),
                    bucket_totals["current"],
                    bucket_totals["1_30"],
                    bucket_totals["31_60"],
                    bucket_totals["61_90"],
                    bucket_totals["over_90"],
                    total,
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                book,
                document["id"],
                "created",
                actor,
                {"total_cents": total, "as_of_date": payload.as_of_date},
                at,
            )
        return self.detail(actor, book_id, document["id"])

    # ---------------------------------------------------------------- reads
    def list_documents(
        self,
        actor,
        book_id,
        *,
        customer=None,
        contract_ref=None,
        aging_bucket=None,
        status=None,
        period=None,
        limit=20,
        offset=0,
    ):
        if aging_bucket is not None and aging_bucket not in AGING_BUCKETS:
            raise AccountingError("账龄区间无效", 422)
        with self.db.transaction(actor=actor) as conn:
            self.documents.access.book(conn, actor, book_id, "read")
            clauses = ["p.book_id=?", "d.document_type='arrears_settlement'"]
            params = [book_id]
            if customer:
                clauses.append("(p.customer_name LIKE ? OR p.customer_external_id LIKE ?)")
                params.extend([f"%{customer}%", f"%{customer}%"])
            if contract_ref:
                clauses.append("p.contract_ref LIKE ?")
                params.append(f"%{contract_ref}%")
            if aging_bucket:
                clauses.append(f"p.bucket_{aging_bucket}_cents > 0")
            if status:
                clauses.append("d.status=?")
                params.append(status)
            if period:
                clauses.append("d.period=?")
                params.append(period)
            where = " AND ".join(clauses)
            total = conn.execute(
                "SELECT COUNT(*) FROM arrears_settlement_profiles p "
                "JOIN accounting_documents d ON d.id=p.document_id "
                f"WHERE {where}",
                params,
            ).fetchone()[0]
            rows = conn.execute(
                "SELECT p.*, d.document_type, d.document_no, d.period, d.document_date, "
                "d.status, d.summary, d.total_amount_cents, d.created_by, d.created_at, "
                "d.version FROM arrears_settlement_profiles p "
                "JOIN accounting_documents d ON d.id=p.document_id "
                f"WHERE {where} ORDER BY d.created_at DESC, d.id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            items = [self._summary(dict(row)) for row in rows]
            fleet.list_states(conn, book_id, items)
            return {
                "items": items,
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(items) < int(total),
            }

    def detail(self, actor, book_id, document_id):
        document = self.documents.detail(actor, book_id, document_id)
        if document.get("document_type") != "arrears_settlement":
            raise AccountingError("单据不是欠费结算单", 404)
        with self.db.transaction(actor=actor) as conn:
            profile = self._profile(conn, document_id)
            if json.loads(profile["fee_receivable_ids_json"]):
                book = self.documents.access.book(conn, actor, book_id)
                document["fleet"] = fleet.view(conn, book, actor, document)
            events = [
                dict(row)
                for row in conn.execute(
                    "SELECT action, actor_id, details_json, created_at "
                    "FROM ledger_audit_events WHERE entity_type='arrears_profile' "
                    "AND entity_id=? ORDER BY created_at, id",
                    (document_id,),
                ).fetchall()
            ]
        for event in events:
            event["details"] = json.loads(event.pop("details_json") or "{}")
        document["arrears"] = self._profile_view(profile)
        document["ledger_events"] = events
        return document

    # ---------------------------------------------------------------- update
    def update(self, actor, book_id, document_id, payload: ArrearsUpdate):
        document = self.documents.detail(actor, book_id, document_id)
        if document.get("document_type") != "arrears_settlement":
            raise AccountingError("单据不是欠费结算单", 404)
        if document["status"] != "draft":
            raise AccountingError("只有草稿欠费结算单可以修改", 409)
        if payload.summary is not None or payload.collection_records is not None:
            if payload.summary is not None:
                self.documents.update(
                    actor,
                    book_id,
                    document_id,
                    DocumentUpdate(
                        expected_version=payload.expected_version, summary=payload.summary
                    ),
                )
        if payload.collection_records is not None:
            with self.db.transaction(actor=actor) as conn:
                book = self.documents.access.book(conn, actor, book_id, "edit")
            at = now()
            with self.db.transaction(
                write=True,
                actor=actor,
                company_id=book["company_id"],
                write_scope="company",
            ) as conn:
                row = conn.execute(
                    "SELECT status FROM accounting_documents WHERE id=?", (document_id,)
                ).fetchone()
                if row is None or row["status"] != "draft":
                    raise AccountingError("只有草稿欠费结算单可以修改催收记录", 409)
                conn.execute(
                    "UPDATE arrears_settlement_profiles SET collection_records_json=?, "
                    "updated_by=?, updated_at=? WHERE document_id=?",
                    (
                        json.dumps(
                            [record.model_dump() for record in payload.collection_records],
                            ensure_ascii=False,
                        ),
                        actor.user_id,
                        at,
                        document_id,
                    ),
                )
                self._audit(
                    conn,
                    book,
                    document_id,
                    "collections_updated",
                    actor,
                    {"count": len(payload.collection_records)},
                    at,
                )
        return self.detail(actor, book_id, document_id)

    def fleet_action(self, actor, book_id, document_id, payload):
        return fleet.apply(self, actor, book_id, document_id, payload)

    def add_collection(self, actor, book_id, document_id, record: CollectionRecord):
        return self._append_collection(actor, book_id, document_id, [record])

    def _append_collection(self, actor, book_id, document_id, records):
        document = self.documents.detail(actor, book_id, document_id)
        if document.get("document_type") != "arrears_settlement":
            raise AccountingError("单据不是欠费结算单", 404)
        if document["status"] != "draft":
            raise AccountingError("只有草稿欠费结算单可以登记催收记录", 409)
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            self.documents.access.book(conn, actor, book_id, "edit")
            current = self.documents._require_document(conn, book, document_id, for_update=True)
            self.documents._require_open_period(conn, book_id, current["period"])
            if current["status"] != "draft" or current["version"] != document["version"]:
                raise AccountingError("欠费单已变更，请刷新后重新核对", 409)
            row = conn.execute(
                "SELECT collection_records_json FROM arrears_settlement_profiles "
                "WHERE document_id=?",
                (document_id,),
            ).fetchone()
            existing = json.loads(row["collection_records_json"] or "[]")
            existing.extend(record.model_dump() for record in records)
            if len(existing) > 200:
                raise AccountingError("催收记录不能超过 200 条", 422)
            conn.execute(
                "UPDATE arrears_settlement_profiles SET collection_records_json=?, "
                "updated_by=?, updated_at=? WHERE document_id=?",
                (json.dumps(existing, ensure_ascii=False), actor.user_id, at, document_id),
            )
            self._audit(
                conn,
                book,
                document_id,
                "collection_added",
                actor,
                {"records": [r.model_dump() for r in records]},
                at,
            )
        return self.detail(actor, book_id, document_id)


def build_arrears_router(actor_dependency):
    router = APIRouter(prefix="/api/books/{book_id}/arrears", tags=["欠费结算单"])

    def service(request: Request):
        return request.app.state.arrears

    @router.get("/aging")
    def aging(
        book_id: str,
        as_of: str = Query(pattern=r"^20\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"),
        customer: str | None = Query(default=None, max_length=120),
        bucket: str | None = Query(default=None),
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.aging(current, book_id, as_of, customer=customer, bucket=bucket)

    @router.get("/sources")
    def sources(
        book_id: str,
        as_of: str = Query(pattern=r"^20\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"),
        customer: str | None = Query(default=None, max_length=120),
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.sources(current, book_id, as_of, customer=customer)

    @router.get("/documents")
    def list_documents(
        book_id: str,
        customer: str | None = Query(default=None, max_length=120),
        contract_ref: str | None = Query(default=None, max_length=120),
        aging_bucket: str | None = Query(default=None),
        status: str | None = Query(default=None),
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.list_documents(
            current,
            book_id,
            customer=customer,
            contract_ref=contract_ref,
            aging_bucket=aging_bucket,
            status=status,
            period=period,
            limit=limit,
            offset=offset,
        )

    @router.post("/documents", status_code=201)
    def create_document(
        book_id: str,
        payload: ArrearsCreate,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.create(current, book_id, payload)

    @router.get("/documents/{document_id}")
    def document_detail(
        book_id: str,
        document_id: str,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.detail(current, book_id, document_id)

    @router.patch("/documents/{document_id}")
    def update_document(
        book_id: str,
        document_id: str,
        payload: ArrearsUpdate,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.update(current, book_id, document_id, payload)

    @router.post("/documents/{document_id}/collections", status_code=201)
    def add_collection(
        book_id: str,
        document_id: str,
        payload: CollectionRecord,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.add_collection(current, book_id, document_id, payload)

    # Existing document chain endpoints reused for state, vouchers and reversal.
    @router.post("/documents/{document_id}/fleet")
    def fleet_action(
        book_id: str,
        document_id: str,
        payload: fleet.FleetAction,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.fleet_action(current, book_id, document_id, payload)

    @router.post("/documents/{document_id}/submit")
    def submit_document(
        book_id: str,
        document_id: str,
        payload: DocumentSubmit,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.documents.submit(current, book_id, document_id, payload)

    @router.post("/documents/{document_id}/approve")
    def approve_document(
        book_id: str,
        document_id: str,
        payload: DocumentApprove,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.documents.approve(current, book_id, document_id, payload)

    @router.post("/documents/{document_id}/reject")
    def reject_document(
        book_id: str,
        document_id: str,
        payload: DocumentReject,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.documents.reject(current, book_id, document_id, payload)

    @router.post("/documents/{document_id}/cancel")
    def cancel_document(
        book_id: str,
        document_id: str,
        payload: DocumentCancel,
        current=Depends(actor_dependency),
        arrears=Depends(service),
    ):
        return arrears.documents.cancel(current, book_id, document_id, payload)

    return router
