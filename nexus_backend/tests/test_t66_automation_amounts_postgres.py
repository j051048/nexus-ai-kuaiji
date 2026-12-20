from test_postgres_integration import case, postgres, pytestmark, peer
from test_t66_automation_amounts import check_amounts
from test_c7c8_automation import AUTOMATION_ACCOUNTS
from test_p1_02_document_vouchers import _formal_opening


def test_income_gross_and_conflicts_pg(case):
    _formal_opening(case.db, case.actor, case.reviewer, {"id": case.book, "period": "2026-10"})
    with case.db.transaction(
        write=True, actor=case.actor, company_id=case.company, write_scope="company"
    ) as conn:
        for code, name in AUTOMATION_ACCOUNTS:
            conn.execute(
                "INSERT INTO accounts(book_id,code,name,active) VALUES(?,?,?,1) ON CONFLICT DO NOTHING",
                (case.book, code, name),
            )
    check_amounts(
        case.db,
        case.actor,
        peer(case, firm_role="operator", book_role="editor"),
        peer(case, firm_role="reviewer", book_role="reviewer"),
        case.book,
    )
    with case.db.transaction(actor=peer(case, other_firm=True)) as conn:
        assert not conn.execute(
            "SELECT * FROM draft_controls WHERE book_id=?", (case.book,)
        ).fetchall()
        assert not conn.execute(
            "SELECT * FROM automation_suggestions WHERE book_id=?", (case.book,)
        ).fetchall()
