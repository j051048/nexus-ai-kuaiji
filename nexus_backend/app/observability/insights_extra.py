"""Phase 2/3 read-only drill-downs for the firm insights dashboard."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..reports.service import ReportService
from .insights import FirmInsightsService


def _json(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _missing_amounts(balance, profit, cash):
    # Preserve absent fields from older snapshots separately from actual zeros.
    fields = {
        "assets_cents": balance.get("assets"),
        "liabilities_cents": balance.get("liabilities"),
        "equity_cents": balance.get("equity"),
        "revenue_cents": profit.get("revenue_cents"),
        "expenses_cents": profit.get("expense_cents"),
        "profit_cents": profit.get("profit_cents"),
        "cash_closing_cents": cash.get("closing_cash_cents"),
    }
    missing = [key for key, value in fields.items() if type(value) is not int]
    if not isinstance(balance.get("items"), list):
        missing.extend(("receivables_cents", "payables_cents"))
    return missing


def _period(value: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 7
        or value[4] != "-"
        or not value[:4].isdigit()
        or not value[5:].isdigit()
        or not 1 <= int(value[5:]) <= 12
    ):
        raise AccountingError("期间格式应为 YYYY-MM", 422)
    return value


def _previous_period(period: str) -> str:
    year, month = int(period[:4]), int(period[5:7])
    month -= 1
    if month == 0:
        year, month = year - 1, 12
    return f"{year:04d}-{month:02d}"


class FirmInsightsExtraService:
    def __init__(self, db, access=None):
        self.db = db
        self.access = access or AccessControl()

    @staticmethod
    def _latest(conn, firm_id: str, book_id: str, period: str):
        row = conn.execute(
            "SELECT rr.version,rr.status,rr.mode,rr.policy_version,rr.policy_approver,rr.standard_kind,rr.content_json,b.purpose FROM report_runs rr "
            "JOIN books b ON b.id=rr.book_id WHERE b.firm_id=? AND rr.book_id=? "
            "AND rr.period=? AND rr.status IN ('reviewed','published') "
            "ORDER BY rr.version DESC LIMIT 1",
            (firm_id, book_id, period),
        ).fetchone()
        if (
            not row
            or row["purpose"] != "formal"
            or ReportService.effective_mode(row)[0] != "formal"
        ):
            return None
        return {
            "standard_kind": row["standard_kind"],
            "version": row["version"],
            "status": row["status"],
            "content": _json(row["content_json"]),
        }

    def company(self, actor, book_id: str):
        with self.db.transaction(actor=actor) as conn:
            self.access.require_manager(conn, actor)
            book = conn.execute(
                "SELECT b.id,b.company_id,b.period,c.name AS company_name FROM books b "
                "JOIN companies c ON c.id=b.company_id WHERE b.id=? AND b.firm_id=?",
                (book_id, actor.firm_id),
            ).fetchone()
            if not book:
                raise AccountingError("账套不存在或不在当前事务所", 404)
            report = self._latest(conn, actor.firm_id, book["id"], book["period"])
            aging_rows = conn.execute(
                "SELECT si.id,si.amount_cents,si.created_at,si.counterparty_original,"
                "COALESCE((SELECT SUM(a.amount_cents) FROM settlement_allocations a "
                "LEFT JOIN settlement_reversals r ON r.allocation_id=a.id "
                "WHERE a.item_id=si.id AND r.id IS NULL),0) AS applied "
                "FROM settlement_items si WHERE si.book_id=? AND si.clearing_account IN ('1122','1221')",
                (book_id,),
            ).fetchall()
            history_books = conn.execute(
                "SELECT b.id,b.period FROM ledger_periods anchor "
                "JOIN ledger_periods lp ON lp.ledger_id=anchor.ledger_id "
                "AND lp.firm_id=anchor.firm_id AND lp.company_id=anchor.company_id "
                "JOIN books b ON b.id=lp.book_id AND b.period=lp.period "
                "AND b.company_id=lp.company_id AND b.firm_id=lp.firm_id "
                "WHERE anchor.book_id=? AND anchor.firm_id=? AND anchor.company_id=? "
                "AND anchor.period=? AND lp.period<=anchor.period "
                "ORDER BY b.period DESC LIMIT 6",
                (book_id, actor.firm_id, book["company_id"], book["period"]),
            ).fetchall() or [book]
            history = []
            for row in reversed(history_books):
                entry = self._latest(conn, actor.firm_id, row["id"], row["period"])
                if entry and report and entry["standard_kind"] != report["standard_kind"]:
                    entry = None
                profit = _json(entry["content"].get("profit_statement")) if entry else {}
                history.append(
                    {
                        "period": row["period"],
                        "known": bool(entry),
                        "revenue_cents": _int(profit.get("revenue_cents")),
                        "profit_cents": _int(profit.get("profit_cents")),
                    }
                )

        content = report["content"] if report else {}
        balance = _json(content.get("balance_sheet"))
        profit = _json(content.get("profit_statement"))
        cash = _json(content.get("cash_flow"))
        checks = _json(content.get("checks"))
        items = balance.get("items") if isinstance(balance.get("items"), list) else []
        profit_items = profit.get("items") if isinstance(profit.get("items"), list) else []
        buckets = {"0-30": 0, "31-60": 0, "61-90": 0, "90+": 0}
        aging_items = []
        for row in aging_rows:
            open_cents = max(0, _int(row["amount_cents"]) - _int(row["applied"]))
            if not open_cents:
                continue
            try:
                age = (date.today() - date.fromisoformat(str(row["created_at"])[:10])).days
            except ValueError:
                age = 0
            bucket = "90+" if age > 90 else "61-90" if age > 60 else "31-60" if age > 30 else "0-30"
            buckets[bucket] += open_cents
            aging_items.append(
                {
                    "counterparty": row["counterparty_original"],
                    "amount_cents": open_cents,
                    "age_days": age,
                    "bucket": bucket,
                }
            )
        return {
            "book_id": book["id"],
            "company_id": book["company_id"],
            "company_name": book["company_name"],
            "period": book["period"],
            "known": bool(report),
            "report_status": report["status"] if report else "missing",
            "report_version": report["version"] if report else None,
            "balance": {
                "assets_cents": _int(balance.get("assets")),
                "liabilities_cents": _int(balance.get("liabilities")),
                "equity_cents": _int(balance.get("equity")),
                "unclosed_profit_cents": _int(balance.get("unclosed_profit")),
                "items": items,
            },
            "profit": {
                "revenue_cents": _int(profit.get("revenue_cents")),
                "expenses_cents": _int(profit.get("expense_cents")),
                "profit_cents": _int(profit.get("profit_cents")),
                "items": profit_items,
            },
            "cash": {
                "closing_cash_cents": _int(cash.get("closing_cash_cents")),
                "opening_cash_cents": _int(cash.get("opening_cash_cents")),
                "net_change_cents": _int(cash.get("net_change_cents")),
                "unclassified_cents": _int(
                    checks.get("unclassified_cash_cents", cash.get("unclassified_cents"))
                ),
            },
            "working_capital": {
                "receivables_cents": sum(
                    _int(item.get("amount_cents"))
                    for item in items
                    if str(item.get("code", "")).startswith(("1122", "1221"))
                ),
                "payables_cents": sum(
                    _int(item.get("amount_cents"))
                    for item in items
                    if str(item.get("code", "")).startswith(("2202", "2241"))
                ),
            },
            "aging": {"known": bool(aging_rows), "buckets": buckets, "items": aging_items},
            "history": history,
        }

    def _check_export_source(self, conn, actor, book_id, report):
        # A reviewed snapshot can become obsolete without changing its status.
        book = self.access.book(conn, actor, book_id, "export")
        service = ReportService(self.db)
        source = service._current_in_transaction(conn, actor, report["id"])
        if (
            source["book_id"] != book_id
            or source["status"] != report["status"]
            or source["version"] != report["version"]
        ):
            raise AccountingError("报表版本已变化，请刷新后再导出", 409)
        if service._lineage_reasons(conn, book):
            raise AccountingError("演练或合成数据不能导出", 409)

    def comparison(
        self, actor, period: str, *, company_id: str | None = None, export: bool = False
    ):
        period = _period(period)
        previous_period = _previous_period(period)
        with self.db.transaction(actor=actor) as conn:
            self.access.require_manager(conn, actor)
            # ledger_periods is unique by book and by (ledger_id, period).
            # Never infer a predecessor from a company name or report version.
            books = conn.execute(
                "SELECT b.id,b.name AS book_name,b.purpose,b.company_id,c.name AS company_name,"
                "lp.ledger_id,prev.id AS previous_id FROM books b "
                "JOIN companies c ON c.id=b.company_id "
                "LEFT JOIN ledger_periods lp ON lp.book_id=b.id AND lp.period=b.period "
                "AND lp.company_id=b.company_id AND lp.firm_id=b.firm_id "
                "LEFT JOIN ledger_periods prior ON prior.ledger_id=lp.ledger_id "
                "AND prior.firm_id=b.firm_id AND prior.company_id=b.company_id AND prior.period=? "
                "LEFT JOIN books prev ON prev.id=prior.book_id AND prev.period=prior.period "
                "AND prev.company_id=b.company_id AND prev.firm_id=b.firm_id AND prev.purpose=b.purpose "
                "WHERE b.firm_id=? AND b.period=? "
                + ("AND b.company_id=? " if company_id is not None else "")
                + "ORDER BY c.name,b.id",
                (previous_period, actor.firm_id, period)
                + ((company_id,) if company_id is not None else ()),
            ).fetchall()
            if company_id is not None and not books:
                raise AccountingError("本期没有可查看的账套", 404)
            current = FirmInsightsService._latest_reports(conn, actor.firm_id, period)
            prior = FirmInsightsService._latest_reports(conn, actor.firm_id, previous_period)
            rows = []
            for book in books:
                report = current.get(book["id"])
                if book["purpose"] != "formal" or (report and report["effective_mode"] != "formal"):
                    report = None
                content = report["content"] if report else {}
                balance = _json(content.get("balance_sheet"))
                profit = _json(content.get("profit_statement"))
                cash = _json(content.get("cash_flow"))
                items = balance.get("items") if isinstance(balance.get("items"), list) else []
                previous_report = prior.get(book["previous_id"])
                previous_content = previous_report["content"] if previous_report else {}
                previous_profit = _json(previous_content.get("profit_statement"))
                reason = ""
                if book["purpose"] != "formal":
                    reason = "演练账套"
                elif not report:
                    reason = "本期无已复核正式报表"
                elif not book["ledger_id"] or not book["previous_id"]:
                    reason = "未关联同一账套的上期"
                elif not previous_report or previous_report["effective_mode"] != "formal":
                    reason = "上期无已复核正式报表"
                elif (
                    report["standard_kind"] == "unassessed"
                    or report["standard_kind"] != previous_report["standard_kind"]
                ):
                    reason = "两期会计准则未核定或不同"
                elif any(
                    type(doc.get(key)) is not int
                    for doc in (profit, previous_profit)
                    for key in ("revenue_cents", "profit_cents")
                ):
                    reason = "两期收入或利润缺失"
                previous_known = not reason
                if export:
                    if report:
                        self._check_export_source(conn, actor, book["id"], report)
                    else:
                        self.access.book(conn, actor, book["id"], "export")
                    if previous_known:
                        self._check_export_source(conn, actor, book["previous_id"], previous_report)
                rows.append(
                    {
                        "book_id": book["id"],
                        "book_name": book["book_name"],
                        "company_id": book["company_id"],
                        "company_name": book["company_name"],
                        "known": bool(report),
                        "report_status": report["status"] if report else "missing",
                        "missing_fields": _missing_amounts(balance, profit, cash),
                        "comparison_reason": reason,
                        "report_id": report["id"] if report else None,
                        "previous_report_id": previous_report["id"] if previous_known else None,
                        "report_version": report["version"] if report else None,
                        "previous_version": previous_report["version"] if previous_known else None,
                        "previous_book_id": book["previous_id"] if previous_known else None,
                        "previous_known": previous_known,
                        "previous_revenue_cents": _int(previous_profit.get("revenue_cents"))
                        if previous_known
                        else None,
                        "previous_profit_cents": _int(previous_profit.get("profit_cents"))
                        if previous_known
                        else None,
                        "revenue_delta_cents": _int(profit.get("revenue_cents"))
                        - _int(previous_profit.get("revenue_cents"))
                        if previous_known and report
                        else None,
                        "profit_delta_cents": _int(profit.get("profit_cents"))
                        - _int(previous_profit.get("profit_cents"))
                        if previous_known and report
                        else None,
                        "assets_cents": _int(balance.get("assets")),
                        "liabilities_cents": _int(balance.get("liabilities")),
                        "equity_cents": _int(balance.get("equity")),
                        "revenue_cents": _int(profit.get("revenue_cents")),
                        "expenses_cents": _int(profit.get("expense_cents")),
                        "profit_cents": _int(profit.get("profit_cents")),
                        "cash_closing_cents": _int(cash.get("closing_cash_cents")),
                        "receivables_cents": sum(
                            _int(item.get("amount_cents"))
                            for item in items
                            if str(item.get("code", "")).startswith(("1122", "1221"))
                        ),
                        "payables_cents": sum(
                            _int(item.get("amount_cents"))
                            for item in items
                            if str(item.get("code", "")).startswith(("2202", "2241"))
                        ),
                    }
                )
        return {"period": period, "compare_period": previous_period, "rows": rows}

    def timeline(self, actor, period: str):
        period = _period(period)
        with self.db.transaction(actor=actor) as conn:
            self.access.require_manager(conn, actor)
            rows = conn.execute(
                "SELECT b.id AS book_id,b.period,b.company_id,c.name AS company_name,"
                "COALESCE((SELECT lead_user_id FROM service_plan_versions sp WHERE sp.book_id=b.id "
                "ORDER BY sp.version DESC LIMIT 1),NULL) AS lead_user_id,"
                "COALESCE((SELECT due_on FROM service_plan_versions sp WHERE sp.book_id=b.id "
                "ORDER BY sp.version DESC LIMIT 1),NULL) AS due_on "
                "FROM books b JOIN companies c ON c.id=b.company_id "
                "WHERE b.firm_id=? AND b.period=? ORDER BY c.name,b.id",
                (actor.firm_id, period),
            ).fetchall()
        return {"period": period, "rows": [dict(row) for row in rows]}
