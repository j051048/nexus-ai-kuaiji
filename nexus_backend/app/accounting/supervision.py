"""Restricted five-desk reporting. Payment approval alone grants no ledger access."""


def supervised_books(conn, actor, access, period):
    if access.firm_role(conn, actor) != "reviewer":
        return {}
    candidates = conn.execute(
        "SELECT b.id,b.company_id FROM books b "
        "JOIN book_access a ON a.book_id=b.id AND a.firm_id=b.firm_id "
        "JOIN book_funding_policies p ON p.book_id=b.id AND p.firm_id=b.firm_id "
        "JOIN book_funding_authorizations f ON f.book_id=b.id AND f.firm_id=b.firm_id "
        "AND f.company_id=b.company_id AND f.user_id=a.user_id "
        "JOIN companies c ON c.id=b.company_id AND c.status='active' "
        "JOIN firm_clients fc ON fc.company_id=c.id AND fc.firm_id=b.firm_id AND fc.status='active' "
        "WHERE b.firm_id=? AND b.period=? AND b.purpose='formal' AND a.user_id=? "
        "AND a.role='reviewer' AND p.mode='explicit' AND f.state='active' AND f.auth_role='payment_approver'",
        (actor.firm_id, period, actor.user_id),
    ).fetchall()
    books = access.review_books(
        conn, actor, [row["id"] for row in candidates], allow_delegation=False
    )
    return {
        key: book["company_id"]
        for key, book in books.items()
        if book["permissions"]["approve_payment"]
    }
