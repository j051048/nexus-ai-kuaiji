"""Narrow existing, live-authorized queues. A desk is never a grant."""

from ..accounting.access import FIRM_MANAGERS
from ..accounting.domain import AccountingError

DESKS = {
    "cashier": ("writeoff", "bridge_return", "fee_variance", "case", "handoff", "finance"),
    "accountant": (
        "bank_intake",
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
        "migration",
        "bank_intake",
        "review",
        "case",
        "approval",
        "alert",
        "writeoff",
        "fee_variance",
        "bridge_return",
    ),
    "archive": ("delivery", "export", "material", "case"),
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


MANAGER_DESKS = ("accountant", "cashier", "tax", "reviewer", "archive")
DESK_BOOKS_SQL = """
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
        WHERE a.firm_id=? AND a.user_id=?
"""


def _perspective(row, role):
    desk = DUTIES.get(row["duty"])
    if desk:
        return desk
    if row["role"] == "reviewer" and role == "reviewer":
        return "reviewer"
    if row["role"] in ("editor", "reviewer"):
        return "accountant"
    return None


def desk_names(role, grants):
    if role in FIRM_MANAGERS:
        return list(MANAGER_DESKS)
    if role not in ("reviewer", "operator"):
        return []
    held = {_perspective(row, role) for row in grants}
    return [name for name in DESKS if name in held]


def desk_books(conn, actor, role):
    if role in FIRM_MANAGERS:
        # Management may inspect other queues. Every row still comes from
        # the ordinary workspace projection, including maker/reviewer checks.
        return dict.fromkeys(MANAGER_DESKS)
    if role not in ("reviewer", "operator"):
        return {}
    rows = conn.execute(
        DESK_BOOKS_SQL + " ORDER BY b.id", [actor.firm_id, actor.user_id] * 4
    ).fetchall()
    result = {}
    for row in rows:
        desk = _perspective(row, role)
        if desk:
            result.setdefault(desk, {})[row["id"]] = row["company_id"]
    return {key: result[key] for key in DESKS if key in result}


def require_desk(conn, actor, role, desk):
    grants = desk_books(conn, actor, role)
    if desk not in grants:
        raise AccountingError("当前账号未获该岗位授权，请刷新岗位或联系管理员", 403)
    return grants[desk]


def task_scope(conn, actor, role, desk, company_id, period, book_id=None):
    clauses, params = [], []
    if desk:
        books = require_desk(conn, actor, role, desk)
        kinds = (*DESKS[desk], "inspection")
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
    if book_id:
        clauses.append("book_id=?")
        params.append(book_id)
    if period:
        clauses.append("book_id IN (SELECT id FROM books WHERE firm_id=? AND period=?)")
        params.extend((actor.firm_id, period))
    return " AND ".join(clauses) or "1=1", params


def receipt_tasks(conn, access, actor, company, period, book):
    """Only feed receipts the actor may independently verify into this desk."""
    from ..accounting.staffing_actions import pending_tax_receipts
    from ..tax_workbench.facts import roster_verifier

    filters = ["r.firm_id=?"]
    args = [actor.firm_id]
    for key, value in (("company_id", company), ("period", period), ("book_id", book)):
        if value:
            filters.append("r." + key + "=?")
            args.append(value)
    ids = [
        x["book_id"]
        for x in conn.execute(
            "SELECT DISTINCT r.book_id FROM tax_filing_receipts r JOIN effective_book_access a ON a.book_id=r.book_id "
            "AND a.firm_id=r.firm_id AND a.user_id=? AND a.role='reviewer' WHERE "
            + " AND ".join(filters),
            [actor.user_id, *args],
        ).fetchall()
    ]
    refs = []
    for current in access.review_books(conn, actor, ids, allow_delegation=False).values():
        if current["period_status"] != "open" or not roster_verifier(conn, current, actor):
            continue
        refs.extend(
            row["id"]
            for row, excluded, stale in pending_tax_receipts(conn, current)
            if not stale and actor.user_id not in excluded
        )
    if not refs:
        return "", []
    return (
        """ UNION ALL SELECT 'inspection',r.id,r.company_id,r.book_id,NULL,NULL,NULL,
        CASE WHEN r.receipt_type='filing' THEN '申报回执核验' ELSE '缴款回执核验' END,
        'tax_receipt',2,NULL,CAST(r.created_at AS TEXT),'action','核验回执','财务主管',NULL
        FROM tax_filing_receipts r WHERE r.firm_id=? AND r.id IN ("""
        + ",".join("?" for _ in refs)
        + ")",
        [actor.firm_id, *refs],
    )


def live_inspections(actor, desk):
    """Include live findings before counts and pagination in both query paths.

    task_scope applies the active desk grant, including book revocations.
    Material requests additionally require edit access, as in the pool.
    """
    codes, role = {
        "tax": (("invoice", "followup_invoice"), "税务会计"),
        "cashier": (("bank", "followup_bank_import"), "出纳"),
        "accountant": (
            (
                "materials",
                "followup_bank_intake",
                "followup_auto_draft",
                "industry",
                "sheetprepare",
            ),
            "核算会计",
        ),
        "reviewer": (("close", "sheetconfirm"), "财务主管"),
        "archive": (("tplus",), "档案员"),
    }[desk]
    filters = ["p.dedup_key LIKE ?" for _ in codes]
    args = [
        role,
        actor.firm_id,
        actor.user_id,
        "inspection:materials:%",
        "inspection:industry:%",
        "inspection:sheetconfirm:%",
        "inspection:sheetprepare:%",
        *(f"inspection:{code}:%" for code in codes),
    ]
    if desk == "cashier":
        filters.append("""EXISTS(SELECT 1 FROM connector_bank_matches m
          WHERE m.book_id=b.id AND m.exception_item_id=p.id)""")
        filters.append("""EXISTS(SELECT 1 FROM writeoff_exceptions x
          WHERE x.book_id=b.id AND x.pool_item_id=p.id)""")
    if desk == "archive":
        filters.append("""EXISTS(SELECT 1 FROM tplus_export_receipt_items r
          JOIN tplus_export_batches x ON x.id=r.batch_id AND x.current_version=r.batch_version
          WHERE x.book_id=b.id AND x.status='receipt_diff' AND r.exception_item_id=p.id
          AND r.receipt_id=(SELECT id FROM tplus_export_receipts t WHERE t.batch_id=x.id
          AND t.batch_version=x.current_version ORDER BY t.received_at DESC,t.id DESC LIMIT 1))""")
    sql = (
        """SELECT 'inspection',p.id,b.company_id,b.id,NULL,NULL,NULL,p.title,p.status,
          3,NULL,p.updated_at,'action','核对异常',?,NULL
          FROM exception_pool_items p JOIN books b ON b.id=p.book_id AND p.company_id=b.company_id
          AND b.firm_id=p.firm_id JOIN firm_clients fc ON fc.company_id=b.company_id AND fc.firm_id=b.firm_id
          AND fc.status='active' JOIN companies c ON c.id=b.company_id AND c.status='active'
          WHERE p.firm_id=? AND p.merged_into IS NULL AND p.status<>'resolved'
          AND (p.assignee_id IS NULL OR p.assignee_id=?)
          AND ((p.dedup_key NOT LIKE ? AND p.dedup_key NOT LIKE ? AND p.dedup_key NOT LIKE ? AND p.dedup_key NOT LIKE ?)
            OR EXISTS(SELECT 1 FROM edit_books e WHERE e.id=b.id))
          AND ("""
        + " OR ".join(filters)
        + ")"
    )
    if desk == "accountant":
        sql += """ UNION ALL SELECT 'inspection','watch:'||b.id,b.company_id,b.id,NULL,NULL,NULL,
            CASE WHEN w.state='attention' THEN '账套巡检暂停，请接手复查' ELSE '本期尚未登记巡检，请复查' END,
            'watch',2,NULL,COALESCE(w.next_at,b.period),'action','接手复查','核算会计',NULL
            FROM edit_books b JOIN periods t ON t.book_id=b.id
            LEFT JOIN inspection_watches w ON w.book_id=b.id AND w.firm_id=b.firm_id
            WHERE b.firm_id=? AND t.status='open' AND (w.book_id IS NULL OR w.state='attention')"""
        args.append(actor.firm_id)
    return sql, args
