"""Live period-end evidence nested in the existing eight close checks."""

from ..accounting.domain import AccountingError
from ..documents.month_end import reviewer_active
from ..periodic.authority import closing_stage, current_receipts
from ..periodic.balances import pl_balances
from ..tax.workpaper import TaxWorkpaperService


def tax_evidence(conn, book, db):
    row = conn.execute(
        "SELECT * FROM tax_workpapers WHERE book_id=? AND period=? ORDER BY version DESC LIMIT 1",
        (book["id"], book["period"]),
    ).fetchone()
    if not row:
        return None
    pending = []
    if (
        row["status"] != "reviewed"
        or row["reviewed_by"] == row["created_by"]
        or not reviewer_active(conn, book, row["reviewed_by"])
    ):
        pending.append("税务底稿待独立复核或复核授权已变化，请税务会计重新办理")
    else:
        try:
            TaxWorkpaperService(db).assert_current(conn, book, row)
        except AccountingError as error:
            if error.status != 409:
                raise
            pending.append("税务底稿来源变化，请重新生成并独立复核")
    return {
        **{
            key: row[key]
            for key in ("id", "version", "source_digest", "variance_cents", "reviewed_by", "status")
        },
        "pending": pending,
    }


def income_balances(trial, splits=()):
    accounts = {r["account_id"]: r for r in trial["rows"] if "account_id" in r}
    details = []
    covered = set()
    for item in splits:
        if item["category"] not in ("income", "expense"):
            continue
        row = accounts.get(item["account_id"])
        if not row:
            raise AccountingError("损益科目不在本期试算表，请核对科目版本", 409)
        covered.add(item["account_id"])
        details.append(
            dict(
                code=row["code"],
                name=row["name"],
                aux=item["aux"],
                difference_cents=item["balance"],
            )
        )
    return details + [
        dict(code=row["code"], name=row["name"], difference_cents=int(row["closing_cents"]))
        for row in trial["rows"]
        if row.get("account_id") not in covered
        and row["is_leaf"]
        and row["category"] in ("income", "expense")
        and row["closing_cents"]
    ]


def label_dimensions(conn, book, balances):
    ids = sorted(
        {v for item in balances for v in item.get("aux", {}).values() if isinstance(v, str)}
    )
    labels = {}
    for offset in range(0, len(ids), 400):
        batch = ids[offset : offset + 400]
        rows = conn.execute(
            "SELECT id,code,name FROM company_master_entities WHERE firm_id=? AND company_id=? AND id IN ("
            + ",".join("?" * len(batch))
            + ")",
            (book["firm_id"], book["company_id"], *batch),
        )
        labels.update({row["id"]: f"{row['code']} {row['name']}" for row in rows})
    for item in balances:
        if item.get("aux"):
            item["aux_label"] = " / ".join(
                labels.get(v, v) for _, v in sorted(item["aux"].items()) if isinstance(v, str)
            )


def review_queue(conn, b):
    # Never infer posting from approval, export, or an external file receipt.
    rows = conn.execute(
        "SELECT q.*,COUNT(*) OVER() AS total FROM ("
        "SELECT s.external_id AS reference,d.id,d.version,s.amount_cents,d.status,'draft' AS kind "
        "FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id "
        "WHERE d.book_id=? AND (d.status NOT IN ('approved','exported') OR NOT EXISTS ("
        "SELECT 1 FROM vouchers v WHERE v.book_id=d.book_id AND v.source_id=d.id "
        "AND v.source_kind='draft' AND v.status='posted')) UNION ALL "
        "SELECT d.document_no,d.id,d.version,d.total_amount_cents,d.status,'document' "
        "FROM accounting_documents d WHERE d.book_id=? AND d.status NOT IN ('cancelled','reversed') "
        "AND NOT EXISTS (SELECT 1 FROM accounting_document_vouchers g JOIN vouchers v "
        "ON v.id=g.voucher_id AND v.book_id=g.book_id AND v.status='posted' "
        "WHERE g.document_id=d.id AND g.book_id=d.book_id AND g.kind='generation')"
        ") q ORDER BY q.reference,q.id LIMIT 20",
        (b, b),
    ).fetchall()
    total = int(rows[0]["total"]) if rows else 0
    items = [
        {key: r[key] for key in ("reference", "id", "version", "amount_cents", "status", "kind")}
        for r in rows
    ]
    return {
        "total": total,
        "items": items,
        "reason": f"{total} 项业务单据或凭证尚未完成复核和记账，请先核对凭证管理清单",
    }


def posting_check(conn, book):
    from ..documents.month_end import month_check
    from ..fsc.sheet_close import sheet_check

    periodic = conn.execute(
        "SELECT COUNT(*) FROM periodic_drafts d JOIN periodic_runs r ON r.id=d.run_id "
        "WHERE d.book_id=? AND d.period=? AND r.status<>'void' AND (d.status<>'posted' OR "
        "NOT EXISTS (SELECT 1 FROM vouchers v WHERE v.id=d.posted_voucher_id AND v.book_id=d.book_id "
        "AND v.status='posted' AND v.periodic_review_id=d.id))",
        (book["id"], book["period"]),
    ).fetchone()[0]
    manual = conn.execute(
        "SELECT COUNT(*) FROM manual_review_requests m WHERE m.book_id=? "
        "AND NOT EXISTS(SELECT 1 FROM manual_review_withdrawals w WHERE w.request_id=m.id) "
        "AND NOT EXISTS(SELECT 1 FROM vouchers v WHERE v.review_request_id=m.id AND v.book_id=m.book_id AND v.status='posted')",
        (book["id"],),
    ).fetchone()[0]
    month = month_check(conn, book)
    sheets = sheet_check(conn, book)
    if sheets:
        month = month or {"status": "pass", "detail": {"pending": [], "total": 0}}
        month["detail"]["industry_sheet"] = sheets
        if sheets["total"]:
            month["status"] = "blocked"
            month["detail"]["pending"].extend(sheets["pending"])
            month["detail"]["total"] += sheets["total"]
    return periodic, manual, review_queue(conn, book["id"]), month


def require_posted_sources(conn, book):
    """Recheck even historical locks made before posting completeness was required."""
    periodic, manual, queue, month = posting_check(conn, book)
    if queue["total"]:
        raise AccountingError(queue["reason"], 409)
    if periodic or manual:
        raise AccountingError(f"仍有 {periodic} 张期末凭证、{manual} 张手工凭证未记账", 409)
    if month and month["status"] == "blocked":
        raise AccountingError("月末资料未完成：" + "、".join(month["detail"]["pending"][:3]), 409)


def period_end(conn, book, trial, db, plan):
    tax = tax_evidence(conn, book, db)
    if not plan["configured"] and not tax:
        return None
    pending = []
    result = {"basis": plan["basis"], "mode": plan["mode"], "tax": tax, "pending": pending}
    if plan["configured"]:
        splits = pl_balances(conn, book, include_closing=True) if plan["mode"] == "internal" else []
        stage = closing_stage(conn, book, plan, splits=splits)
        result["stage"] = stage
        if plan["problem"]:
            pending.append(plan["problem"])
        if plan["external"]:
            # The internal lock freezes handoff only. Receipt correspondence
            # does not attest to posting or to the external period lock.
            result["receipts"] = current_receipts(conn, book, plan)
            if not result["receipts"]:
                pending.append("请复核会计登记本期及当前政策版本的外部结转回执")
            if stage == "内部结转待核对":
                pending.append("存在内部结转，请主管核对主账与结转方式，防止重复记账")
        elif plan["mode"] == "internal":
            balances = income_balances(trial, splits)
            label_dimensions(conn, book, balances)
            result["balances"] = balances
            if balances:
                pending.append("损益科目仍有余额，请核算会计核对明细并完成结转")
    if tax:
        pending.extend(tax["pending"])
    return result
