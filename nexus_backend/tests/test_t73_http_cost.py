"""Keep book reads bounded without caching permission results."""

from contextlib import contextmanager

import pytest
from app.accounting.domain import AccountingError
from app.accounting.seed import LOCAL_ACTOR
from test_accounting import book, client, import_rows, row, service  # noqa: F401


@pytest.mark.parametrize("focused", [False, True])
def test_query_once_for_filter_and_page(service, book, monkeypatch, focused):
    import_rows(service, book, [row(external_id=str(i)) for i in range(5)])
    service.suggestions(LOCAL_ACTOR, book)
    previous = service.get_book(LOCAL_ACTOR, book, summaries=True)
    assert previous["book"]["pending_count"] == 5
    target = previous["drafts"][3]
    sql = []
    original = service.db.transaction

    @contextmanager
    def traced(*args, **kwargs):
        with original(*args, **kwargs) as conn:
            conn.set_trace_callback(sql.append)
            try:
                yield conn
            finally:
                conn.set_trace_callback(None)

    monkeypatch.setattr(service.db, "transaction", traced)
    result = service.get_book(
        LOCAL_ACTOR,
        book,
        limit=2,
        offset=16,
        source_offset=21,
        filter="approved",
        focus_draft_id=target["id"] if focused else None,
        summaries=True,
    )
    assert result["book"] == previous["book"]
    assert result["source_page_ids"] == []
    assert result["source_pagination"]["total"] == 5
    if focused:
        assert result["pagination"] == dict(limit=2, offset=2, total=5, has_more=True)
        assert result["drafts"] == previous["drafts"][2:4]
        assert {s["id"] for s in result["sources"]} == {d["source_id"] for d in result["drafts"]}
    else:
        assert not result["drafts"] and not result["sources"]
        assert result["pagination"] == dict(limit=2, offset=16, total=0, has_more=False)
    assert sum("WITH visible_books" in q for q in sql) == 1


def test_empty_and_missing_focus(service, book):
    result = service.get_book(LOCAL_ACTOR, book)
    assert result["book"]["pending_count"] == 0 and not result["drafts"]
    assert not result["sources"] and not result["pagination"]["total"]
    with pytest.raises(AccountingError) as err:
        service.get_book(LOCAL_ACTOR, book, focus_draft_id="missing")
    assert err.value.status == 404


def test_import_rechecks_edit_under_lock_without_extra_read(client, monkeypatch):
    client.headers["Authorization"] = "Bearer " + client.get("/api/session").json()["token"]
    key = client.post("/api/books", json={"name": "权限复验", "period": "2026-10"}).json()["id"]
    svc = client.app.state.service
    checks = []
    orig = svc.access.book

    def counted(conn, actor, book_id, capability="read"):
        checks.append(capability)
        return orig(conn, actor, book_id, capability)

    monkeypatch.setattr(svc.access, "book", counted)
    res = client.post(
        f"/api/books/{key}/imports",
        json={"source_name": "凭据", "rows": [row().model_dump(mode="json")]},
    )
    assert res.status_code == 200 and res.json()["imported"] == 1
    assert checks == ["read", "edit"]
    assert client.post("/api/books/not-permitted/imports", json={}).status_code == 404


def test_lock_hint_never_allows_another_company(service, book):
    from app.accounting.models import ImportRequest

    with pytest.raises(AccountingError) as err:
        service.import_sources(
            LOCAL_ACTOR,
            book,
            ImportRequest(source_name="错企业", rows=[row()]),
            lock_company_id="other",
        )
    assert err.value.status == 409
    assert not service.get_book(LOCAL_ACTOR, book)["sources"]


def test_import_permission_revoked_after_precheck(client, monkeypatch):
    client.headers["Authorization"] = "Bearer " + client.get("/api/session").json()["token"]
    key = client.post("/api/books", json={"name": "撤权", "period": "2026-10"}).json()["id"]
    svc = client.app.state.service
    orig = svc.access.book

    def revoked(conn, actor, book_id, capability="read"):
        if capability == "edit":
            raise AccountingError("账套已撤权", 403)
        return orig(conn, actor, book_id, capability)

    monkeypatch.setattr(svc.access, "book", revoked)
    res = client.post(
        f"/api/books/{key}/imports",
        json={"source_name": "凭据", "rows": [row().model_dump(mode="json")]},
    )
    assert res.status_code == 403
    assert not client.get(f"/api/books/{key}").json()["sources"]


def test_single_book_postgres_restricts_lines_before_aggregation():
    from app.accounting.queries import health_cte

    scope = "SELECT id FROM books WHERE id=?"
    sql = health_cte(scope, "postgres", single_book=True)
    assert "FROM book_drafts target" in sql
    assert "l.draft_id=target.id AND l.book_id=target.book_id" in sql
    assert "FROM book_drafts d" in sql
    # Bulk pages must still aggregate all authorized books in one pass.
    for other in (health_cte(scope, "postgres"), health_cte(scope, "sqlite", single_book=True)):
        assert "FROM draft_lines l JOIN visible_books" in other
        assert "LATERAL" not in other


def test_fixture_uses_imported_source_even_when_new_draft_sorts_last(service, book, monkeypatch):
    from uuid import UUID

    from test_accounting import make_draft

    # Source and draft identifiers are random, not a creation sequence.
    ids = iter((100, 101, 10, 11))
    monkeypatch.setattr("app.accounting.service.uuid4", lambda: UUID(int=next(ids)))
    first = make_draft(service, book)
    second = make_draft(service, book, external_id="bank-001:0002", evidence_ref="second")
    assert second["id"] < first["id"]
    assert second["source_id"] != first["source_id"]
    assert second["evidence_ref"] == "second"
