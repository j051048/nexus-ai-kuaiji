"""Shadow drafts must agree with a human-reviewed document before activation."""

from concurrent.futures import ThreadPoolExecutor
import pytest
from app.accounting.domain import AccountingError
from app.automation.models import SettingsUpdate, SuggestionConfirm
from app.automation.service import AutomationService
from app.documents.models import DocumentApprove, DocumentSubmit, DocumentUpdate, DocumentReject
from test_c7c8_automation import docs, _base_docs, _income_request

INCOME = "income_confirmation"


def enable(book, version=0, kind=INCOME):
    return SettingsUpdate(
        book_id=book,
        l3_enabled=True,
        l3_whitelist=[kind],
        reason="抽样核对通过，按本账套试用",
        expected_version=version,
    )


def trial(service, author, reviewer, request, *, change=None, reject=False):
    run = service.run_document_classification(author, request)
    suggestion = run["suggestions"][0]
    if run["l3_auto_drafts"]:
        created = run["l3_auto_drafts"][0]["result"]
    else:
        created = service.confirm(author, suggestion["id"], SuggestionConfirm(expected_version=1))[
            "result"
        ]
    doc = created["document_id"]
    version = created["version"]
    if change:
        lines = suggestion["payload"]["document"]["lines"]
        if change == "amount":
            lines[0]["amount"] = "114.00"
            lines[1]["amount"] = "101.00"
        if change == "aux":
            lines[1]["payload"] = {"department": "模拟部门"}
        if change == "account":
            lines[1]["account_code"] = "6602"
        version = service.documents.update(
            author, request.book_id, doc, DocumentUpdate(expected_version=version, lines=lines)
        )["version"]
    submitted = service.documents.submit(
        author, request.book_id, doc, DocumentSubmit(expected_version=version)
    )
    if reject:
        return service.documents.reject(
            reviewer,
            request.book_id,
            doc,
            DocumentReject(expected_version=submitted["version"], note="收入需要重查"),
        )
    return service.documents.approve(
        reviewer, request.book_id, doc, DocumentApprove(expected_version=submitted["version"])
    )


def trial_id(s, actor, b, kind=INCOME):
    return {kind: s.settings(actor, b)["draft_paths"][kind]["control_id"]}


def prime(service, author, reviewer, request):
    return trial(
        service,
        author,
        reviewer,
        request.model_copy(
            update={
                "source_ref": "sample-" + request.source_ref,
                "idempotency_key": None,
                "counterparty": "合成独立对照户",
            }
        ),
    )


def test_untrusted_new_reference_does_not_repeat_same_business(docs):
    s, b = AutomationService(docs.db), docs.book["id"]
    prime(s, docs.creator, docs.reviewer, _income_request(b))
    s.update_settings(
        docs.manager, enable(b).model_copy(update={"trial_ids": trial_id(s, docs.manager, b)})
    )
    one = s.run_document_classification(docs.creator, _income_request(b))
    assert one["l3_auto_drafts"][0]["status"] == "confirmed"
    another = s.run_document_classification(
        docs.creator, _income_request(b, source_ref="other-number")
    )
    assert another["suggestions"][0]["status"] == "manual_review"
    assert not s.settings(docs.manager, b)["l3_enabled"]


def test_no_permission_from_legacy_switch_or_unreviewed_draft(docs):
    s, b = AutomationService(docs.db), docs.book["id"]
    with pytest.raises(AccountingError, match="对照"):
        s.update_settings(docs.manager, enable(b))
    suggestion = s.run_document_classification(docs.creator, _income_request(b))["suggestions"][0]
    assert suggestion["level"] == "L2"
    s.confirm(docs.creator, suggestion["id"], SuggestionConfirm(expected_version=1))
    with pytest.raises(AccountingError, match="对照"):
        s.update_settings(docs.manager, enable(b))
    assert s.settings(docs.manager, b)["draft_paths"][INCOME]["state"] == "observing"


@pytest.mark.parametrize("change", ["aux", "account", "amount"])
def test_compare_real_approved_lines(docs, change):
    s, b = AutomationService(docs.db), docs.book["id"]
    trial(s, docs.creator, docs.reviewer, _income_request(b), change=change)
    path = s.settings(docs.manager, b)["draft_paths"][INCOME]
    assert path["state"] == "stopped" and change in path["differences"]
    with pytest.raises(AccountingError, match="对照"):
        s.update_settings(docs.manager, enable(b))


def check_gate(db, manager, creator, reviewer, b):
    s = AutomationService(db)
    prime(s, creator, reviewer, _income_request(b))
    assert s.settings(manager, b)["draft_paths"][INCOME]["state"] == "matched"
    sample = s.settings(manager, b)["draft_paths"][INCOME]["control_id"]

    def activate(_):
        try:
            return s.update_settings(
                manager, enable(b).model_copy(update={"trial_ids": {INCOME: sample}})
            )["version"]
        except AccountingError as error:
            return error.status

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(activate, range(2))) == [1, 409]
    request = _income_request(b)
    first = s.run_document_classification(creator, request)
    assert first["l3_auto_drafts"][0]["result"]["status"] == "draft"
    assert not s.run_document_classification(creator, request)["l3_auto_drafts"]
    assert s.settings(manager, b)["draft_paths"][INCOME]["state"] == "enabled"
    conflict = s.run_document_classification(
        creator, _income_request(b, source_ref=" DOC-1 ", amount="300.00")
    )
    assert conflict["suggestions"][0]["status"] == "manual_review"
    assert not conflict["l3_auto_drafts"]
    state = s.settings(manager, b)
    assert state["draft_paths"][INCOME]["state"] == "stopped" and not state["l3_enabled"]
    with pytest.raises(AccountingError, match="对照"):
        s.update_settings(manager, enable(b, state["version"]))
    with db.transaction(actor=manager) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting_documents WHERE book_id=? AND status='draft'", (b,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting_document_vouchers WHERE book_id=?", (b,)
            ).fetchone()[0]
            == 0
        )


def test_independent_trial_duplicate_halt(docs):
    check_gate(docs.db, docs.manager, docs.creator, docs.reviewer, docs.book["id"])


def test_self_activation_and_missing_source(docs):
    s, b = AutomationService(docs.db), docs.book["id"]
    prime(s, docs.manager, docs.reviewer, _income_request(b))
    with pytest.raises(AccountingError) as denied:
        s.update_settings(docs.manager, enable(b))
    assert denied.value.status == 403
    trial(s, docs.creator, docs.reviewer, _income_request(b, source_ref=""))
    with pytest.raises(AccountingError):
        s.update_settings(docs.manager, enable(b))


def test_superseded_comparison_and_revoked_rules_cannot_enable(docs):
    s, b = AutomationService(docs.db), docs.book["id"]
    prime(s, docs.creator, docs.reviewer, _income_request(b))
    stale = enable(b).model_copy(update={"trial_ids": trial_id(s, docs.manager, b)})
    trial(s, docs.creator, docs.reviewer, _income_request(b, source_ref="002"))
    with pytest.raises(AccountingError, match="对照记录已变化"):
        s.update_settings(docs.manager, stale)
    current = enable(b).model_copy(update={"trial_ids": trial_id(s, docs.manager, b)})
    s.update_settings(docs.manager, current)
    with docs.db.transaction(write=True, actor=docs.manager) as conn:
        conn.execute(
            "UPDATE accounts SET auxiliary_requirements=? WHERE book_id=? AND code='6001'",
            ('["department"]', b),
        )
    assert not s.settings(docs.manager, b)["l3_enabled"]
    changed = s.run_document_classification(docs.creator, _income_request(b, amount="300.00"))
    assert not changed["l3_auto_drafts"] and changed["suggestions"][0]["status"] == "manual_review"


def test_rejected_auto_draft_pauses_future_work(docs):
    s, b = AutomationService(docs.db), docs.book["id"]
    prime(s, docs.creator, docs.reviewer, _income_request(b))
    s.update_settings(
        docs.manager, enable(b).model_copy(update={"trial_ids": trial_id(s, docs.manager, b)})
    )
    trial(s, docs.creator, docs.reviewer, _income_request(b), reject=True)
    assert not s.settings(docs.manager, b)["l3_enabled"]
    assert not s.run_document_classification(
        docs.creator, _income_request(b, source_ref="DOC-555")
    )["l3_auto_drafts"]
