"""Original-sheet subledgers. Never carry balances from another long-term ledger."""

from collections import defaultdict
import json

from ..accounting.domain import AccountingError
from ..accounting.invariants import MAX_CENTS
from ..documents.accrual_ledger import _index_to_period, _month_index
from .industry_period import SCHEDULES


def identity(kind, keys, detail):
    if kind in {"media_schedule", "media_followup"}:
        return (keys[0].strip().casefold(),)
    if kind == "property_prepaid":
        return (detail["contract"].casefold(), keys[1].casefold())
    return (keys[0], detail["contract"].casefold(), detail["due_date"])


def _books(access, conn, actor, book, *, allow_delegation=True):
    months = conn.execute(
        "SELECT p.book_id,p.period FROM ledger_periods p JOIN ledger_periods current_p "
        "ON p.ledger_id=current_p.ledger_id AND current_p.firm_id=p.firm_id "
        "AND p.company_id=current_p.company_id JOIN books b ON b.id=p.book_id "
        "AND b.period=p.period AND b.company_id=p.company_id AND b.firm_id=p.firm_id "
        "WHERE current_p.book_id=? AND p.firm_id=? AND p.company_id=? AND p.period BETWEEN ? AND ? "
        "ORDER BY p.period",
        (
            book["id"],
            actor.firm_id,
            book["company_id"],
            _index_to_period(_month_index(book["period"]) - 119),
            book["period"],
        ),
    ).fetchall()
    selected = {r["book_id"]: r["period"] for r in months}
    selected[book["id"]] = book["period"]
    permitted = access.readable_books(
        conn, actor, list(selected), allow_delegation=allow_delegation
    )
    return {
        key: period
        for key, period in selected.items()
        if key in permitted
        and any(permitted[key]["permissions"][cap] for cap in ("edit", "review"))
    }


def _posted(record, rows, groups):
    """Count only independently posted, unreversed vouchers tied to the immutable issuance."""
    from .sheet_vouchers import _check_binding

    if (
        not record["issuance"]
        or record["status"] != "confirmed"
        or not record["has_original"]
        or not record["confirmed_by"]
        or record["confirmed_by"] in (record["created_by"], record["maker"])
    ):
        return {}
    event = record["issuance"]
    data = event if isinstance(event, dict) else json.loads(event)
    if len(data["ids"]) != len(groups):
        raise AccountingError("制单分组与原表不一致", 409)
    posted = {}
    for row in rows:
        index = _check_binding(row, row["draft_id"], data)
        if row["amount_cents"] != groups[index]["values"]["current"] or index in posted:
            raise AccountingError("凭证与分摊金额不一致", 409)
        if (
            row["draft_status"] in ("approved", "exported")
            and row["voucher_status"] == "posted"
            and not row["reversed_voucher"]
            and row["review_mode"] == "independent"
            and row["review_maker_id"]
            and row["review_reviewer_id"]
            and row["review_maker_id"] != row["review_reviewer_id"]
        ):
            posted[index] = row["voucher_id"]
    return posted


def history(service, conn, actor, book, kind, *, prior=False, allow_delegation=True):
    from .sheet_close import _postings

    books = _books(service.access, conn, actor, book, allow_delegation=allow_delegation)
    if book["id"] not in books:
        raise AccountingError("无权查看此账套的行业明细", 403)
    if kind == "taxi_ledger":
        books = {book["id"]: book["period"]}
    if prior:
        books.pop(book["id"])
    events = defaultdict(list)
    if not books:
        return events
    marks = ",".join("?" for _ in books)
    records = conn.execute(
        "SELECT e.*,d.actor_id AS maker,d.detail_json AS issuance,"
        "EXISTS(SELECT 1 FROM fsc_import_envelope_events f WHERE f.envelope_id=e.id "
        "AND f.event='sheet.original' AND f.actor_id=e.created_by) AS has_original "
        "FROM fsc_import_envelopes e LEFT JOIN fsc_import_envelope_events d "
        "ON d.envelope_id=e.id AND d.event='sheet.drafts' "
        f"WHERE e.book_id IN ({marks}) AND e.firm_id=? AND e.company_id=? "
        "AND e.source_system='industry_original' AND e.source_object=? "
        "AND e.status IN ('draft','confirmed') ORDER BY e.period,e.id",
        (*books, actor.firm_id, book["company_id"], kind),
    )
    postings = {}
    for rec in records.fetchall():
        bid, period = rec["book_id"], rec["period"]
        if period != books[bid]:
            raise AccountingError("原表账期与台账不一致", 409)
        sheet = service.sheet_data(rec)
        posted = {}
        if rec["issuance"] and kind in SCHEDULES:
            if bid not in postings:
                postings[bid] = _postings(conn, {"id": bid, "period": period})
                reversals = {
                    r["reversal_of"]
                    for r in conn.execute(
                        "SELECT reversal_of FROM vouchers WHERE book_id=? AND reversal_of IS NOT NULL",
                        (bid,),
                    )
                }
                for group in postings[bid].values():
                    for voucher in group:
                        voucher["reversed_voucher"] = voucher["voucher_id"] in reversals
            posted = _posted(rec, postings[bid][rec["id"]], sheet["industry"]["groups"])
        rows = {row["line"]: row for row in sheet["details"]}
        for i, g in enumerate(sheet["groups"]):
            for line in g["lines"]:
                row = rows[line]
                meta = row["industry"]
                identity_key = identity(kind, g["keys"], meta)
                events[identity_key].append(
                    dict(
                        period=period,
                        book_id=bid,
                        envelope_id=rec["id"],
                        line=line,
                        date=row["date"],
                        external_id=row["external_id"],
                        status=rec["status"],
                        keys=g["keys"],
                        voucher_id=posted.get(i),
                        posted=meta["values"].get("current") if i in posted else None,
                        **{k: v for k, v in meta.items() if k != "values"},
                        **meta["values"],
                    )
                )
    return events


def _range(start, end):
    return [_index_to_period(i) for i in range(_month_index(start), _month_index(end) + 1)]


def _total(rows, name):
    value = sum(r.get(name, 0) for r in rows)
    if abs(value) > MAX_CENTS:
        raise AccountingError("跨期台账金额超出范围", 409)
    return value


def _schedule_item(rows, period, kind, followups):
    latest = rows[-1]
    actual = {r["period"] for r in rows if r["posted"] is not None}
    start = next((r["start"] for r in reversed(rows) if "start" in r), None)
    end = next((r["end"] for r in reversed(rows) if "end" in r), None)
    missing = (
        [m for m in _range(start, min(end, period)) if m < period and m not in actual]
        if start
        else []
    )
    active = latest["period"] == period
    gap = not active and bool(end and end >= period)
    key = latest.get("contract", latest["keys"][0])
    item = dict(
        key=key,
        group=" / ".join(latest["keys"]),
        history=rows,
        missing=missing,
        current=latest.get("current") if active else None,
        posted=latest["posted"] if active else None,
        posted_total=_total([r for r in rows if r["posted"] is not None], "posted"),
        remaining=latest.get("remaining") if active else None,
        missing_source=gap,
        refund=latest.get("refund", 0),
        issue=latest.get("issue", ""),
        change=latest.get("change", ""),
    )
    if gap and not latest.get("issue"):
        item["expected"] = latest["last"] if end == period else latest["monthly"]
    if kind == "media_schedule":
        eligible = [
            r
            for r in followups
            if r["status"] == "confirmed"
            and r["keys"] == latest["keys"]
            and r["gross"] == latest["gross"]
            and end
            and r["period"] > end
        ]
        activity = rows + eligible
        item.update(
            pending_followups=len(followups) - len(eligible),
            history=rows + followups,
            invoiced=_total(activity, "invoiced"),
            received=_total(activity, "received"),
            cost=_total(rows, "cost"),
            supplement=_total(activity, "supplement"),
            profit=_total(rows, "profit"),
        )
        item.update(
            invoice_gap=latest["gross"] - item["invoiced"],
            receipt_gap=latest["gross"] - item["received"],
        )
    duplicate = len({r["period"] for r in rows}) != len(rows)
    if duplicate:
        raise AccountingError("同一项目或合同多批重复，请先更正原表", 409)
    item["attention"] = bool(
        missing
        or gap
        or latest.get("issue")
        or latest.get("status") == "draft"
        or active
        and latest["posted"] is None
        or item.get("pending_followups")
        or item.get("invoice_gap")
        or item.get("receipt_gap")
    )
    return item


def _assignments(conn, book, events):
    # Resolve by stable external IDs and service date. Never infer a driver from a name.
    slots = defaultdict(list)
    for rec in conn.execute(
        "SELECT v.external_id AS plate,d.external_id AS driver,x.contract_external_id AS contract,"
        "x.valid_from,x.valid_to FROM transport_assignments x "
        "JOIN transport_subjects v ON v.id=x.vehicle_id AND v.company_id=x.company_id AND v.firm_id=x.firm_id "
        "JOIN transport_subjects d ON d.id=x.driver_id AND d.company_id=x.company_id AND d.firm_id=x.firm_id "
        "WHERE x.firm_id=? AND x.company_id=? AND v.kind='vehicle' AND d.kind='driver' "
        "AND v.active AND d.active",
        (book["firm_id"], book["company_id"]),
    ):
        slots[rec["plate"]].append(rec)
    for (plate, _, _), group in events.items():
        for row in group:
            valid = {
                (s["driver"], s["contract"])
                for s in slots[plate]
                if str(s["valid_from"]) <= row["date"]
                and (not s["valid_to"] or str(s["valid_to"]) >= row["date"])
            }
            row["assignment"] = (
                "已核对"
                if (row["driver"], row["contract"]) in valid
                else "合同或驾驶员不符"
                if valid
                else "未核实"
            )


def _fleet(events, period):
    plates = defaultdict(list)
    for key, rows in events.items():
        for r in rows:
            if r["period"] == period:
                plates[key[0]].append(r)
    for plate, rows in plates.items():
        values = {
            k: _total(rows, k)
            for k in (
                "gross",
                "received",
                "due",
                "repair",
                "insurance",
                "depreciation",
                "cost",
                "third_party",
                "overpaid",
            )
        }
        # Deposits are balances, not monthly receipts. Count each contract once.
        deposits = defaultdict(set)
        for r in rows:
            deposits[r["contract"].casefold()].add(r["deposit"])
        conflict = any(len(v) != 1 for v in deposits.values())
        incomplete = any("parts" not in r for r in rows)
        yield dict(
            key=plate,
            history=rows,
            **values,
            driver="、".join(sorted({r["driver"] for r in rows})),
            contract="、".join(sorted({r["contract"] for r in rows})),
            deposit=None if conflict else sum(next(iter(v)) for v in deposits.values()),
            issue="合同押金余额不一致" if conflict else "",
            parts=None if incomplete else _total(rows, "parts"),
            missing_parts=incomplete,
            operating_profit=None if incomplete else values["gross"] - values["cost"],
            attention=conflict
            or incomplete
            or any(r["assignment"] != "已核对" for r in rows)
            or any(r.get("issue") or r["status"] != "confirmed" for r in rows),
        )


def ledger(service, actor, bid, kind):
    if kind not in SCHEDULES | {"taxi_ledger"}:
        raise AccountingError("请选择单车、物业预收或传媒排期", 422)
    with service.db.transaction(actor=actor) as conn:
        book = service.access.book(conn, actor, bid)
        records = history(service, conn, actor, book, kind)
        period = book["period"]
        if kind == "taxi_ledger":
            _assignments(conn, book, records)
        followups = (
            history(service, conn, actor, book, "media_followup")
            if kind == "media_schedule"
            else {}
        )
        items = (
            list(_fleet(records, period))
            if kind == "taxi_ledger"
            else [
                _schedule_item(records[k], period, kind, followups.get(k, []))
                for k in sorted(records)
            ]
        )
        items.sort(key=lambda x: (not x["attention"], x["key"]))
        return dict(
            book_id=bid,
            period=period,
            recipe=kind,
            items=items,
            attention=sum(x["attention"] for x in items),
        )


def validate(service, conn, actor, book, kind, rows):
    """A revised plan is prospective only. Missing history never means a zero opening."""
    if kind == "media_followup":
        projects = history(service, conn, actor, book, "media_schedule")
        for row in rows:
            keys = row["raw"]["group"]
            matches = projects.get(identity(kind, keys, {}), [])
            if (
                not matches
                or matches[-1]["keys"] != keys
                or matches[-1]["status"] != "confirmed"
                or matches[-1]["gross"] != row["amount_cents"]
                or matches[-1]["end"] >= book["period"]
            ):
                raise AccountingError("请核对同账套已确认且已到期的项目、客户和合同金额", 409)
        return
    if kind not in SCHEDULES:
        return
    prior = history(service, conn, actor, book, kind, prior=True)
    for row in rows:
        raw = row["raw"]
        meta = raw["industry"]
        if meta.get("issue"):
            continue
        records = prior.get(identity(kind, raw["group"], meta), [])
        values = meta["values"]
        m = book["period"]
        if records:
            last = records[-1]
            if last.get("start") != meta["start"] or last["keys"][:2] != raw["group"][:2]:
                raise AccountingError("项目或合同归属、起始月已变化，请核对历史记录", 409)
            if not meta.get("change") and (
                last.get("change")
                or last.get("end") != meta["end"]
                or last["gross"] != values["gross"]
            ):
                raise AccountingError("合同金额或排期已变，请填写期初已确认和变更依据", 409)
        if not meta.get("change"):
            continue
        expected = _range(meta["start"], m)[:-1]
        if (
            [r["period"] for r in records] != expected
            or any(r["posted"] is None for r in records)
            or _total(records, "posted") != values["prior"]
        ):
            raise AccountingError("历史入账未核齐或与期初已确认不符，请逐月核对后再变更", 409)
        if records and values.get("refund", 0) < last.get("refund", 0):
            raise AccountingError("累计退款少于历史记录，请走更正流程", 409)
