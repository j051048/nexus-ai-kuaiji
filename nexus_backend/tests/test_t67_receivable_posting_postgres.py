"""Use the normal application role and foreign tenant, never a bypass role."""

from types import SimpleNamespace

import pytest

from app.accounting.domain import AccountingError
from app.documents.roles import DocumentVoucherRoleService
from app.documents.service import DocumentService
from test_postgres_integration import case, postgres, pytestmark, peer  # noqa: F401
from test_p1_02_document_vouchers import _formal_opening
from test_t67_receivable_posting import prepare, review, verify_post, verify_reversal


@pytest.fixture
def operator(case):
    c = SimpleNamespace(
        db=case.db,
        manager=case.actor,
        creator=peer(case, firm_role="operator", book_role="editor"),
        reviewer=case.reviewer,
        book=dict(id=case.book, company_id=case.company, period="2026-10"),
        service=DocumentService(case.db),
    )
    _formal_opening(c.db, c.manager, c.reviewer, c.book)
    roles = DocumentVoucherRoleService(c.db)
    for user, role in [(c.creator, "voucher_maker"), (c.reviewer, "voucher_reviewer")]:
        roles.grant(c.manager, case.book, user.user_id, role=role, reason="合成出管应收记账核对")
    return c


def test_review_once_reversal_and_isolation(operator, case):
    d, _, _ = prepare(operator)
    item = verify_post(operator, d)
    with case.db.transaction(actor=peer(case, other_firm=True)) as conn:
        assert not conn.execute(
            "SELECT id FROM c01_item_residuals WHERE id=?", (item["id"],)
        ).fetchall()
        assert not conn.execute(
            "SELECT item_id FROM c01_income_receivables WHERE item_id=?", (item["id"],)
        ).fetchall()
    verify_reversal(operator, d, item)


def test_missing_party_rolls_back_posting(operator, case):
    d, _, _ = prepare(operator, party=False)
    with pytest.raises(AccountingError) as exc:
        review(operator, d)
    assert exc.value.status == 409
    with case.db.transaction(actor=case.actor) as conn:
        for table in ("vouchers", "subledger_items"):
            assert not conn.execute(
                f"SELECT id FROM {table} WHERE book_id=?", (case.book,)
            ).fetchall()
