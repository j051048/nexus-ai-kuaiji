"""Verify focused paging, book counts and foreign-tenant denial with RLS enabled."""

import pytest
from app.accounting.domain import AccountingError
from test_postgres_integration import case, peer, postgres, pytestmark, request  # noqa: F401


def test_summary_and_focus_use_the_same_book_snapshot(case):
    svc, actor, key = case.service, case.actor, case.book
    for i in range(3):
        svc.import_sources(
            actor,
            key,
            request(external_id=f"item-{i}", amount=f"{i + 1}.00"),
            lock_company_id=case.company,
        )
    svc.suggestions(actor, key)
    items = svc.get_book(actor, key, summaries=True)
    assert items["book"]["pending_count"] == 3
    target = items["drafts"][-1]
    focused = svc.get_book(
        actor,
        key,
        limit=2,
        filter="approved",
        focus_draft_id=target["id"],
        source_offset=20,
        summaries=True,
    )
    assert focused["book"] == items["book"]
    assert focused["pagination"] == dict(total=3, limit=2, offset=2, has_more=False)
    assert focused["drafts"] == [target]
    assert not focused["source_page_ids"] and focused["sources"][0]["id"] == target["source_id"]
    empty = svc.get_book(actor, key, filter="approved", offset=20)
    assert not empty["drafts"] and empty["book"] == items["book"]
    with pytest.raises(AccountingError) as blocked:
        svc.get_book(peer(case, other_firm=True), key, focus_draft_id=target["id"])
    assert blocked.value.status == 404
