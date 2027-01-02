"""集团财务快报。按月重查授权和已记账金额，投屏仅返回汇总。"""

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime
import json
import re
from zoneinfo import ZoneInfo

from ..accounting.access import FIRM_MANAGERS
from ..accounting.domain import AccountingError
from ..accounting.supervision import supervised_books
from ..fsc.external_gate import external_completion_gate
from ..operations.role_measurement import role_measurement
from ..reports.consolidation import ConsolidationService
from ..reports.intercompany import months, reconcile
from ..reports.service import ReportService
from ..workspace.desks import require_desk


def _end(period):
    return date.fromisoformat(period + "-01").replace(
        day=monthrange(*map(int, period.split("-")))[1]
    )


def _cutoff(period, through, today):
    if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", period):
        raise AccountingError("请选择有效月份", 422)
    if through is None:
        return min(_end(period), today) if period <= today.isoformat()[:7] else None
    try:
        selected = date.fromisoformat(through)
    except ValueError as exc:
        raise AccountingError("请核实截止日期", 422) from exc
    if through != selected.isoformat() or through[:7] != period or selected > today:
        raise AccountingError("截止日期须在所选月份内，且不能晚于今天", 422)
    return selected


def movement(current, base):
    """Only identical sets of (company, long-lived ledger, standard) may be compared."""
    if not current or not base or current.keys() != base.keys():
        return None
    change = defaultdict(int)
    for key, value in current.items():
        change[key[0]] += value - base[key]
    ranked = sorted(change.items(), key=lambda x: (-abs(x[1]), x[0]))
    return dict(
        delta_cents=sum(change.values()),
        base_cents=sum(base.values()),
        top=[dict(company_id=k, cents=v) for k, v in ranked[:3]],
        other_cents=sum(v for _, v in ranked[3:]),
    )


def _total(rows):
    if not rows or any(r is None for r in rows):
        return None
    return {k: sum(r[k] for r in rows) for k in ("cash_cents", "revenue_cents", "profit_cents")}


def _work(conn, firm, books):
    items = [
        dict(company_id=cid, books=[dict(book_id=b["id"]) for b in rows])
        for cid, rows in books.items()
        if rows
    ]
    if not items:
        return 0, 0
    total = role_measurement(conn, firm, items)["total"]
    return sum(1 for r in items if r["role_measurement"]["total"]["sample_books"]), total[
        "sample_books"
    ]


class GroupSnapshot:
    def __init__(self, db):
        self.reports = ReportService(db)
        self.access = self.reports.accounting.access
        self.group = ConsolidationService(db)

    def _books(self, conn, actor, period, manager):
        if manager:
            scope = {
                r["id"]: r["name"]
                for r in conn.execute(
                    "SELECT c.id,c.name FROM companies c JOIN firm_clients fc ON fc.company_id=c.id "
                    "WHERE fc.firm_id=? AND fc.status='active' AND c.status='active' ORDER BY c.name,c.id",
                    (actor.firm_id,),
                )
            }
        else:
            allowed = supervised_books(conn, actor, self.access, period)
            scope = {}
            if not allowed:
                return scope, {}
        rows = conn.execute(
            "SELECT b.id,b.firm_id,b.company_id,b.period,b.purpose,b.name AS book_name,c.name AS company_name,lp.ledger_id,"
            "EXISTS(SELECT 1 FROM internal_period_locks l WHERE l.firm_id=b.firm_id "
            "AND l.book_id=b.id AND l.period=b.period) AS locked "
            "FROM books b JOIN companies c ON b.company_id=c.id "
            "LEFT JOIN ledger_periods lp ON lp.book_id=b.id AND lp.period=b.period "
            "AND lp.company_id=b.company_id AND lp.firm_id=b.firm_id "
            "WHERE b.firm_id=? AND b.period=? AND b.purpose='formal' "
            + ("" if manager else "AND b.id IN (" + ",".join("?" for _ in allowed) + ") ")
            + "ORDER BY c.name,b.id",
            (actor.firm_id, period, *(() if manager else allowed)),
        )
        books = defaultdict(list)
        for row in rows:
            cid = row["company_id"]
            if not manager and allowed.get(row["id"]) == cid:
                scope[cid] = row["company_name"]
            if cid in scope:
                books[cid].append(dict(row))
        return scope, books

    def _posted(self, conn, book, through):
        ledger = book["ledger_id"]
        if not ledger or self.reports._lineage_reasons(conn, book):
            return None
        policies = conn.execute(
            "SELECT standard_kind FROM accounting_policies WHERE ledger_id=? AND firm_id=? AND company_id=? "
            "AND status='active' AND approved_by IS NOT NULL AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?)",
            (ledger, book["firm_id"], book["company_id"], book["period"], book["period"]),
        ).fetchall()
        if len(policies) != 1 or policies[0]["standard_kind"] not in self.reports.TEMPLATES:
            return None
        try:
            binding = self.reports.posting._binding(conn, book["id"])
        except AccountingError:
            return None
        if binding["ledger_id"] != ledger or binding["period"] != book["period"]:
            return None
        accounts = self.reports.posting._accounts(conn, ledger, book["period"])
        opening = {
            r["account_id"]: int(r["amount"])
            for r in conn.execute(
                "SELECT account_id,SUM(opening_cents) AS amount FROM opening_lines WHERE package_version_id=? GROUP BY account_id",
                (binding["package_version_id"],),
            )
        }
        activity, _ = self.reports._activity(conn, book, through=through.isoformat())
        cash = revenue = expense = 0
        for key in opening.keys() | activity.keys():
            account = accounts.get(key)
            if not account or not account["is_leaf"]:
                return None
            debit, credit = activity.get(key, (0, 0))
            if account["code"].startswith(("1001", "1002")):
                cash += opening.get(key, 0) + debit - credit
            if account["category"] == "income":
                revenue += credit - debit
            elif account["category"] == "expense":
                expense += debit - credit
        return policies[0]["standard_kind"], dict(
            cash_cents=cash, revenue_cents=revenue, profit_cents=revenue - expense
        )

    def _official(self, conn, actor, book, posted):
        if not book["locked"] or not posted:
            return None
        row = conn.execute(
            "SELECT * FROM report_runs WHERE book_id=? AND period=? ORDER BY version DESC LIMIT 1",
            (book["id"], book["period"]),
        ).fetchone()
        if (
            not row
            or row["status"] != "published"
            or self.reports.effective_mode(row)[0] != "formal"
            or row["standard_kind"] != posted[0]
        ):
            return None
        try:
            self.reports._current_in_transaction(conn, actor, row["id"])
            gate = external_completion_gate(conn, book, report=row, stage="monthly_delivery")
        except AccountingError:
            return None
        if not gate["required"] or gate["blockers"] or not gate["readback"]:
            return None
        data = json.loads(row["content_json"])
        profit = data["profit_statement"]
        actual = dict(
            cash_cents=data["cash_flow"]["closing_cash_cents"],
            revenue_cents=profit["revenue_cents"],
            profit_cents=profit["profit_cents"],
        )
        if actual != posted[1]:
            return None
        return dict(
            report_id=row["id"],
            book_id=book["id"],
            version=row["version"],
            revision=gate["readback"]["revision"],
            amounts=actual,
        )

    def _values(self, conn, scope, books, cutoff):
        values = {}
        if cutoff:
            for rows in books.values():
                for b in rows:
                    values[b["id"]] = self._posted(conn, b, cutoff)
        complete = bool(scope) and set(scope) == set(books) and values and all(values.values())
        revenue = None
        if complete and len({value[0] for value in values.values()}) == 1:
            revenue = {
                (cid, b["ledger_id"], values[b["id"]][0]): values[b["id"]][1]["revenue_cents"]
                for cid, rows in books.items()
                for b in rows
            }
        return values, revenue

    def read(self, actor, period, *, through=None, detail=False, analysis=False):
        if analysis and not detail:
            raise AccountingError("投屏不提供单位分析", 422)
        from . import management

        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        cutoff = _cutoff(period, through, today)
        with self.reports.db.transaction(actor=actor) as conn:
            role = self.access.firm_role(conn, actor)
            manager = role in FIRM_MANAGERS
            if not manager:
                require_desk(conn, actor, role, "reviewer")
            scope, books = self._books(conn, actor, period, manager)
            if not manager and not books:
                raise AccountingError("未获本期分管授权", 403)
            expected = {period: (scope, books)}
            values, revenue = self._values(conn, scope, books, cutoff)
            units = []
            ids = set()
            for cid, name in scope.items():
                items = books.get(cid, [])
                amounts = []
                reports = []
                kinds = set()
                for book in items:
                    ids.add(book["id"])
                    value = values.get(book["id"])
                    amounts.append(value[1] if value else None)
                    if value:
                        kinds.add(value[0])
                    if cutoff == _end(period):
                        item = self._official(conn, actor, book, value)
                        if item:
                            reports.append(item)
                units.append(
                    dict(
                        company_id=cid,
                        name=name,
                        books=len(items),
                        locked=sum(int(b["locked"]) for b in items),
                        posted=_total(amounts) if len(kinds) == 1 else None,
                        official=_total([r["amounts"] for r in reports])
                        if len(reports) == len(items) and len(kinds) == 1
                        else None,
                        reports=reports,
                    )
                )
            comparisons = {}
            metrics = {"previous": None, "year": None}
            whole = management.indexed(books, values) if revenue and analysis else None
            for key, baseline in (
                ("previous", months(period)[0]),
                ("year", str(int(period[:4]) - 1) + period[4:]),
            ):
                end = _end(baseline)
                when = None
                if cutoff:
                    when = (
                        end if cutoff == _end(period) else end.replace(day=min(end.day, cutoff.day))
                    )
                diff = None
                if revenue:
                    prior, prior_books = self._books(conn, actor, baseline, manager)
                    expected[baseline] = (prior, prior_books)
                    prior_values, base = self._values(conn, prior, prior_books, when)
                    if whole and base:
                        metrics[key] = management.changes(
                            whole, management.indexed(prior_books, prior_values)
                        )
                    diff = movement(revenue, base)
                    if diff and not detail:
                        diff["top"] = [dict(cents=r["cents"]) for r in diff["top"]]
                comparisons[key] = dict(through=when, change=diff)
            pending = checked = None
            if manager and ids:
                standards, lines, _ = self.group._scope_lines(conn, actor, period, list(scope))
                checks = reconcile(
                    [r for r in lines if r["period"] != period or r["book_id"] in ids],
                    period,
                    standards,
                )
                checked = len(checks)
                pending = sum(1 for r in checks if not r["match_id"])
            samples, measured = _work(conn, actor.firm_id, books)
            result = dict(
                period=period,
                through=cutoff,
                generated_on=today,
                companies=len(scope),
                books=len(ids),
                locked_books=sum(r["locked"] for r in units),
                locked_companies=sum(1 for r in units if r["books"] and r["books"] == r["locked"]),
                posted_companies=sum(1 for r in units if r["posted"]),
                official_companies=sum(1 for r in units if r["official"]),
                posted=_total([r["posted"] for r in units]) if revenue else None,
                official=_total([r["official"] for r in units]) if revenue else None,
                pending=pending,
                checked=checked,
                work_companies=samples,
                measured_books=measured,
                covered_companies=len(books),
                budget=None,
                **comparisons,
            )
            if detail:
                result["units"] = units
            if analysis and cutoff:
                allowed = management.rights(self, conn, actor, ids)
                result["analysis"] = management.summarize(
                    self, conn, actor, scope, books, whole, cutoff, allowed, metrics
                )
        # Re-open the read transaction so SQLite snapshots cannot hide a concurrent
        # revocation. Recheck prior grants too, before returning any comparison.
        with self.reports.db.transaction(actor=actor) as conn:
            if self.access.firm_role(conn, actor) != role:
                raise AccountingError("授权已变化，请刷新", 403)
            if not manager:
                require_desk(conn, actor, role, "reviewer")
            if analysis and cutoff and management.rights(self, conn, actor, ids) != allowed:
                raise AccountingError("明细权限已变化，请刷新", 409)
            for month, original in expected.items():
                if self._books(conn, actor, month, manager) != original:
                    raise AccountingError("授权或账套范围已变化，请重新取数", 409)
        return result
