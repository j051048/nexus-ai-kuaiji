"""Business-engine linkage for connector channels (C2–C4).

The connector foundation (C1) registers template data per row. The channels
added for 出管 (contract / receivable / receipt / settlement / payment
ledger), bank statements / receipts and 泛微 OA (paid list / approvals) go one
step further: every accepted row is written into the existing business engine
(payment ledger, bank statement lines, bank receipt matching or the exception
pool) inside the same connector import transaction, and every linkage is
recorded in ``connector_record_links`` for traceability.

Rules kept deliberately strict:
* No nested service transactions are opened: callers pass their connection
  and this module writes plain SQL under the same transaction.
* Exact matching only (receipt_matcher: five fields equal and unique). Any
  incomplete / ambiguous / missing candidate becomes a manual match plus an
  open exception-pool item; nothing is silently resolved or guessed.
* Imported data never approves payments, creates vouchers or closes
  exceptions on its own.
"""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from ..documents.payment_ledger import _dedupe_key
from ..treasury.funding import apply_ledger_source
from ..treasury.receipt_matcher import Receipt, StatementLine, match as match_receipts

CATEGORY_PRIORITY = (
    "approval_missing",
    "amount_mismatch",
    "source_missing",
    "incomplete",
    "other",
)

CHANNEL_LABELS = {
    "chuguan_contract": "出管合同",
    "chuguan_receivable": "出管应收",
    "chuguan_receipt": "出管实收",
    "chuguan_settlement": "出管结算",
    "chuguan_payment": "出管付款台账",
    "bank_statement": "银行流水",
    "bank_receipt": "银行回单",
    "weaver_oa_paid": "泛微 OA 已付款清单",
    "weaver_oa_approval": "泛微 OA 审批结果",
}


def pool_dedup_key(company_id: str, channel: str, external_key: str) -> str:
    # Stable deduplication key, not a security digest. Keep SHA-1 truncation so
    # existing idempotency keys remain unchanged; explicitly mark the use.
    digest = hashlib.sha1(external_key.encode("utf-8"), usedforsecurity=False).hexdigest()[:24]
    return f"connector:{company_id}:{channel}:{digest}"[:200]


def _pick_category(issues: list[tuple[str, str]]) -> str:
    present = {category for category, _ in issues}
    for category in CATEGORY_PRIORITY:
        if category in present:
            return category
    return "other"


def _pool_event(conn, firm_id, company_id, item_id, action, actor, note, at, payload=None):
    sequence = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM exception_pool_events WHERE item_id = ?",
        (item_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO exception_pool_events "
        "(id, firm_id, company_id, item_id, sequence, action, actor_id, note, "
        "from_status, to_status, payload_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
        (
            uuid4().hex,
            firm_id,
            company_id,
            item_id,
            int(sequence),
            action,
            actor.user_id,
            (note or "")[:1000],
            json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
            at,
        ),
    )


def ensure_pool_item(
    conn,
    actor,
    *,
    company_id,
    book_id,
    dedup_key,
    title,
    category,
    source_id,
    source_ref,
    detail,
    at,
):
    """Create (or reuse) an open exception-pool item for a connector row."""
    firm_id = actor.firm_id
    existing = conn.execute(
        "SELECT id FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
        "AND dedup_key = ?",
        (firm_id, company_id, dedup_key),
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE exception_pool_items SET last_seen_at = ?, updated_at = ?, "
            "updated_by = ? WHERE id = ?",
            (at, at, actor.user_id, existing["id"]),
        )
        _pool_event(
            conn,
            firm_id,
            company_id,
            existing["id"],
            "commented",
            actor,
            f"连接器再次导入同一来源记录：{detail}",
            at,
            {"source_ref": source_ref},
        )
        return existing["id"], False
    item_id = "epi_" + uuid4().hex[:24]
    title = title.strip()[:200]
    if len(title) < 2:
        title = (title + " 异常")[:200]
    detail = (detail or title)[:1000]
    conn.execute(
        "INSERT INTO exception_pool_items "
        "(id, firm_id, company_id, book_id, dedup_key, source_type, source_id, "
        "source_ref, title, category, severity, status, priority, assignee_id, "
        "due_at, first_seen_at, last_seen_at, resolved_at, resolved_by, "
        "resolution_code, resolution_note, version, created_by, created_at, "
        "updated_by, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 'manual', ?, ?, ?, ?, 'warning', 'open', 'high', "
        "NULL, NULL, ?, ?, NULL, NULL, NULL, NULL, 1, ?, ?, ?, ?)",
        (
            item_id,
            firm_id,
            company_id,
            book_id,
            dedup_key,
            source_id,
            (source_ref or "")[:200],
            title,
            category,
            at,
            at,
            actor.user_id,
            at,
            actor.user_id,
            at,
        ),
    )
    conn.execute(
        "INSERT INTO exception_pool_sources "
        "(id, firm_id, company_id, item_id, source_type, source_id, source_ref, "
        "detail, linked_by, linked_at) VALUES (?, ?, ?, ?, 'manual', ?, ?, ?, ?, ?)",
        (
            uuid4().hex,
            firm_id,
            company_id,
            item_id,
            source_id,
            (source_ref or "")[:200],
            detail[:1000],
            actor.user_id,
            at,
        ),
    )
    _pool_event(
        conn,
        firm_id,
        company_id,
        item_id,
        "collected",
        actor,
        detail,
        at,
        {"source_ref": source_ref},
    )
    return item_id, True


def comment_pool_item(conn, actor, *, company_id, item_id, note, at, payload=None):
    """Append a comment event to a pool item without changing its status."""
    if not item_id:
        return
    _pool_event(
        conn,
        actor.firm_id,
        company_id,
        item_id,
        "commented",
        actor,
        (note or "")[:1000],
        at,
        payload or {},
    )


def _result(links, issues, *, source_ref, title):
    texts = [text for _, text in issues]
    message = "；".join(texts)
    exception = None
    if issues:
        exception = {
            "category": _pick_category(issues),
            "title": title[:200],
            "detail": message[:1000],
            "source_ref": source_ref,
        }
    return {"links": links, "exception": exception, "message": message}


def apply_record(
    conn,
    actor,
    *,
    company_id,
    book_id,
    book,
    channel,
    external_key,
    record,
    record_id,
    at,
):
    """Write one accepted connector record into its business engine.

    Returns ``{"links": [...], "exception": None|{category,title,detail,source_ref},
    "message": str}``. The caller persists the links and the exception item in
    the same transaction.
    """
    if channel in ("chuguan_payment", "weaver_oa_paid"):
        return _apply_payment(
            conn,
            actor,
            company_id=company_id,
            book_id=book_id,
            book=book,
            channel=channel,
            record=record,
            external_key=external_key,
            record_id=record_id,
            at=at,
        )
    if channel == "bank_statement":
        return _apply_bank_statement(
            conn,
            actor,
            company_id=company_id,
            book=book,
            book_id=book_id,
            record=record,
            external_key=external_key,
            record_id=record_id,
            at=at,
        )
    if channel == "bank_receipt":
        return _apply_bank_receipt(
            conn,
            actor,
            company_id=company_id,
            book=book,
            book_id=book_id,
            record=record,
            external_key=external_key,
            record_id=record_id,
            at=at,
        )
    if channel == "weaver_oa_approval":
        return {
            "links": [
                {
                    "engine": "oa_approval",
                    "entity_type": "connector_record",
                    "entity_id": record_id,
                    "status": "registered",
                    "detail": {
                        "approval_no": record["approval_no"],
                        "status": record["status"],
                        "amount_cents": record["amount_cents"],
                    },
                }
            ],
            "exception": None,
            "message": "",
        }
    if channel in (
        "chuguan_contract",
        "chuguan_receivable",
        "chuguan_receipt",
        "chuguan_settlement",
    ):
        return _apply_chuguan(
            conn,
            actor,
            company_id=company_id,
            book_id=book_id,
            channel=channel,
            external_key=external_key,
            record=record,
            record_id=record_id,
        )
    return {"links": [], "exception": None, "message": ""}


# --------------------------------------------------------------- C2 出管
def _apply_chuguan(conn, actor, *, company_id, book_id, channel, external_key, record, record_id):
    firm_id = actor.firm_id
    label = CHANNEL_LABELS.get(channel, channel)
    links = []
    issues: list[tuple[str, str]] = []
    scoped = channel != "chuguan_contract" and book_id and record.get("contract_no")
    if scoped:
        from .contract_changes import effective_version, contract_history

        date = (
            record.get("receivable_date")
            or record.get("receipt_date")
            or record.get("settlement_date")
        )
        versions = contract_history(
            conn, actor, dict(company_id=company_id, id=book_id), record["contract_no"]
        )
        version_id, version = effective_version(versions, date)
        if not version_id:
            return _result(
                [],
                [("source_missing", "请核对本账套合同版本及访问权限")],
                source_ref=external_key,
                title=f"{label} 合同来源待核对",
            )
        if version["status"] == "终止":
            return _result(
                [],
                [("other", "合同已终止，请核对业务日期")],
                source_ref=external_key,
                title=f"{label} 合同状态待核对",
            )
    if channel == "chuguan_receivable" and record.get("contract_no"):
        contract_no = record["contract_no"]
        contract = (
            {"record_json": json.dumps(version)}
            if scoped
            else conn.execute(
                "SELECT record_json FROM connector_records WHERE firm_id = ? AND company_id = ? "
                "AND channel = 'chuguan_contract' AND external_key = ?",
                (firm_id, company_id, contract_no),
            ).fetchone()
        )
        if contract is not None:
            try:
                contract_amount = int(json.loads(contract["record_json"]).get("amount_cents", 0))
            except (TypeError, ValueError, json.JSONDecodeError):
                contract_amount = 0
            existing_total = 0
            rows = conn.execute(
                "SELECT r.record_json FROM connector_records r JOIN connector_imports i "
                "ON i.id=r.first_import_id AND i.company_id=r.company_id AND i.firm_id=r.firm_id "
                "LEFT JOIN ledger_periods s ON s.book_id=i.book_id AND s.company_id=r.company_id AND s.firm_id=r.firm_id "
                "LEFT JOIN ledger_periods d ON d.book_id=? AND d.ledger_id=s.ledger_id AND d.company_id=s.company_id AND d.firm_id=s.firm_id "
                "WHERE r.firm_id=? AND r.company_id=? AND r.channel='chuguan_receivable' AND r.id<>? "
                "AND (i.book_id=? OR (d.ledger_id IS NOT NULL AND s.period<=d.period) OR (i.book_id IS NULL AND ?=1))",
                (book_id, firm_id, company_id, record_id, book_id, int(not book_id)),
            ).fetchall()
            for row in rows:
                try:
                    item = json.loads(row["record_json"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                if str(item.get("contract_no") or "") == contract_no:
                    existing_total += int(item.get("amount_cents") or 0)
            amount = int(record.get("amount_cents") or 0)
            if contract_amount > 0 and existing_total + amount > contract_amount:
                issues.append(
                    (
                        "other",
                        f"出管合同 {contract_no} 已有应收清单 {existing_total / 100:.2f} 元，"
                        f"加上本行 {amount / 100:.2f} 元超过合同金额 "
                        f"{contract_amount / 100:.2f} 元，疑似合同推算与应收清单重复计入，"
                        "已阻断业务联动",
                    )
                )
                return _result(
                    [],
                    issues,
                    source_ref=external_key,
                    title=f"{label} {external_key} 重复计入阻断",
                )
    if channel == "chuguan_contract":
        links.append(
            {
                "engine": "contract_register",
                "entity_type": "connector_record",
                "entity_id": record_id,
                "status": "registered",
                "detail": {
                    "contract_no": record["contract_no"],
                    "customer_name": record["customer_name"],
                    "amount_cents": record["amount_cents"],
                },
            }
        )
        return _result(links, issues, source_ref=external_key, title="")
    contract_no = record.get("contract_no") or ""
    if contract_no:
        contract = (
            {"id": version_id}
            if scoped
            else conn.execute(
                "SELECT id FROM connector_records WHERE firm_id = ? AND company_id = ? "
                "AND channel = 'chuguan_contract' AND external_key = ?",
                (firm_id, company_id, contract_no),
            ).fetchone()
        )
        if contract is None:
            issues.append(("source_missing", f"合同号 {contract_no} 未在已登记出管合同中找到"))
        else:
            links.append(
                {
                    "engine": "contract_register",
                    "entity_type": "connector_record",
                    "entity_id": contract["id"],
                    "status": "linked",
                    "detail": {"contract_no": contract_no},
                }
            )
    if channel == "chuguan_receipt" and record.get("receivable_no"):
        receivable_no = record["receivable_no"]
        receivable = conn.execute(
            "SELECT id FROM connector_records WHERE firm_id = ? AND company_id = ? "
            "AND channel = 'chuguan_receivable' AND external_key = ?",
            (firm_id, company_id, receivable_no),
        ).fetchone()
        if receivable is None:
            issues.append(("source_missing", f"应收单号 {receivable_no} 未在已登记出管应收中找到"))
        else:
            links.append(
                {
                    "engine": "receivable_register",
                    "entity_type": "connector_record",
                    "entity_id": receivable["id"],
                    "status": "linked",
                    "detail": {"receivable_no": receivable_no},
                }
            )
    if book_id:
        item = conn.execute(
            "SELECT id FROM subledger_items WHERE firm_id = ? AND company_id = ? "
            "AND book_id = ? AND (id = ? OR source_id = ?) "
            "ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END LIMIT 1",
            (firm_id, company_id, book_id, external_key, external_key, external_key),
        ).fetchone()
        links.append(
            {
                "engine": "subledger",
                "entity_type": "subledger_item",
                "entity_id": item["id"] if item else "",
                "status": "linked" if item else "unlinked",
                "detail": {"lookup_key": external_key},
            }
        )
    return _result(
        links,
        issues,
        source_ref=external_key,
        title=f"{label} {external_key} 来源校验未通过",
    )


# ----------------------------------------------------------- C2/C4 付款台账
def _apply_payment(
    conn, actor, *, company_id, book_id, book, channel, record, external_key, record_id, at
):
    firm_id = actor.firm_id
    label = CHANNEL_LABELS.get(channel, channel)
    issues: list[tuple[str, str]] = []
    if not book_id or not book:
        issues.append(("source_missing", "未指定账套，无法登记付款台账"))
        return _result(
            [],
            issues,
            source_ref=external_key,
            title=f"{label} {external_key} 缺少账套",
        )
    amount = int(record["amount_cents"])
    supplier = record["supplier_name"]
    invoice_no = record.get("invoice_no", "")
    source_ref = f"{channel}:{record['payment_no']}"[:160]
    dedupe = _dedupe_key(
        "oa_paid_list", source_ref, supplier, amount, record["payment_date"], invoice_no
    )
    if record.get("invoice_status") == "verified" and int(
        record.get("invoice_amount_cents", 0)
    ) not in (0, amount):
        issues.append(("amount_mismatch", "已核验发票金额与付款金额不一致"))
    if channel == "weaver_oa_paid":
        oa_approval_no = str(record.get("approval_no") or "").strip()
        prior_rows = conn.execute(
            "SELECT id, auxiliary_json, supplier_name, amount_cents, invoice_no "
            "FROM payment_ledger_entries WHERE firm_id = ? AND company_id = ? "
            "AND book_id = ? AND source_type = 'oa_paid_list' AND status = 'imported'",
            (firm_id, company_id, book_id),
        ).fetchall()
        prior_duplicate_id = ""
        for prior in prior_rows:
            try:
                aux = json.loads(prior["auxiliary_json"] or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                aux = {}
            prior_approval = str(aux.get("approval_no") or "").strip()
            if oa_approval_no and prior_approval == oa_approval_no:
                prior_duplicate_id = prior["id"]
                break
            if (
                invoice_no
                and prior["invoice_no"] == invoice_no
                and prior["supplier_name"] == supplier[:160]
                and int(prior["amount_cents"]) == amount
            ):
                prior_duplicate_id = prior["id"]
                break
        if prior_duplicate_id:
            issues.append(
                (
                    "other",
                    f"该 OA 已付清单对应的审批单 {oa_approval_no or '-'} 或发票 {invoice_no or '-'} "
                    f"已在付款台账入账（{prior_duplicate_id}），不得再次触发付款；已阻断付款台账落账",
                )
            )
            return _result(
                [],
                issues,
                source_ref=source_ref,
                title=f"{label} {external_key} 重复已付阻断",
            )
    if not record.get("account_code") or not record.get("counter_account_code"):
        issues.append(("incomplete", "缺少核算科目映射（核算科目/对方科目）"))
    approval_verified = False
    if channel == "weaver_oa_paid":
        approval_no = record.get("approval_no", "")
        if not approval_no:
            issues.append(("approval_missing", "缺少 OA 审批单号，无法确认审批结果"))
        else:
            approval = conn.execute(
                "SELECT record_json FROM connector_records WHERE firm_id = ? "
                "AND company_id = ? AND channel = 'weaver_oa_approval' "
                "AND external_key = ?",
                (firm_id, company_id, approval_no),
            ).fetchone()
            if approval is None:
                issues.append(
                    ("approval_missing", f"OA 审批结果尚未导入（审批单号 {approval_no}）")
                )
            else:
                approval_record = json.loads(approval["record_json"])
                if approval_record.get("status") != "approved":
                    issues.append(
                        (
                            "approval_missing",
                            f"OA 审批状态为 {approval_record.get('status')}，未通过审批",
                        )
                    )
                elif int(approval_record.get("amount_cents", 0)) != amount:
                    issues.append(
                        (
                            "amount_mismatch",
                            f"OA 审批金额 {approval_record.get('amount')} 与付款金额 "
                            f"{record.get('amount')} 不一致",
                        )
                    )
                else:
                    approval_verified = True
    existing = conn.execute(
        "SELECT id FROM payment_ledger_entries WHERE book_id = ? AND dedupe_key = ?",
        (book_id, dedupe),
    ).fetchone()
    duplicate_of = existing["id"] if existing else None
    if existing is not None:
        issues.append(("other", f"疑似重复付款，已关联付款台账记录 {duplicate_of}"))
    ledger_status = "exception" if issues else "imported"
    exception_reason = "；".join(text for _, text in issues)[:1000]
    approval_no = record.get("approval_no", "") if channel == "weaver_oa_paid" else ""
    if channel == "weaver_oa_paid" and approval_no:
        source_key = f"oa_approval:{approval_no}"[:200]
    else:
        source_key = f"oa_payment:{record['payment_no']}"[:200]
    blocking_issues = [code for code, _ in issues if code != "other"]
    source_status = "already_paid" if not blocking_issues else "manual_review"
    funding_source_id = apply_ledger_source(
        conn,
        book,
        actor,
        source_key=source_key,
        period=record["payment_date"][:7],
        source_type="oa_paid_list",
        source_ref=source_ref,
        approval_status="approved" if approval_verified else "unknown",
        source_status=source_status,
        settlement_status="paid",
        approved_amount_cents=amount,
        paid_amount_cents=amount if source_status == "already_paid" else 0,
        supplier_name=supplier[:160],
        payee_account=record.get("payee_account", ""),
        oa_event_id=f"connector:{record_id}"[:120],
        review_reason=exception_reason[:1000],
    )
    entry_id = f"ple-{uuid4().hex[:16]}"
    aux_json = json.dumps(
        {
            "connector": {"channel": channel, "record_id": record_id},
            "approval_no": record.get("approval_no", ""),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    conn.execute(
        "INSERT INTO payment_ledger_entries "
        "(id, firm_id, company_id, book_id, period, source_type, source_ref, "
        "oa_snapshot_id, oa_event_id, oa_line_no, supplier_name, supplier_code, "
        "payee_account, amount_cents, payment_date, invoice_status, invoice_no, "
        "invoice_amount_cents, budget_code, budget_amount_cents, account_code, "
        "counter_account_code, auxiliary_json, status, exception_reason, dedupe_key, "
        "duplicate_of, document_id, payment_order_id, source_url, version, created_by, "
        "created_at, updated_by, updated_at, funding_source_id) "
        "VALUES (?, ?, ?, ?, ?, 'oa_paid_list', ?, NULL, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, 1, ?, ?, ?, ?, ?)",
        (
            entry_id,
            firm_id,
            company_id,
            book_id,
            record["payment_date"][:7],
            source_ref,
            f"connector:{record_id}"[:120],
            supplier[:160],
            record.get("supplier_code", ""),
            record.get("payee_account", ""),
            amount,
            record["payment_date"],
            record.get("invoice_status", "none"),
            invoice_no,
            int(record.get("invoice_amount_cents", 0)),
            record.get("budget_code", ""),
            int(record.get("budget_amount_cents", 0)),
            record.get("account_code", ""),
            record.get("counter_account_code", ""),
            aux_json,
            ledger_status,
            exception_reason,
            dedupe,
            duplicate_of,
            record.get("source_url", ""),
            actor.user_id,
            at,
            actor.user_id,
            at,
            funding_source_id,
        ),
    )
    conn.execute(
        "INSERT INTO ledger_audit_events "
        "(id, firm_id, company_id, book_id, entity_type, entity_id, action, actor_id, "
        "details_json, created_at) VALUES (?, ?, ?, ?, 'payment_ledger_entry', ?, "
        "'imported', ?, ?, ?)",
        (
            uuid4().hex,
            firm_id,
            company_id,
            book_id,
            entry_id,
            actor.user_id,
            json.dumps(
                {
                    "channel": channel,
                    "record_id": record_id,
                    "source_ref": source_ref,
                    "status": ledger_status,
                    "funding_source_id": funding_source_id,
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            at,
        ),
    )
    links = [
        {
            "engine": "payment_ledger",
            "entity_type": "payment_ledger_entry",
            "entity_id": entry_id,
            "status": "exception" if issues else "linked",
            "detail": {
                "channel": channel,
                "source_ref": source_ref,
                "ledger_status": ledger_status,
                "book_id": book_id,
            },
        }
    ]
    return _result(
        links,
        issues,
        source_ref=external_key,
        title=f"{label} {external_key} 未通过付款台账核验",
    )


# ---------------------------------------------------------------- C3 银行
def _line_ref(record):
    return f"{record['account_no']}|{record['serial_no']}"


def _candidate_lines(conn, book_id, *, external_key=None):
    clause = "AND l.external_ref = ? " if external_key is not None else ""
    params = (book_id, external_key) if clause else (book_id,)
    lines = []
    for row in conn.execute(
        "SELECT l.id, l.external_ref, l.line_date, l.description, l.amount_cents, r.record_json FROM "
        "bank_statement_lines l LEFT JOIN connector_record_links k "
        "ON k.book_id=l.book_id AND k.entity_id=l.id AND k.engine='bank_statement' "
        "AND k.entity_type='bank_statement_line' AND k.channel='bank_statement' "
        "LEFT JOIN connector_records r ON r.id=k.record_id AND r.channel=k.channel "
        "WHERE l.book_id = ? AND l.status = 'unmatched' "
        "AND l.external_ref IS NOT NULL "
        + clause
        + "AND NOT EXISTS (SELECT 1 FROM connector_bank_matches m WHERE m.book_id=l.book_id "
        "AND m.status='matched' AND m.statement_line_id=l.id) ORDER BY l.line_date, l.id",
        params,
    ).fetchall():
        # An explicit proxy hint requires human evidence, even when all five
        # fields match. The line description alone omits the bank summary.
        if row["record_json"] and "代付" in json.loads(row["record_json"]).get("summary", ""):
            continue
        reference = row["external_ref"] or ""
        if "|" not in reference:
            continue
        account, serial = reference.split("|", 1)
        description = row["description"] or ""
        suffix = " " + serial
        counterparty = description[: -len(suffix)] if description.endswith(suffix) else description
        lines.append(
            StatementLine(
                account=account,
                serial=serial,
                traded_on=row["line_date"],
                amount_cents=int(row["amount_cents"]),
                counterparty=counterparty,
                line_id=row["id"],
            )
        )
    return lines


def _receipt_from_record(record, record_id):
    return Receipt(
        account=record["account_no"],
        serial=record["serial_no"],
        traded_on=record["trade_date"],
        amount_cents=int(record["amount_cents"]),
        counterparty=record["counterparty_name"],
        receipt_id=record_id,
    )


def _apply_bank_statement(
    conn, actor, *, company_id, book, book_id, record, external_key, record_id, at
):
    firm_id = actor.firm_id
    issues: list[tuple[str, str]] = []
    links = []
    if not book_id or not book:
        issues.append(("source_missing", "未指定账套，无法登记银行流水行"))
        return _result(
            links,
            issues,
            source_ref=external_key,
            title=f"银行流水 {external_key} 缺少账套",
        )
    reference = _line_ref(record)
    if not book.get("permissions", {}).get("review"):
        issues.append(("incomplete", "当前账号没有该账套复核权限，无法登记银行流水行"))
    if record["trade_date"][:7] != book["period"]:
        issues.append(
            (
                "incomplete",
                f"交易日期 {record['trade_date']} 不属于账套期间 {book['period']}",
            )
        )
    if issues:
        return _result(
            links, issues, source_ref=external_key, title=f"银行流水 {external_key} 无法落库"
        )
    existing = conn.execute(
        "SELECT id FROM bank_statement_lines WHERE book_id = ? AND external_ref = ?",
        (book_id, reference),
    ).fetchone()
    if existing is not None:
        line_id = existing["id"]
        message = "流水行已存在，未重复落库"
    else:
        line_id = uuid4().hex
        description = f"{record['counterparty_name']} {record['serial_no']}".strip()
        conn.execute(
            "INSERT INTO bank_statement_lines "
            "(id, book_id, period, line_date, description, amount_cents, status, "
            "created_by, created_at, bank_account_id, source_id, external_ref) "
            "VALUES (?, ?, ?, ?, ?, ?, 'unmatched', ?, ?, NULL, NULL, ?)",
            (
                line_id,
                book_id,
                book["period"],
                record["trade_date"],
                description or "银行流水",
                int(record["amount_cents"]),
                actor.user_id,
                at,
                reference,
            ),
        )
        message = "已登记为待勾对银行流水行"
    links.append(
        {
            "engine": "bank_statement",
            "entity_type": "bank_statement_line",
            "entity_id": line_id,
            "status": "linked",
            "detail": {
                "external_ref": reference,
                "amount_cents": int(record["amount_cents"]),
                "trade_date": record["trade_date"],
                "existing": existing is not None,
            },
        }
    )
    if "代付" in record.get("summary", ""):
        return _result(
            links,
            [("other", "银行摘要标注代付，请核实代付依据")],
            source_ref=external_key,
            title=f"流水 {external_key} 标注代付，转人工核对",
        )
    return {
        "links": links,
        "exception": None,
        "message": message,
        "after_bank_statement": True,
    }


def _apply_bank_receipt(
    conn, actor, *, company_id, book, book_id, record, external_key, record_id, at
):
    firm_id = actor.firm_id
    links = []
    if not book_id or not book:
        return _result(
            links,
            [("source_missing", "未指定账套，无法匹配银行回单")],
            source_ref=external_key,
            title=f"银行回单 {external_key} 缺少账套",
        )
    receipt = _receipt_from_record(record, record_id)
    result = match_receipts([receipt], _candidate_lines(conn, book_id, external_key=external_key))
    match_id = uuid4().hex
    if result.matched:
        _, line_id = result.matched[0]
        conn.execute(
            "INSERT INTO connector_bank_matches "
            "(id, firm_id, company_id, book_id, receipt_record_id, receipt_external_key, "
            "statement_record_id, statement_line_id, status, reason, detail_json, "
            "exception_item_id, created_by, created_at, updated_by, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'matched', '', ?, NULL, ?, ?, ?, ?)",
            (
                match_id,
                firm_id,
                company_id,
                book_id,
                record_id,
                external_key,
                None,
                line_id,
                json.dumps(
                    {
                        "matched_fields": [
                            "account",
                            "serial",
                            "traded_on",
                            "amount_cents",
                            "counterparty",
                        ]
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                actor.user_id,
                at,
                actor.user_id,
                at,
            ),
        )
        links.append(
            {
                "engine": "bank_receipt_match",
                "entity_type": "bank_match",
                "entity_id": match_id,
                "status": "matched",
                "detail": {"statement_line_id": line_id, "match": "exact_unique_five_fields"},
            }
        )
        return {
            "links": links,
            "exception": None,
            "message": "银行回单与流水行五字段精确匹配，已登记匹配关系",
        }
    manual = (
        result.manual[0]
        if result.manual
        else {
            "reason": "no_candidate",
            "detail": "没有可匹配的流水行",
        }
    )
    reason = manual["reason"]
    detail = manual["detail"]
    category = {
        "no_candidate": "source_missing",
        "ambiguous": "other",
        "receipt_incomplete": "incomplete",
        "line_incomplete": "incomplete",
    }.get(reason, "other")
    conn.execute(
        "INSERT INTO connector_bank_matches "
        "(id, firm_id, company_id, book_id, receipt_record_id, receipt_external_key, "
        "statement_record_id, statement_line_id, status, reason, detail_json, "
        "exception_item_id, created_by, created_at, updated_by, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, 'manual', ?, ?, NULL, ?, ?, ?, ?)",
        (
            match_id,
            firm_id,
            company_id,
            book_id,
            record_id,
            external_key,
            reason,
            json.dumps({"detail": detail}, ensure_ascii=False, sort_keys=True),
            actor.user_id,
            at,
            actor.user_id,
            at,
        ),
    )
    links.append(
        {
            "engine": "bank_receipt_match",
            "entity_type": "bank_match",
            "entity_id": match_id,
            "status": "manual",
            "detail": {"reason": reason, "detail": detail},
        }
    )
    issues = [(category, f"回单未能自动匹配（{reason}）：{detail}")]
    return _result(
        links,
        issues,
        source_ref=external_key,
        title=f"银行回单 {external_key} 未匹配流水，转人工",
    )


def retry_pending_matches(conn, actor, *, company_id, book_id, external_key, at):
    """Re-evaluate manual bank-receipt matches after new statement lines arrive.

    Only exact unique matches are converted; the exception item stays open and
    records a comment so a human still confirms the pairing.
    """
    firm_id = actor.firm_id
    updated = 0
    manual = conn.execute(
        "SELECT * FROM connector_bank_matches WHERE firm_id = ? AND company_id = ? "
        "AND book_id = ? AND receipt_external_key = ? AND status = 'manual' ORDER BY created_at, id",
        (firm_id, company_id, book_id, external_key),
    ).fetchall()
    for row in manual:
        record_row = conn.execute(
            "SELECT * FROM connector_records WHERE id = ?", (row["receipt_record_id"],)
        ).fetchone()
        if record_row is None:
            continue
        record = json.loads(record_row["record_json"])
        receipt = _receipt_from_record(record, row["receipt_record_id"])
        result = match_receipts(
            [receipt], _candidate_lines(conn, book_id, external_key=external_key)
        )
        if not result.matched:
            continue
        _, line_id = result.matched[0]
        conn.execute(
            "UPDATE connector_bank_matches SET status = 'matched', reason = '', "
            "statement_line_id = ?, detail_json = ?, updated_by = ?, updated_at = ?, "
            "version = version + 1 "
            "WHERE id = ?",
            (
                line_id,
                json.dumps(
                    {
                        "matched_fields": [
                            "account",
                            "serial",
                            "traded_on",
                            "amount_cents",
                            "counterparty",
                        ]
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                actor.user_id,
                at,
                row["id"],
            ),
        )
        conn.execute(
            "INSERT INTO connector_record_links "
            "(id, firm_id, company_id, channel, book_id, record_id, engine, entity_type, "
            "entity_id, status, detail_json, created_by, created_at) "
            "VALUES (?, ?, ?, 'bank_receipt', ?, ?, 'bank_receipt_match', 'bank_match', ?, "
            "'matched', ?, ?, ?)",
            (
                uuid4().hex,
                firm_id,
                company_id,
                book_id,
                row["receipt_record_id"],
                row["id"],
                json.dumps(
                    {
                        "statement_line_id": line_id,
                        "previous_status": "manual",
                        "previous_reason": row["reason"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                actor.user_id,
                at,
            ),
        )
        if row["exception_item_id"]:
            _pool_event(
                conn,
                firm_id,
                company_id,
                row["exception_item_id"],
                "commented",
                actor,
                f"回单已与新导入流水行精确匹配（{line_id}），等待人工在异常池确认处理",
                at,
                {"match_id": row["id"], "statement_line_id": line_id},
            )
        updated += 1
    return updated
