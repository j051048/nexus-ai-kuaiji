"""Group actual time by explicit desk grants. No individual identifiers leave this reader."""

from collections import defaultdict
from datetime import datetime, timezone

from ..workspace.desks import DUTIES
from .efficiency_workload import ROLES

_FIELDS = ("active_ms", "wait_ms", "offline_minutes", "credited_seconds")
_ALIASES = {"accountant": "accounting", "reviewer": "supervisor"}
# Only for attribution within a recorded grant interval. Never grants a desk.
_MEASURE_DUTIES = {**DUTIES, "payment_approver": "reviewer"}


class _Sample:
    def __init__(self):
        self.people = set()
        self.books = set()
        self.times = dict.fromkeys(_FIELDS)

    def add(self, interval):
        if interval["active_ms"] or interval["offline_minutes"] or interval["credited_seconds"]:
            self.people.add(interval["user_id"])
            self.books.add(interval["book_id"])
        for key in _FIELDS:
            if interval[key] is not None:
                self.times[key] = (self.times[key] or 0) + int(interval[key])

    def view(self):
        return dict(self.times, operators=len(self.people), sample_books=len(self.books))


def _instant(raw):
    instant = datetime.fromisoformat(raw)
    if instant.tzinfo is None:
        raise ValueError("Missing timezone")
    return instant.astimezone(timezone.utc)


def _role(interval, grants):
    # An ambiguous or partially covered stream cannot safely be split. Never infer
    # a job from a screen, the user's current permissions or the manager's title.
    try:
        start = _instant(interval["begun"])
        end = _instant(interval["ended"])
        held = set()
        for grant in grants:
            first = _instant(grant["granted_at"])
            last = _instant(grant["revoked_at"]) if grant["revoked_at"] else None
            if first > end or (last and last <= start):
                continue
            if first > start or (last and last <= end):
                return "unassigned"
            desk = _MEASURE_DUTIES[grant["role"]]
            held.add(_ALIASES.get(desk, desk))
        return held.pop() if len(held) == 1 else "unassigned"
    except (TypeError, ValueError, OverflowError):
        return "unassigned"


def role_measurement(conn, firm, items):
    # IDs come only from the manager's filtered formal-book page, not the client.
    scope = {book["book_id"]: item["company_id"] for item in items for book in item["books"]}
    marks = ",".join("?" for _ in scope)
    filt = f" WHERE firm_id=? AND book_id IN ({marks})"
    args = [firm, *scope]
    grants = defaultdict(list)
    for row in conn.execute(
        "SELECT book_id,company_id,user_id,role,granted_at,revoked_at FROM book_duty_roles"
        + filt
        + " UNION ALL SELECT book_id,company_id,user_id,role,granted_at,revoked_at FROM book_payment_roles"
        + filt
        + " UNION ALL SELECT book_id,company_id,user_id,auth_role,granted_at,revoked_at FROM book_funding_authorizations"
        + filt,
        args * 3,
    ):
        if row["role"] in _MEASURE_DUTIES and scope[row["book_id"]] == row["company_id"]:
            grants[row["book_id"], row["user_id"]].append(row)

    def empty():
        return {role: _Sample() for role in (*ROLES, "unassigned", "total")}

    total = empty()
    units = {company: empty() for company in scope.values()}
    # Collapse heartbeat ticks to streams before joining responsibilities. One
    # cashier may have several grants for the same desk, but only one clock.
    for row in conn.execute(
        "SELECT book_id,user_id,MIN(observed_at) AS begun,MAX(observed_at) AS ended,"
        "SUM(CASE WHEN seq>0 THEN active_ms END) AS active_ms,"
        "SUM(CASE WHEN seq>0 THEN wait_ms END) AS wait_ms,"
        "SUM(NULLIF(offline_minutes,0)) AS offline_minutes,NULL AS credited_seconds "
        "FROM human_work_observations" + filt + " GROUP BY book_id,user_id,stream"
        " HAVING MAX(seq)>0 OR SUM(offline_minutes)>0"
        " UNION ALL SELECT book_id,user_id,started_at,last_active_at,NULL,NULL,NULL,credited_seconds"
        " FROM human_work_sessions" + filt,
        args * 2,
    ):
        role = _role(row, grants[row["book_id"], row["user_id"]])
        for summary in (total, units[scope[row["book_id"]]]):
            summary[role].add(row)
            summary["total"].add(row)

    for item in items:
        item["role_measurement"] = {role: s.view() for role, s in units[item["company_id"]].items()}
    return {role: s.view() for role, s in total.items()}
