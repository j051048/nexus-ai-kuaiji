"""Narrow existing, live-authorized queues. A desk is never a grant."""

from ..accounting.access import FIRM_MANAGERS
from ..accounting.domain import AccountingError

DESKS = {
    "cashier": ("writeoff", "bridge_return", "fee_variance", "case", "handoff", "finance"),
    "accountant": (
        "handoff",
        "case",
        "ocr",
        "proposal",
        "migration",
        "material",
        "fee_variance",
        "bridge_return",
        "writeoff",
        "intake",
        "business",
    ),
    "tax": ("case", "material", "ocr", "fee_variance", "bridge_return"),
    "reviewer": (
        "review",
        "case",
        "approval",
        "alert",
        "writeoff",
        "fee_variance",
        "bridge_return",
    ),
    "archive": ("delivery", "export", "material", "case"),
    "management": ("alert", "approval", "case", "delivery", "fee_variance", "bridge_return"),
}
DUTIES = {
    "funds_operator": "cashier",
    "cashier": "cashier",
    "payment_maker": "cashier",
    "accounting_operator": "accountant",
    "tax_operator": "tax",
    "review_supervisor": "reviewer",
    "independent_reviewer": "reviewer",
    "archive_manager": "archive",
}


def desk_books(conn, actor, role):
    if role in FIRM_MANAGERS:
        # Management may inspect other queues. Every row still comes from
        # the ordinary workspace projection, including maker/reviewer checks.
        return dict.fromkeys(("management", "accountant", "cashier", "tax", "reviewer", "archive"))
    if role not in ("reviewer", "operator"):
        return {}
    rows = conn.execute(
        """
        WITH held AS (
          SELECT book_id,role FROM book_duty_roles WHERE firm_id=? AND user_id=? AND state='active'
          UNION ALL SELECT book_id,role FROM book_payment_roles WHERE firm_id=? AND user_id=? AND state='active'
          UNION ALL SELECT book_id,auth_role FROM book_funding_authorizations WHERE firm_id=? AND user_id=? AND state='active'
        )
        SELECT b.id,b.company_id,a.role,h.role AS duty
        FROM effective_book_access a JOIN books b ON b.id=a.book_id AND b.firm_id=a.firm_id
        JOIN firm_clients fc ON fc.company_id=b.company_id AND fc.firm_id=b.firm_id AND fc.status='active'
        JOIN companies c ON c.id=b.company_id AND c.status='active'
        LEFT JOIN held h ON h.book_id=b.id
        WHERE a.firm_id=? AND a.user_id=? ORDER BY b.id
    """,
        [actor.firm_id, actor.user_id] * 4,
    ).fetchall()
    result = {}
    for row in rows:
        desk = DUTIES.get(row["duty"])
        if desk is None:
            if row["role"] == "reviewer" and role == "reviewer":
                desk = "reviewer"
            elif row["role"] in ("editor", "reviewer"):
                desk = "accountant"
        if desk:
            result.setdefault(desk, {})[row["id"]] = row["company_id"]
    return {key: result[key] for key in DESKS if key in result}


def require_desk(conn, actor, role, desk):
    grants = desk_books(conn, actor, role)
    if desk not in grants:
        raise AccountingError("当前账号未获该岗位授权，请刷新岗位或联系管理员", 403)
    return grants[desk]


def task_scope(conn, actor, role, desk, company_id, period):
    clauses, params = [], []
    if desk:
        books = require_desk(conn, actor, role, desk)
        kinds = DESKS[desk]
        clauses.append("kind IN (" + ",".join("?" for _ in kinds) + ")")
        params.extend(kinds)
        if books is not None:
            companies = sorted(set(books.values()))
            clauses.append(
                "(book_id IN ("
                + ",".join("?" for _ in books)
                + ") OR (book_id IS NULL AND company_id IN ("
                + ",".join("?" for _ in companies)
                + ")))"
            )
            params.extend(books)
            params.extend(companies)
        if company_id:
            clauses.append("company_id=?")
            params.append(company_id)
    if period:
        clauses.append("book_id IN (SELECT id FROM books WHERE firm_id=? AND period=?)")
        params.extend((actor.firm_id, period))
    return " AND ".join(clauses) or "1=1", params
