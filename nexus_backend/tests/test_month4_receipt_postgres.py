from uuid import uuid4

from app.posting.models import ManualLine, ManualVoucher
from app.posting.service import PostingService
from review_policy_fixtures import post_reviewed_manual
from test_fix03_tplus_postgres import (
    business_case,
    business_postgres,
    pytestmark,
    _posted,
    _create_batch,
)
from test_d1d3_tplus import TplusService, ReceiptSubmit, _receipt_csv, cents_to_money


def test_only_rejected_item_is_reconciled(business_case):
    case = business_case
    ids = _posted(case)
    post_reviewed_manual(
        PostingService(case.db),
        case.owner,
        ManualVoucher(
            command_key="month4-" + uuid4().hex,
            book_id=case.book,
            voucher_date="2026-10-17",
            description="待补回执",
            lines=[
                ManualLine(account_id=ids["1002"]["id"], account_version=1, debit="1.23"),
                ManualLine(account_id=ids["2202"]["id"], account_version=1, credit="1.23"),
            ],
        ),
    )
    svc = TplusService(case.db)
    data = _create_batch(svc, case, case.owner, "month4")
    b = data["batch"]
    a, rejected = [
        dict(
            key=r["item_key"],
            ref=f"记-{i}",
            debit=cents_to_money(r["debit_cents"]),
            credit=cents_to_money(r["credit_cents"]),
        )
        for i, r in enumerate(data["items"], 1)
    ]

    def submit(ref, rows):
        csv = _receipt_csv(b["id"], 1, b["content_sha256"], rows)
        return svc.submit_receipt(case.owner, b["id"], ReceiptSubmit(receipt_ref=ref, content=csv))

    first = submit("首批回执", [a, dict(rejected, status="失败", ref="")])
    assert first["batch"]["status"] == "receipt_diff"
    fixed = submit("补交回执", [rejected])
    assert fixed["receipt"]["matched_count"] == 2
    assert any(first["receipt"]["id"] in item["note"] for item in fixed["receipt"]["items"])
    assert fixed["batch"]["external_posted"] is False
    assert submit("补交回执", [rejected])["idempotent_replay"]
