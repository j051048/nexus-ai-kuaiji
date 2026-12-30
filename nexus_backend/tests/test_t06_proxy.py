import pytest
from app.accounting.domain import AccountingError
from app.accounting.duty_roles import DutyRoleService
from app.business.storage import AttachmentStore, validate_attachment
from app.documents.service import DocumentService
from app.documents.attachments import DocumentAttachmentService
from app.documents.models import DocumentCreate, DocumentLineInput, DocumentSubmit, DocumentApprove
from test_opt07_writeoff import (
    case,
    _import_receipt,
    CD_RECEIPT_HEADER,
    _spec,
    _remaining,
    _create_order,
    WriteoffPartInput,
    WriteoffVersionRequest,
    WriteoffConfirm,
    WriteoffReview,
    WriteoffPost,
)  # noqa: F401


def proof(c, path, *, structured=False):
    service = DocumentService(c.db)
    bid = c.book["id"]
    doc = service.create(
        c.maker,
        bid,
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="按出管应收生成的收入确认",
            counterparty="合成客户甲",
            lines=[DocumentLineInput(summary="规费收入", account_code="6001", amount="14400.00")],
        ),
    )
    store = AttachmentStore(root=path / "proof")
    data = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    name, mime = validate_attachment("代付证明.pdf", "application/pdf", data)
    v = DocumentAttachmentService(service, store).add(
        c.maker, bid, doc["id"], doc["version"], store.put_original(name, mime, data)
    )
    sub = service.submit(c.maker, bid, doc["id"], DocumentSubmit(expected_version=v["version"]))
    return service.approve(
        c.reviewer,
        bid,
        doc["id"],
        DocumentApprove(
            expected_version=sub["version"],
            note="已核对车队原件" if structured else "车队补证原件核实 HT-06 合成代付方代付 CD-62",
        ),
    )


def scenario(c, tmp_path, *, structured=False):
    bid = c.book["id"]
    item = c.item("合成客户甲", "receivable", "14400.00", 5, "1122")

    duty = DutyRoleService(c.db)
    grant = duty.grant(
        c.manager, bid, c.viewer.user_id, role="funds_operator", reason="出纳核对银行资料"
    )

    def receive(payer, n):
        from app.writeoff.intake import Intake, Upload

        flow = Intake(c.writeoff)
        raw = f"CD-6{n},2026-10-15,收款,{payer},62220000111{n},合成回单公司,622200009999,7200.00,规费,十月规费,HT-06"
        with pytest.raises(AccountingError) as denied:
            _import_receipt(c, "chengdu_bank", [raw], actor=c.viewer, key=f"t06-direct-{n}")
        assert denied.value.status == 403
        upload = Upload(
            book_id=bid,
            bank="chengdu_bank",
            kind="bank_receipt",
            filename=f"回单{n}.csv",
            content=CD_RECEIPT_HEADER + "\n" + raw,
            account="622200009999",
            date_from="2026-10-15",
            date_to="2026-10-15",
        )
        fp = flow.preview(c.viewer, upload)["fingerprint"]
        task = flow.submit(c.viewer, upload, fp)
        with pytest.raises(AccountingError):
            flow.register(c.viewer, bid, task["id"], fp)
        return flow.register(c.maker, bid, task["id"], fp)["created"]["receipts"][0]

    normal = receive("合成客户甲", 1)
    proxy = receive("合成代付方", 2)

    def create(r):
        return _create_order(
            c,
            receipt_id=r,
            source_type="receipt",
            total="7200.00",
            allocations=[WriteoffPartInput(item_id=item["id"], amount="7200.00")],
            voucher_spec=_spec(c, "1002", "1122", "7200.00", "合成客户甲十月规费收款"),
            idempotency_key="t06-alloc-" + r,
        )["order"]

    def post(order):
        k = order["id"]
        c.writeoff.accept(c.maker, k, WriteoffVersionRequest(expected_version=1))
        review = c.writeoff.confirm(c.maker, k, WriteoffConfirm(expected_version=2))[
            "voucher_review"
        ]
        c.writeoff.review(
            c.reviewer,
            k,
            WriteoffReview(
                expected_version=3,
                expected_review_version=review["version"],
                expected_policy_version=review["policy_version"],
                reason="T06 独立核对两笔回单",
            ),
        )
        done = c.writeoff.post(
            c.reviewer,
            k,
            WriteoffPost(expected_version=4, expected_review_version=review["version"] + 1),
        )
        assert done["voucher_status"] == "posted"

    post(create(normal))
    assert _remaining(c, item) == 720000
    with pytest.raises(AccountingError, match="代付"):
        create(proxy)
    doc = proof(c, tmp_path, structured=structured)
    from app.writeoff.proxy import Checks, Check

    checks = Checks(c.writeoff)
    record = Check(
        receipt_id=proxy,
        document_id=doc["id"],
        version=doc["version"],
        item_id=item["id"],
        attachment_id=doc["attachments"][0]["id"],
        reason="出纳已向车队核实代付依据",
    )
    # Even an exact memo match cannot authorize a new confirmation.
    with pytest.raises(AccountingError, match="关联"):
        checks.confirm(c.viewer, bid, record)
    if structured:
        with pytest.raises(AccountingError):
            checks.link(c.viewer, bid, record)
        with pytest.raises(AccountingError):
            checks.link(c.reviewer, bid, record.model_copy(update={"version": 1}))
        assert checks.link(c.reviewer, bid, record)["replay"] is False
        assert checks.link(c.reviewer, bid, record)["replay"] is True
        link = checks.list(c.viewer, bid)["links"][0]
        assert link["receipt_id"] == proxy and link["item_id"] == item["id"]
        assert link["attachment_id"] == record.attachment_id and "HT-06" in link["summary"]
    else:
        assert checks.link(c.reviewer, bid, record)["replay"] is False
    with pytest.raises(AccountingError):
        checks.confirm(c.maker, bid, record)
    for change in ({"version": 1}, {"receipt_id": normal}, {"attachment_id": "wrong"}):
        with pytest.raises(AccountingError):
            checks.confirm(c.viewer, bid, record.model_copy(update=change))
    assert checks.confirm(c.viewer, bid, record)["replay"] is False
    # A replay must still validate the task, and must match the original proof and reason.
    unrelated = Check(
        **record.model_dump(exclude={"pool_origin"}),
        pool_origin={"exception_id": "unrelated", "version": 1},
    )
    with pytest.raises(AccountingError, match="待办与回单") as mismatch:
        checks.confirm(c.viewer, bid, unrelated)
    assert mismatch.value.status == 409
    with pytest.raises(AccountingError, match="已有核实记录") as changed:
        checks.confirm(c.viewer, bid, record.model_copy(update={"reason": "核实说明被改动"}))
    assert changed.value.status == 409
    assert checks.confirm(c.viewer, bid, record)["replay"] is True
    assert any(
        r["receipt_id"] == proxy and r["active"] for r in checks.list(c.maker, bid)["confirmed"]
    )
    if structured:
        from app.accounting.models import BookMemberGrant

        c.directory.grant_book_member(
            c.manager, bid, c.reviewer.user_id, BookMemberGrant(role="viewer")
        )
        with pytest.raises(AccountingError, match="审核权限"):
            create(proxy)
        assert not checks.list(c.maker, bid)["confirmed"][0]["active"]
        assert not checks.list(c.viewer, bid)["links"]
        assert checks.link(c.manager, bid, record)["replay"] is False
        c.directory.grant_book_member(
            c.manager, bid, c.reviewer.user_id, BookMemberGrant(role="reviewer")
        )
    assert _remaining(c, item) == 720000
    duty.revoke(c.manager, bid, grant["id"], reason="出纳撤权后旧证明待重核")
    with pytest.raises(AccountingError):
        create(proxy)
    assert _remaining(c, item) == 720000
    duty.grant(
        c.manager, bid, c.viewer.user_id, role="funds_operator", reason="重新授权出纳核对银行资料"
    )
    assert checks.confirm(c.viewer, bid, record)["replay"] is False
    order = create(proxy)
    order_id = order["id"]
    post(order)
    assert _remaining(c, item) == 0
    detail = c.writeoff.get_order(c.reviewer, order_id)
    assert detail["proxy_check"]["document_id"] == doc["id"]
    assert detail["proxy_check"]["version"] == doc["version"]
    assert detail["proxy_check"]["confirmed_by"] == c.viewer.user_id
    verify_trace(c, detail, doc)


def verify_trace(c, detail, doc):
    from test_d1d3_tplus import (
        TplusService,
        ExportBatchCreate,
        ReceiptSubmit,
        _receipt_csv,
        cents_to_money,
    )
    from app.archive.service import ArchiveService

    bid = c.book["id"]
    svc = TplusService(c.db)
    request = ExportBatchCreate(
        book_id=bid, dataset="vouchers", idempotency_key="t06-receipt-export"
    )
    with pytest.raises(AccountingError):
        svc.create_batch(c.viewer, request)
    result = svc.create_batch(c.reviewer, request)
    batch = result["batch"]
    lines = [
        dict(
            key=i["item_key"],
            ref=f"记-{n}",
            debit=cents_to_money(i["debit_cents"]),
            credit=cents_to_money(i["credit_cents"]),
        )
        for n, i in enumerate(result["items"], 1)
    ]
    svc.submit_receipt(
        c.reviewer,
        batch["id"],
        ReceiptSubmit(
            receipt_ref="合成代付回执",
            content=_receipt_csv(batch["id"], 1, batch["content_sha256"], lines),
        ),
    )
    trace = svc.get_batch(c.reviewer, batch["id"])["voucher_trace"]
    assert not svc.get_batch(c.viewer, batch["id"])["voucher_trace"]
    match = next(x for x in trace if x["receipt_no"] == "CD-62")
    assert match["external_ref"] == next(
        x["ref"] for x in lines if x["key"] == detail["voucher_id"]
    )
    assert match["allocations"] == [dict(period="2026-10", amount_cents=720000)]
    book = c.writeoff._read_book(c.reviewer, bid)
    with c.db.transaction(actor=c.reviewer) as conn:
        # Test the pre-freeze builder only. Production still requires the actual frozen package.
        items = ArchiveService(c.db)._build_items(
            conn,
            book,
            dict(
                id="t06-unit",
                report_id="unit-report",
                report_version=1,
                created_by=c.reviewer.user_id,
                contact_user_id=None,
                period=book["period"],
                version=1,
                created_at="2026-10-31",
                manifest_sha256="0" * 64,
                snapshot_json="{}",
            ),
            dict(files={}, manifest={"files": []}),
        )
    voucher = next(
        x
        for x in items
        if x["kind"] == "accounting_voucher" and x["ref_id"] == detail["voucher_id"]
    )
    (ref,) = voucher["detail"]["writeoffs"]
    assert ref["order_id"] == detail["id"] and ref["receipt_no"] == "CD-62"
    assert ref["proxy_check"]["id"] == detail["proxy_check"]["id"]
    assert ref["proxy_check"]["document_id"] == doc["id"]
    assert ref["proxy_check"]["sha256"] == detail["proxy_check"]["sha256"]
    assert ref["matched_receipts"] == [dict(batch_id=batch["id"], version=1)]


def test_two_same_amount_receipts_require_current_cashier_and_approved_attachment(case, tmp_path):
    scenario(case, tmp_path)


def test_structured_proxy_handoff_without_memo_syntax(case, tmp_path):
    scenario(case, tmp_path, structured=True)


def test_t456_recovery_contract():
    from scripts.recovery_opt_contract import TABLE_FIELDS, HASHED_FIELDS

    for table in ("writeoff_intakes", "connector_imports"):
        assert {"date_from", "date_to"} <= set(TABLE_FIELDS[table].split())
    assert {"sha256", "granted_at", "confirmed_by", "version"} <= set(
        TABLE_FIELDS["writeoff_proxy_checks"].split()
    )
    assert "reason" in HASHED_FIELDS["writeoff_proxy_checks"]
