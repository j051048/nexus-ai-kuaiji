import pytest
from app.accounting.domain import AccountingError
from test_d1d3_tplus import (
    docs,
    _approved_document,
    _generate_and_post,
    _receipt_csv,
    TplusService,
    ExportBatchCreate,
    ReceiptSubmit,
    cents_to_money,
)


def test_reused_receipt_and_changed_set(docs):
    svc = TplusService(docs.db)

    def post(i):
        _generate_and_post(docs, _approved_document(docs, summary=f"合成收入{i}"))

    post(1)
    post(2)
    response = svc.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"], dataset="vouchers", idempotency_key="month4-receipt"
        ),
    )
    b = response["batch"]
    rows = [
        dict(
            key=item["item_key"],
            ref="记-001",
            debit=cents_to_money(item["debit_cents"]),
            credit=cents_to_money(item["credit_cents"]),
            status="成功",
            note="",
        )
        for item in response["items"]
    ]
    content = _receipt_csv(b["id"], 1, b["content_sha256"], rows)
    with pytest.raises(AccountingError, match="外部"):
        svc.submit_receipt(
            docs.manager, b["id"], ReceiptSubmit(receipt_ref="月末回执", content=content)
        )
    post(3)
    with pytest.raises(AccountingError, match="变化"):
        svc.get_batch_content(docs.manager, b["id"])


@pytest.mark.parametrize("scenario", ["empty", "change", "partial", "stale"])
def test_late_receipts(docs, scenario):
    svc = TplusService(docs.db)
    for i in range(2):
        _generate_and_post(docs, _approved_document(docs, summary=f"回执核对{i}"))
    result = svc.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"], dataset="vouchers", idempotency_key="partial-test"
        ),
    )
    b = result["batch"]
    rows = [
        dict(
            key=item["item_key"],
            ref=f"记-{i}",
            debit=cents_to_money(item["debit_cents"]),
            credit=cents_to_money(item["credit_cents"]),
        )
        for i, item in enumerate(result["items"])
    ]

    def submit(ref, lines):
        content = _receipt_csv(b["id"], 1, b["content_sha256"], lines)
        return svc.submit_receipt(
            docs.manager, b["id"], ReceiptSubmit(receipt_ref=ref, content=content)
        )

    if scenario == "empty":
        with pytest.raises(AccountingError, match="外部"):
            submit("无编号", [{**rows[0], "ref": ""}, rows[1]])
        return
    if scenario == "stale":
        _generate_and_post(docs, _approved_document(docs, summary="新增第三张"))
        with pytest.raises(AccountingError, match="变化"):
            submit("旧集合", rows)
        return
    first = submit("第一批", [rows[0], {**rows[1], "status": "失败", "ref": ""}])
    assert first["receipt"]["matched_count"] == 1
    if scenario == "change":
        with pytest.raises(AccountingError, match="外部"):
            submit("错号", [{**rows[0], "ref": "记-99"}, rows[1]])
    else:
        fixed = submit("仅补拒收", [rows[1]])
        assert fixed["batch"]["status"] == "receipt_matched"
        assert fixed["receipt"]["matched_count"] == 2
        assert submit("仅补拒收", [rows[1]])["idempotent_replay"]
