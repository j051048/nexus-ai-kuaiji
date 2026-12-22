import pytest
from app.accounting.domain import AccountingError
from app.observability.insights import FirmInsightsService
from test_business import business  # noqa: F401


def check_progress(c, reviewer, cashier):
    service = FirmInsightsService(c.db)
    with pytest.raises(AccountingError) as denied:
        service.overview(reviewer, "2026-10")
    assert denied.value.status == 403
    from app.accounting.queries import inactive_source_sql
    from test_stage19_request_reads import count_statements

    with pytest.MonkeyPatch.context() as patch, count_statements(c.db, patch) as statements:
        result = service.review_progress(reviewer, "2026-10")
    # Repeating the RLS-aware function per metric took 10s for the five-book fixture.
    assert sum(sql.count(inactive_source_sql(c.db.dialect)) for sql in statements) == 1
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


def test_progress_does_not_load_access_per_book_twice(business, monkeypatch):
    c = business
    service = FirmInsightsService(c.db)
    calls = []
    original = service.access.book

    def counted(*args, **kwargs):
        calls.append(args[2])
        return original(*args, **kwargs)

    monkeypatch.setattr(service.access, "book", counted)
    rows = service.review_progress(c.actors["accountant"], "2026-10")["close_matrix"]
    assert [r["book_id"] for r in rows] == [c.book["id"]]
    assert not calls, "authorization should be batched before reading and returning rows"


def test_progress_excludes_other_company_and_revoked_books(business):
    check_progress(business, business.actors["accountant"], business.actors["cashier"])
