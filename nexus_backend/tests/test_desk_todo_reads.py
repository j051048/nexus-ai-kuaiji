"""Bound live permission reads and keep per-book scopes on the shared desk."""

from app.documents.models import DocumentCreate
from app.documents.service import DocumentService
from test_business import business  # noqa: F401
from test_queue_workflow import queue_case  # noqa: F401
from test_intelligence_workflow import ai_case  # noqa: F401
from test_p1_02_document_vouchers import _balanced_lines


def check_reads(db, actor, books, monkeypatch):
    service = DocumentService(db)
    for book in books:
        service.create(
            actor,
            book,
            DocumentCreate(
                document_type="income_confirmation",
                document_date="2026-10-15",
                summary="合成收款",
                counterparty="模拟车队",
                lines=_balanced_lines(),
            ),
        )
    with db.transaction(actor=actor) as conn:
        company_id = service.access.book(conn, actor, books[0])["company_id"]
    reported = []
    metric = db.metrics.record

    def observed(**event):
        reported.append(event["company_id"])
        metric(**event)

    monkeypatch.setattr(db.metrics, "record", observed)
    calls = []
    access = service.access._access_rows

    def record(conn, principal, ids):
        calls.append(ids)
        return access(conn, principal, ids)

    monkeypatch.setattr(service.access, "_access_rows", record)
    result = service.todos(actor, perspective="accountant", limit=1)
    assert result["total"] == 2 and result["has_more"]
    assert reported[-1] is None
    assert result["counts"] == {"review": 0, "author": 2}
    assert len(calls) == 1 and set(calls[0]) == set(books)
    other = service.todos(actor, perspective="accountant", offset=1)
    assert {r["book_id"] for r in result["items"] + other["items"]} == set(books)
    assert calls[1] == calls[0]
    assert service.todos(actor, perspective="accountant", book_id=books[0])["total"] == 1
    assert list(calls[2]) == [books[0]]
    assert reported[-1] == company_id
    assert service.todos(actor, perspective="reviewer")["total"] == 0
    assert service.todos(actor, perspective="accountant", period="2025-07")["total"] == 0


def test_personal_desk_uses_one_live_access_query(business, monkeypatch):
    c = business
    check_reads(c.db, c.manager, [c.book["id"], c.other_book["id"]], monkeypatch)


def test_review_desk_does_not_plan_export_or_ocr(business, monkeypatch):
    from test_stage12_workspace import workspace

    check_desk_branches(workspace(business), business.manager, monkeypatch)


def check_desk_branches(service, actor, monkeypatch):
    from test_stage19_request_reads import count_statements

    real_gates = service._task_gates
    for projected in (False, True):

        def gates(conn, actor, clean=projected):
            role, allowed, _ = real_gates(conn, actor)
            return role, allowed, clean

        monkeypatch.setattr(service, "_task_gates", gates)
        with count_statements(service.db, monkeypatch) as statements:
            service.list(actor, perspective="reviewer", limit=1)
            service.list(actor, perspective="archive", limit=1)
            service.list(actor, limit=1)
        review, archive, every = [s for s in statements if "matching_count AS" in s]
        assert ("FROM workspace_task_projections p" in review) == projected
        assert "'review' AS kind" in review and "'bank_intake' AS kind" in review
        assert "'export' AS kind" not in review and "'ocr' AS kind" not in review
        assert "'export' AS kind" in archive and "'review' AS kind" not in archive
        assert "'bank_intake' AS kind" not in archive
        if not projected:
            # The live anti-join must not rescan RLS-protected jobs per draft.
            assert "proposal_jobs j WHERE j.draft_id=e.id" not in review
            assert "active_proposals" in review and "active_proposals" not in archive
            if service.db.dialect == "postgres":
                assert "active_proposals AS MATERIALIZED" in review
        assert "'export' AS kind" in every and "'review' AS kind" in every


def test_active_proposal_hides_only_its_draft_from_reviewer(queue_case):
    from test_intelligence_workflow import create_event, handoff
    from test_stage12_workspace import bank
    from test_stage14_agent_workspace import services

    c = queue_case
    svc, _ = services(c)
    unrelated = bank(c)
    c.business.proposal_queue = c.queue.proposals
    queued = handoff(c, create_event(c))
    pending = svc.list(c.manager, kind="review", perspective="reviewer", use_projection=False)
    assert queued["draft_id"] != unrelated["id"]
    assert [row["ref"] for row in pending["tasks"]] == [unrelated["id"]]
    assert pending["review_count"] == 1
