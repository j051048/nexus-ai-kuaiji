"""FSC-R09. Independent signing and current evidence for T+ vouchers and balances."""

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.invariants import signed_cents_to_money
from app.tplus.models import ExportBatchCreate, ReceiptSubmit
from app.tplus.service import TplusService
from test_d1d3_tplus import _receipt_csv
from test_fix03_tplus_export_authority import docs, _approved_document, _generate_and_post  # noqa: F401
from test_sheet_voucher_flow import team


def _sign(s, reviewer, bid, dataset):
    request = ExportBatchCreate(book_id=bid, dataset=dataset, idempotency_key="r09-" + dataset)
    proof = s.review_preview(reviewer, request)
    assert proof["rows"] and proof["dataset"] == dataset and "content" not in proof
    return s.authorize_export(
        reviewer, request.model_copy(update={"preview_digest": proof["digest"]})
    )


def _report(detail, reference):
    batch = detail["batch"]
    rows = [
        {
            "key": item["item_key"],
            "ref": reference(item),
            "closing": signed_cents_to_money(item["amount_cents"]),
        }
        for item in detail["items"]
    ]
    return ReceiptSubmit(
        receipt_ref="TP-BAL-R09",
        content=_receipt_csv(batch["id"], batch["current_version"], batch["content_sha256"], rows),
    )


def check_book(db, owner, bid):
    roles = team(db, owner, bid)
    e, a = roles["E"], roles["A"]
    s = TplusService(db)
    voucher = _sign(s, e, bid, "vouchers")
    balance = _sign(s, e, bid, "trial_balance")
    overview = s.overview(a, bid)
    assert overview["review_grant"] == voucher
    assert overview["balance_review_grant"] == balance
    cmd = ExportBatchCreate(**balance)
    for forged in (
        cmd.model_copy(update={"dataset": "vouchers"}),
        cmd.model_copy(update={"note": "伪造"}),
    ):
        with pytest.raises(AccountingError):
            s.create_batch(a, forged)
    for role in "BCDE":
        with pytest.raises(AccountingError):
            s.create_batch(roles[role], cmd)
    with pytest.raises(AccountingError):
        s.review_preview(a, cmd)
    detail = s.create_batch(a, cmd)
    assert s.create_batch(a, cmd)["idempotent_replay"]
    assert detail["content_available"] and detail["batch"]["dataset"] == "trial_balance"
    assert s.overview(a, bid)["balance_handoff_batch"]["claimed"]
    batch_id = detail["batch"]["id"]
    assert s.get_batch_content(a, batch_id)["content"] == detail["content"]["content"]
    voucher_batch = s.create_batch(a, ExportBatchCreate(**voucher))["batch"]
    assert voucher_batch["dataset"] == "vouchers" and voucher_batch["id"] != batch_id
    with pytest.raises(AccountingError):
        s.get_batch_content(e, batch_id)
    manual = _report(detail, lambda item: "T+余额回执-1123")
    receipt = s.submit_receipt(a, batch_id, manual)["receipt"]
    assert receipt["result_status"] == "matched"
    assert receipt["source"] == "manual_registration" and receipt["external_verified"] is False
    assert s.get_batch(a, batch_id)["receipts"][0]["external_verified"] is False
    DirectoryService(db).revoke_book_member(owner, bid, e.user_id)
    for current in (batch_id, voucher_batch["id"]):
        assert not s.get_batch(a, current)["content_available"]
        with pytest.raises(AccountingError):
            s.get_batch_content(a, current)
        with pytest.raises(AccountingError):
            s.list_receipts(a, current)
    with pytest.raises(AccountingError):
        s.submit_receipt(a, batch_id, manual)


def test_signatures_cannot_cross_datasets(docs):
    _generate_and_post(docs, _approved_document(docs, summary="两份独立签认"))
    check_book(docs.db, docs.manager, docs.book["id"])


def test_direct_receipt_rows_close_with_revoked_signer(docs):
    _generate_and_post(docs, _approved_document(docs, summary="签认人撤权后回执明细"))
    db, owner, bid = docs.db, docs.manager, docs.book["id"]
    users = team(db, owner, bid)
    s = TplusService(db)
    grant = _sign(s, users["E"], bid, "vouchers")
    result = s.create_batch(users["A"], ExportBatchCreate(**grant))
    bid_batch = result["batch"]["id"]
    assert s.list_receipts(users["A"], bid_batch)["receipts"] == []
    DirectoryService(db).revoke_book_member(owner, bid, users["E"].user_id)
    with pytest.raises(AccountingError):
        s.list_receipts(users["A"], bid_batch)


@pytest.mark.parametrize("source", ["blank", "same_key", "batch", "hash"])
def test_generated_balances_cannot_be_accepted_as_receipt(docs, source):
    _generate_and_post(docs, _approved_document(docs, summary="回执不接受回显"))
    s = TplusService(docs.db)
    detail = s.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"], dataset="trial_balance", idempotency_key="r09-balance"
        ),
    )
    batch = detail["batch"]
    fake = _report(
        detail,
        lambda item: {
            "blank": "  ",
            "same_key": item["item_key"],
            "batch": batch["id"],
            "hash": batch["content_sha256"],
        }[source],
    )
    with pytest.raises(AccountingError) as bad:
        s.submit_receipt(docs.manager, batch["id"], fake)
    assert bad.value.status == 422 and "外部引用" in str(bad.value)
    assert s.get_batch(docs.manager, batch["id"])["batch"]["status"] == "exported"
    assert s.list_receipts(docs.manager, batch["id"])["receipts"] == []
