"""Real posted vouchers; a review is not a file download grant."""

import pytest
from test_fix03_tplus_export_authority import (
    docs,
    _approved_document,
    _generate_and_post,
    _member,
    DutyRoleService,
    DirectoryService,
    TplusService,
    ExportBatchCreate,
    AccountingError,
)


def test_archive_requires_exact_live_handoff(docs):
    service = TplusService(docs.db)
    book = docs.book["id"]
    _generate_and_post(docs, _approved_document(docs, summary="独立复核后交接"))
    a = _member(docs, "archive-test", "reviewer", "viewer")
    e = docs.reviewer
    DutyRoleService(docs.db).grant(
        docs.manager, book, a.user_id, role="archive_manager", reason="测试独立归档授权"
    )
    req = ExportBatchCreate(book_id=book, dataset="vouchers", idempotency_key="split-fixture")
    for actor in (a, e):
        with pytest.raises(AccountingError) as denied:
            service.create_batch(actor, req)
        assert denied.value.status == 403
    with pytest.raises(AccountingError):
        service.review_preview(a, req)
    view = service.review_preview(e, req)
    assert "content" not in view
    with pytest.raises(AccountingError):
        service.authorize_export(e, req.model_copy(update={"preview_digest": "0" * 64}))
    signed = req.model_copy(update={"preview_digest": view["digest"]})
    grant = service.authorize_export(e, signed)
    assert grant == service.authorize_export(e, signed)
    assert service.overview(a, book)["review_grant"] == grant
    cmd = ExportBatchCreate(**grant)
    with pytest.raises(AccountingError):
        service.create_batch(e, cmd)
    with pytest.raises(AccountingError):
        service.create_batch(a, cmd.model_copy(update={"dataset": "trial_balance"}))
    with pytest.raises(AccountingError):
        service.create_batch(a, cmd.model_copy(update={"idempotency_key": "another"}))
    result = service.create_batch(a, cmd)
    assert result["content_available"] and result["batch"]["created_by"] == a.user_id
    assert service.create_batch(a, cmd)["idempotent_replay"]
    with pytest.raises(AccountingError):
        service.get_batch_content(e, result["batch"]["id"])
    _generate_and_post(docs, _approved_document(docs, summary="预览后新增凭证"))
    with pytest.raises(AccountingError):
        service.create_batch(a, cmd)
    with pytest.raises(AccountingError):
        service.get_batch_content(a, result["batch"]["id"])
    req = req.model_copy(update={"idempotency_key": "next"})
    updated = service.review_preview(e, req)
    fresh = service.authorize_export(
        e, req.model_copy(update={"preview_digest": updated["digest"]})
    )
    DirectoryService(docs.db).revoke_book_member(docs.manager, book, e.user_id)
    with pytest.raises(AccountingError):
        service.create_batch(a, ExportBatchCreate(**fresh))
