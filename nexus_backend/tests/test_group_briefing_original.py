"""Originals on formal vouchers follow recorded batches and live book access."""

from app.business.storage import AttachmentStore
from app.accounting.review import ReviewService
from app.accounting.review_models import ReviewConfirmRequest, ReviewPreviewRequest
from app.posting.models import PostDraft
from app.reports.service import ReportService
from app.reports.models import ReportCommand
from app.fsc.imports import FscImportService
from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers
from app.posting.originals import linked_originals
from test_business import business  # noqa: F401
from test_b04_pilot import setup_b03
from test_sheet_voucher_flow import receive, team, SHEET
from app.fsc.sheet_close import sheet_check


def test_confirmed_sheet_original_is_found_only_for_review_or_edit(business, tmp_path):
    db = business.db
    bid = business.book["id"]
    users = team(db, business.manager, bid)
    imports = FscImportService(db, storage=AttachmentStore(tmp_path))
    source = receive(imports, users["D"], bid)
    imports.confirm(users["E"], source["id"], 1)
    flow = SheetVouchers(imports, business.ledger)
    args = users["B"], bid, source["id"], SheetSelection(debit="1002", credit="1122")
    batch = flow.prepare(*args, flow.prepare(*args, "")["fingerprint"])

    def files(who, kind="draft"):
        with db.transaction(actor=who) as conn:
            book = imports.access.book(conn, who, bid)
            voucher = dict(
                id="isolated-voucher",
                book_id=bid,
                firm_id=book["firm_id"],
                company_id=book["company_id"],
                period=book["period"],
                source_kind=kind,
                source_id=batch["items"][1]["draft_id"],
            )
            return linked_originals(conn, who, book, voucher)

    for role in ("B", "E"):
        (original,) = files(users[role])
        assert original["kind"] == "industry_sheet"
        assert original["id"] == source["id"]
        assert original["name"] == "taxi-2026-10.csv"
        assert "storage_key" not in original
        assert flow.original(users[role], bid, original["id"])[1] == SHEET.encode()
    assert files(users["A"]) == []
    assert files(users["B"], "manual") == []


def test_group_expense_reconciles_posted_sheet_batch_and_returns_original(business, tmp_path):
    db = business.db
    bid = business.book["id"]
    _, posting = setup_b03(business)
    business.ledger.sheet_storage = AttachmentStore(tmp_path)
    posting.accounting.sheet_storage = business.ledger.sheet_storage
    users = team(db, business.manager, bid)
    imports = FscImportService(db, storage=AttachmentStore(tmp_path))
    csv = (
        "日期,部门,关联方,金额\n2026-10-11,财务部,乙单位,8.01\n"
        "2026-10-12,财务部,乙单位,2.02\n2026-10-13,档案室,甲单位,11.00\n"
        "合计,,,21.03"
    ).encode()
    receive_args = users["D"], bid, "management", "test.csv", "text/csv", csv
    token = imports.original_sheet(*receive_args)["fingerprint"]
    envelope = imports.original_sheet(*receive_args, token)["registration"]["id"]
    imports.confirm(users["E"], envelope, 1)
    flow = SheetVouchers(imports, business.ledger)
    args = users["B"], bid, envelope, SheetSelection(debit="6602.02", credit="1002")
    drafts = flow.prepare(*args, flow.prepare(*args, "")["fingerprint"])["items"]
    assert len(drafts) == 2
    review = ReviewService(db, business.ledger)
    preview = review.preview(
        users["E"],
        ReviewPreviewRequest(
            items=[dict(book_id=bid, draft_id=x["draft_id"], expected_version=1) for x in drafts]
        ),
    )
    approved = review.confirm(
        users["E"], preview["id"], ReviewConfirmRequest(idempotency_key="review-" + envelope)
    )
    assert approved["approved_count"] == 2

    def progress(role):
        return imports.registered_sheet(users[role], bid, "management")

    assert progress("E")["can_post"] is True
    for key in ("B", "C", "D"):
        assert not progress(key)["can_post"]
    for count, item in enumerate(drafts, 1):
        draft = business.ledger.get_draft(users["E"], bid, item["draft_id"])
        result = posting.post_draft(
            users["E"],
            bid,
            item["draft_id"],
            PostDraft(
                command_key="post-" + item["draft_id"],
                expected_version=draft["version"],
                voucher_date="2026-10-20",
            ),
        )
        status = progress("E")
        assert status["can_post"] is (count < 2)
        assert sum(bool(v["posted_id"]) for v in status["vouchers"]) == count
        assert status["vouchers"][count - 1]["posted_id"] == result["voucher"]["id"]
        assert status["vouchers"][count - 1]["voucher_no"] == result["voucher"]["voucher_no"]
        assert all(v["status"] == "approved" for v in status["vouchers"])
        with db.transaction(actor=users["E"]) as conn:
            assert sheet_check(conn, business.book)["total"] == 2 - count
    reports = ReportService(db)
    report = reports.create(business.manager, bid, "2026-10")["report"]
    reports.validate(business.manager, report["id"])
    reports.review(
        users["E"],
        report["id"],
        ReportCommand(expected_version=report["version"], reason="集团汇报复核"),
    )
    trace = reports.briefing(
        business.manager,
        company_id=business.company["id"],
        book_id=bid,
        period="2026-10",
        report_id=report["id"],
        version=report["version"],
        metric="expenses_cents",
    )
    assert trace["total_cents"] == 2103 and trace["count"] == 2
    args = dict(
        company_id=business.company["id"],
        book_id=bid,
        period="2026-10",
        report_id=report["id"],
        version=report["version"],
        metric="expenses_cents",
        group_by="original",
    )
    summary = reports.briefing(business.manager, **args)
    assert {g["label"]: g["amount_cents"] for g in summary["groups"]} == {
        "管理费用 · 财务部 / 乙单位": 1003,
        "管理费用 · 档案室 / 甲单位": 1100,
    }
    first = reports.briefing(business.manager, **args, group_key=summary["groups"][0]["key"])
    assert first["count"] == 1 and first["lines"][0]["amount_cents"] == 1100
    for item in trace["lines"]:
        (original,) = posting.voucher_detail(business.manager, item["voucher_id"])["originals"]
        assert original["id"] == envelope
        assert flow.original(business.manager, bid, original["id"])[1] == csv
