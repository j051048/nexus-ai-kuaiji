"""Read-only deterministic investigation. Keep unmasked parties out of shared tasks."""

from collections import defaultdict
from datetime import timedelta

from ..accounting.queries import inactive_source_sql
from .inspection_rules import Check, source_key

# Keep the underlying inspection desk and its restricted PG assignment policy.
# A risk notice must never be cleared by an unrelated receipt match.
DESKS = {"doublepay": "bank", "highcost": "bank", "carrygap": "materials"}


def prefix(code):
    if code in DESKS:
        return f"inspection:{DESKS[code]}:{code}:"
    return f"inspection:{code}:"


def _add(check, bid, key, text):
    suffix = source_key(check.code, bid, key).split(":")[-1]
    check.findings[prefix(check.code) + suffix] = (text, None)


def payment_risks(conn, db, book):
    if not book["permissions"]["edit"] or book["period_status"] != "open":
        return []
    bid = book["id"]
    groups = defaultdict(list)
    parties = defaultdict(list)
    rows = conn.execute(
        "SELECT s.id,s.date,s.amount_cents,s.counterparty FROM sources s "
        "WHERE s.book_id=? AND s.source_kind='bank' AND s.direction='expense' "
        f"AND s.amount_cents>0 AND NOT ({inactive_source_sql(db.dialect)}) ORDER BY s.date,s.id",
        (bid,),
    )
    for row in rows:
        party = (row["counterparty"] or "").strip()
        if party:
            groups[(party, row["date"], row["amount_cents"])].append(row)
            parties[party].append(row)
    double = Check(
        "doublepay", "疑似重复付款", "出纳", "同日同收款方同金额，按银行流水号核实，勿直接核销"
    )
    unusual = Check(
        "highcost", "付款金额偏高", "出纳", "与本期同收款方其他付款的中位数比较，核对合同和付款依据"
    )
    for (_, day, _), matched in groups.items():
        double.checked += len(matched)
        if len(matched) > 1:
            _add(
                double,
                bid,
                sorted(r["id"] for r in matched),
                f"{day} · 有 {len(matched)} 笔相似付款",
            )
    for payments in parties.values():
        # Only the high tail can exceed three times the leave-one-out median.
        # Sorting once keeps a busy counterparty O(n log n).
        if len(payments) < 4:
            continue
        ordered = sorted(payments, key=lambda r: r["amount_cents"])
        others = len(ordered) - 1
        doubled = ordered[(others - 1) // 2]["amount_cents"] + ordered[others // 2]["amount_cents"]
        unusual.checked += len(payments)
        for payment in ordered:
            if payment["amount_cents"] * 2 >= 3 * doubled:
                _add(
                    unusual,
                    bid,
                    payment["id"],
                    f"{payment['date']} · 达另 {others} 笔付款中位数的 3 倍或以上",
                )
    return [c for c in (double, unusual) if c.checked]


def gaps(conn, db, actor, book, day):
    from ..fsc.industry_ledger import history, _schedule_item
    from ..fsc.imports import FscImportService

    if not book["permissions"]["edit"] or book["period_status"] != "open":
        return []
    bid = book["id"]
    # Common path for books without recurring business. No cross-period data
    # ever leaves the authorized projection below.
    if not conn.execute(
        "SELECT 1 FROM fsc_import_envelopes WHERE firm_id=? AND company_id=? AND period<=? "
        "AND source_system='industry_original' AND source_object IN ('property_prepaid','media_schedule') "
        "AND status IN ('draft','confirmed') LIMIT 1",
        (book["firm_id"], book["company_id"], book["period"]),
    ).fetchone():
        return []
    check = Check(
        "carrygap",
        "跨月资料与入账核对",
        "核算会计",
        "打开原表核对中的合同分摊或项目核算台账，核实缺月和未入账记录",
    )
    ending = (day + timedelta(days=1)).strftime("%Y-%m") > book["period"]
    service = FscImportService(db)
    for kind, title in (("property_prepaid", "物业"), ("media_schedule", "传媒")):
        data = history(service, conn, actor, book, kind, allow_delegation=False)
        issues = defaultdict(list)
        for key, events in data.items():
            check.checked += 1
            item = _schedule_item(events, book["period"], kind, [])
            if item["missing_source"] and ending:
                issues["本月缺表"].append(key)
            elif item["missing"]:
                issues["历史月份入账未核齐"].append(key)
        for label, keys in issues.items():
            # Source keys are never displayed or persisted in clear text.
            _add(
                check,
                bid,
                [kind, label, sorted(keys)],
                f"{title} · {label} · {len(keys)} 项，按有权期间核对",
            )
    return [check] if check.checked else []
