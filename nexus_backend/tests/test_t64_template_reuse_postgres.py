from app.accounting.models import BookCreate
from test_postgres_integration import case, peer, postgres, pytestmark  # noqa: F401
from test_t64_template_reuse import exercise


def test_template_copy_independent_review_race_and_rls(case):
    source = case.service.create_book(
        case.actor, BookCreate(name="共享中心参考账套", period="2026-10")
    )
    denied = peer(case, firm_role="admin", other_firm=True)
    exercise(
        case.db,
        case.actor,
        case.reviewer,
        denied,
        source["company_id"],
        case.company,
        source["id"],
        case.book,
        race=True,
    )
    with case.db.transaction(actor=denied) as conn:
        assert not conn.execute(
            "SELECT 1 FROM journal_template_copies WHERE book_id=?", (case.book,)
        ).fetchall()
