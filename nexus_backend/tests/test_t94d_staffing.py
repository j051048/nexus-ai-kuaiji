"""T94-D: the advertised replacement must be able to perform this very action."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.accounting.admin_service import AdminService
from app.accounting.admin_staffing import staffing
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.accounting.review_delegations import (
    ReviewDelegationRevoke,
    ReviewDelegationService,
    ReviewDelegationWrite,
)
from test_business import business  # noqa: F401
from test_tax_workpaper import tax  # noqa: F401
from test_opt07_writeoff import case as bank_case, _user, CD_STATEMENT_HEADER  # noqa: F401
from test_opt08_tax_external_facts import (
    case,  # noqa: F401
    _prepare_vat_confirmed,
    _register_receipt,
    _verify_fund,
    _verify_receipt,
)
from test_t77_handoffs import handover
from test_p1_02_document_vouchers import docs, _approved_document  # noqa: F401


def _actions(db, manager, bid, absent=None):
    rows = staffing(AdminService(db), manager, "2026-10", absent, actions=True)["rows"]
    return {a["ref"]: a for b in rows if b["book_id"] == bid for a in b["actions"]}


def _reserve(c):
    book = c.book["id"]
    u = _user(c.directory, "reserve-" + uuid4().hex)
    c.directory.grant_firm_member(c.manager, FirmMemberGrant(email=u.email, role="reviewer"))
    c.directory.grant_book_member(c.manager, book, u.user_id, BookMemberGrant(role="viewer"))
    service = ReviewDelegationService(c.db)
    now = datetime.now(timezone.utc)
    requested = service.create(
        c.actor_accountant,
        book,
        ReviewDelegationWrite(
            to_user_id=u.user_id,
            starts_at=(now - timedelta(minutes=2)).isoformat(),
            ends_at=(now + timedelta(hours=1)).isoformat(),
            reason="临时独立复核交接",
        ),
    )
    service.approve(c.manager, book, requested["id"])
    return Actor(u.user_id, c.manager.firm_id), requested["id"]


def test_ledger_delegation_does_not_grant_tax_verification(case):
    ret = _prepare_vat_confirmed(case)
    receipt = _register_receipt(case, ret, "filing", "T94D-TAX-01", "30.00")
    reserve, _ = _reserve(case)
    with pytest.raises(AccountingError) as denied:
        _verify_receipt(case, receipt, actor=reserve)
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as denied:
        _verify_fund(case, receipt, "not-a-bank-line", actor=reserve)
    assert denied.value.status == 403


def test_t107_tax_pending_in_reviewer_queue(case):
    from types import SimpleNamespace
    from test_stage12_workspace import workspace
    from app.accounting.service import AccountingService
    from app.business.service import BusinessService

    w = workspace(
        SimpleNamespace(
            db=case.db, ledger=AccountingService(case.db), service=BusinessService(case.db)
        )
    )
    ret = _prepare_vat_confirmed(case)
    receipt = _register_receipt(case, ret, "filing", "T107-TAX-Q", "30.00")
    book = case.book["id"]

    def refs(actor, projected):
        data = w.list(
            actor, perspective="reviewer", book_id=book, use_projection=projected, q="回执核验"
        )
        return [i["ref"] for i in data["tasks"] if i["state"] == "tax_receipt"]

    u = _user(case.directory, "independent-" + uuid4().hex)
    case.directory.grant_firm_member(case.manager, FirmMemberGrant(email=u.email, role="reviewer"))
    case.directory.grant_book_member(
        case.manager, book, u.user_id, BookMemberGrant(role="reviewer")
    )
    independent = Actor(u.user_id, case.manager.firm_id)
    for mode in [True, False]:
        assert refs(case.actor_accountant, mode) == []
        assert refs(case.manager, mode) == []
        assert refs(independent, mode) == [receipt["id"]]
    _verify_receipt(case, receipt, actor=independent)
    assert refs(independent, True) == []


def check_bank(c):
    flow, bid, tid, fp = handover(c)
    with pytest.raises(AccountingError) as denied:
        _actions(c.db, c.tax, bid)
    assert denied.value.status == 403
    action = _actions(c.db, c.manager, bid)[tid]
    # The opaque intake ID can contain "6222". Match every permitted field
    # exactly so neither bank details nor additional fields can leak.
    assert action == {
        "kind": "bank_receipt",
        "ref": tid,
        "label": "银行回单登记",
        "candidates": [{"user_id": c.maker.user_id, "name": "wo-maker", "until": None}],
        "reason": "",
        "next": "",
    }
    gap = _actions(c.db, c.manager, bid, c.maker.user_id)[tid]
    assert not gap["candidates"] and gap["reason"] and gap["next"]
    flow.register(c.maker, bid, tid, fp)
    assert tid not in _actions(c.db, c.manager, bid)


def test_bank_handoff_lives_until_registered(bank_case):
    check_bank(bank_case)


def test_bank_statement_requires_distinct_reviewer(bank_case):
    from app.writeoff.intake import Upload

    c = bank_case
    flow, bid, _, _ = handover(c)
    for index, author in enumerate((c.viewer, c.reviewer)):
        upload = Upload(
            book_id=bid,
            bank="chengdu_bank",
            kind="bank_statement",
            bank_account_id=c.bank_account["id"],
            account="622200009999",
            filename="合成银行流水.csv",
            content=CD_STATEMENT_HEADER
            + f"\nPT94-{index},2026-10-05,合成回单公司,622200009999,模拟驾驶员,622200001112,贷,387.15,1387.15,规费,十月规费,HT-06,",
            date_from="2026-10-05",
            date_to="2026-10-05",
        )
        fp = flow.preview(author, upload)["fingerprint"]
        task = flow.submit(author, upload, fp)["id"]
        action = _actions(c.db, c.manager, bid)[task]
        expected = [] if index else [c.reviewer.user_id]
        assert [u["user_id"] for u in action["candidates"]] == expected
        assert not _actions(c.db, c.manager, bid, c.reviewer.user_id)[task]["candidates"]


def test_tax_receipt_no_eligible_person_until_an_independent_reviewer_is_granted(case):
    ret = _prepare_vat_confirmed(case)
    receipt = _register_receipt(case, ret, "filing", "T94D-TAX-02", "30.00")
    reserve, _ = _reserve(case)
    bid = case.book["id"]
    action = _actions(case.db, case.manager, bid)[receipt["id"]]
    assert action["kind"] == "tax_receipt" and not action["candidates"]
    assert "核验" in action["reason"] and "T94D-TAX-02" not in str(action)
    assert not _actions(case.db, case.manager, case.other_book["id"])
    case.directory.grant_book_member(
        case.manager, bid, reserve.user_id, BookMemberGrant(role="reviewer")
    )
    qualified = _actions(case.db, case.manager, bid)[receipt["id"]]["candidates"]
    assert [c["user_id"] for c in qualified] == [reserve.user_id]
    _verify_receipt(case, receipt, actor=reserve)
    assert receipt["id"] not in _actions(case.db, case.manager, bid)


def test_full_five_person_roster_still_stops_on_registration_conflict(case):
    from app.accounting.duty_roles import DutyRoleService
    from app.documents.roles import DocumentVoucherRoleService
    from app.tax.filings import record

    c = case
    bid = c.book["id"]
    ret = _prepare_vat_confirmed(c)
    # Fixture supplies D (cashier) and E (reviewer). Add distinct A, B and C.
    for uid, firm, book, duty in [
        ("A", "reviewer", "viewer", "archive_manager"),
        ("B", "operator", "editor", "accounting_operator"),
        ("C", "operator", "editor", "tax_operator"),
    ]:
        identity = _user(c.directory, uid)
        c.directory.grant_firm_member(c.manager, FirmMemberGrant(email=identity.email, role=firm))
        c.directory.grant_book_member(c.manager, bid, uid, BookMemberGrant(role=book))
        DutyRoleService(c.db).grant(c.manager, bid, uid, role=duty, reason="合成五岗分工")
    DocumentVoucherRoleService(c.db).grant(
        c.manager, bid, "B", role="voucher_maker", reason="核算独立制单"
    )
    ref = "T94D-TAX-03"
    record(
        c.tax,
        c.actor_accountant,
        dict(
            book_id=bid,
            period="2026-10",
            kind="vat",
            status="filed",
            amount_cents=3000,
            external_ref=ref,
            occurred_at=ret["confirmed_at"][:10],
        ),
    )
    tax_actor = Actor("C", c.manager.firm_id)
    receipt = _register_receipt(case, ret, "filing", ref, "30.00", actor=tax_actor)
    result = staffing(AdminService(c.db), c.manager, "2026-10", actions=True)
    row = next(x for x in result["rows"] if x["book_id"] == bid)
    assert not row["missing"] and row["independent"]
    assert len(row["actions"]) == 1
    assert not row["actions"][0]["candidates"]
    assert "核验" in row["actions"][0]["reason"]
    for actor in (tax_actor, c.actor_accountant, c.manager):
        with pytest.raises(AccountingError) as denied:
            _verify_receipt(c, receipt, actor=actor)
        assert denied.value.status == 403


def test_submitter_excluded_and_replacement_expiry_and_revocation(case, monkeypatch):
    from app.documents.service import DocumentService
    from test_p1_01_document_chain import _create, _submit

    c = case
    bid = c.book["id"]
    service = DocumentService(c.db)
    doc = _create(service, c.actor_accountant, c.book)
    _submit(service, c.actor_accountant, c.book, doc)

    def candidates():
        return _actions(c.db, c.manager, bid)[doc["id"]]["candidates"]

    assert not candidates()
    reserve, key = _reserve(c)
    active = candidates()
    assert len(active) == 1 and active[0]["user_id"] == reserve.user_id and active[0]["until"]
    with monkeypatch.context() as clock:
        clock.setattr("app.accounting.duty_roles._now", lambda: active[0]["until"])
        assert not candidates()
    ReviewDelegationService(c.db).revoke(
        c.manager, bid, key, ReviewDelegationRevoke(reason="模拟复核员返岗")
    )
    assert not candidates()


def test_voucher_review_then_archive_pickup_and_expired_authority(docs):
    from app.accounting.directory import DirectoryService
    from app.accounting.duty_roles import DutyRoleService
    from app.documents.models import DocumentVoucherRequest, DocumentVoucherReview
    from app.tplus.models import ExportBatchCreate
    from app.tplus.service import TplusService

    c = docs
    bid = c.book["id"]
    directory = DirectoryService(c.db)
    archive = _user(directory, "archive-" + uuid4().hex)
    directory.grant_firm_member(c.manager, FirmMemberGrant(email=archive.email, role="reviewer"))
    directory.grant_book_member(c.manager, bid, archive.user_id, BookMemberGrant(role="viewer"))
    DutyRoleService(c.db).grant(
        c.manager, bid, archive.user_id, role="archive_manager", reason="验证分岗领取凭证"
    )
    doc = _approved_document(c)
    c.service.generate_voucher(
        c.creator, bid, doc["id"], DocumentVoucherRequest(expected_version=doc["version"])
    )
    pending = list(_actions(c.db, c.manager, bid).values())
    assert len(pending) == 1 and pending[0]["kind"] == "voucher"
    assert [u["user_id"] for u in pending[0]["candidates"]] == [c.reviewer.user_id]
    c.service.review_voucher(
        c.reviewer,
        bid,
        doc["id"],
        DocumentVoucherReview(expected_version=doc["version"], reason="独立核对单据凭证"),
    )
    service = TplusService(c.db)
    payload = ExportBatchCreate(book_id=bid, dataset="vouchers", idempotency_key="t94d-preview")
    digest = service.review_preview(c.reviewer, payload)["digest"]
    service.authorize_export(c.reviewer, payload.model_copy(update={"preview_digest": digest}))
    pickup = _actions(c.db, c.manager, bid)[digest]
    assert [p["user_id"] for p in pickup["candidates"]] == [archive.user_id]
    assert not _actions(c.db, c.manager, bid, archive.user_id)[digest]["candidates"]
    directory.revoke_book_member(c.manager, bid, c.reviewer.user_id)
    assert not _actions(c.db, c.manager, bid)[digest]["candidates"]
