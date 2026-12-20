from app.documents.service import DocumentService
from test_postgres_integration import ADMIN_URL, case, postgres, pytestmark, peer
from test_t64_document_lookup import check_lookup


def test_lookup_scope_and_revoke_pg(case):
    member = peer(case, firm_role="operator", book_role="editor")
    check_lookup(case.db, case.actor, case.book, member)
    other = peer(case, firm_role="owner", other_firm=True)
    service = DocumentService(case.db)
    empty = {"items": [], "has_more": False}
    assert service.lookup_number(other, "记-202610-0001") == empty
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "DELETE FROM accounting.book_access WHERE book_id=%s AND user_id=%s",
            (case.book, member.user_id),
        )
    assert service.lookup_number(member, "记-202610-0001") == empty
