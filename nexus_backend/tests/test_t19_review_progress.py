import pytest
from app.accounting.domain import AccountingError
from app.observability.insights import FirmInsightsService
from test_business import business  # noqa: F401


def check_progress(c, reviewer, cashier):
    service = FirmInsightsService(c.db)
    with pytest.raises(AccountingError) as denied:
        service.overview(reviewer, "2026-10")
    assert denied.value.status == 403
    result = service.review_progress(reviewer, "2026-10")
    assert set(result) == {"period", "generated_on", "close_matrix"}
    assert [r["book_id"] for r in result["close_matrix"]] == [c.book["id"]]
    assert result["close_matrix"][0]["review_pending"] == 0
    assert result["close_matrix"][0]["steps"]["close"]["status"] == "pending"
    assert service.review_progress(reviewer, "2026-11")["close_matrix"] == []
    with pytest.raises(AccountingError) as denied:
        service.review_progress(cashier, "2026-10")
    assert denied.value.status == 403
    c.directory.revoke_book_member(c.manager, c.book["id"], reviewer.user_id)
    with pytest.raises(AccountingError) as denied:
        service.review_progress(reviewer, "2026-10")
    assert denied.value.status == 403


def test_progress_excludes_other_company_and_revoked_books(business):
    check_progress(business, business.actors["accountant"], business.actors["cashier"])
