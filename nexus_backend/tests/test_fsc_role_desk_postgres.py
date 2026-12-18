import pytest
from app.accounting.domain import AccountingError
from app.accounting.service import AccountingService
from app.business.service import BusinessService
from test_stage12_workspace import workspace
from test_opt02_fix01_postgres import pg_migrated, pg_case, APP_URL, ADMIN_URL  # noqa: F401

pytestmark = pytest.mark.skipif(not APP_URL or not ADMIN_URL, reason="isolated PG only")


def test_role_documents(pg_case):
    from test_fsc_desk_document import verify_personal_docs

    verify_personal_docs(pg_case.db, pg_case.manager, pg_case.book)


def test_role_revalidated_before_queue_projection(pg_case):
    c = pg_case
    c.ledger = AccountingService(c.db)
    c.service = BusinessService(c.db)
    desk = workspace(c)
    assert desk.profile(c.cashier)["work_perspectives"] == ["cashier"]
    assert "reviewer" in desk.profile(c.approver)["work_perspectives"]
    assert desk.list(c.cashier, perspective="cashier", period="2026-10")["tasks"] == []
    for role in ("management", "tax", "reviewer", "archive"):
        with pytest.raises(AccountingError) as denied:
            desk.list(c.cashier, perspective=role)
        assert denied.value.status == 403
