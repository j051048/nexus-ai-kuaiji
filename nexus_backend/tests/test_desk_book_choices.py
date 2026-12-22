"""Dropdown reads keep the accounting workbench's live authorization, not its aggregations."""

import pytest
from app.accounting.domain import AccountingError
from test_business import business  # noqa: F401


def check_choices(ledger, actors, monkeypatch):
    from app.accounting import service as accounting

    expected = []
    for actor in actors:
        page = ledger.workbench(actor, limit=100)
        expected.append(
            [
                {key: value for key, value in book.items() if not key.endswith("_count")}
                for book in page["books"]
            ]
        )
    assert len(expected[0]) >= 2
    assert len(expected[1]) == 1
    assert not expected[2]

    def unexpected_stats(*args, **kwargs):
        pytest.fail("dropdown read tried to compute accounting totals")

    monkeypatch.setattr(accounting, "health_cte", unexpected_stats)
    for actor, books in zip(actors, expected):
        for offset in range(len(books) + 1):
            page = ledger.workbench(actor, limit=1, offset=offset, choices_only=True)
            assert page["books"] == books[offset : offset + 1]
            assert page["pagination"] == dict(
                limit=1, offset=offset, total=len(books), has_more=offset + 1 < len(books)
            )
            assert "stats" not in page
    for incompatible in (
        dict(filter="pending"),
        dict(search="查询"),
        dict(focus_book_id=expected[0][0]["id"]),
    ):
        with pytest.raises(AccountingError):
            ledger.workbench(actors[0], choices_only=True, **incompatible)


def test_choices_keep_whole_authorized_set_and_permissions(business, monkeypatch):
    c = business
    check_choices(
        c.ledger,
        [c.manager, c.actors["cashier"], c.actors["employee"], c.actors["accountant"]],
        monkeypatch,
    )
