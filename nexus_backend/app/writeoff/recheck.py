"""Bank imports produce evidence only. Re-evaluate the two sides of the affected keys.

The import transaction must mark ambiguities before a person can pick a false
unique candidate. The continuation re-reads current evidence, e.g. when another
file was registered before the worker ran. It never posts or writes off funds.
"""

import json
from collections import defaultdict

from ..accounting.domain import AccountingError
from ..accounting.service import now
from ..automation.followups import enqueue


def _import_version(row):
    return f"{row['file_sha256']}:{row['template_version']}"


def schedule_import(conn, actor, book, row, correction=None):
    version = _import_version(row)
    if correction:
        version += ":" + correction
    enqueue(conn, actor, book, "bank_import", row["id"], version)


def _mapped(conn, actor, book, source_id, version, db):
    from ..connectors.service import ConnectorService

    row = conn.execute(
        "SELECT * FROM connector_imports WHERE id=? AND firm_id=? AND company_id=? AND book_id=? "
        "AND state IN ('completed','partial') AND channel IN ('bank_receipt','bank_statement')",
        (source_id, actor.firm_id, book["company_id"], book["id"]),
    ).fetchone()
    if not row:
        raise AccountingError("银行导入批次不可用", 409)
    channel = row["channel"]
    service = ConnectorService(db)
    service._require_import(conn, actor, book["company_id"], book["id"], channel)
    if reason := service._preview_only(book, channel):
        raise AccountingError(reason, 403)
    base = _import_version(row)
    if version == base:
        clause = "AND e.id IS NULL"
        params = ()
    elif version.startswith(base + ":"):
        clause = "AND e.resolution_code='corrected' AND r.id=?"
        params = (version[len(base) + 1 :],)
    else:
        raise AccountingError("银行文件或模板版本已变更", 409)
    # Same key is account + serial; a corresponding receipt from any other
    # book must not even enter the suggestion scope. A corrected row has its
    # own continuation, including when the first task has not yet run.
    records = conn.execute(
        "SELECT r.record_json, m.receipt_record_id, m.status FROM connector_records r "
        "LEFT JOIN connector_errors e ON e.import_id=r.first_import_id AND e.row_id=r.first_row_id "
        "LEFT JOIN connector_bank_matches m ON m.receipt_external_key=r.external_key "
        "AND m.book_id=? AND m.firm_id=r.firm_id AND m.company_id=r.company_id "
        "WHERE r.firm_id=? AND r.company_id=? AND r.first_import_id=? AND r.channel=? "
        + clause
        + " ORDER BY r.id",
        (book["id"], actor.firm_id, book["company_id"], source_id, channel, *params),
    ).fetchall()
    if not records:
        raise AccountingError("银行批次没有对应的已登记行", 409)
    receipt_ids = [r["receipt_record_id"] for r in records if r["receipt_record_id"]]
    matched = sum(r["status"] == "matched" for r in records)
    flagged = sum(
        not r["receipt_record_id"] and "代付" in json.loads(r["record_json"]).get("summary", "")
        for r in records
    )
    return dict(
        total=len(records),
        matched=matched,
        manual=len(receipt_ids) - matched + flagged,
        waiting=len(records) - len(receipt_ids) - flagged,
        receipt_ids=receipt_ids,
    )


def proxy_hint(row):
    """A text hint is sufficient to stop a suggestion, never to approve a proxy."""
    return any("代付" in row[key] for key in ("purpose", "summary"))


def _key(row):
    return tuple(row[k] for k in ("bank", "our_account", "trade_date", "direction", "amount_cents"))


def _scope(conn, book, source_id, receipt_file):
    table = "writeoff_receipts" if receipt_file else "writeoff_statement_meta"
    scope = (
        "WITH affected AS (SELECT DISTINCT bank,our_account,trade_date,direction,amount_cents "
        f"FROM {table} WHERE book_id=? AND source_file_id=?) "
    )
    keys = "JOIN affected USING(bank,our_account,trade_date,direction,amount_cents) "
    params = (book["id"], source_id, book["id"])
    receipts = conn.execute(
        scope
        + "SELECT r.* FROM writeoff_receipts r "
        + keys
        + "WHERE r.book_id=? AND r.state IN ('unmatched','ambiguous') ORDER BY r.source_row, r.id",
        params,
    ).fetchall()
    lines = conn.execute(
        scope
        + "SELECT m.* FROM writeoff_statement_meta m "
        + keys
        + "JOIN bank_statement_lines l ON l.id=m.line_id AND l.book_id=m.book_id "
        "AND l.line_date=m.trade_date AND l.amount_cents=m.signed_cents "
        "WHERE m.book_id=? AND l.status='unmatched' AND l.matched_voucher_line_id IS NULL "
        "ORDER BY m.source_row, m.line_id",
        params,
    ).fetchall()
    return receipts, lines


def check_intake(service, conn, actor, book, source_id, kind, at):
    """Resolve collisions in either direction, including a late second receipt."""
    receipt_file = kind == "bank_receipt"
    receipts, lines = _scope(conn, book, source_id, receipt_file)
    by_key = defaultdict(list)
    for r in receipts:
        by_key[_key(r)].append(r)
    for_receipt = defaultdict(list)
    for_line = defaultdict(list)
    for line in lines:
        for r in by_key[_key(line)]:
            if service._pair_problem(r, {"amount_cents": line["signed_cents"]}, line):
                continue
            if not (
                line["counterparty_name"] or line["counterparty_account"] or line["receipt_ref"]
            ):
                continue
            for_receipt[r["id"]].append(line)
            for_line[line["line_id"]].append(r)

    new = []
    ambiguous = set()

    def record_issue(target, kind, key, title, detail):
        reference = target["source_file_id"]
        exc_id, pool_id, created = service._ensure_exception(
            conn,
            actor,
            book,
            kind=kind,
            dedup_key=f"writeoff:{kind}:{key}",
            title=title,
            category="other",
            source_id=reference,
            source_ref=target["external_key"],
            detail=dict(
                detail, file_id=reference, row=target["source_row"], trigger_file_id=source_id
            ),
            at=at,
        )
        if created:
            new.append(dict(exception_id=exc_id, pool_item_id=pool_id))

    def mark(target, candidates, receipt):
        if len(candidates) < 2 or not (
            target["source_file_id"] == source_id
            or any(x["source_file_id"] == source_id for x in candidates)
        ):
            return
        if receipt:
            kind = "ambiguous_receipt"
            key = target["id"]
            title = f"回单 {target['receipt_no']} 存在 {len(candidates)} 条同名同额候选流水"
            detail = dict(
                receipt_id=key,
                candidates=[
                    dict(
                        line_id=m["line_id"],
                        line_date=m["trade_date"],
                        amount_cents=m["signed_cents"],
                    )
                    for m in candidates
                ],
            )
            ambiguous.add(key)
        else:
            kind = "ambiguous_statement"
            key = target["line_id"]
            title = f"流水 {target['serial_no']} 与 {len(candidates)} 张回单同名同额"
            detail = dict(line_id=key, receipt_ids=[r["id"] for r in candidates])
            ambiguous.update(detail["receipt_ids"])
        record_issue(target, kind, key, title, detail)

    for r in receipts:
        mark(r, for_receipt[r["id"]], True)
    for line in lines:
        mark(line, for_line[line["line_id"]], False)
    for rid in ambiguous:
        conn.execute(
            "UPDATE writeoff_receipts SET state='ambiguous' WHERE book_id=? AND id=? AND state='unmatched'",
            (book["id"], rid),
        )

    total = manual = matched = 0
    first = None
    for origin in receipts if receipt_file else lines:
        if origin["source_file_id"] != source_id:
            continue
        total += 1
        options = for_receipt[origin["id"]] if receipt_file else for_line[origin["line_id"]]
        r = origin if receipt_file else (options[0] if len(options) == 1 else None)
        if r and not first:
            first = r["id"]
        if len(options) > 1 or (r and (r["state"] == "ambiguous" or r["id"] in ambiguous)):
            manual += 1
            continue
        line = origin if not receipt_file else (options[0] if options else None)
        if line and not (line["counterparty_name"] and line["counterparty_account"]):
            record_issue(
                line,
                "incomplete_statement",
                line["line_id"],
                f"流水 {line['serial_no']} 缺少对方户名或账号，请核对原件",
                {"line_id": line["line_id"]},
            )
            manual += 1
        elif r and (proxy_hint(r) or (line and proxy_hint(line))):
            record_issue(
                r,
                "proxy_review",
                r["id"],
                f"回单 {r['receipt_no']} 标注代付，请核实代付依据",
                {"receipt_id": r["id"], "line_id": line["line_id"] if line else None},
            )
            manual += 1
        elif options:
            matched += 1
    return new, dict(
        total=total,
        matched=matched,
        manual=manual,
        waiting=total - manual - matched,
        receipt_id=first,
    )


def process_bank(conn, actor, book, kind, source_id, version, db):
    from .intake import _may_register
    from .service import WriteoffService

    service = WriteoffService(db)
    service._require_open_period(conn, book)
    if kind == "bank_import":
        return _mapped(conn, actor, book, source_id, version, db)
    file = conn.execute(
        "SELECT * FROM writeoff_bank_files WHERE id=? AND firm_id=? AND company_id=? AND book_id=?",
        (source_id, actor.firm_id, book["company_id"], book["id"]),
    ).fetchone()
    if kind != "bank_intake" or not file or file["sha256"] != version:
        raise AccountingError("银行登记来源或版本已变化", 409)
    if not _may_register(conn, actor, book) or (
        file["kind"] == "bank_statement" and not book["permissions"]["review"]
    ):
        raise AccountingError("当前岗位不能登记银行资料", 403)
    _, result = check_intake(service, conn, actor, book, source_id, file["kind"], now())
    return result
