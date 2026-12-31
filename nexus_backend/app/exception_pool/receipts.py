"""Month-end receipts use explicit material requests, never guessed filenames."""

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from collections import defaultdict
from ..accounting.domain import AccountingError
from ..fsc.imports import FscImportService
from ..fsc.sheet_vouchers import LABELS

LOCAL = timezone(timedelta(hours=8))
CLOSED = {"accepted", "zero", "not_applicable"}


def _day(stamp):
    return datetime.fromisoformat(stamp).astimezone(LOCAL).date()


def receipt_state(last, submitted, batch):
    if last and last["state"] == "returned":
        return "returned"
    if batch == "failed":
        return "failed"
    if last and last["state"] == "accepted":
        if batch == "review":
            return "review"
        return {
            "no_activity": "zero",
            "not_applicable": "not_applicable",
            "provided": "accepted",
        }.get(submitted["mode"] if submitted else None, "review")
    if submitted or batch:
        return "review"
    return "missing"


def schedule_summary(conn, book, day):
    if not book["permissions"]["edit"]:
        return None
    args = (book["firm_id"], book["company_id"], book["id"], book["period"])
    requests = conn.execute(
        "SELECT id,item_key,due_on,created_at FROM material_requests WHERE firm_id=? AND company_id=? "
        "AND book_id=? AND period=? AND required=1 ORDER BY due_on,id",
        args,
    ).fetchall()
    events = defaultdict(list)
    if requests:
        for a in conn.execute(
            "SELECT a.request_id,a.action,a.state,a.version,a.mode,a.created_at FROM material_request_actions a "
            "JOIN material_requests r ON a.request_id=r.id AND a.book_id=r.book_id AND a.company_id=r.company_id AND a.firm_id=r.firm_id "
            "WHERE r.firm_id=? AND r.company_id=? AND r.book_id=? AND r.period=? AND r.required=1 ORDER BY a.request_id,a.version",
            args,
        ):
            events[a["request_id"]].append(a)
    # Only explicitly mapped sheet_<recipe> keys can refer to an original.
    # A confirmed file is not acceptance of the monthly request.
    wanted = {r["item_key"] for r in requests if r["item_key"].startswith("sheet_")}
    batches = defaultdict(list)
    if wanted:
        for row in conn.execute(
            "SELECT * FROM fsc_import_envelopes WHERE firm_id=? AND company_id=? AND book_id=? AND period=? "
            "AND source_system='industry_original' AND status IN ('draft','confirmed') ORDER BY created_at,id",
            args,
        ):
            key = "sheet_" + row["source_object"]
            if key not in wanted:
                continue
            try:
                FscImportService.verified_rows(row)
                state = row["status"]
            except (AccountingError, ValueError, KeyError, TypeError):
                state = "failed"
            batches[key].append((row["created_at"], state))
    followups = {}
    if requests:
        for row in conn.execute(
            "SELECT kind,state,created_at FROM automation_followups WHERE firm_id=? AND company_id=? AND book_id=? AND period=? AND kind IN ('invoice','bank_import','bank_intake') ORDER BY created_at,id",
            args,
        ):
            record = followups.setdefault(row["kind"], {"attention": False})
            record["attention"] |= row["state"] == "attention"
            record["at"] = row["created_at"]
    year, month = map(int, book["period"].split("-"))
    end = date(year, month, monthrange(year, month)[1])
    items = []
    for req in requests:
        actions = events[req["id"]]
        last = actions[-1] if actions else None
        submitted = next((a for a in reversed(actions) if a["action"] == "submit"), None)
        mode = submitted["mode"] if submitted else None
        batch = batches[req["item_key"]]
        state = None
        if batch:
            state = "failed" if any(s == "failed" for _, s in batch) else "confirmed"
            if state != "failed" and (
                mode != "provided"
                or any(s != "confirmed" or t > submitted["created_at"] for t, s in batch)
            ):
                state = "review"
        follow = followups.get(req["item_key"])
        if follow:
            if follow["attention"]:
                state = "failed"
            elif not submitted or mode != "provided" or follow["at"] > submitted["created_at"]:
                state = "review"
        status = receipt_state(last, submitted, state)
        stamp = max(
            [t for t, _ in batch]
            + ([follow["at"]] if follow else [])
            + ([submitted["created_at"]] if submitted else []),
            default=None,
        )
        done = status in CLOSED
        due = date.fromisoformat(req["due_on"])
        if status == "missing" and day < due:
            status = "waiting"

        source = (
            LABELS.get(req["item_key"].removeprefix("sheet_"))
            if req["item_key"].startswith("sheet_")
            else None
        )
        source = source or {
            "bank_import": "银行流水",
            "bank_intake": "银行回单",
            "invoice": "发票清单",
        }.get(req["item_key"], "月度清单第 " + str(len(items) + 1) + " 项")
        items.append(
            dict(
                id=req["id"],
                source=source,
                due_on=req["due_on"],
                last_received=stamp,
                version=last["version"] if last else 1,
                state=status,
                mode=mode,
                overdue=not done and day > due,
                in_month=done and _day(last["created_at"]).strftime("%Y-%m") == book["period"],
                open_at_end=day > end
                and _day(req["created_at"]) <= end
                and next(
                    (a["state"] for a in reversed(actions) if _day(a["created_at"]) <= end), None
                )
                != "accepted",
            )
        )
    stop = min(
        day + timedelta(days=6 - day.weekday()),
        date(
            day.year,
            day.month,
            next(n for n in (10, 20, monthrange(day.year, day.month)[1]) if n >= day.day),
        ),
    )
    resolved = sum(i["state"] in CLOSED for i in items)
    return dict(
        items=items,
        checked_on=day.isoformat(),
        resolved=resolved,
        remaining=len(items) - resolved,
        in_month=sum(i["in_month"] for i in items),
        until=stop.isoformat(),
        due_soon=sum(i["state"] not in CLOSED and i["due_on"] <= stop.isoformat() for i in items),
        open_at_end=sum(i["open_at_end"] for i in items) if day > end else None,
    )
