"""Read-only management views. No projection output, posting or signoff."""

from datetime import date, timedelta
from ..accounting.domain import AccountingError
from ..accounting.invariants import MAX_CENTS
from .group_snapshot import movement


def changes(current, base):
    if (
        not current
        or not base
        or current.keys() != base.keys()
        or len({k[2] for k in current}) != 1
    ):
        return None

    def series(data, metric):
        return {
            key: row["revenue_cents"] - row["profit_cents"]
            if metric == "expense"
            else row[metric + "_cents"]
            for key, row in data.items()
        }

    return {
        metric: movement(series(current, metric), series(base, metric))
        for metric in ("revenue", "expense", "profit", "cash")
    }


def indexed(books, values):
    return {
        (cid, b["ledger_id"], values[b["id"]][0]): values[b["id"]][1]
        for cid, rows in books.items()
        for b in rows
    }


def cash_plan(day, lines):
    """Each pair is receipts/payments. Past and unknown dates never roll into week one."""
    result = {k: [0, 0] for k in ("past", "today", "later", "unknown")}
    result.update(items=0, past_receivable=[0] * 4, weeks=[[0, 0] for _ in range(13)])
    for kind, due, n in lines:
        if kind not in ("receivable", "payable") or n < 0:
            raise AccountingError("未结余额有差异，请先核对往来台账", 409)
        if not n:
            continue
        result["items"] += 1
        target = result["unknown"]
        if due:
            days = (date.fromisoformat(due) - day).days
            if days < 0:
                target = result["past"]
                if kind == "receivable":
                    result["past_receivable"][min(3, (-days - 1) // 30)] += n
            elif not days:
                target = result["today"]
            elif days > 91:
                target = result["later"]
            else:
                target = result["weeks"][(days - 1) // 7]
        target[int(kind == "payable")] += n
    return result


def outstanding(conn, b, day):
    # Same as SubledgerService._settlements as of the requested day, in one query.
    # Include later settlements, excluding their allocations until the allocated date.
    rows = conn.execute(
        "SELECT i.kind,i.due_date,i.amount_cents,COALESCE(SUM(a.amount_cents),0) AS allocated "
        "FROM subledger_items i LEFT JOIN subledger_allocations a ON a.item_id=i.id AND a.allocated_on<=? "
        "AND NOT EXISTS (SELECT 1 FROM subledger_allocation_reversals r WHERE r.allocation_id=a.id) "
        "WHERE i.firm_id=? AND i.company_id=? AND i.book_id=? AND i.ledger_id=? AND i.period=? AND i.original_date<=? "
        "AND i.kind IN ('receivable','payable') AND i.status<>'cancelled' "
        "AND NOT EXISTS (SELECT 1 FROM c01_income_receivables c WHERE i.source_kind='voucher' AND c.item_id=i.id "
        "AND c.book_id=i.book_id AND c.reversed_on IS NOT NULL AND c.reversed_on<=?) "
        "GROUP BY i.id,i.kind,i.due_date,i.amount_cents",
        (day, b["firm_id"], b["company_id"], b["id"], b["ledger_id"], b["period"], day, day),
    )
    return ((r["kind"], r["due_date"], int(r["amount_cents"]) - int(r["allocated"])) for r in rows)


def budget(conn, b, day):
    # A repeated budget code is one ceiling, not a new allowance on every payment.
    rows = conn.execute(
        "SELECT budget_code,amount_cents,budget_amount_cents,status,duplicate_of FROM payment_ledger_entries "
        "WHERE firm_id=? AND company_id=? AND book_id=? AND period=? AND payment_date<=?",
        (b["firm_id"], b["company_id"], b["id"], b["period"], day),
    )
    groups = {}
    invalid = 0
    for r in rows:
        code = (r["budget_code"] or "").strip()
        cap = r["budget_amount_cents"]
        if not code or not cap or cap < 0 or r["status"] == "exception" or r["duplicate_of"]:
            invalid += 1
            continue
        item = groups.setdefault(code, [cap, 0])
        if item[0] != cap:
            invalid += 1
        item[1] += r["amount_cents"]
    complete = groups and not invalid
    return dict(
        unverified=invalid,
        codes=len(groups),
        over=sum(value > limit for limit, value in groups.values()) if complete else None,
        limit_cents=sum(limit for limit, _ in groups.values()) if complete else None,
        registered_cents=sum(value for _, value in groups.values()) if complete else None,
    )


def fleet(conn, db, actor, b, day):
    from ..fsc.imports import FscImportService
    from ..fsc.industry_ledger import history, _assignments, _fleet

    if not conn.execute(
        "SELECT 1 FROM fsc_import_envelopes WHERE book_id=? AND firm_id=? AND company_id=? "
        "AND source_system='industry_original' AND source_object='taxi_ledger' AND status='confirmed' LIMIT 1",
        (b["id"], b["firm_id"], b["company_id"]),
    ).fetchone():
        return None
    records = history(FscImportService(db), conn, actor, b, "taxi_ledger", allow_delegation=False)
    filtered = {
        k: [e for e in events if e["date"] <= day and e["status"] == "confirmed"]
        for k, events in records.items()
    }
    _assignments(conn, b, filtered)
    items = list(_fleet(filtered, b["period"]))
    if not items:
        return None
    missing = sum(1 for row in items if row["attention"])
    return dict(
        vehicles=len(items),
        attention=missing,
        gross_cents=sum(r["gross"] for r in items),
        due_cents=sum(r["due"] for r in items),
        profit_cents=None if missing else sum(r["operating_profit"] for r in items),
    )


def rights(board, conn, actor, ids):
    keys = sorted(ids)
    allowed = set()
    for i in range(0, len(keys), 100):
        books = board.access.readable_books(
            conn, actor, keys[i : i + 100], allow_delegation=False, tag=False
        )
        allowed.update(
            k for k, v in books.items() if v["permissions"]["edit"] or v["permissions"]["review"]
        )
    return allowed


def summarize(board, conn, actor, scope, books, whole, cutoff, allowed, metrics):
    date_from = cutoff.replace(day=max(1, cutoff.day - 6))
    before = None
    if whole and date_from.day > 1:
        basis, ok = board._values(conn, scope, books, date_from - timedelta(days=1))
        if ok:
            before = indexed(books, basis)
    week = None
    if whole and (date_from.day == 1 or before and before.keys() == whole.keys()):
        week = {
            k: sum(v[k] for v in whole.values()) - sum(v[k] for v in (before or {}).values())
            for k in ("revenue_cents", "profit_cents")
        }
    ledgers = []
    for cid, rows in books.items():
        for b in rows:
            if b["id"] not in allowed:
                continue
            day = cutoff.isoformat()
            ledgers.append(
                dict(
                    book_id=b["id"],
                    company_id=cid,
                    name=b["book_name"],
                    cash_plan=cash_plan(cutoff, outstanding(conn, b, day)),
                    budget=budget(conn, b, day),
                    fleet=fleet(conn, board.reports.db, actor, b, day),
                )
            )
    data = dict(
        period=cutoff.strftime("%Y-%m"),
        through=cutoff,
        weekly=dict(start=date_from, amounts=week),
        ledgers=ledgers,
        **metrics,
    )

    def validate(obj):
        if isinstance(obj, dict):
            for v in obj.values():
                validate(v)
        elif isinstance(obj, list):
            for v in obj:
                validate(v)
        elif isinstance(obj, int) and abs(obj) > MAX_CENTS:
            raise AccountingError("分析金额超出范围，请缩小范围核对", 409)

    validate(data)
    return data
