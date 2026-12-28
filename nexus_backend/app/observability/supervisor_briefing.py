"""Scoped report projection. Never fetch the manager's company population or history."""

from ..reports.service import ReportService
from .insights_extra import _missing_amounts
from .insights import FirmInsightsService, _json


def supervisor_summary(conn, actor, period, today, matrix, books):
    ids = [r["book_id"] for r in matrix]
    reports = FirmInsightsService._latest_reports(conn, actor.firm_id, period, ids)
    # 正式账锁期与资料关期独立，不能从报表发布或签收状态推断。
    locked = (
        {
            row["book_id"]
            for row in conn.execute(
                "SELECT book_id FROM internal_period_locks WHERE firm_id=? AND period=? "
                "AND book_id IN (" + ",".join("?" for _ in ids) + ")",
                (actor.firm_id, period, *ids),
            )
        }
        if ids
        else set()
    )
    exceptions = {
        r["book_id"]: r["n"]
        for r in conn.execute(
            "SELECT book_id,COUNT(*) AS n FROM case_tasks WHERE firm_id=? "
            "AND state IN ('open','awaiting_info','response_submitted','in_review') "
            "AND book_id IN (" + ",".join("?" for _ in ids) + ") GROUP BY book_id",
            (actor.firm_id, *ids),
        )
    }
    rows, standards = [], set()
    for line in matrix:
        bid = line["book_id"]
        line["internal_locked"] = bid in locked
        line["open_cases"] = exceptions.get(bid, 0)
        report = reports.get(bid)
        line["has_report"] = bool(
            report
            and report["effective_mode"] == "formal"
            and not ReportService._lineage_reasons(conn, books[bid])
        )
        if not line["has_report"]:
            continue
        standards.add(report["standard_kind"])
        content = report["content"]
        profit = _json(content.get("profit_statement"))
        cash = _json(content.get("cash_flow"))
        rows.append(
            {
                "book_id": bid,
                "book_name": line["book_name"],
                "company_id": line["company_id"],
                "company_name": line["company_name"],
                "known": True,
                "report_id": report["id"],
                "report_version": report["version"],
                "report_status": report["status"],
                "revenue_cents": profit.get("revenue_cents"),
                "expenses_cents": profit.get("expense_cents"),
                "profit_cents": profit.get("profit_cents"),
                "cash_closing_cents": cash.get("closing_cash_cents"),
                "missing_fields": _missing_amounts({}, profit, cash),
            }
        )
    comparable = bool(rows) and len(standards) == 1 and "unassessed" not in standards
    totals = {}
    for field in ("revenue_cents", "expenses_cents", "profit_cents", "cash_closing_cents"):
        values = [row[field] for row in rows]
        totals[field] = sum(values) if comparable and all(type(x) is int for x in values) else None
    return {
        "period": period,
        "generated_on": today,
        "close_matrix": matrix,
        "rows": rows,
        "financial": {
            **totals,
            "known_books": len(rows),
            "missing_books": len(matrix) - len(rows),
            "totals_comparable": comparable,
            "mixed_standards": len(standards) > 1,
            "complete": len(rows) == len(matrix),
        },
        "kpis": {
            "companies": len({r["company_id"] for r in matrix}),
            "books": len(matrix),
            "closed": sum(r["steps"]["close"]["status"] == "done" for r in matrix),
            "overdue": sum(r["overdue"] for r in matrix),
            "materials_pending": sum(r["materials_pending"] for r in matrix),
            "review_pending": sum(r["review_pending"] for r in matrix),
            "exceptions": sum(exceptions.values()),
        },
    }
