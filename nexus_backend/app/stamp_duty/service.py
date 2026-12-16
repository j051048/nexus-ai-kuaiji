"""E6 stamp duty closed loop service.

Contract ledger -> versioned contract type / tax item mapping (cites a versioned
entry of the tax policy library) -> deterministic accrual run computed by the
existing stamp duty engine -> human-registered filing/payment records ->
recomputable reconciliation -> manual-voucher review request.

Boundaries enforced here, not only documented:
* never contacts an e-tax bureau, never files, never pays and never fabricates
  a receipt; a receipt exists only after explicit human registration with
  ``confirmed=true``, and records are append-only;
* no rate or tax item is hard coded and no model computes any amount: the rate
  is frozen from the policy library into the mapping snapshot and every cent is
  produced by ``app.tax.engines.stamp_duty``;
* runs, receipts, reconciliations and voucher links are versioned append-only
  (also guarded by database triggers); historical records are never overwritten;
* the accrual voucher enters only the existing manual-voucher independent review
  path (``ManualReviewService.prepare_in_transaction``); nothing here approves
  or posts a voucher.
"""

from __future__ import annotations

import calendar
import json
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import (
    cents_to_money,
    money_to_cents,
    validate_date,
    validate_period,
)
from ..accounting.service import fingerprint, now
from ..posting.manual_review import ManualReviewService
from ..posting.models import ManualVoucher
from ..posting.service import PostingService
from ..tax.accrual import accrual_lines
from ..tax.accrual_posting import manual_voucher, normalize_source
from ..tax.engines import stamp_duty
from ..tax_policy.library import TaxPolicyLibraryService, cite, rate_text, status_at
from .catalog import BOUNDARY, DIFFERENCE_CODES, RECORD_TYPES, catalog
from .models import (
    ContractCreate,
    ContractVoid,
    MappingCreate,
    ReconciliationCreate,
    RecordRegister,
    RunGenerate,
    RunReview,
    VoucherLinkCreate,
)

LIMIT_CENTS = 1_000_000_000_000
RECORD_TYPE_LABELS = {item["code"]: item["label"] for item in RECORD_TYPES}
RECORD_TYPE_SET = set(RECORD_TYPE_LABELS)
DIFFERENCE_META = {item["code"]: item for item in DIFFERENCE_CODES}
REQUEST_STATUS_LABELS = {
    "pending": "待独立复核",
    "approved": "已批准待过账",
    "rejected": "已驳回",
}


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _period(value, label: str = "期间") -> str:
    try:
        return validate_period(value)
    except ValueError as exc:
        raise AccountingError(f"{label}必须为2000至2099年内的有效YYYY-MM月份", 422) from exc


def _date(value, label: str = "日期") -> str:
    try:
        return validate_date(str(value).strip())
    except ValueError as exc:
        raise AccountingError(f"{label}必须为有效的 YYYY-MM-DD", 422) from exc


def _previous_month(value: str) -> str:
    year, month = int(value[:4]), int(value[5:7])
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def _month_end(period_value: str) -> str:
    year, month = int(period_value[:4]), int(period_value[5:7])
    return f"{period_value}-{calendar.monthrange(year, month)[1]:02d}"


def _required_text(data, key, label, low, high):
    value = data.get(key)
    if not isinstance(value, str):
        raise AccountingError(f"{label}必须为文本", 422)
    value = value.strip()
    if not low <= len(value) <= high:
        raise AccountingError(f"{label}长度需为 {low}-{high} 字", 422)
    return value


def _optional_text(data, key, label, max_length):
    value = data.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise AccountingError(f"{label}必须为文本", 422)
    value = value.strip()
    if len(value) > max_length:
        raise AccountingError(f"{label}不能超过 {max_length} 字", 422)
    return value


def _money(value, label="金额"):
    if not isinstance(value, str):
        raise AccountingError(f"{label}必须是非负十进制字符串，最多两位小数", 422)
    try:
        cents = money_to_cents(value.strip())
    except ValueError as exc:
        raise AccountingError(f"{label}必须是非负十进制字符串，最多两位小数", 422) from exc
    if cents > LIMIT_CENTS:
        raise AccountingError(f"{label}超出允许范围", 422)
    return cents


def _mapping_fingerprint(record: dict) -> str:
    return fingerprint(
        {
            "book_id": record["book_id"],
            "contract_type": record["contract_type"],
            "version_no": int(record["version_no"]),
            "policy_entry_id": record["policy_entry_id"],
            "policy_code": record["policy_code"],
            "policy_name": record["policy_name"],
            "policy_version_no": int(record["policy_version_no"]),
            "policy_rate_bp": int(record["policy_rate_bp"]),
            "policy_fingerprint": record["policy_fingerprint"],
            "policy_authority": record["policy_authority"],
            "policy_basis": record["policy_basis"],
            "policy_source_ref": record["policy_source_ref"],
            "effective_from": record["effective_from"],
            "reason": record["reason"],
        }
    )


def _contract_fingerprint(record: dict) -> str:
    return fingerprint(
        {
            "book_id": record["book_id"],
            "period": record["period"],
            "contract_no": record["contract_no"],
            "contract_type": record["contract_type"],
            "counterparty": record["counterparty"],
            "amount_cents": int(record["amount_cents"]),
            "signed_on": record["signed_on"],
            "note": record["note"],
        }
    )


def _run_fingerprint(record: dict) -> str:
    return fingerprint(
        {
            "book_id": record["book_id"],
            "period": record["period"],
            "version_no": int(record["version_no"]),
            "contract_count": int(record["contract_count"]),
            "total_cents": int(record["total_cents"]),
            "lines": record["lines"],
            "policy_refs": record["policy_refs"],
            "snapshot": record["snapshot"],
            "source_digest": record["source_digest"],
            "reason": record["reason"],
        }
    )


def _contract_snapshot(row) -> dict:
    return {
        "id": row["id"],
        "contract_no": row["contract_no"],
        "contract_type": row["contract_type"],
        "counterparty": row["counterparty"],
        "amount_cents": int(row["amount_cents"]),
        "signed_on": row["signed_on"],
        "note": row["note"],
        "fingerprint": row["fingerprint"],
    }


def _mapping_snapshot(row) -> dict:
    return {
        "id": row["id"],
        "contract_type": row["contract_type"],
        "version_no": int(row["version_no"]),
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"],
        "policy_entry_id": row["policy_entry_id"],
        "policy_code": row["policy_code"],
        "policy_name": row["policy_name"],
        "policy_version_no": int(row["policy_version_no"]),
        "policy_rate_bp": int(row["policy_rate_bp"]),
        "policy_fingerprint": row["policy_fingerprint"],
        "policy_authority": row["policy_authority"],
        "policy_basis": row["policy_basis"],
        "policy_source_ref": row["policy_source_ref"],
        "fingerprint": row["fingerprint"],
    }


def _policy_matches_mapping(entry, mapping) -> bool:
    return bool(
        entry
        and entry["kind"] == "stamp_duty"
        and entry["code"] == mapping["policy_code"]
        and entry["name"] == mapping["policy_name"]
        and int(entry["version_no"]) == int(mapping["policy_version_no"])
        and int(entry["rate_bp"]) == int(mapping["policy_rate_bp"])
        and entry["fingerprint"] == mapping["policy_fingerprint"]
        and entry["authority"] == mapping["policy_authority"]
        and entry["basis"] == mapping["policy_basis"]
        and entry["source_ref"] == mapping["policy_source_ref"]
    )


def _verify_run_row(row) -> None:
    try:
        lines = json.loads(row["lines_json"])
        refs = json.loads(row["policy_refs_json"])
        snapshot = json.loads(row["snapshot_json"])
    except ValueError as exc:
        raise AccountingError("印花税底稿内容损坏，不能复核", 409) from exc
    record = {
        "book_id": row["book_id"],
        "period": row["period"],
        "version_no": int(row["version_no"]),
        "contract_count": int(row["contract_count"]),
        "total_cents": int(row["total_cents"]),
        "lines": lines,
        "policy_refs": refs,
        "snapshot": snapshot,
        "source_digest": row["source_digest"],
        "reason": row["reason"],
    }
    if _run_fingerprint(record) != row["fingerprint"]:
        raise AccountingError("印花税底稿内容指纹不一致，不能复核", 409)
    digest = fingerprint(
        {
            "contracts": snapshot.get("contracts", []),
            "mappings": snapshot.get("mappings", []),
        }
    )
    if digest != row["source_digest"]:
        raise AccountingError("印花税底稿来源摘要不一致，不能复核", 409)
    if sum(int(line.get("amount_cents", 0)) for line in lines) != int(row["total_cents"]):
        raise AccountingError("印花税底稿明细合计与合计字段不一致，不能复核", 409)


class StampDutyService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()
        self.policy = TaxPolicyLibraryService(db)
        self.reviews = ManualReviewService(db)
        self.posting = PostingService(db)

    # ---- common ---------------------------------------------------------
    def _scope_view(self, book) -> dict:
        return {
            "book_id": book["id"],
            "firm_id": book["firm_id"],
            "company_id": book["company_id"],
            "period": book["period"],
            "period_status": book["period_status"],
            "permissions": book["permissions"],
        }

    def _audit(self, conn, actor, book, action, object_id, details):
        conn.execute(
            "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                book["id"],
                actor.user_id,
                action,
                object_id,
                _encode(details),
                now(),
            ),
        )

    def _load_run(self, conn, run_id):
        row = conn.execute("SELECT * FROM stamp_duty_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise AccountingError("印花税计提底稿不存在或无权访问", 404)
        return row

    def _load_contract(self, conn, contract_id):
        row = conn.execute(
            "SELECT * FROM stamp_duty_contracts WHERE id=?", (contract_id,)
        ).fetchone()
        if not row:
            raise AccountingError("合同不存在或无权访问", 404)
        return row

    def _policy_row(self, conn, book, entry_id):
        row = conn.execute(
            "SELECT * FROM tax_policy_entries WHERE id=? AND firm_id=? AND company_id=?",
            (entry_id, book["firm_id"], book["company_id"]),
        ).fetchone()
        if not row:
            raise AccountingError("政策库中不存在该条目或不属于当前公司", 404)
        if row["kind"] != "stamp_duty":
            raise AccountingError("合同类型只能映射到政策库中的印花税（stamp_duty）条目", 409)
        return row

    # ---- catalog / overview --------------------------------------------
    def catalog(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            return {**catalog(), "scope": self._scope_view(book)}

    def overview(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            mapping_rows = conn.execute(
                "SELECT * FROM stamp_duty_mappings WHERE book_id=? ORDER BY contract_type, version_no DESC",
                (book["id"],),
            ).fetchall()
            active_mappings = [
                row
                for row in mapping_rows
                if row["effective_from"] <= period
                and (row["effective_to"] is None or row["effective_to"] >= period)
            ]
            contract_stats = conn.execute(
                "SELECT COUNT(*) AS total_count,"
                " COALESCE(SUM(CASE WHEN status='active' THEN 1 ELSE 0 END),0) AS active_count,"
                " COALESCE(SUM(CASE WHEN status='active' THEN amount_cents ELSE 0 END),0) AS active_cents,"
                " COALESCE(SUM(CASE WHEN status='void' THEN 1 ELSE 0 END),0) AS void_count"
                " FROM stamp_duty_contracts WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()
            active_contract_types = {
                row["contract_type"]
                for row in conn.execute(
                    "SELECT DISTINCT contract_type FROM stamp_duty_contracts"
                    " WHERE book_id=? AND period=? AND status='active'",
                    (book["id"], period),
                ).fetchall()
            }
            mapped_types = {row["contract_type"] for row in active_mappings}
            missing_types = sorted(active_contract_types - mapped_types)
            runs = conn.execute(
                "SELECT * FROM stamp_duty_runs WHERE book_id=? AND period=? ORDER BY version_no DESC",
                (book["id"], period),
            ).fetchall()
            latest_reviewed = next((row for row in runs if row["status"] == "reviewed"), None)
            filings = conn.execute(
                "SELECT * FROM stamp_duty_filings WHERE book_id=? AND period=?"
                " ORDER BY occurred_on DESC, created_at DESC",
                (book["id"], period),
            ).fetchall()
            filing_rows = [row for row in filings if row["record_type"] == "filing"]
            payment_rows = [row for row in filings if row["record_type"] == "payment"]
            filing_total = sum(int(row["amount_cents"]) for row in filing_rows)
            payment_total = sum(int(row["amount_cents"]) for row in payment_rows)
            reconciliations = conn.execute(
                "SELECT * FROM stamp_duty_reconciliations WHERE book_id=? AND period=?"
                " ORDER BY version_no DESC",
                (book["id"], period),
            ).fetchall()
            link = None
            if latest_reviewed is not None:
                link_row = conn.execute(
                    "SELECT * FROM stamp_duty_voucher_links WHERE run_id=?",
                    (latest_reviewed["id"],),
                ).fetchone()
                if link_row:
                    link = self._present_link(conn, link_row)
            return {
                "scope": self._scope_view(book),
                "period": period,
                "boundary": BOUNDARY,
                "record_types": RECORD_TYPES,
                "difference_codes": DIFFERENCE_CODES,
                "mappings": {
                    "active_count": len(active_mappings),
                    "contract_types": [
                        {
                            "contract_type": row["contract_type"],
                            "mapping_id": row["id"],
                            "version_no": int(row["version_no"]),
                            "effective_from": row["effective_from"],
                            "effective_to": row["effective_to"],
                            "policy_entry_id": row["policy_entry_id"],
                            "policy_code": row["policy_code"],
                            "policy_name": row["policy_name"],
                            "policy_version_no": int(row["policy_version_no"]),
                            "rate_bp": int(row["policy_rate_bp"]),
                            "rate_text": rate_text(row["policy_rate_bp"]),
                            "mapping_status": row["status"],
                        }
                        for row in active_mappings
                    ],
                },
                "contracts": {
                    "total_count": int(contract_stats["total_count"] or 0),
                    "active_count": int(contract_stats["active_count"] or 0),
                    "void_count": int(contract_stats["void_count"] or 0),
                    "active_amount_cents": int(contract_stats["active_cents"] or 0),
                    "active_amount": cents_to_money(int(contract_stats["active_cents"] or 0)),
                },
                "runs": {
                    "count": len(runs),
                    "draft_count": sum(1 for row in runs if row["status"] == "draft"),
                    "reviewed_count": sum(1 for row in runs if row["status"] == "reviewed"),
                    "latest": self._present_run_summary(runs[0]) if runs else None,
                    "latest_reviewed": self._present_run_summary(latest_reviewed)
                    if latest_reviewed
                    else None,
                },
                "records": {
                    "filing_count": len(filing_rows),
                    "filing_total_cents": filing_total,
                    "filing_total": cents_to_money(filing_total),
                    "payment_count": len(payment_rows),
                    "payment_total_cents": payment_total,
                    "payment_total": cents_to_money(payment_total),
                },
                "latest_reconciliation": self._present_reconciliation(
                    reconciliations[0], include_differences=True
                )
                if reconciliations
                else None,
                "voucher_link": link,
                "closure": {
                    "mapping_ready": not missing_types,
                    "missing_contract_types": missing_types,
                    "run_reviewed": latest_reviewed is not None,
                    "latest_reconciliation_clean": bool(
                        reconciliations and reconciliations[0]["status"] == "clean"
                    ),
                    "voucher_requested": link is not None,
                },
            }

    # ---- mappings -------------------------------------------------------
    def _present_mapping(self, conn, row, entry_row=None, period_value=None) -> dict:
        if entry_row is None:
            entry_row = conn.execute(
                "SELECT * FROM tax_policy_entries WHERE id=?", (row["policy_entry_id"],)
            ).fetchone()
        snapshot = {
            "entry_id": row["policy_entry_id"],
            "kind": "stamp_duty",
            "kind_label": "印花税",
            "code": row["policy_code"],
            "name": row["policy_name"],
            "version_no": int(row["policy_version_no"]),
            "rate_bp": int(row["policy_rate_bp"]),
            "rate_text": rate_text(row["policy_rate_bp"]),
            "basis": row["policy_basis"],
            "authority": row["policy_authority"],
            "source_ref": row["policy_source_ref"],
            "fingerprint": row["policy_fingerprint"],
        }
        if entry_row is not None:
            policy_ref = cite(entry_row)
        else:
            policy_ref = {**snapshot, "missing_in_library": True}
        effective_as_of = (
            status_at(
                {"effective_from": row["effective_from"], "effective_to": row["effective_to"]},
                period_value,
            )
            if period_value
            else None
        )
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "contract_type": row["contract_type"],
            "version_no": int(row["version_no"]),
            "effective_from": row["effective_from"],
            "effective_to": row["effective_to"],
            "status": row["status"],
            "status_label": "当前版本" if row["status"] == "active" else "已替代",
            "effective_as_of": effective_as_of,
            "reason": row["reason"],
            "fingerprint": row["fingerprint"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "closed_by": row["closed_by"],
            "closed_at": row["closed_at"],
            "policy_ref": policy_ref,
            "policy_snapshot": snapshot,
            "policy_matches_library": _policy_matches_mapping(entry_row, row),
        }

    def list_mappings(
        self, actor, book_id, contract_type=None, status=None, period_value=None
    ):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            clauses = ["book_id=?"]
            params = [book["id"]]
            if contract_type:
                clauses.append("contract_type=?")
                params.append(str(contract_type).strip())
            if status:
                if status not in {"active", "superseded"}:
                    raise AccountingError("映射状态只能是 active 或 superseded", 422)
                clauses.append("status=?")
                params.append(status)
            rows = conn.execute(
                "SELECT * FROM stamp_duty_mappings WHERE " + " AND ".join(clauses)
                + " ORDER BY contract_type, version_no DESC",
                tuple(params),
            ).fetchall()
            mappings = [self._present_mapping(conn, row, period_value=period) for row in rows]
            return {
                "scope": self._scope_view(book),
                "period": period,
                "mappings": mappings,
                "can_manage": bool(book["permissions"].get("manage")),
                "policy_library_note": "映射只引用政策库中生效中的印花税条目；税率与依据冻结保存，政策库变更不改历史映射。",
            }

    def mapping_options(self, actor, book_id, period_value=None):
        from ..tax_policy.library import present_entry

        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            rows = conn.execute(
                "SELECT * FROM tax_policy_entries WHERE firm_id=? AND company_id=?"
                " AND kind='stamp_duty' ORDER BY code, version_no DESC",
                (book["firm_id"], book["company_id"]),
            ).fetchall()
            entries = []
            for row in rows:
                item = present_entry(row, period)
                item["usable"] = row["status"] == "active" and status_at(row, period) == "effective"
                entries.append(item)
            mapped_rows = conn.execute(
                "SELECT * FROM stamp_duty_mappings WHERE book_id=? AND status='active'"
                " ORDER BY contract_type",
                (book["id"],),
            ).fetchall()
            return {
                "scope": self._scope_view(book),
                "period": period,
                "entries": entries,
                "active_mappings": [
                    {
                        "id": row["id"],
                        "contract_type": row["contract_type"],
                        "version_no": int(row["version_no"]),
                        "policy_entry_id": row["policy_entry_id"],
                        "policy_code": row["policy_code"],
                    }
                    for row in mapped_rows
                ],
                "can_manage": bool(book["permissions"].get("manage")),
                "note": "税目税率只取自本公司政策库中的印花税条目；无可用条目时请先由公司管理者在政策库建立税目政策（不引入外部政策源）。",
            }

    def create_mapping(self, actor, payload: MappingCreate):
        data = payload.model_dump()
        contract_type = _required_text(data, "contract_type", "合同类型", 2, 40)
        effective_from = _period(data["effective_from"], "生效月份")
        reason = _required_text(data, "reason", "建立说明", 3, 500)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
            entry = self._policy_row(conn, book, data["policy_entry_id"])
            if entry["status"] != "active":
                raise AccountingError(
                    "只能引用政策库中生效中的印花税条目；所选条目已失效或已停用，请引用现行版本", 409
                )
            if effective_from < entry["effective_from"]:
                raise AccountingError("映射生效月份不能早于所引用政策条目的生效月份", 409)
            if entry["effective_to"] is not None and effective_from > entry["effective_to"]:
                raise AccountingError("所引用政策条目在映射生效月份已过有效期，请引用现行版本", 409)
            rows = conn.execute(
                "SELECT * FROM stamp_duty_mappings WHERE book_id=? AND contract_type=?"
                " ORDER BY version_no",
                (book["id"], contract_type),
            ).fetchall()
            version_no = int(rows[-1]["version_no"]) + 1 if rows else 1
            if rows and effective_from <= rows[-1]["effective_from"]:
                raise AccountingError("新映射版本的生效月份必须晚于同一合同类型的已有版本", 409)
            active = next((row for row in rows if row["status"] == "active"), None)
            if active is not None:
                end = _previous_month(effective_from)
                if end < active["effective_from"]:
                    raise AccountingError(
                        "新映射版本的生效月份过近，无法为上一活性版本保留有效区间", 409
                    )
                cursor = conn.execute(
                    "UPDATE stamp_duty_mappings SET status='superseded', effective_to=?,"
                    " closed_by=?, closed_at=? WHERE id=? AND status='active'",
                    (end, actor.user_id, now(), active["id"]),
                )
                if cursor.rowcount != 1:
                    raise AccountingError("印花税税目映射状态已变化，请刷新后重试", 409)
                self._audit(
                    conn,
                    actor,
                    book,
                    "stamp.mapping.supersede",
                    active["id"],
                    {
                        "contract_type": contract_type,
                        "version_no": int(active["version_no"]),
                        "effective_to": end,
                        "superseded_by_effective_from": effective_from,
                    },
                )
            mapping_id = uuid4().hex
            record = {
                "book_id": book["id"],
                "contract_type": contract_type,
                "version_no": version_no,
                "policy_entry_id": entry["id"],
                "policy_code": entry["code"],
                "policy_name": entry["name"],
                "policy_version_no": int(entry["version_no"]),
                "policy_rate_bp": int(entry["rate_bp"]),
                "policy_fingerprint": entry["fingerprint"],
                "policy_authority": entry["authority"],
                "policy_basis": entry["basis"],
                "policy_source_ref": entry["source_ref"],
                "effective_from": effective_from,
                "reason": reason,
            }
            created_at = now()
            conn.execute(
                "INSERT INTO stamp_duty_mappings(id,firm_id,company_id,book_id,contract_type,"
                "version_no,policy_entry_id,policy_code,policy_name,policy_version_no,"
                "policy_rate_bp,policy_fingerprint,policy_authority,policy_basis,"
                "policy_source_ref,effective_from,effective_to,status,reason,fingerprint,"
                "created_by,created_at,closed_by,closed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,'active',?,?,?,?,NULL,NULL)",
                (
                    mapping_id,
                    book["firm_id"],
                    book["company_id"],
                    record["book_id"],
                    record["contract_type"],
                    record["version_no"],
                    record["policy_entry_id"],
                    record["policy_code"],
                    record["policy_name"],
                    record["policy_version_no"],
                    record["policy_rate_bp"],
                    record["policy_fingerprint"],
                    record["policy_authority"],
                    record["policy_basis"],
                    record["policy_source_ref"],
                    record["effective_from"],
                    record["reason"],
                    _mapping_fingerprint(record),
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "stamp.mapping.create",
                mapping_id,
                {
                    "contract_type": contract_type,
                    "version_no": version_no,
                    "policy_entry_id": entry["id"],
                    "policy_code": entry["code"],
                    "policy_version_no": int(entry["version_no"]),
                    "rate_bp": int(entry["rate_bp"]),
                    "effective_from": effective_from,
                },
            )
            row = conn.execute(
                "SELECT * FROM stamp_duty_mappings WHERE id=?", (mapping_id,)
            ).fetchone()
            result = self._present_mapping(
                conn, row, entry_row=entry, period_value=book["period"]
            )
        return result

    # ---- contracts ------------------------------------------------------
    def _present_contract(self, row) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "contract_no": row["contract_no"],
            "contract_type": row["contract_type"],
            "counterparty": row["counterparty"],
            "amount_cents": int(row["amount_cents"]),
            "amount": cents_to_money(int(row["amount_cents"])),
            "signed_on": row["signed_on"],
            "note": row["note"],
            "status": row["status"],
            "status_label": "有效" if row["status"] == "active" else "已作废",
            "void_reason": row["void_reason"],
            "voided_by": row["voided_by"],
            "voided_at": row["voided_at"],
            "fingerprint": row["fingerprint"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def list_contracts(
        self, actor, book_id, period_value=None, status=None, contract_type=None
    ):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            clauses = ["book_id=?", "period=?"]
            params = [book["id"], period]
            if status:
                if status not in {"active", "void"}:
                    raise AccountingError("合同状态只能是 active 或 void", 422)
                clauses.append("status=?")
                params.append(status)
            if contract_type:
                clauses.append("contract_type=?")
                params.append(str(contract_type).strip())
            rows = conn.execute(
                "SELECT * FROM stamp_duty_contracts WHERE " + " AND ".join(clauses)
                + " ORDER BY contract_no",
                tuple(params),
            ).fetchall()
            active_rows = [row for row in rows if row["status"] == "active"]
            active_cents = sum(int(row["amount_cents"]) for row in active_rows)
            return {
                "scope": self._scope_view(book),
                "period": period,
                "contracts": [self._present_contract(row) for row in rows],
                "summary": {
                    "active_count": len(active_rows),
                    "active_amount_cents": active_cents,
                    "active_amount": cents_to_money(active_cents),
                    "void_count": sum(1 for row in rows if row["status"] == "void"),
                },
                "can_edit": bool(book["permissions"].get("edit")),
            }

    def create_contract(self, actor, payload: ContractCreate):
        data = payload.model_dump()
        contract_no = _required_text(data, "contract_no", "合同编号", 2, 60)
        contract_type = _required_text(data, "contract_type", "合同类型", 2, 40)
        counterparty = _required_text(data, "counterparty", "对方单位", 2, 100)
        amount_cents = _money(data["amount"], "合同金额")
        signed_on = _date(data["signed_on"], "签订日期")
        note = _optional_text(data, "note", "备注", 300)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            period = book["period"]
            if signed_on[:7] != period:
                raise AccountingError(
                    "合同签订日期必须属于当前账套月份；跨期合同请交人工核验", 409
                )
            if book["period_status"] != "open":
                raise AccountingError("该账套当前期间已关闭，不能登记合同", 409)
            locked = conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()
            if locked:
                raise AccountingError("该期间已被内部关账锁定，不能登记合同", 409)
            if conn.execute(
                "SELECT 1 FROM stamp_duty_contracts WHERE book_id=? AND contract_no=?",
                (book["id"], contract_no),
            ).fetchone():
                raise AccountingError("合同编号已存在，不能重复登记；作废合同请使用作废操作", 409)
            contract_id = uuid4().hex
            record = {
                "book_id": book["id"],
                "period": period,
                "contract_no": contract_no,
                "contract_type": contract_type,
                "counterparty": counterparty,
                "amount_cents": amount_cents,
                "signed_on": signed_on,
                "note": note,
            }
            created_at = now()
            conn.execute(
                "INSERT INTO stamp_duty_contracts(id,firm_id,company_id,book_id,period,"
                "contract_no,contract_type,counterparty,amount_cents,signed_on,note,status,"
                "void_reason,voided_by,voided_at,fingerprint,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,'active','',NULL,NULL,?,?,?)",
                (
                    contract_id,
                    book["firm_id"],
                    book["company_id"],
                    record["book_id"],
                    record["period"],
                    record["contract_no"],
                    record["contract_type"],
                    record["counterparty"],
                    record["amount_cents"],
                    record["signed_on"],
                    record["note"],
                    _contract_fingerprint(record),
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "stamp.contract.create",
                contract_id,
                {
                    "contract_no": contract_no,
                    "contract_type": contract_type,
                    "amount_cents": amount_cents,
                    "period": period,
                },
            )
            row = self._load_contract(conn, contract_id)
            result = self._present_contract(row)
        return result

    def void_contract(self, actor, contract_id, payload: ContractVoid):
        data = payload.model_dump()
        reason = _required_text(data, "reason", "作废说明", 3, 500)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            row = self._load_contract(conn, contract_id)
            if row["book_id"] != book["id"]:
                raise AccountingError("合同不存在或无权访问", 404)
            if row["status"] != "active":
                raise AccountingError("合同已作废，不能重复作废", 409)
            if row["period"] != book["period"]:
                raise AccountingError(
                    "只能作废当前账套月份的合同；历史期间合同与底稿已保留，不能修改", 409
                )
            if book["period_status"] != "open":
                raise AccountingError("该账套当前期间已关闭，不能作废合同", 409)
            locked = conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], row["period"]),
            ).fetchone()
            if locked:
                raise AccountingError("该期间已被内部关账锁定，不能作废合同", 409)
            voided_at = now()
            cursor = conn.execute(
                "UPDATE stamp_duty_contracts SET status='void', void_reason=?, voided_by=?,"
                " voided_at=? WHERE id=? AND status='active'",
                (reason, actor.user_id, voided_at, contract_id),
            )
            if cursor.rowcount != 1:
                raise AccountingError("合同状态已变化，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                book,
                "stamp.contract.void",
                contract_id,
                {
                    "contract_no": row["contract_no"],
                    "contract_type": row["contract_type"],
                    "amount_cents": int(row["amount_cents"]),
                    "reason": reason,
                },
            )
            row = self._load_contract(conn, contract_id)
            result = self._present_contract(row)
        return result

    # ---- runs -----------------------------------------------------------
    def _present_run_summary(self, row) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "version_no": int(row["version_no"]),
            "status": row["status"],
            "status_label": "已复核" if row["status"] == "reviewed" else "草稿（待复核）",
            "contract_count": int(row["contract_count"]),
            "total_cents": int(row["total_cents"]),
            "total": cents_to_money(int(row["total_cents"])),
            "source_digest": row["source_digest"],
            "fingerprint": row["fingerprint"],
            "reason": row["reason"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
        }

    def _present_record(self, row) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "run_id": row["run_id"],
            "run_version_no": int(row["run_version_no"]),
            "run_fingerprint": row["run_fingerprint"],
            "record_type": row["record_type"],
            "record_type_label": RECORD_TYPE_LABELS.get(row["record_type"], row["record_type"]),
            "external_ref": row["external_ref"],
            "occurred_on": row["occurred_on"],
            "amount_cents": int(row["amount_cents"]),
            "amount": cents_to_money(int(row["amount_cents"])),
            "note": row["note"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _present_reconciliation(self, row, include_differences=True) -> dict:
        data = {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "version_no": int(row["version_no"]),
            "run_id": row["run_id"],
            "run_version_no": int(row["run_version_no"]),
            "run_fingerprint": row["run_fingerprint"],
            "filing_count": int(row["filing_count"]),
            "filing_total_cents": int(row["filing_total_cents"]),
            "filing_total": cents_to_money(int(row["filing_total_cents"])),
            "payment_count": int(row["payment_count"]),
            "payment_total_cents": int(row["payment_total_cents"]),
            "payment_total": cents_to_money(int(row["payment_total_cents"])),
            "filings_sha256": row["filings_sha256"],
            "difference_count": int(row["difference_count"]),
            "blocking_count": int(row["blocking_count"]),
            "status": row["status"],
            "status_label": "无差异" if row["status"] == "clean" else "存在差异",
            "content_sha256": row["content_sha256"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }
        if include_differences:
            data["differences"] = json.loads(row["differences_json"])
        return data

    def _present_link(self, conn, row) -> dict:
        request = conn.execute(
            "SELECT * FROM manual_review_requests WHERE id=?", (row["request_id"],)
        ).fetchone()
        voucher = conn.execute(
            "SELECT id FROM vouchers WHERE review_request_id=?", (row["request_id"],)
        ).fetchone()
        status = request["status"] if request else None
        if voucher:
            status_label = "已过账"
        else:
            status_label = REQUEST_STATUS_LABELS.get(status, "未知状态")
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "run_id": row["run_id"],
            "run_version_no": int(row["run_version_no"]),
            "run_fingerprint": row["run_fingerprint"],
            "command_key": row["command_key"],
            "request_id": row["request_id"],
            "total_cents": int(row["total_cents"]),
            "total": cents_to_money(int(row["total_cents"])),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "request_status": status,
            "request_status_label": status_label,
            "posted_voucher_id": voucher["id"] if voucher else None,
        }

    def _run_detail(self, conn, row) -> dict:
        lines = json.loads(row["lines_json"])
        policy_refs = json.loads(row["policy_refs_json"])
        snapshot = json.loads(row["snapshot_json"])
        filings = conn.execute(
            "SELECT * FROM stamp_duty_filings WHERE run_id=? ORDER BY record_type, occurred_on, external_ref",
            (row["id"],),
        ).fetchall()
        reconciliations = conn.execute(
            "SELECT * FROM stamp_duty_reconciliations WHERE run_id=? ORDER BY version_no DESC",
            (row["id"],),
        ).fetchall()
        link = conn.execute(
            "SELECT * FROM stamp_duty_voucher_links WHERE run_id=?", (row["id"],)
        ).fetchone()
        return {
            **self._present_run_summary(row),
            "lines": lines,
            "policy_refs": policy_refs,
            "snapshot": {
                "contracts": snapshot.get("contracts", []),
                "mappings": snapshot.get("mappings", []),
                "engine": snapshot.get("engine"),
            },
            "independent_review_required": True,
            "filings": [self._present_record(item) for item in filings],
            "reconciliations": [
                self._present_reconciliation(item, include_differences=True)
                for item in reconciliations
            ],
            "voucher_link": self._present_link(conn, link) if link else None,
        }

    def _run_view(self, conn, actor, book, row) -> dict:
        detail = self._run_detail(conn, row)
        latest = conn.execute(
            "SELECT COALESCE(MAX(version_no),0) AS latest FROM stamp_duty_runs"
            " WHERE book_id=? AND period=? AND status='reviewed'",
            (book["id"], row["period"]),
        ).fetchone()["latest"]
        latest_reviewed = int(latest) if latest else None
        is_latest_reviewed = (
            row["status"] == "reviewed" and int(row["version_no"]) == int(latest_reviewed or 0)
        )
        permissions = book["permissions"]
        detail.update(
            {
                "scope": self._scope_view(book),
                "latest_reviewed_version": latest_reviewed,
                "can_review": bool(permissions.get("review"))
                and row["status"] == "draft"
                and row["created_by"] != actor.user_id,
                "can_edit": bool(permissions.get("edit")),
                "can_register": is_latest_reviewed and bool(permissions.get("edit")),
                "can_reconcile": is_latest_reviewed and bool(permissions.get("edit")),
                "can_voucher": bool(permissions.get("edit"))
                and is_latest_reviewed
                and int(row["total_cents"]) > 0
                and row["period"] == book["period"],
            }
        )
        return detail

    def list_runs(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            rows = conn.execute(
                "SELECT * FROM stamp_duty_runs WHERE book_id=? AND period=? ORDER BY version_no DESC",
                (book["id"], period),
            ).fetchall()
            latest_reviewed = next((row for row in rows if row["status"] == "reviewed"), None)
            return {
                "scope": self._scope_view(book),
                "period": period,
                "runs": [self._present_run_summary(row) for row in rows],
                "latest_reviewed_version": int(latest_reviewed["version_no"])
                if latest_reviewed
                else None,
                "can_edit": bool(book["permissions"].get("edit")),
                "can_review": bool(book["permissions"].get("review")),
                "note": "底稿只能由确定性印花税引擎基于政策库冻结税率逐分计算；新版本只增不改，复核须由非制单人独立完成。",
            }

    def get_run(self, actor, book_id, run_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = self._load_run(conn, run_id)
            if row["book_id"] != book["id"]:
                raise AccountingError("印花税计提底稿不存在或无权访问", 404)
            return self._run_view(conn, actor, book, row)

    def generate_run(self, actor, payload: RunGenerate):
        data = payload.model_dump()
        reason = _required_text(data, "reason", "生成说明", 3, 500)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        requested_period = _period(data["period"]) if data.get("period") else book["period"]
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            period = requested_period
            if period != book["period"]:
                raise AccountingError(
                    "印花税计提底稿期间必须与当前账套月份一致，跨期处理请交人工核验", 409
                )
            if book["period_status"] != "open":
                raise AccountingError("该账套当前期间已关闭，不能生成印花税计提底稿", 409)
            locked = conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()
            if locked:
                raise AccountingError("该期间已被内部关账锁定，不能生成印花税计提底稿", 409)
            contracts = conn.execute(
                "SELECT * FROM stamp_duty_contracts WHERE book_id=? AND period=?"
                " AND status='active' ORDER BY contract_no",
                (book["id"], period),
            ).fetchall()
            mapping_rows = conn.execute(
                "SELECT * FROM stamp_duty_mappings WHERE book_id=? ORDER BY contract_type, version_no",
                (book["id"],),
            ).fetchall()
            resolved = {}
            for row in mapping_rows:
                if row["effective_from"] <= period and (
                    row["effective_to"] is None or row["effective_to"] >= period
                ):
                    resolved[row["contract_type"]] = row
            missing = sorted({row["contract_type"] for row in contracts} - set(resolved))
            if missing:
                raise AccountingError(
                    "缺少合同类型对应的生效税目映射：" + "、".join(missing)
                    + "；请先在税目映射中引用本公司政策库中的印花税条目", 409
                )
            rates = {}
            used_refs = []
            for contract_type in sorted({row["contract_type"] for row in contracts}):
                mapping = resolved[contract_type]
                entry = conn.execute(
                    "SELECT * FROM tax_policy_entries WHERE id=?", (mapping["policy_entry_id"],)
                ).fetchone()
                if (
                    not entry
                    or entry["firm_id"] != book["firm_id"]
                    or entry["company_id"] != book["company_id"]
                ):
                    raise AccountingError(
                        f"合同类型「{contract_type}」的税目映射所引用政策条目不存在或已不适用", 409
                    )
                if not _policy_matches_mapping(entry, mapping):
                    raise AccountingError(
                        f"合同类型「{contract_type}」的税目映射与政策库第 {mapping['policy_version_no']} 版条目不一致，请重新建立映射版本",
                        409,
                    )
                covers = entry["effective_from"] <= period and (
                    entry["effective_to"] is None or entry["effective_to"] >= period
                )
                if not covers:
                    raise AccountingError(
                        f"合同类型「{contract_type}」的税目映射引用的政策条目第 {mapping['policy_version_no']} 版在期间 {period} 不在生效期内；请先建立引用现行政策的新映射版本",
                        409,
                    )
                rates[contract_type] = int(mapping["policy_rate_bp"])
                used_refs.append(_mapping_snapshot(mapping))
            contract_items = [
                {
                    "key": row["id"],
                    "kind": row["contract_type"],
                    "cents": int(row["amount_cents"]),
                }
                for row in contracts
            ]
            result = stamp_duty(contract_items, rates)
            contract_by_id = {row["id"]: row for row in contracts}
            lines = []
            for item in result["lines"]:
                contract = contract_by_id[item["key"]]
                mapping = resolved[contract["contract_type"]]
                lines.append(
                    {
                        "key": item["key"],
                        "contract_no": contract["contract_no"],
                        "contract_type": contract["contract_type"],
                        "counterparty": contract["counterparty"],
                        "contract_amount_cents": int(contract["amount_cents"]),
                        "rate_bp": int(item["rate_bp"]),
                        "amount_cents": int(item["amount_cents"]),
                        "mapping_id": mapping["id"],
                        "mapping_version_no": int(mapping["version_no"]),
                        "policy_entry_id": mapping["policy_entry_id"],
                        "policy_code": mapping["policy_code"],
                        "policy_name": mapping["policy_name"],
                        "policy_version_no": int(mapping["policy_version_no"]),
                    }
                )
            total_cents = int(result["total_cents"])
            if total_cents != sum(line["amount_cents"] for line in lines):
                raise AccountingError("印花税引擎返回合计与明细不一致，已拒绝生成底稿", 500)
            contracts_snapshot = [_contract_snapshot(row) for row in contracts]
            source_digest = fingerprint(
                {"contracts": contracts_snapshot, "mappings": used_refs}
            )
            snapshot = {
                "contracts": contracts_snapshot,
                "mappings": used_refs,
                "engine": {
                    "module": "app.tax.engines",
                    "function": "stamp_duty",
                    "rounding": "scale_by_basis_points",
                },
                "period": period,
            }
            version_no = int(
                conn.execute(
                    "SELECT COALESCE(MAX(version_no),0)+1 AS next FROM stamp_duty_runs"
                    " WHERE book_id=? AND period=?",
                    (book["id"], period),
                ).fetchone()["next"]
            )
            run_id = uuid4().hex
            record = {
                "book_id": book["id"],
                "period": period,
                "version_no": version_no,
                "contract_count": len(contracts),
                "total_cents": total_cents,
                "lines": lines,
                "policy_refs": used_refs,
                "snapshot": snapshot,
                "source_digest": source_digest,
                "reason": reason,
            }
            created_at = now()
            conn.execute(
                "INSERT INTO stamp_duty_runs(id,firm_id,company_id,book_id,period,version_no,"
                "status,contract_count,total_cents,lines_json,policy_refs_json,snapshot_json,"
                "source_digest,fingerprint,reason,created_by,created_at,reviewed_by,reviewed_at,"
                "review_note) VALUES(?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?,NULL,NULL,'')",
                (
                    run_id,
                    book["firm_id"],
                    book["company_id"],
                    record["book_id"],
                    record["period"],
                    record["version_no"],
                    record["contract_count"],
                    record["total_cents"],
                    _encode(record["lines"]),
                    _encode(record["policy_refs"]),
                    _encode(record["snapshot"]),
                    record["source_digest"],
                    _run_fingerprint(record),
                    record["reason"],
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "stamp.run.generate",
                run_id,
                {
                    "period": period,
                    "version_no": version_no,
                    "contract_count": len(contracts),
                    "total_cents": total_cents,
                    "source_digest": source_digest,
                },
            )
            row = self._load_run(conn, run_id)
            view = self._run_view(conn, actor, book, row)
        return view

    def review_run(self, actor, run_id, payload: RunReview):
        data = payload.model_dump()
        if data.get("confirmed") is not True:
            raise AccountingError(
                "复核印花税计提底稿必须显式确认已核对合同金额、税目映射与政策版本", 422
            )
        note = _optional_text(data, "note", "复核说明", 500)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "review")
            row = self._load_run(conn, run_id)
            if row["book_id"] != book["id"]:
                raise AccountingError("印花税计提底稿不存在或无权访问", 404)
            if row["status"] != "draft":
                raise AccountingError("印花税计提底稿已复核，不能重复复核或修改", 409)
            if int(row["version_no"]) != int(data["expected_version"]):
                raise AccountingError("印花税计提底稿版本已变化，请刷新后重试", 409)
            if row["created_by"] == actor.user_id:
                raise AccountingError("印花税计提底稿的制单人与复核人不能为同一人", 403)
            _verify_run_row(row)
            reviewed_at = now()
            cursor = conn.execute(
                "UPDATE stamp_duty_runs SET status='reviewed', reviewed_by=?, reviewed_at=?,"
                " review_note=? WHERE id=? AND status='draft' AND version_no=?",
                (actor.user_id, reviewed_at, note, run_id, int(data["expected_version"])),
            )
            if cursor.rowcount != 1:
                raise AccountingError("印花税计提底稿状态已变化，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                book,
                "stamp.run.review",
                run_id,
                {
                    "period": row["period"],
                    "version_no": int(row["version_no"]),
                    "total_cents": int(row["total_cents"]),
                    "note": note,
                },
            )
            row = self._load_run(conn, run_id)
            view = self._run_view(conn, actor, book, row)
        return view

    # ---- filing / payment records --------------------------------------
    def list_records(self, actor, book_id, period_value=None, run_id=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            rows = conn.execute(
                "SELECT * FROM stamp_duty_filings WHERE book_id=? AND period=?"
                " ORDER BY run_version_no DESC, record_type, occurred_on, created_at, id",
                (book["id"], period),
            ).fetchall()
            records = [
                self._present_record(row)
                for row in rows
                if not run_id or row["run_id"] == run_id
            ]
            return {
                "scope": self._scope_view(book),
                "period": period,
                "records": records,
                "can_edit": bool(book["permissions"].get("edit")),
                "note": "回执由人工登记，只追加、不修改、不删除；系统不连接电子税局、不代申报、不代缴，也不校验回执真伪。",
            }

    def register_record(self, actor, run_id, payload: RecordRegister):
        data = payload.model_dump()
        if data.get("confirmed") is not True:
            raise AccountingError(
                "登记申报/缴款回执必须显式确认该信息来自真实人工回执，系统不代申报、不代缴", 422
            )
        external_ref = _required_text(data, "external_ref", "回执编号", 3, 100)
        occurred_on = _date(data["occurred_on"], "回执日期")
        amount_cents = _money(data["amount"], "回执金额")
        note = _optional_text(data, "note", "备注", 300)
        record_type = data["record_type"]
        if record_type not in RECORD_TYPE_SET:
            raise AccountingError("回执类型只能是 filing 或 payment", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            run = self._load_run(conn, run_id)
            if run["book_id"] != book["id"]:
                raise AccountingError("印花税计提底稿不存在或无权访问", 404)
            if run["status"] != "reviewed":
                raise AccountingError("只有已复核的印花税计提底稿才能登记申报/缴款回执", 409)
            latest = conn.execute(
                "SELECT COALESCE(MAX(version_no),0) AS latest FROM stamp_duty_runs"
                " WHERE book_id=? AND period=? AND status='reviewed'",
                (book["id"], run["period"]),
            ).fetchone()["latest"]
            if int(run["version_no"]) != int(latest):
                raise AccountingError(
                    "只能为最近一次已复核的印花税计提底稿登记申报/缴款回执；旧版本已保留但不能再追加回执",
                    409,
                )
            duplicate = conn.execute(
                "SELECT id FROM stamp_duty_filings WHERE run_id=? AND record_type=?"
                " AND external_ref=?",
                (run_id, record_type, external_ref),
            ).fetchone()
            if duplicate:
                raise AccountingError(
                    "该底稿已登记相同编号与类型的回执，如需更正请登记新的回执记录", 409
                )
            identifier = uuid4().hex
            created_at = now()
            conn.execute(
                "INSERT INTO stamp_duty_filings(id,firm_id,company_id,book_id,run_id,"
                "run_version_no,run_fingerprint,period,record_type,external_ref,occurred_on,"
                "amount_cents,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    identifier,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    run_id,
                    int(run["version_no"]),
                    run["fingerprint"],
                    run["period"],
                    record_type,
                    external_ref,
                    occurred_on,
                    amount_cents,
                    note,
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "stamp.record.register",
                identifier,
                {
                    "run_id": run_id,
                    "run_version_no": int(run["version_no"]),
                    "record_type": record_type,
                    "external_ref": external_ref,
                    "occurred_on": occurred_on,
                    "amount_cents": amount_cents,
                },
            )
            row = conn.execute(
                "SELECT * FROM stamp_duty_filings WHERE id=?", (identifier,)
            ).fetchone()
            result = {
                **self._present_record(row),
                "note_hint": "回执已登记并保存；已登记回执不可修改或删除，如需更正请追加新的回执记录。",
            }
        return result

    # ---- reconciliations ------------------------------------------------
    def list_reconciliations(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            rows = conn.execute(
                "SELECT * FROM stamp_duty_reconciliations WHERE book_id=? AND period=?"
                " ORDER BY version_no DESC",
                (book["id"], period),
            ).fetchall()
            return {
                "scope": self._scope_view(book),
                "period": period,
                "reconciliations": [
                    self._present_reconciliation(row, include_differences=True) for row in rows
                ],
                "can_edit": bool(book["permissions"].get("edit")),
            }

    def create_reconciliation(self, actor, payload: ReconciliationCreate):
        data = payload.model_dump()
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            if data.get("run_id"):
                run = self._load_run(conn, data["run_id"])
                if run["book_id"] != book["id"]:
                    raise AccountingError("印花税计提底稿不存在或无权访问", 404)
            else:
                run = conn.execute(
                    "SELECT * FROM stamp_duty_runs WHERE book_id=? AND status='reviewed'"
                    " ORDER BY period DESC, version_no DESC LIMIT 1",
                    (book["id"],),
                ).fetchone()
                if not run:
                    raise AccountingError("当前账套尚无已复核的印花税计提底稿，不能生成差异比对", 409)
            if run["status"] != "reviewed":
                raise AccountingError("只有已复核的印花税计提底稿才能生成差异比对", 409)
            period = run["period"]
            latest = conn.execute(
                "SELECT COALESCE(MAX(version_no),0) AS latest FROM stamp_duty_runs"
                " WHERE book_id=? AND period=? AND status='reviewed'",
                (book["id"], period),
            ).fetchone()["latest"]
            if int(run["version_no"]) != int(latest):
                raise AccountingError("只能对最近一次已复核的印花税计提底稿生成差异比对", 409)
            filings = conn.execute(
                "SELECT * FROM stamp_duty_filings WHERE run_id=?"
                " ORDER BY record_type, occurred_on, external_ref, id",
                (run["id"],),
            ).fetchall()
            filing_rows = [row for row in filings if row["record_type"] == "filing"]
            payment_rows = [row for row in filings if row["record_type"] == "payment"]
            filing_total = sum(int(row["amount_cents"]) for row in filing_rows)
            payment_total = sum(int(row["amount_cents"]) for row in payment_rows)
            expected = int(run["total_cents"])
            lines = json.loads(run["lines_json"])
            snapshot = json.loads(run["snapshot_json"])
            differences = []

            def add(code, message, *, expected_cents=None, registered_cents=None,
                    difference_cents=None):
                meta = DIFFERENCE_META.get(code, {})
                differences.append(
                    {
                        "code": code,
                        "label": meta.get("label", code),
                        "blocking": bool(meta.get("blocking", True)),
                        "message": message,
                        "expected_cents": expected_cents,
                        "registered_cents": registered_cents,
                        "difference_cents": difference_cents,
                    }
                )

            line_total = sum(int(line.get("amount_cents", 0)) for line in lines)
            if line_total != expected:
                add(
                    "run_total_mismatch",
                    f"底稿明细行合计 {cents_to_money(line_total)} 元与底稿合计 {cents_to_money(expected)} 元不一致",
                    expected_cents=expected,
                    registered_cents=line_total,
                    difference_cents=line_total - expected,
                )
            if expected > 0:
                if not filing_rows:
                    add(
                        "filing_missing",
                        "已复核底稿有应纳税额但尚未登记申报回执；本系统不代申报，请人工完成申报后登记",
                        expected_cents=expected,
                        registered_cents=0,
                    )
                elif filing_total != expected:
                    add(
                        "filing_amount_diff",
                        f"已登记申报回执合计 {cents_to_money(filing_total)} 元与底稿计提 {cents_to_money(expected)} 元不一致",
                        expected_cents=expected,
                        registered_cents=filing_total,
                        difference_cents=filing_total - expected,
                    )
                if not payment_rows:
                    add(
                        "payment_missing",
                        "已复核底稿有应纳税额但尚未登记缴款回执；本系统不代缴，请人工缴款后登记",
                        expected_cents=expected,
                        registered_cents=0,
                    )
                elif payment_total != expected:
                    add(
                        "payment_amount_diff",
                        f"已登记缴款回执合计 {cents_to_money(payment_total)} 元与底稿计提 {cents_to_money(expected)} 元不一致",
                        expected_cents=expected,
                        registered_cents=payment_total,
                        difference_cents=payment_total - expected,
                    )
            else:
                if filing_rows and filing_total != 0:
                    add(
                        "filing_amount_diff",
                        f"底稿本期应纳税额为 0 元，但已登记申报回执合计 {cents_to_money(filing_total)} 元",
                        expected_cents=0,
                        registered_cents=filing_total,
                        difference_cents=filing_total,
                    )
                if payment_rows and payment_total != 0:
                    add(
                        "payment_amount_diff",
                        f"底稿本期应纳税额为 0 元，但已登记缴款回执合计 {cents_to_money(payment_total)} 元",
                        expected_cents=0,
                        registered_cents=payment_total,
                        difference_cents=payment_total,
                    )
            current = conn.execute(
                "SELECT * FROM stamp_duty_contracts WHERE book_id=? AND period=?"
                " AND status='active' ORDER BY contract_no",
                (book["id"], period),
            ).fetchall()
            current_snapshot = [_contract_snapshot(row) for row in current]
            if _encode(current_snapshot) != _encode(snapshot.get("contracts") or []):
                add(
                    "contract_ledger_changed",
                    "当前期间有效合同台账与底稿快照不一致（新增、作废或内容变化），请重新生成新版本底稿后再比对",
                    expected_cents=expected,
                    registered_cents=line_total,
                    difference_cents=line_total - expected,
                )
            difference_count = len(differences)
            blocking_count = sum(1 for item in differences if item["blocking"])
            status = "clean" if difference_count == 0 else "differences"
            filings_sha256 = fingerprint(
                {
                    "records": [
                        {
                            "id": row["id"],
                            "record_type": row["record_type"],
                            "external_ref": row["external_ref"],
                            "occurred_on": row["occurred_on"],
                            "amount_cents": int(row["amount_cents"]),
                        }
                        for row in filings
                    ]
                }
            )
            content_sha256 = fingerprint(
                {
                    "period": period,
                    "run_id": run["id"],
                    "run_version_no": int(run["version_no"]),
                    "run_fingerprint": run["fingerprint"],
                    "filing_count": len(filing_rows),
                    "filing_total_cents": filing_total,
                    "payment_count": len(payment_rows),
                    "payment_total_cents": payment_total,
                    "filings_sha256": filings_sha256,
                    "differences": differences,
                    "difference_count": difference_count,
                    "blocking_count": blocking_count,
                    "status": status,
                }
            )
            version_no = int(
                conn.execute(
                    "SELECT COALESCE(MAX(version_no),0)+1 AS next FROM stamp_duty_reconciliations"
                    " WHERE book_id=? AND period=?",
                    (book["id"], period),
                ).fetchone()["next"]
            )
            reconciliation_id = uuid4().hex
            created_at = now()
            conn.execute(
                "INSERT INTO stamp_duty_reconciliations(id,firm_id,company_id,book_id,period,"
                "version_no,run_id,run_version_no,run_fingerprint,filing_count,"
                "filing_total_cents,payment_count,payment_total_cents,filings_sha256,"
                "differences_json,difference_count,blocking_count,status,content_sha256,"
                "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    reconciliation_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    period,
                    version_no,
                    run["id"],
                    int(run["version_no"]),
                    run["fingerprint"],
                    len(filing_rows),
                    filing_total,
                    len(payment_rows),
                    payment_total,
                    filings_sha256,
                    _encode(differences),
                    difference_count,
                    blocking_count,
                    status,
                    content_sha256,
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "stamp.reconciliation.create",
                reconciliation_id,
                {
                    "period": period,
                    "version_no": version_no,
                    "run_id": run["id"],
                    "run_version_no": int(run["version_no"]),
                    "difference_count": difference_count,
                    "blocking_count": blocking_count,
                    "status": status,
                },
            )
            row = conn.execute(
                "SELECT * FROM stamp_duty_reconciliations WHERE id=?", (reconciliation_id,)
            ).fetchone()
            result = {
                **self._present_reconciliation(row, include_differences=True),
                "scope": self._scope_view(book),
                "note": "比对结果只读可复算：底稿、回执与当前合同台账的差异已冻结记录，不修改任何上游单据。",
            }
        return result

    # ---- voucher link ---------------------------------------------------
    def create_voucher_link(self, actor, run_id, payload: VoucherLinkCreate):
        data = payload.model_dump()
        description = _optional_text(data, "description", "凭证摘要", 500)
        reason = _optional_text(data, "reason", "申请理由", 1000)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            run = self._load_run(conn, run_id)
            if run["book_id"] != book["id"]:
                raise AccountingError("印花税计提底稿不存在或无权访问", 404)
            if run["status"] != "reviewed":
                raise AccountingError("只有已复核的印花税计提底稿才能生成计提凭证申请", 409)
            period = run["period"]
            if period != book["period"]:
                raise AccountingError("印花税计提凭证只能在底稿所属期间生成", 409)
            total_cents = int(run["total_cents"])
            if total_cents <= 0:
                raise AccountingError("本期印花税计提金额为 0，不需要生成计提凭证", 409)
            latest = conn.execute(
                "SELECT COALESCE(MAX(version_no),0) AS latest FROM stamp_duty_runs"
                " WHERE book_id=? AND period=? AND status='reviewed'",
                (book["id"], period),
            ).fetchone()["latest"]
            if int(run["version_no"]) != int(latest):
                raise AccountingError(
                    "只能为最近一次已复核的印花税计提底稿生成计提凭证申请", 409
                )
            if book["period_status"] != "open":
                raise AccountingError("该账套当前期间已关闭，不能生成印花税计提凭证申请", 409)
            locked = conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()
            if locked:
                raise AccountingError("该期间已被内部关账锁定，不能生成印花税计提凭证申请", 409)
            voucher_date = (
                _date(data["voucher_date"], "凭证日期")
                if data.get("voucher_date")
                else _month_end(period)
            )
            if voucher_date[:7] != period:
                raise AccountingError("计提凭证日期必须落在印花税底稿期间内", 422)
            existing = conn.execute(
                "SELECT * FROM stamp_duty_voucher_links WHERE book_id=? AND run_id=?",
                (book["id"], run_id),
            ).fetchone()
            if existing:
                request_row = conn.execute(
                    "SELECT * FROM manual_review_requests WHERE id=?",
                    (existing["request_id"],),
                ).fetchone()
                request = self.reviews._view(conn, actor, request_row)
                row = self._load_run(conn, run_id)
                return {
                    "link": self._present_link(conn, existing),
                    "request": request,
                    "run": self._run_view(conn, actor, book, row),
                    "posted": False,
                    "replayed": True,
                    "note": "该已复核底稿此前已生成过手工凭证申请；按幂等键重放，没有新建第二张凭证。",
                }
            ledger_id = self.posting._book(conn, actor, book["id"], write=False)[1]
            accounts = self.posting._accounts(conn, ledger_id, period)
            by_code = {
                meta["code"]: {"id": account_id, "version": int(meta["version"])}
                for account_id, meta in accounts.items()
            }
            package = {
                "period": period,
                "source": normalize_source(
                    {
                        "kind": "stamp_duty_run",
                        "id": run["id"],
                        "version": int(run["version_no"]),
                        "status": "reviewed",
                        "digest": run["source_digest"],
                    }
                ),
                "surtax": {"total_cents": 0},
                "cit_prepayment": {"due_cents": 0},
                "stamp_duty": {
                    "status": "computed",
                    "total_cents": total_cents,
                    "notice": "",
                },
            }
            lines_info = accrual_lines(package)
            body = manual_voucher(
                package,
                lines_info["entries"],
                by_code,
                book_id=book["id"],
                voucher_date=voucher_date,
                description=description or f"印花税计提（{period}）",
                reason=reason or "印花税计提底稿计提入账",
            )
            prepared = self.reviews.prepare_in_transaction(conn, actor, ManualVoucher(**body))
            request = prepared["request"]
            link_id = uuid4().hex
            created_at = now()
            conn.execute(
                "INSERT INTO stamp_duty_voucher_links(id,firm_id,company_id,book_id,period,"
                "run_id,run_version_no,run_fingerprint,command_key,request_id,total_cents,"
                "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    link_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    period,
                    run_id,
                    int(run["version_no"]),
                    run["fingerprint"],
                    body["command_key"],
                    request["id"],
                    total_cents,
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "stamp.voucher.link",
                link_id,
                {
                    "run_id": run_id,
                    "run_version_no": int(run["version_no"]),
                    "request_id": request["id"],
                    "command_key": body["command_key"],
                    "total_cents": total_cents,
                },
            )
            link = conn.execute(
                "SELECT * FROM stamp_duty_voucher_links WHERE id=?", (link_id,)
            ).fetchone()
            row = self._load_run(conn, run_id)
            result = {
                "link": self._present_link(conn, link),
                "request": request,
                "run": self._run_view(conn, actor, book, row),
                "posted": False,
                "replayed": False,
                "note": "已生成待独立复核的手工凭证申请；本接口不审批、不过账，复核人批准并由有权人员过账前，凭证不会进入账簿。",
            }
        return result
