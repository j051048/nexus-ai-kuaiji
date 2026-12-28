"""Synthetic only, from an unedited native export through split-duty CSV handover."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.duty_roles import DutyRoleService
from app.accounting.models import BookMemberGrant, ExportRequest, FirmMemberGrant
from app.accounting.review import ReviewService
from app.accounting.review_models import ReviewConfirmRequest, ReviewPreviewRequest
from app.accounting.service import AccountingService
from app.business.storage import AttachmentStore
from app.documents.roles import DocumentVoucherRoleService
from app.fsc.imports import FscImportService
from test_business import business  # noqa: F401


def team(db, owner, book_id):
    directory = DirectoryService(db)
    people = {}
    for key, firm, access, duty in (
        ("D", "operator", "editor", "funds_operator"),
        ("B", "operator", "editor", "accounting_operator"),
        ("C", "operator", "editor", "tax_operator"),
        ("A", "reviewer", "viewer", "archive_manager"),
        ("E", "reviewer", "reviewer", ""),
    ):
        who = Actor(uuid4().hex, owner.firm_id)
        address = who.user_id + "@example.test"
        directory.register_identity(
            SimpleNamespace(user_id=who.user_id, display_name="模拟岗位" + key, email=address)
        )
        directory.grant_firm_member(owner, FirmMemberGrant(email=address, role=firm))
        directory.grant_book_member(owner, book_id, who.user_id, BookMemberGrant(role=access))
        if duty:
            DutyRoleService(db).grant(
                owner, book_id, who.user_id, role=duty, reason="原表汇总制单验收"
            )
        if key == "B":
            DocumentVoucherRoleService(db).grant(
                owner, book_id, who.user_id, role="voucher_maker", reason="原表汇总制单验收"
            )
        people[key] = who
    return people


SHEET = """出租车月收款表
日期,车牌号,单号,金额
2026-10-03,川A12345,A001,12.01
2026-10-04,川A12345,A002,0.03
2026-10-05,川A12346,A003,8.05
合计,,,20.09"""


def receive(service, who, bid, text=SHEET):
    args = who, bid, "taxi", "test.csv", "text/csv", text.encode()
    preview = service.original_sheet(*args)
    assert preview["can_register"], "出纳无法在授权账套登记核对结果"
    return service.original_sheet(*args, preview["fingerprint"])["registration"]


def exercise(db, owner, bid, tmp_path):
    roles = team(db, owner, bid)
    service = FscImportService(db, storage=AttachmentStore(tmp_path))
    ledger = AccountingService(db)
    ledger.sheet_storage = service.storage
    review = ReviewService(db, ledger)
    d, b, c, e, a = [roles[k] for k in "DBCEA"]
    recorded = receive(service, d, bid)
    assert receive(service, d, bid)["replayed"]
    envelope = recorded["id"]
    from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers

    flow = SheetVouchers(service, ledger)
    choice = SheetSelection(debit="1002", credit="1122")

    def prepare(actor=b, token="", accounts=choice):
        return flow.prepare(actor, bid, envelope, accounts, token)

    with pytest.raises(AccountingError, match="确认"):
        prepare()
    with pytest.raises(AccountingError):
        service.confirm(d, envelope, 1)
    assert service.registered_sheet(c, bid, "taxi")["total_cents"] == 2009
    service.confirm(e, envelope, 1)
    for wrong in (e, c, d, a):
        with pytest.raises(AccountingError):
            prepare(wrong)
    preview = prepare()
    assert [g["total_cents"] for g in preview["items"]] == [1204, 805]
    assert preview["state"] == "preview"
    with pytest.raises(AccountingError):
        prepare(token=preview["fingerprint"], accounts=SheetSelection(debit="1002", credit="6001"))
    assert not review.list_drafts(e, book_id=bid)["items"]
    result = prepare(token=preview["fingerprint"])
    assert result["state"] == "created"
    ids = [r["draft_id"] for r in result["items"]]
    assert len(set(ids)) == 2
    assert [r["draft_id"] for r in prepare(token=preview["fingerprint"])["items"]] == ids
    assert flow.evidence(e, bid, ids[0])["group"]["lines"] == [3, 4]
    assert flow.original(e, bid, envelope)[1] == SHEET.encode()
    with pytest.raises(AccountingError):
        flow.evidence(a, bid, ids[0])
    batch = review.list_drafts(e, book_id=bid, template="original_sheet")
    assert len(batch["items"]) == 2
    assert {r["risk"] for r in batch["items"]} == {"medium"}
    assert {r["original_sheet"]["group_index"] for r in batch["items"]} == {0, 1}
    assert not review.list_drafts(e, book_id=bid, risk="low")["items"]
    selection = ReviewPreviewRequest(
        items=[dict(book_id=bid, draft_id=i, expected_version=1) for i in ids]
    )
    with pytest.raises(AccountingError):
        review.preview(b, selection)
    handover = ExportRequest(draft_ids=ids, idempotency_key="handover-" + envelope)
    with pytest.raises(AccountingError):
        ledger.export(e, bid, handover, freeze_only=True)
    pre = review.preview(e, selection)
    assert all(row["ready"] for row in pre["items"]), pre
    from app.fsc.sheet_vouchers import _file

    with db.transaction(actor=e) as conn:
        original = service.storage._path(
            _file(conn, service._row(conn, e, envelope))["storage_key"]
        )
    original.write_bytes(b"corrupt before review")
    try:
        rejected = review.confirm(
            e, pre["id"], ReviewConfirmRequest(idempotency_key="bad-file-" + envelope)
        )
        assert rejected["approved_count"] == 0
    finally:
        original.write_bytes(SHEET.encode())
    pre = review.preview(e, selection)
    ok = review.confirm(e, pre["id"], ReviewConfirmRequest(idempotency_key="approve-" + envelope))
    assert ok["approved_count"] == 2, ok
    with pytest.raises(AccountingError):
        ledger.export(e, bid, handover)
    original.write_bytes(b"corrupt before handover")
    try:
        with pytest.raises(AccountingError):
            ledger.export(e, bid, handover, freeze_only=True)
    finally:
        original.write_bytes(SHEET.encode())
    frozen = ledger.export(e, bid, handover, freeze_only=True)
    assert "csv" not in frozen
    for wrong in (e, c, d, b):
        with pytest.raises(AccountingError):
            ledger.get_export(wrong, bid, frozen["id"])
    data = ledger.get_export(a, bid, frozen["id"])
    assert data["count"] == 2 and all(x in data["csv"] for x in [*ids, "12.04", "8.05"])
    assert all(
        r["status"] == "exported" for r in service.registered_sheet(b, bid, "taxi")["vouchers"]
    )
    args = d, bid, "taxi", "test.csv", "text/csv", SHEET.encode()
    seen = service.original_sheet(*args, service.original_sheet(*args)["fingerprint"])
    assert seen["registration"]["replayed"] and len(seen["vouchers"]) == 2


def test_five_distinct_roles_one_sheet_two_groups(business, tmp_path):
    exercise(business.db, business.manager, business.book["id"], tmp_path)


def test_management_expenses_cannot_absorb_receipts(business, tmp_path):
    from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers

    service = FscImportService(business.db, storage=AttachmentStore(tmp_path))
    bid = business.book["id"]
    text = "日期,部门,关联方,方向,金额\n2026-10-03,财务部,乙单位,收入,8.01\n合计,,,,8.01"
    args = business.manager, bid, "management", "test.csv", "text/csv", text.encode()
    record = service.original_sheet(*args, service.original_sheet(*args)["fingerprint"])[
        "registration"
    ]
    service.confirm(business.actors["accountant"], record["id"], 1)
    with pytest.raises(AccountingError, match="收支方向"):
        SheetVouchers(service, business.ledger).prepare(
            business.manager, bid, record["id"], SheetSelection(debit="6602.02", credit="1002")
        )


def test_property_sheet_3000_rows_only_15_drafts(business, tmp_path):
    from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers

    service = FscImportService(business.db, storage=AttachmentStore(tmp_path))
    bid = business.book["id"]
    text = "日期,单号,小区,收费项目,收款方式,金额\n"
    text += "".join(f"2026-10-02,{i},小区{i % 15},物业费,转账,0.01\n" for i in range(3000))
    args = (
        business.manager,
        bid,
        "property",
        "test.csv",
        "text/csv",
        (text + "合计,,,,,30.00").encode(),
    )
    record = service.original_sheet(*args, service.original_sheet(*args)["fingerprint"])[
        "registration"
    ]
    reviewer = business.actors["accountant"]
    service.confirm(reviewer, record["id"], 1)
    flow = SheetVouchers(service, business.ledger)
    choice = SheetSelection(debit="1002", credit="1122")
    args = business.manager, bid, record["id"], choice
    preview = flow.prepare(*args)
    issued = flow.prepare(*args, preview["fingerprint"])
    assert len(issued["items"]) == 15
    assert issued["total_cents"] == 3000
    assert all(i["total_cents"] == 200 for i in issued["items"])
    lines = [line for i in issued["items"] for line in i["lines"]]
    assert sorted(lines) == list(range(2, 3002))
    assert len(flow.evidence(reviewer, bid, issued["items"][0]["draft_id"])["details"]) == 200


@pytest.mark.parametrize("extra", ["税额", "审批状态", "收费项目", ""])
def test_summary_cannot_drop_unmapped_columns_or_reverse_bank(business, tmp_path, extra):
    from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers

    service = FscImportService(business.db, storage=AttachmentStore(tmp_path))
    bid = business.book["id"]
    lines = SHEET.splitlines()
    if extra:
        lines[1] += "," + extra
        for i in range(2, 5):
            lines[i] += ",1"
        lines[-1] += ","
    record = receive(service, business.manager, bid, "\n".join(lines))
    if extra:
        assert (
            "未映射" in service.registered_sheet(business.manager, bid, "taxi")["voucher_blocker"]
        )
    service.confirm(business.actors["accountant"], record["id"], 1)
    flow = SheetVouchers(service, business.ledger)
    accounts = (
        SheetSelection(debit="1002", credit="1122")
        if extra
        else SheetSelection(debit="1122", credit="1002")
    )
    with pytest.raises(AccountingError, match="未映射|收支方向"):
        flow.prepare(business.manager, bid, record["id"], accounts)
    assert not service.registered_sheet(business.manager, bid, "taxi")["vouchers"]


def test_saved_original_in_backup_and_corruption_blocks_generation(business, tmp_path):
    import sqlite3
    from scripts.backup_accounting import original_rows

    store = AttachmentStore(tmp_path)
    s = FscImportService(business.db, storage=store)
    bid = business.book["id"]
    row = receive(s, business.manager, bid)
    with sqlite3.connect(business.db.path) as conn:
        _, originals = original_rows(conn, "sqlite")
    found = [x for x in originals if x["sha256"] == row["sha256"]]
    assert len(found) == 1
    s.confirm(business.actors["accountant"], row["id"], 1)
    from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers

    flow = SheetVouchers(s, business.ledger)
    choice = SheetSelection(debit="1002", credit="1122")
    token = flow.prepare(business.manager, bid, row["id"], choice, "")["fingerprint"]
    store._path(found[0]["storage_key"]).write_bytes(b"bad")
    with pytest.raises(AccountingError):
        flow.prepare(business.manager, bid, row["id"], choice, token)
    assert not ReviewService(business.db).list_drafts(business.manager, book_id=bid)["items"]


def test_cannot_mix_refunds_or_switch_books(business, tmp_path):
    s = FscImportService(business.db, storage=AttachmentStore(tmp_path))
    bid = business.book["id"]
    row = receive(
        s, business.manager, bid, SHEET.replace("0.03", "-0.03").replace("20.09", "20.03")
    )
    from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers

    flow = SheetVouchers(s, business.ledger)
    choice = SheetSelection(debit="1002", credit="1122")
    s.confirm(business.actors["accountant"], row["id"], 1)
    with pytest.raises(AccountingError, match="退费|负数"):
        flow.prepare(business.manager, bid, row["id"], choice, "")
    with pytest.raises(AccountingError):
        flow.prepare(business.manager, business.other_book["id"], row["id"], choice, "")
    with pytest.raises(AccountingError):
        flow.original(business.manager, business.other_book["id"], row["id"])
