"""E2：发票池 ↔ OA 报销/付款 ↔ 凭证 只读比对。

边界：
- 只读取本账套、本期间的进项发票与同一公司的报销单、OA 审批快照、付款台账记录；
- 不修改发票、报销、付款、凭证或账簿状态，不自动核销、不自动过账；
- 匹配规则全部确定性：付款记录发票号、文件 SHA-256 指纹、
  （对方名称 + 开票日期 ±31 天 + 含税金额）组合；金额逐分比较；
- 多张同对方发票合计等于记录金额时建立多票关联；候选不唯一且金额不唯一时记为歧义风险，
  不强行匹配、不隐藏未匹配记录。
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations

from ..accounting.domain import AccountingError
from ..accounting.invariants import money_to_cents
from ..accounting.service import AccountingService, fingerprint
from .common import (
    AGING_LABELS,
    READ_ONLY_NOTICE,
    add_aging,
    aging_bucket,
    as_of_date,
    checked_period,
    days_between,
    document_chain,
    draft_chain,
    empty_aging,
    invoice_booking,
    money,
    normalize_key,
    optional_date,
    parse_json,
)

DATE_WINDOW_DAYS = 31
MAX_MULTI_CANDIDATES = 20


def _safe_amount_cents(value):
    if value is None:
        return None
    try:
        return money_to_cents(value)
    except (AccountingError, ValueError, TypeError):
        return None


def _int_or_none(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _date_diff_days(left, right):
    if not left or not right:
        return None
    try:
        from datetime import date

        return abs((date.fromisoformat(left) - date.fromisoformat(right)).days)
    except (TypeError, ValueError):
        return None


def _party_match(record, invoice):
    seller = normalize_key(invoice.get("seller") or "")
    party = normalize_key(record.get("party") or "")
    text = normalize_key(record.get("text") or "")
    if not seller:
        return None
    if party and party == seller:
        return "party_exact"
    if len(seller) >= 2 and seller in text:
        return "text_seller"
    if party and min(len(party), len(seller)) >= 4 and (party in seller or seller in party):
        return "party_partial"
    return None


class ReimbursementReconService:
    """E2 发票池/报销/付款/凭证只读比对。"""

    def __init__(self, db):
        self.db = db
        self.accounting = AccountingService(db)

    def reconcile(self, actor, book_id, period, as_of=None, batch_id=None):
        period = checked_period(period)
        as_of = as_of_date(as_of)
        with self.db.transaction(actor=actor) as conn:
            book = self.accounting.access.book(conn, actor, book_id, "read")
            return self._reconcile(conn, book, period, as_of, batch_id)

    # ------------------------------------------------------------------ loading
    def _load_invoices(self, conn, book_id, period, batch_id):
        clauses = ["book_id=?"]
        params = [book_id]
        if batch_id:
            clauses.append("id=?")
            params.append(batch_id)
        batches = conn.execute(
            "SELECT * FROM invoice_import_batches WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at, id",
            tuple(params),
        ).fetchall()
        invoices = []
        counts = Counter()
        for batch in batches:
            rows = parse_json(batch["rows_json"], [])
            if not isinstance(rows, list):
                rows = []
            counts["batches"] += 1
            counts["rows_total"] += len(rows)
            seen_keys = set()
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    counts["malformed_rows"] += 1
                    continue
                line = row.get("line", index + 1)
                direction = row.get("direction") or "unknown"
                void = bool(row.get("void"))
                day = optional_date(row.get("date"))
                number = (row.get("number") or "").strip()
                code = (row.get("code") or "").strip()
                key = (row.get("key") or (f"{code}:{number}" if code else number)).strip()
                amount_cents = _int_or_none(row.get("amount_cents"))
                tax_cents = _int_or_none(row.get("tax_cents"))
                total_cents = _int_or_none(row.get("total_cents"))
                repeated = False
                if direction == "input" and not void and key:
                    if key in seen_keys:
                        repeated = True
                    seen_keys.add(key)
                duplicate = bool(row.get("duplicate")) or repeated
                in_period = bool(day) and day.startswith(period)
                invoice = {
                    "id": f"inv:{batch['id']}:{line}",
                    "batch_id": batch["id"],
                    "line": line,
                    "number": number,
                    "code": code,
                    "key": key,
                    "date": day,
                    "seller": (row.get("seller") or "").strip(),
                    "seller_tax": (row.get("seller_tax") or "").strip(),
                    "buyer": (row.get("buyer") or "").strip(),
                    "buyer_tax": (row.get("buyer_tax") or "").strip(),
                    "amount_cents": amount_cents,
                    "tax_cents": tax_cents,
                    "total_cents": total_cents,
                    "amount": money(amount_cents),
                    "tax": money(tax_cents),
                    "total": money(total_cents),
                    "kind": row.get("kind") or "",
                    "status": row.get("status") or "",
                    "item": row.get("item") or "",
                    "direction": direction,
                    "red": bool(row.get("red")),
                    "void": void,
                    "duplicate": duplicate,
                    "duplicate_source": "batch_row"
                    if row.get("duplicate")
                    else ("repeated_key" if repeated else None),
                    "fingerprint": row.get("fingerprint") or "",
                    "batch_sha256": batch["sha256"],
                    "batch_filename": batch["filename"],
                    "original_url": f"/api/books/{book_id}/invoice-imports/{batch['id']}/original",
                    "in_period": in_period,
                    "links": [],
                }
                if direction == "output":
                    counts["output_rows_skipped"] += 1
                elif direction == "unknown":
                    counts["unknown_direction_skipped"] += 1
                elif void:
                    counts["void_rows"] += 1
                elif not in_period:
                    counts["out_of_period_rows"] += 1
                if direction == "input" and void and in_period:
                    counts["void_input_rows"] += 1
                if direction == "input" and day is None:
                    counts["missing_date_rows"] += 1
                invoices.append(invoice)
        # 同一发票池内跨批次重复票号（非 parser 标记）也会在上面按批次内检测；
        # 跨批次重复由 parser 在导入时标记 duplicate；这里再做一次跨批次兜底。
        seen_cross = set()
        for invoice in sorted(
            invoices, key=lambda item: (item["batch_id"], int(item["line"] or 0))
        ):
            if invoice["direction"] != "input" or invoice["void"] or not invoice["key"]:
                continue
            if invoice["key"] in seen_cross and not invoice["duplicate"]:
                invoice["duplicate"] = True
                invoice["duplicate_source"] = "repeated_key_cross_batch"
            seen_cross.add(invoice["key"])
        return invoices, counts

    def _load_oa_events(self, conn, book, period):
        records = []
        counts = Counter()
        events = conn.execute(
            "SELECT e.*, d.name AS department_name, m.book_id AS mapped_book_id, "
            "m.draft_id AS mapped_draft_id "
            "FROM business_events e LEFT JOIN departments d ON d.id=e.department_id "
            "LEFT JOIN business_mappings m ON m.event_id=e.id "
            "WHERE e.firm_id=? AND e.company_id=? AND e.template_id='reimbursement' "
            "AND e.status IN ('finance_approved','handed_off') "
            "ORDER BY e.created_at, e.id",
            (book["firm_id"], book["company_id"]),
        ).fetchall()
        for event in events:
            payload = parse_json(event["payload"], {})
            occurred_on = optional_date(payload.get("occurred_on")) or payload.get("occurred_on")
            if not isinstance(occurred_on, str) or not occurred_on.startswith(period):
                continue
            counts["events_in_period"] += 1
            if payload.get("direction") != "expense":
                counts["non_expense_events_skipped"] += 1
                continue
            mapped_book = event["mapped_book_id"]
            if mapped_book and mapped_book != book["id"]:
                counts["mapped_other_book_skipped"] += 1
                continue
            attachments = conn.execute(
                "SELECT sha256 FROM business_attachments WHERE event_id=?",
                (event["id"],),
            ).fetchall()
            file_shas = sorted({row["sha256"] for row in attachments if row["sha256"]})
            amount_cents = _safe_amount_cents(payload.get("amount"))
            description = payload.get("description") or ""
            text = " ".join(
                str(item)
                for item in (
                    description,
                    payload.get("purpose"),
                    payload.get("category"),
                    payload.get("project"),
                    payload.get("counterparty"),
                )
                if item
            )
            draft_id = event["mapped_draft_id"] if mapped_book == book["id"] else None
            records.append(
                {
                    "record_kind": "oa_event",
                    "record_id": event["id"],
                    "oa_event_id": event["id"],
                    "title": description,
                    "party": payload.get("counterparty") or "",
                    "text": text,
                    "date": occurred_on,
                    "amount_cents": amount_cents,
                    "amount": money(amount_cents),
                    "status": event["status"],
                    "applicant_id": event["applicant_id"],
                    "department_id": event["department_id"],
                    "department_name": event["department_name"],
                    "mapped_book_id": mapped_book,
                    "mapped_draft_id": event["mapped_draft_id"],
                    "file_sha256": file_shas,
                    "links": [],
                    "booking": draft_chain(conn, book["id"], draft_id)
                    if draft_id
                    else draft_chain(conn, book["id"], None),
                }
            )
        return records, counts

    def _load_oa_snapshots(self, conn, book, period):
        records = []
        counts = Counter()
        snapshots = conn.execute(
            "SELECT * FROM oa_approval_snapshots WHERE book_id=? AND period=? AND firm_id=? AND company_id=? "
            "ORDER BY oa_event_id, oa_version DESC, id DESC",
            (book["id"], period, book["firm_id"], book["company_id"]),
        ).fetchall()
        seen_events = set()
        for snapshot in snapshots:
            counts["snapshot_rows"] += 1
            if snapshot["oa_event_id"] in seen_events:
                counts["snapshot_old_versions_skipped"] += 1
                continue
            seen_events.add(snapshot["oa_event_id"])
            lines = parse_json(snapshot["lines_json"], [])
            amount_cents = 0
            valid = True
            for line in lines:
                if not isinstance(line, dict):
                    valid = False
                    break
                value = _int_or_none(line.get("amount_cents"))
                if value is None:
                    valid = False
                    break
                amount_cents += value
            if not valid or not lines:
                amount_cents = None
            event = conn.execute(
                "SELECT * FROM business_events WHERE id=? AND company_id=?",
                (snapshot["oa_event_id"], book["company_id"]),
            ).fetchone()
            payload = parse_json(event["payload"], {}) if event else {}
            party = (payload.get("counterparty") or "") if event else ""
            description = (payload.get("description") or "") if event else ""
            text = " ".join(str(item) for item in (snapshot["title"], description, party) if item)
            mapping = conn.execute(
                "SELECT book_id, draft_id FROM business_mappings WHERE event_id=?",
                (snapshot["oa_event_id"],),
            ).fetchone()
            draft_id = mapping["draft_id"] if mapping and mapping["book_id"] == book["id"] else None
            records.append(
                {
                    "record_kind": "oa_snapshot",
                    "record_id": snapshot["id"],
                    "oa_event_id": snapshot["oa_event_id"],
                    "oa_version": int(snapshot["oa_version"]),
                    "title": snapshot["title"],
                    "party": party,
                    "text": text,
                    "date": optional_date(snapshot["approved_at"]) or snapshot["approved_at"],
                    "amount_cents": amount_cents,
                    "amount": money(amount_cents),
                    "approved_by": snapshot["approved_by"],
                    "approved_at": snapshot["approved_at"],
                    "period": snapshot["period"],
                    "source_sha256": snapshot["source_sha256"],
                    "fingerprint": snapshot["fingerprint"],
                    "line_count": len(lines) if isinstance(lines, list) else 0,
                    "file_sha256": [snapshot["source_sha256"]] if snapshot["source_sha256"] else [],
                    "links": [],
                    "booking": draft_chain(conn, book["id"], draft_id)
                    if draft_id
                    else draft_chain(conn, book["id"], None),
                }
            )
        return records, counts

    def _load_payment_entries(self, conn, book, period):
        records = []
        counts = Counter()
        entries = conn.execute(
            "SELECT * FROM payment_ledger_entries WHERE book_id=? AND period=? ORDER BY created_at, id",
            (book["id"], period),
        ).fetchall()
        for entry in entries:
            counts["payment_rows"] += 1
            amount_cents = int(entry["amount_cents"] or 0)
            invoice_amount = (
                int(entry["invoice_amount_cents"])
                if entry["invoice_amount_cents"] is not None
                else None
            )
            records.append(
                {
                    "record_kind": "payment_entry",
                    "record_id": entry["id"],
                    "title": entry["supplier_name"] or "",
                    "party": entry["supplier_name"] or "",
                    "text": " ".join(
                        str(item)
                        for item in (
                            entry["supplier_name"],
                            entry["supplier_code"],
                            entry["source_ref"],
                        )
                        if item
                    ),
                    "date": optional_date(entry["payment_date"]) or entry["payment_date"],
                    "amount_cents": amount_cents,
                    "amount": money(amount_cents),
                    "invoice_no": entry["invoice_no"],
                    "invoice_amount_cents": invoice_amount,
                    "invoice_amount": money(invoice_amount),
                    "invoice_status": entry["invoice_status"],
                    "status": entry["status"],
                    "exception_reason": entry["exception_reason"],
                    "source_type": entry["source_type"],
                    "source_ref": entry["source_ref"],
                    "source_url": entry["source_url"],
                    "oa_event_id": entry["oa_event_id"],
                    "oa_snapshot_id": entry["oa_snapshot_id"],
                    "document_id": entry["document_id"],
                    "payment_order_id": entry["payment_order_id"],
                    "dedupe_key": entry["dedupe_key"],
                    "duplicate_of": entry["duplicate_of"],
                    "links": [],
                    "booking": document_chain(conn, book["id"], entry["document_id"]),
                }
            )
        return records, counts

    # ------------------------------------------------------------------ matching
    def _link_invoices(
        self, conn, book_id, invoices, active, claim_records, payment_records, risks
    ):
        by_sha = {}
        for invoice in active:
            by_sha.setdefault(invoice["batch_sha256"], []).append(invoice)
        number_index = {}
        key_index = {}
        for invoice in active:
            number = normalize_key(invoice["number"])
            key = normalize_key(invoice["key"])
            if number:
                number_index.setdefault(number, []).append(invoice)
            if key:
                key_index.setdefault(key, []).append(invoice)

        def lookup_number(value):
            normalized = normalize_key(value)
            if not normalized:
                return []
            found = {}
            for invoice in key_index.get(normalized, []) + number_index.get(normalized, []):
                found[invoice["id"]] = invoice
            return list(found.values())

        def add_link(record, basis, matched_invoices):
            matched_total = sum(int(inv["total_cents"] or 0) for inv in matched_invoices)
            record_amount = record["amount_cents"]
            amount_matches = record_amount is not None and record_amount == matched_total
            link = {
                "record_kind": record["record_kind"],
                "record_id": record["record_id"],
                "oa_event_id": record.get("oa_event_id"),
                "basis": basis,
                "invoice_ids": [inv["id"] for inv in matched_invoices],
                "invoice_total_cents": matched_total,
                "invoice_total": money(matched_total),
                "record_amount_cents": record_amount,
                "record_amount": money(record_amount),
                "amount_matches": amount_matches,
                "multi_invoice": len(matched_invoices) > 1,
            }
            record["links"].append(link)
            for invoice in matched_invoices:
                invoice["links"].append(
                    {
                        "record_kind": record["record_kind"],
                        "record_id": record["record_id"],
                        "oa_event_id": record.get("oa_event_id"),
                        "basis": basis,
                        "invoice_ids": list(link["invoice_ids"]),
                        "invoice_total_cents": matched_total,
                        "invoice_total": money(matched_total),
                        "record_amount_cents": record_amount,
                        "record_amount": money(record_amount),
                        "amount_matches": amount_matches,
                        "multi_invoice": len(matched_invoices) > 1,
                        "shared_record": len(matched_invoices) > 1,
                    }
                )

        # 1) 付款记录发票号精确匹配
        for record in payment_records:
            raw_invoice_no = record.get("invoice_no")
            if not isinstance(raw_invoice_no, str) or not raw_invoice_no.strip():
                continue
            tokens = [
                token
                for token in raw_invoice_no.replace("，", ",")
                .replace("；", ";")
                .replace(";", ",")
                .replace(" ", ",")
                .split(",")
                if token.strip()
            ]
            matched = {}
            for token in tokens:
                for invoice in lookup_number(token):
                    matched[invoice["id"]] = invoice
            if matched:
                add_link(record, "invoice_number", list(matched.values()))
            else:
                risks.append(
                    {
                        "type": "payment_invoice_number_missing",
                        "record_kind": "payment_entry",
                        "record_id": record["record_id"],
                        "invoice_no": raw_invoice_no,
                        "message": "付款台账记录的发票号未在发票池中找到对应进项发票",
                    }
                )

        # 2) 文件指纹（报销单附件 SHA-256 / 审批快照 source_sha256 == 发票导入文件 SHA-256）
        for record in claim_records:
            if record["links"]:
                continue
            matched = {}
            file_shas = record.get("file_sha256") or []
            for file_sha in file_shas:
                for invoice in by_sha.get(file_sha, []):
                    matched[invoice["id"]] = invoice
            if matched:
                add_link(record, "file_fingerprint", list(matched.values()))

        # 3) 组合匹配：对方名称 + 开票日期 ±31 天 + 含税金额
        skip_composite = set()
        for record in payment_records:
            if record["links"]:
                continue
            raw_invoice_no = record.get("invoice_no")
            if isinstance(raw_invoice_no, str) and raw_invoice_no.strip():
                # 已给出票号但池内无匹配：不再用组合匹配猜测其他发票
                skip_composite.add((record["record_kind"], record["record_id"]))
        for record in claim_records + payment_records:
            if record["links"]:
                continue
            if (record["record_kind"], record["record_id"]) in skip_composite:
                continue
            record_amount = record["amount_cents"]
            if record_amount is None:
                continue
            candidates = []
            for invoice in active:
                if _party_match(record, invoice) is None:
                    continue
                delta = _date_diff_days(record.get("date"), invoice["date"])
                if delta is None or delta > DATE_WINDOW_DAYS:
                    continue
                candidates.append(invoice)
            if not candidates:
                continue
            exact = [inv for inv in candidates if int(inv["total_cents"] or 0) == record_amount]
            if len(exact) == 1:
                add_link(record, "composite_exact", exact)
                continue
            if len(exact) > 1:
                risks.append(
                    {
                        "type": "ambiguous_record",
                        "record_kind": record["record_kind"],
                        "record_id": record["record_id"],
                        "candidate_invoice_ids": [inv["id"] for inv in exact],
                        "message": "同一对方、日期窗口内有多张金额相同的候选发票，未自动建立关联",
                    }
                )
                continue
            subset_match = None
            ambiguous_subsets = 0
            pool = candidates[:MAX_MULTI_CANDIDATES]
            for size in (2, 3):
                for subset in combinations(pool, size):
                    total = sum(int(inv["total_cents"] or 0) for inv in subset)
                    if total == record_amount:
                        ambiguous_subsets += 1
                        if subset_match is None:
                            subset_match = list(subset)
            if subset_match is not None:
                if ambiguous_subsets > 1:
                    risks.append(
                        {
                            "type": "ambiguous_record",
                            "record_kind": record["record_kind"],
                            "record_id": record["record_id"],
                            "candidate_invoice_ids": [inv["id"] for inv in subset_match],
                            "message": "存在多组同对方发票合计等于记录金额，未自动建立关联",
                        }
                    )
                else:
                    add_link(record, "composite_multi_invoice", subset_match)
                continue
            if len(candidates) == 1:
                add_link(record, "composite_amount_mismatch", candidates)
            else:
                risks.append(
                    {
                        "type": "ambiguous_record",
                        "record_kind": record["record_kind"],
                        "record_id": record["record_id"],
                        "candidate_invoice_ids": [inv["id"] for inv in candidates],
                        "message": "同一对方、日期窗口内候选发票不唯一且金额无法唯一确定，未自动建立关联",
                    }
                )

    # ------------------------------------------------------------------ main
    def _reconcile(self, conn, book, period, as_of, batch_id=None):
        book_id = book["id"]
        invoices, invoice_counts = self._load_invoices(conn, book_id, period, batch_id)
        claim_events, event_counts = self._load_oa_events(conn, book, period)
        snapshots, snapshot_counts = self._load_oa_snapshots(conn, book, period)
        payments, payment_counts = self._load_payment_entries(conn, book, period)
        claim_records = claim_events + snapshots

        active = [
            invoice
            for invoice in invoices
            if invoice["direction"] == "input"
            and invoice["in_period"]
            and not invoice["void"]
            and not invoice["duplicate"]
        ]
        excluded = [
            invoice
            for invoice in invoices
            if invoice["direction"] == "input"
            and invoice["in_period"]
            and (invoice["void"] or invoice["duplicate"])
        ]

        risks = []
        self._link_invoices(conn, book_id, invoices, active, claim_records, payments, risks)

        record_by_key = {}
        for record in claim_records + payments:
            record_by_key[(record["record_kind"], record["record_id"])] = record
        invoice_by_id = {invoice["id"]: invoice for invoice in invoices}

        differences = []
        by_category = Counter()
        blocking = 0

        def add_difference(
            category, diff_type, *, blocking_flag, amount_cents, description, **refs
        ):
            nonlocal blocking
            item = {
                "id": f"e2:{diff_type}:{refs.get('ref_key', fingerprint([diff_type, refs])[:16])}",
                "category": category,
                "type": diff_type,
                "blocking": blocking_flag,
                "amount_cents": int(amount_cents or 0),
                "amount": money(int(amount_cents or 0)),
                "description": description,
                **{key: value for key, value in refs.items() if key != "ref_key"},
            }
            differences.append(item)
            by_category[category] += 1
            if blocking_flag:
                blocking += 1
            return item

        # 重复票号（重复行不参与匹配；首行仍参与）
        for invoice in sorted(
            excluded, key=lambda item: (item["batch_id"], int(item["line"] or 0))
        ):
            if invoice["duplicate"] and not invoice["void"]:
                add_difference(
                    "duplicate",
                    "duplicate_invoice",
                    blocking_flag=True,
                    amount_cents=invoice["total_cents"] or 0,
                    description=(
                        f"发票 {invoice['number'] or invoice['key']} 重复出现"
                        f"（{invoice['batch_filename']} 第 {invoice['line']} 行），重复行已拦截且不参与匹配"
                    ),
                    invoice_id=invoice["id"],
                    batch_id=invoice["batch_id"],
                    line=invoice["line"],
                    invoice_number=invoice["number"],
                    invoice_key=invoice["key"],
                    original_url=invoice["original_url"],
                    ref_key=invoice["id"],
                    action="hold_invoice",
                )

        # 逐发票计算凭证证据与差异
        for invoice in active:
            accrual = invoice_booking(conn, book_id, invoice["batch_id"], invoice["line"])
            claim_bookings = []
            payment_bookings = []
            claim_groups = set()
            claim_records_linked = []
            payment_ids = set()
            payment_records_linked = []
            for link in invoice["links"]:
                key = (link["record_kind"], link["record_id"])
                record = record_by_key.get(key)
                if not record:
                    continue
                if link["record_kind"] in ("oa_event", "oa_snapshot"):
                    claim_records_linked.append((record, link))
                    group = record.get("oa_event_id") or record["record_id"]
                    claim_groups.add(group)
                    claim_bookings.append((record, record.get("booking")))
                elif link["record_kind"] == "payment_entry":
                    payment_records_linked.append((record, link))
                    payment_ids.add(record["record_id"])
                    payment_bookings.append((record, record.get("booking")))

            evidence = []
            evidence.append(
                {
                    "via": "invoice_accrual",
                    "state": accrual["state"],
                    "draft": accrual.get("draft"),
                    "voucher": accrual.get("voucher"),
                    "expense_net_cents": (
                        accrual["nets"]["expense_total_cents"] if accrual.get("nets") else None
                    ),
                    "counts_as_expense_booking": accrual["state"] == "posted",
                }
            )
            for record, booking in claim_bookings:
                state = booking["state"] if booking else "no_draft"
                expense_net = (
                    booking["nets"]["expense_total_cents"]
                    if booking and booking.get("nets")
                    else None
                )
                evidence.append(
                    {
                        "via": "claim",
                        "record_kind": record["record_kind"],
                        "record_id": record["record_id"],
                        "state": state,
                        "draft": {
                            "draft_id": booking["draft_id"],
                            "status": booking["draft_status"],
                        }
                        if booking and booking.get("draft_id")
                        else None,
                        "voucher": booking.get("voucher") if booking else None,
                        "expense_net_cents": expense_net,
                        "counts_as_expense_booking": state == "posted" and (expense_net or 0) > 0,
                    }
                )
            for record, booking in payment_bookings:
                state = booking["state"] if booking else "no_document"
                expense_net = (
                    booking["nets"]["expense_total_cents"]
                    if booking and booking.get("nets")
                    else None
                )
                evidence.append(
                    {
                        "via": "payment",
                        "record_kind": "payment_entry",
                        "record_id": record["record_id"],
                        "state": state,
                        "document": booking.get("document") if booking else None,
                        "voucher": booking.get("voucher") if booking else None,
                        "expense_net_cents": expense_net,
                        "counts_as_expense_booking": state == "posted" and (expense_net or 0) > 0,
                    }
                )
            posted_vouchers = {}
            for entry in evidence:
                voucher = entry.get("voucher")
                if entry["counts_as_expense_booking"] and voucher:
                    slot = posted_vouchers.setdefault(
                        voucher["voucher_id"],
                        {
                            "voucher_id": voucher["voucher_id"],
                            "voucher_no": voucher["voucher_no"],
                            "voucher_date": voucher["voucher_date"],
                            "via": [],
                        },
                    )
                    slot["via"].append(entry["via"])
            booking_count = sum(1 for entry in evidence if entry["counts_as_expense_booking"])
            invoice["booking"] = {
                "evidence": evidence,
                "posted_vouchers": list(posted_vouchers.values()),
                "booked": booking_count > 0,
                "booking_count": booking_count,
                "accrual_state": accrual["state"],
            }
            invoice["reimbursed"] = bool(claim_groups)
            invoice["paid"] = bool(payment_ids)
            invoice["matched"] = bool(invoice["links"])
            invoice["booked"] = bool(invoice["booking"]["booked"])
            invoice["age_days"] = days_between(invoice["date"], as_of)
            invoice["aging_bucket"] = aging_bucket(invoice["age_days"])
            invoice["difference_ids"] = []
            invoice["risks"] = []

            if not invoice["matched"]:
                add_difference(
                    "unreimbursed",
                    "unreimbursed_invoice",
                    blocking_flag=False,
                    amount_cents=invoice["total_cents"] or 0,
                    description="进项发票未关联任何已批准的 OA 报销、审批快照或付款台账记录",
                    invoice_id=invoice["id"],
                    batch_id=invoice["batch_id"],
                    line=invoice["line"],
                    invoice_number=invoice["number"],
                    original_url=invoice["original_url"],
                    ref_key=invoice["id"],
                )["id"]
                invoice["difference_ids"].append(differences[-1]["id"])
            if not invoice["booked"]:
                add_difference(
                    "unbooked",
                    "unbooked_invoice",
                    blocking_flag=False,
                    amount_cents=invoice["total_cents"] or 0,
                    description=(
                        "进项发票没有任何已过账且未红冲的费用类凭证"
                        f"（挂账状态：{accrual['state']}；关联记录凭证状态："
                        f"{'; '.join(sorted({entry['state'] for entry in evidence[1:]})) or '无'}）"
                    ),
                    invoice_id=invoice["id"],
                    batch_id=invoice["batch_id"],
                    line=invoice["line"],
                    invoice_number=invoice["number"],
                    accrual_state=accrual["state"],
                    original_url=invoice["original_url"],
                    ref_key=invoice["id"],
                )
                invoice["difference_ids"].append(differences[-1]["id"])

            # 挂账凭证金额与发票不含税金额一致性
            if accrual["state"] == "posted":
                expense_net = accrual["nets"]["expense_total_cents"]
                if invoice["amount_cents"] is not None and expense_net != invoice["amount_cents"]:
                    diff_cents = expense_net - invoice["amount_cents"]
                    item = add_difference(
                        "amount_mismatch",
                        "invoice_accrual_amount_mismatch",
                        blocking_flag=True,
                        amount_cents=abs(diff_cents),
                        description=(
                            "发票挂账凭证费用净额与发票不含税金额不一致："
                            f"凭证费用净额 {money(expense_net)}，发票不含税金额 {money(invoice['amount_cents'])}"
                        ),
                        invoice_id=invoice["id"],
                        batch_id=invoice["batch_id"],
                        line=invoice["line"],
                        voucher=accrual.get("voucher"),
                        expense_net_cents=expense_net,
                        invoice_amount_cents=invoice["amount_cents"],
                        diff_cents=diff_cents,
                        diff=(f"{'-' if diff_cents < 0 else ''}{money(abs(diff_cents))}"),
                        original_url=invoice["original_url"],
                        ref_key=invoice["id"],
                    )
                    invoice["difference_ids"].append(item["id"])

            # 记录金额与发票含税合计/多票合计一致性
            for record, link in claim_records_linked + payment_records_linked:
                if link["amount_matches"]:
                    continue
                record_amount = link["record_amount_cents"]
                invoice_total = link["invoice_total_cents"]
                diff_cents = (record_amount or 0) - invoice_total
                label = {
                    "oa_event": "OA 报销单",
                    "oa_snapshot": "OA 审批快照",
                    "payment_entry": "付款台账记录",
                }[record["record_kind"]]
                item = add_difference(
                    "amount_mismatch",
                    "record_amount_mismatch",
                    blocking_flag=True,
                    amount_cents=abs(diff_cents),
                    description=(
                        f"{label}金额与关联发票含税合计不一致：记录金额 {money(record_amount)}，"
                        f"发票合计 {money(invoice_total)}"
                    ),
                    invoice_id=invoice["id"],
                    record_kind=record["record_kind"],
                    record_id=record["record_id"],
                    basis=link["basis"],
                    record_amount_cents=record_amount,
                    invoice_total_cents=invoice_total,
                    diff_cents=diff_cents,
                    diff=f"{'-' if diff_cents < 0 else ''}{money(abs(diff_cents))}",
                    original_url=invoice["original_url"],
                    ref_key=f"{invoice['id']}|{record['record_kind']}|{record['record_id']}",
                )
                invoice["difference_ids"].append(item["id"])
                record.setdefault("difference_ids", []).append(item["id"])

            # 重复报销 / 重复付款（同一 OA 事件与其快照算同一条报销）
            if len(claim_groups) >= 2:
                item = add_difference(
                    "duplicate",
                    "duplicate_claim",
                    blocking_flag=True,
                    amount_cents=invoice["total_cents"] or 0,
                    description=(
                        f"同一发票关联了 {len(claim_groups)} 条不同的 OA 报销/审批记录，疑似重复报销，"
                        "需人工核实后退回或保留一条"
                    ),
                    invoice_id=invoice["id"],
                    claim_event_ids=sorted(str(group) for group in claim_groups),
                    original_url=invoice["original_url"],
                    ref_key=invoice["id"],
                    action="review_duplicate_claim",
                )
                invoice["difference_ids"].append(item["id"])
            if len(payment_ids) >= 2:
                item = add_difference(
                    "duplicate",
                    "duplicate_payment",
                    blocking_flag=True,
                    amount_cents=invoice["total_cents"] or 0,
                    description=f"同一发票关联了 {len(payment_ids)} 条付款台账记录，疑似重复付款，需人工核实",
                    invoice_id=invoice["id"],
                    payment_entry_ids=sorted(payment_ids),
                    original_url=invoice["original_url"],
                    ref_key=invoice["id"],
                    action="review_duplicate_payment",
                )
                invoice["difference_ids"].append(item["id"])
            if booking_count >= 2:
                item = add_difference(
                    "duplicate",
                    "duplicate_booking",
                    blocking_flag=True,
                    amount_cents=invoice["amount_cents"] or 0,
                    description=(
                        "同一发票在账上形成了多份已过账费用凭证（"
                        f"{'、'.join(sorted({entry['via'] for entry in evidence if entry['counts_as_expense_booking']}))}），"
                        "疑似重复入账，需人工复核"
                    ),
                    invoice_id=invoice["id"],
                    vouchers=list(posted_vouchers.values()),
                    original_url=invoice["original_url"],
                    ref_key=invoice["id"],
                    action="review_duplicate_booking",
                )
                invoice["difference_ids"].append(item["id"])

        # 记录未匹配到发票 → invoice_missing
        all_records = claim_events + snapshots + payments
        for record in sorted(
            all_records,
            key=lambda item: (
                str(item.get("date") or ""),
                item["record_kind"],
                str(item["record_id"]),
            ),
        ):
            if record["links"]:
                continue
            label = {
                "oa_event": "OA 报销单",
                "oa_snapshot": "OA 审批快照",
                "payment_entry": "付款台账记录",
            }[record["record_kind"]]
            item = add_difference(
                "invoice_missing",
                "record_without_invoice",
                blocking_flag=False,
                amount_cents=record["amount_cents"] or 0,
                description=f"{label}未匹配到发票池中的进项发票（{record.get('party') or '对方名称缺失'}）",
                record_kind=record["record_kind"],
                record_id=record["record_id"],
                record_date=record.get("date"),
                record_amount_cents=record["amount_cents"],
                invoice_no=record.get("invoice_no"),
                ref_key=f"{record['record_kind']}:{record['record_id']}",
            )
            record.setdefault("difference_ids", []).append(item["id"])
        # 歧义风险也作为非阻断差异暴露，不隐藏
        for risk in risks:
            record = record_by_key.get((risk["record_kind"], risk["record_id"]))
            item = {
                "id": f"e2:risk:{fingerprint([risk])[:16]}",
                "category": "ambiguous",
                "type": risk["type"],
                "blocking": False,
                "amount_cents": (record or {}).get("amount_cents") or 0,
                "amount": money((record or {}).get("amount_cents") or 0),
                "description": risk["message"],
                **{key: value for key, value in risk.items() if key not in ("type", "message")},
            }
            differences.append(item)
            if record is not None:
                record.setdefault("difference_ids", []).append(item["id"])
                record.setdefault("risks", []).append(risk)

        # 记录补充字段与汇总
        for record in all_records:
            record["matched"] = bool(record["links"])
            record.setdefault("difference_ids", [])
            record.setdefault("risks", [])
            booking = record.get("booking")
            record["booked"] = bool(
                booking
                and booking.get("state") == "posted"
                and (booking.get("nets") or {}).get("expense_total_cents", 0) > 0
            )
            if record["record_kind"] == "payment_entry":
                record["booking_state"] = booking["state"] if booking else "no_document"
                record["document"] = booking.get("document") if booking else None
            else:
                record["booking_state"] = booking["state"] if booking else "no_draft"
            record.pop("text", None)

        # 汇总 / 账龄 / 月末未入账清单
        unbooked_items = []
        aging = empty_aging()
        unbooked_total = 0
        for invoice in active:
            if invoice["booked"]:
                continue
            unbooked_total += int(invoice["total_cents"] or 0)
            add_aging(aging, invoice["aging_bucket"], int(invoice["total_cents"] or 0))
            unbooked_items.append(
                {
                    "invoice_id": invoice["id"],
                    "batch_id": invoice["batch_id"],
                    "line": invoice["line"],
                    "invoice_number": invoice["number"],
                    "invoice_code": invoice["code"],
                    "date": invoice["date"],
                    "seller": invoice["seller"],
                    "total_cents": invoice["total_cents"],
                    "total": invoice["total"],
                    "amount_cents": invoice["amount_cents"],
                    "amount": invoice["amount"],
                    "age_days": invoice["age_days"],
                    "aging_bucket": invoice["aging_bucket"],
                    "aging_label": AGING_LABELS[invoice["aging_bucket"]],
                    "matched": invoice["matched"],
                    "reimbursed": invoice["reimbursed"],
                    "paid": invoice["paid"],
                    "accrual_state": invoice["booking"]["accrual_state"],
                    "original_url": invoice["original_url"],
                    "difference_ids": invoice["difference_ids"],
                }
            )
        unbooked_items.sort(key=lambda item: (item["date"] or "9999", item["invoice_id"]))

        sets = {
            "duplicate": [item["id"] for item in differences if item["category"] == "duplicate"],
            "unreimbursed": [
                item["id"] for item in differences if item["category"] == "unreimbursed"
            ],
            "unbooked": [item["id"] for item in differences if item["category"] == "unbooked"],
            "amount_mismatch": [
                item["id"] for item in differences if item["category"] == "amount_mismatch"
            ],
            "invoice_missing": [
                item["id"] for item in differences if item["category"] == "invoice_missing"
            ],
            "ambiguous": [item["id"] for item in differences if item["category"] == "ambiguous"],
        }

        active_total = sum(int(invoice["total_cents"] or 0) for invoice in active)
        duplicate_rows = [
            invoice for invoice in excluded if invoice["duplicate"] and not invoice["void"]
        ]
        duplicate_total = sum(int(invoice["total_cents"] or 0) for invoice in duplicate_rows)
        totals = {
            "invoice_rows_period_input": invoice_counts["batches"]
            and len(
                [
                    invoice
                    for invoice in invoices
                    if invoice["direction"] == "input" and invoice["in_period"]
                ]
            ),
            "active_invoices": len(active),
            "active_total_cents": active_total,
            "active_total": money(active_total),
            "matched_invoices": sum(1 for invoice in active if invoice["matched"]),
            "unmatched_invoices": sum(1 for invoice in active if not invoice["matched"]),
            "reimbursed_invoices": sum(1 for invoice in active if invoice["reimbursed"]),
            "paid_invoices": sum(1 for invoice in active if invoice["paid"]),
            "booked_invoices": sum(1 for invoice in active if invoice["booked"]),
            "unbooked_invoices": len(unbooked_items),
            "unbooked_total_cents": unbooked_total,
            "unbooked_total": money(unbooked_total),
            "duplicate_invoices": len(duplicate_rows),
            "duplicate_total_cents": duplicate_total,
            "duplicate_total": money(duplicate_total),
            "void_invoices": sum(1 for invoice in excluded if invoice["void"]),
            "difference_count": len(differences),
            "blocking_differences": blocking,
            "risk_count": len(risks),
            "claims": len(claim_records),
            "payments": len(payments),
        }

        checks = {
            "active_plus_excluded": len(active) + len(excluded)
            == totals["invoice_rows_period_input"],
            "booked_plus_unbooked": totals["booked_invoices"] + totals["unbooked_invoices"]
            == len(active),
            "matched_plus_unmatched": totals["matched_invoices"] + totals["unmatched_invoices"]
            == len(active),
            "aging_matches_unbooked": sum(slot["amount_cents"] for slot in aging.values())
            == unbooked_total,
            "unbooked_items_match_totals": len(unbooked_items) == totals["unbooked_invoices"],
            "all_active_have_original_url": all(invoice["original_url"] for invoice in active),
            "differences_have_ids": len({item["id"] for item in differences}) == len(differences),
        }

        return {
            "mode": "read_only",
            "notice": READ_ONLY_NOTICE,
            "book": {
                "id": book["id"],
                "name": book["name"],
                "company_id": book["company_id"],
                "company_name": book.get("company_name"),
            },
            "period": period,
            "as_of": as_of,
            "rules": {
                "matching": [
                    "付款台账记录发票号：invoice_no 与发票号码或“发票代码:号码”精确匹配（忽略空白与大小写）",
                    "文件指纹：OA 报销单附件 sha256 / 审批快照 source_sha256 与发票导入文件 sha256 相同",
                    "组合匹配：对方名称一致（或说明/标题文本包含销方名称、或名称互相包含且较短名称≥4字）+ 开票日期在 ±31 天内 + 含税金额逐分相等",
                    "多票关联：同一对方、日期窗口内 2–3 张发票含税合计等于记录金额且组合唯一时建立关联",
                    "候选不唯一且金额无法唯一确定时记为 ambiguous 风险，不强行匹配、不隐藏",
                ],
                "definitions": {
                    "duplicate": "重复票号、同一发票关联多条不同 OA 报销/付款记录、同一发票形成多份已过账费用凭证",
                    "unreimbursed": "进项发票未关联任何已批准的 OA 报销、审批快照或付款台账记录",
                    "unbooked": "进项发票没有任何已过账且未红冲的费用类凭证（挂账按 来源→草稿→凭证 链路计算）",
                    "amount_mismatch": "记录金额与发票含税合计（或多票合计）、挂账凭证费用净额与发票不含税金额不一致",
                    "invoice_missing": "OA 报销/审批快照/付款台账记录未匹配到发票池中的进项发票",
                },
                "period_rule": "发票按开票日期归属期间；报销单按 payload.occurred_on 归属期间；审批快照按快照期间；付款台账按台账期间",
                "scope_rule": "OA 报销单仅取同一公司、已批准（finance_approved / handed_off）且已移交本账套或尚未移交的记录；已移交其他账套的记录不计入本账套",
                "oa_snapshot_rule": "同一 OA 事件只取最新审批版本（最大 oa_version）；同一事件的报销单与审批快照视为同一条报销，不判重复",
                "booking_rule": "挂账凭证 = sources.external_id=invoice:{批次}:{行} → 草稿 → 已过账且未红冲凭证；付款台账单据凭证按 accounting_document_vouchers(kind=generation)",
                "aging": "按基准日与开票日期的天数差分桶（0-30 / 31-60 / 61-90 / 90 天以上），仅统计未入账的有效进项发票",
                "blocking": "duplicate 与 amount_mismatch 为阻断项；其他为开放项，均列出供人工复核",
                "read_only": "只读比对，不修改发票/报销/付款/凭证状态，不自动核销、不自动过账、不自动申报",
            },
            "scope": {
                "batches": [
                    {
                        "id": batch["id"],
                        "filename": batch["filename"],
                        "sha256": batch["sha256"],
                        "row_count": batch["row_count"],
                        "direction": batch["direction"],
                        "created_at": batch["created_at"],
                    }
                    for batch in conn.execute(
                        "SELECT id, filename, sha256, row_count, direction, created_at "
                        "FROM invoice_import_batches WHERE book_id=? ORDER BY created_at, id",
                        (book_id,),
                    ).fetchall()
                ],
                "counts": {
                    "batches": invoice_counts["batches"],
                    "rows_total": invoice_counts["rows_total"],
                    "input_rows_in_period": totals["invoice_rows_period_input"],
                    "output_rows_skipped": invoice_counts["output_rows_skipped"],
                    "unknown_direction_skipped": invoice_counts["unknown_direction_skipped"],
                    "void_rows": invoice_counts["void_rows"],
                    "out_of_period_rows": invoice_counts["out_of_period_rows"],
                    "oa_events_in_period": event_counts["events_in_period"],
                    "oa_events_non_expense_skipped": event_counts["non_expense_events_skipped"],
                    "oa_events_other_book_skipped": event_counts["mapped_other_book_skipped"],
                    "oa_snapshots": len(snapshots),
                    "oa_snapshot_old_versions_skipped": snapshot_counts[
                        "snapshot_old_versions_skipped"
                    ],
                    "payment_entries": len(payments),
                },
            },
            "invoices": sorted(
                invoices,
                key=lambda item: (item["date"] or "9999", item["batch_id"], int(item["line"] or 0)),
            ),
            "excluded_invoices": sorted(
                excluded,
                key=lambda item: (item["date"] or "9999", item["batch_id"], int(item["line"] or 0)),
            ),
            "records": {
                "oa_events": sorted(
                    claim_events, key=lambda item: (item.get("date") or "", str(item["record_id"]))
                ),
                "oa_snapshots": sorted(
                    snapshots, key=lambda item: (item.get("date") or "", str(item["record_id"]))
                ),
                "payment_entries": sorted(
                    payments, key=lambda item: (item.get("date") or "", str(item["record_id"]))
                ),
            },
            "differences": {
                "items": differences,
                "sets": sets,
                "by_category": {
                    key: by_category.get(key, 0)
                    for key in (
                        "duplicate",
                        "unreimbursed",
                        "unbooked",
                        "amount_mismatch",
                        "invoice_missing",
                        "ambiguous",
                    )
                },
                "blocking_count": blocking,
            },
            "risks": risks,
            "month_end_unbooked": {
                "items": unbooked_items,
                "count": len(unbooked_items),
                "total_cents": unbooked_total,
                "total": money(unbooked_total),
            },
            "aging": {"buckets": aging, "labels": AGING_LABELS},
            "totals": totals,
            "checks": checks,
        }
