from types import SimpleNamespace
import pytest

from app.documents.service import DocumentService
from test_postgres_integration import case, postgres, peer, pytestmark  # noqa: F401
from test_c7c8_automation import AUTOMATION_ACCOUNTS
from test_t59_followups import check_recovery
import test_t59_followups as followups
import test_t60_invoice_guard as guard


@pytest.fixture
def ledger(case):
    from test_p1_02_document_vouchers import _formal_opening
    _formal_opening(case.db,case.actor,case.reviewer,{"id":case.book,"period":"2026-10"})
    with case.db.transaction(
        write=True, actor=case.actor, company_id=case.company, write_scope="company"
    ) as conn:
        for code, name in AUTOMATION_ACCOUNTS:
            conn.execute(
                "INSERT INTO accounts(book_id,code,name,active) VALUES(?,?,?,1) ON CONFLICT DO NOTHING",
                (case.book, code, name),
            )
    return SimpleNamespace(
        creator=peer(case,firm_role="operator",book_role="editor"), reviewer=peer(case,firm_role="reviewer",book_role="reviewer"),
        db=case.db, manager=case.actor, service=DocumentService(case.db), book={"id": case.book}
    )


@pytest.mark.parametrize(
    "scenario",
    [
        guard.test_prior_oa_goes_to_exception,
        guard.test_invoice_review_rechecks_oa_after_suggestion,
        guard.test_oa_after_accrual_cannot_create_duplicate_document,
    ],
)
def test_oa_accrual_order(ledger, tmp_path, scenario):
    scenario(ledger, tmp_path)


@pytest.mark.parametrize("disable", [True, False])
def test_approved_draft_recovery(ledger, monkeypatch, disable):
    check_recovery(ledger.db, ledger.manager, ledger.book["id"], monkeypatch, disable,ledger.creator,ledger.reviewer)


def test_retired_template_on_resume(ledger, monkeypatch):
    followups.test_retired_template_is_not_reused_on_resume(ledger, monkeypatch)
