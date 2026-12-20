from test_postgres_integration import case, postgres, pytestmark, peer
from test_t62_draft_control import check_gate
from test_c7c8_automation import AUTOMATION_ACCOUNTS


def test_draft_controls_isolated(case):
    from test_p1_02_document_vouchers import _formal_opening

    _formal_opening(case.db, case.actor, case.reviewer, {"id": case.book, "period": "2026-10"})
    with case.db.transaction(
        write=True, actor=case.actor, company_id=case.company, write_scope="company"
    ) as conn:
        for code, name in AUTOMATION_ACCOUNTS:
            conn.execute(
                "INSERT INTO accounts(book_id,code,name,active) VALUES(?,?,?,1) ON CONFLICT DO NOTHING",
                (case.book, code, name),
            )
    check_gate(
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
