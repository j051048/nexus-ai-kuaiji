"""Role filtering must precede totals, ordering and pagination."""

import pytest
from app.accounting.domain import AccountingError
from test_stage12_workspace import business, workspace  # noqa: F401


def test_desk_filter_before_paging_and_counting(business, monkeypatch):
    c = business
    actor = c.actors["cashier"]
    svc = workspace(c)
    assert "cashier" in svc.profile(actor)["work_perspectives"]

    # Isolate the consumer with 60 higher priority tasks from another lane.
    def projected(*args):
        return (
            """WITH RECURSIVE seq(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM seq WHERE n<62),
        edit_books AS (SELECT b.* FROM books b WHERE 1=0),
        tasks AS (SELECT CASE WHEN n<=60 THEN 'review' ELSE 'writeoff' END AS kind,
        CAST(n AS TEXT) AS ref, ? AS company_id, ? AS book_id,
        NULL AS event_id, NULL AS draft_id, NULL AS batch_id, '流水' AS title, 'open' AS state,
        CASE WHEN n<=60 THEN 0 ELSE 1 END AS priority, NULL AS due_on,
        '2026-10-01' AS updated_at, 'action' AS bucket, '核销' AS action_label,
        '出纳' AS responsible, -123 AS amount_cents FROM seq) """,
            [c.company["id"], c.book["id"]],
        )

    monkeypatch.setattr(svc, "_query", projected)
    monkeypatch.setattr(svc, "_projected_query", projected)
    monkeypatch.setattr(svc, "_decorate_task_envelopes", lambda *_: None)
    for page in range(2):
        data = svc.list(actor, perspective="cashier", period="2026-10", limit=1, offset=page)
        assert data["pagination"]["total"] == data["counts"]["action"] == 2
        assert data["tasks"][0]["ref"] == str(61 + page)
        assert data["tasks"][0]["amount"] == "-1.23"
    assert svc.list(actor, perspective="cashier", period="2026-11")["pagination"]["total"] == 0
    assert svc.list(actor, perspective="cashier", company_id=c.other["id"])["counts"] == {}


def test_employee_never_gets_financial_desk(business):
    actor = business.actors["employee"]
    service = workspace(business)
    assert not service.profile(actor).get("work_perspectives")
    with pytest.raises(AccountingError) as denied:
        service.list(actor, perspective="management")
    assert denied.value.status == 403
