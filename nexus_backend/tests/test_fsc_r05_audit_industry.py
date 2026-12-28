"""FSC-R05. A may deliver confirmed posted originals only inside an audited package."""

import io
import json
from zipfile import ZipFile

import pytest

from app.accounting.domain import AccountingError
from app.accounting.duty_roles import DutyRoleService
from app.accounting.models import BookCreate, BookMemberGrant
from app.accounting.review import ReviewService
from app.accounting.review_models import ReviewConfirmRequest, ReviewPreviewRequest
from app.archive.models import ArchiveCreate
from app.b04_close.models import CloseCommand, ClosePreflight
from app.b04_close.service import CloseService
from app.business.storage import AttachmentStore
from app.delivery.monthly_models import MonthlyPackageAcknowledge
from app.delivery.monthly_package import MonthlyPackageService
from app.fsc.imports import FscImportService
from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers
from app.opening.models import AccountCreate, MappingCreate
from app.opening.service import OpeningService
from app.posting.models import PostDraft
from app.posting.service import PostingService
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from app.service_plans.models import PlanSave
from app.service_plans.service import ServicePlansService
from app.subledger.models import ControlApplicability
from app.subledger.service import SubledgerService
from p01_recovery_business import _zero_formal_opening
from test_audit_pack import audit, verify_bundle
from test_business import business  # noqa: F401
from test_monthly_delivery_package import freeze
from test_sheet_voucher_flow import team

SHEET = """日期,部门,关联方,金额
2026-10-11,财务部,乙单位,8.01
2026-10-12,财务部,乙单位,2.02
2026-10-13,档案室,甲单位,11.00
合计,,,21.03"""


def prepare_zero_book(c, e):
    bid = c.book["id"]
    # Bind only after the complete account catalogue is in place.
    with c.db.transaction(actor=c.manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (bid,)
        ).fetchone()[0]
    for code, name, category, normal in (
        ("6602.02", "管理费用—办公费", "expense", "debit"),
        ("2241", "其他应付款", "liability", "credit"),
    ):
        acct = OpeningService(c.db).create_account(
            c.manager,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="合成计提费用",
            ),
        )
        OpeningService(c.db).create_mapping(
            c.manager,
            MappingCreate(
                book_id=bid,
                book_account_code=code,
                account_id=acct["id"],
                account_version=1,
                reason="合成原表映射",
            ),
        )
    _zero_formal_opening(c.db, c.manager, e, c.book)
    SubledgerService(c.db).set_control_applicability(
        c.manager,
        ControlApplicability(
            book_id=bid,
            status="not_applicable",
            effective_from="2026-10",
            reason="仅其他应付款，无应收账款及应付账款发生及余额",
        ),
    )


def _posted(c, tmp_path):
    bid = c.book["id"]
    users = team(c.db, c.manager, bid)
    d, b, e = users["D"], users["B"], users["E"]
    prepare_zero_book(c, e)
    storage = c.ledger.sheet_storage = AttachmentStore(tmp_path / "sheets")
    imports = FscImportService(c.db, storage=storage)
    args = d, bid, "management", "expense.csv", "text/csv", SHEET.encode()
    envelope = imports.original_sheet(*args, imports.original_sheet(*args)["fingerprint"])[
        "registration"
    ]["id"]
    imports.confirm(e, envelope, 1)
    flow = SheetVouchers(imports, c.ledger)
    args = b, bid, envelope, SheetSelection(debit="6602.02", credit="2241")
    drafts = flow.prepare(*args, flow.prepare(*args, "")["fingerprint"])["items"]
    review = ReviewService(c.db, c.ledger)
    preview = review.preview(
        e,
        ReviewPreviewRequest(
            items=[
                dict(book_id=bid, draft_id=draft["draft_id"], expected_version=1)
                for draft in drafts
            ]
        ),
    )
    assert (
        review.confirm(
            e, preview["id"], ReviewConfirmRequest(idempotency_key="review-" + envelope)
        )["approved_count"]
        == 2
    )
    posting = PostingService(c.db)
    posting.accounting.sheet_storage = storage
    for row in drafts:
        draft = c.ledger.get_draft(e, bid, row["draft_id"])
        voucher = posting.post_draft(
            e,
            bid,
            draft["id"],
            PostDraft(
                command_key="post-" + draft["id"],
                expected_version=draft["version"],
                voucher_date="2026-10-20",
            ),
        )
        assert not posting.voucher_detail(users["A"], voucher["voucher"]["id"])["originals"]
    with pytest.raises(AccountingError):
        flow.original(users["A"], bid, envelope)
    return users, envelope


def _archive(c, users):
    bid = c.book["id"]
    c.reviewer = users["E"]
    client = c.actors["finance"]
    ServicePlansService(c.db, c.ledger, c.service).save_plan(
        c.manager,
        bid,
        PlanSave(
            expected_version=0,
            contact_user_id=client.user_id,
            due_on="2026-11-10",
            reason="指定合成客户签收人",
        ),
    )
    reports = ReportService(c.db)
    report = reports.create(c.manager, bid, "2026-10")["report"]
    reports.validate(c.manager, report["id"])
    cmd = ReportCommand(expected_version=report["version"], reason="合成计提费用复核报表")
    c.report = reports.review(c.reviewer, report["id"], cmd)
    close = CloseService(c.db)
    run = close.preflight(
        c.manager,
        ClosePreflight(
            book_id=bid,
            period="2026-10",
            report_id=report["id"],
            idempotency_key="r05-preflight",
            reason="检查合成原表凭证",
        ),
    )
    assert run["close"]["status"] == "preflight_passed", run["checks"]
    action = CloseCommand(expected_version=1, reason="独立复核关账记录")
    close.review(c.reviewer, run["close"]["id"], action)
    close.lock(c.reviewer, run["close"]["id"], action)
    reports.publish(c.reviewer, report["id"], cmd)
    c.packages = MonthlyPackageService(c.db)
    package = freeze(c)
    c.packages.acknowledge(
        client,
        bid,
        package["id"],
        MonthlyPackageAcknowledge(
            manifest_sha256=package["manifest_sha256"], reason="签收本月合成报表"
        ),
    )
    pack = audit(c, c.ledger.sheet_storage)
    record = pack.archive.create(
        users["A"],
        bid,
        ArchiveCreate(idempotency_key="r05-archive", reason="已交付并签收，归档本期"),
    )
    return pack, record


def check_archivist(c, tmp_path, monkeypatch):
    users, envelope = _posted(c, tmp_path)
    pack, record = _archive(c, users)
    a, bid, aid = users["A"], c.book["id"], record["id"]
    for role in "BCDE":
        with pytest.raises(AccountingError):
            pack.preview(users[role], bid, aid)
    with c.db.transaction(actor=a) as conn:
        rights = pack.archive.access.book(conn, a, bid)["permissions"]
        assert rights["export"] and not rights["edit"] and not rights["review"]
        role_id = conn.execute(
            "SELECT id FROM book_duty_roles WHERE book_id=? AND user_id=? AND role='archive_manager' AND state='active'",
            (bid, a.user_id),
        ).fetchone()[0]
    preview = pack.preview(a, bid, aid)
    assert preview["original_count"] == 1 and preview["voucher_count"] == 2
    assert "storage_key" not in json.dumps(preview)
    raw = pack.download(a, bid, aid, preview["fingerprint"])
    verify_bundle(raw, bid, record)
    with ZipFile(io.BytesIO(raw)) as package:
        (original,) = [
            r
            for r in json.loads(package.read("manifest.json"))["files"]
            if r.get("kind") == "industry"
        ]
        assert original["id"] == envelope and "storage_key" not in original
        assert package.read(original["path"]) == SHEET.encode()

    other = c.ledger.create_book(
        c.manager, BookCreate(name="其他月份", company_id=c.company["id"], period="2026-11")
    )
    c.directory.grant_book_member(c.manager, other["id"], a.user_id, BookMemberGrant(role="viewer"))
    duties = DutyRoleService(c.db)
    duties.grant(
        c.manager, other["id"], a.user_id, role="archive_manager", reason="仅本期授权不通用"
    )
    for wrong in [c.other_book["id"], other["id"]]:
        with pytest.raises(AccountingError):
            pack.download(a, wrong, aid, preview["fingerprint"])

    read = pack.storage.read

    def revoke_before_return(meta):
        data = read(meta)
        duties.revoke(c.manager, bid, role_id, reason="打包中途撤销本期授权")
        return data

    monkeypatch.setattr(pack.storage, "read", revoke_before_return)
    with pytest.raises(AccountingError) as denied:
        pack.download(a, bid, aid, preview["fingerprint"])
    assert denied.value.status in {403, 404}
    with pytest.raises(AccountingError):
        pack.preview(a, bid, aid)


def test_archivist_inspection_only_for_posted_sheet(business, tmp_path, monkeypatch):
    check_archivist(business, tmp_path, monkeypatch)
