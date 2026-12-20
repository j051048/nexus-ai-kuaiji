from types import SimpleNamespace
import pytest
from app.accounting.domain import AccountingError
from app.agent.investigation import current_source_version
from app.cases.service import CaseService
from app.exception_pool.inspections import inspections
from app.monthly.cockpit import CloseCockpitService
from test_business import business
from test_stage25_service_plans import generated, ServicePlansService


@pytest.fixture
def restricted(business):
    c = SimpleNamespace(
        db=business.db,
        owner=business.manager,
        employee=business.actors["employee"],
        reviewer=business.actors["accountant"],
        book=business.book["id"],
        plans=ServicePlansService(business.db, business.ledger, business.service),
    )
    generated(c)
    report = inspections(c.db, c.owner, c.book, refresh=True)
    c.item = next(check for check in report["checks"] if check["code"] == "materials")["pool_ids"][
        0
    ]
    c.cashier = business.actors["cashier"]
    return c


def test_investigation_does_not_accept_hidden_pool_item_as_invoice(business, restricted):
    with pytest.raises(AccountingError) as err:
        current_source_version(
            business.ledger, restricted.cashier, business.book, "invoice_exception", restricted.item
        )
    assert err.value.status == 404


def test_close_overview_hides_restricted_inspection_count(business, restricted):
    cockpit = CloseCockpitService(
        business.db, business.ledger, CaseService(business.db, business.service)
    )

    def count(actor):
        items = cockpit.cockpit(actor, business.book["period"])["items"]
        return next(r for r in items if r["book_id"] == restricted.book)["exceptions"]["open_pool"]

    assert count(restricted.owner) == 1
    assert count(restricted.cashier) == 0
