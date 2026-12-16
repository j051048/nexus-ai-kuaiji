"""D4 电子凭证档案中心：冻结来源、只读、权限与不可变回归。"""

import hashlib
import io
import json
import sqlite3
from zipfile import ZipFile

import pytest

from app.accounting.domain import AccountingError
from app.archive.models import ArchiveCreate
from app.archive.service import ArchiveService, ARCHIVE_STATEMENT
from app.b04_close.models import CloseCommand, ClosePreflight
from app.b04_close.service import CloseService
from app.delivery.monthly_models import MonthlyPackageCreate
from app.delivery.monthly_package import MonthlyPackageService
from app.documents.models import (
    DocumentApprove,
    DocumentCreate,
    DocumentLineInput,
    DocumentReversalRequest,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.roles import DocumentVoucherRoleService
from app.documents.service import DocumentService
from app.opening.models import AccountCreate
from app.opening.service import OpeningService
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from app.service_plans.models import PlanSave
from app.service_plans.service import ServicePlansService
from test_business import business  # noqa: F401
from test_p0_close_dependencies import close_case, command  # noqa: F401
from test_monthly_delivery_package import (  # noqa: F401
    freeze,
    ready_case,
)


def service(case):
    return ArchiveService(case.db)


def archive(case, **changes):
    payload = {
        "idempotency_key": "d4-archive-1",
        "reason": "月度交付包冻结后建立电子凭证档案",
    }
    payload.update(changes)
    return service(case).create(
        case.manager,
        case.book["id"],
        ArchiveCreate(**payload),
    )


def test_archive_freezes_latest_package_and_downloads_readonly_zip(ready_case):
    c = ready_case
    package = freeze(c)
    created = archive(c)
    assert created["version"] == 1
    assert created["archive_no"] == "ARC-202610-0001"
    assert created["status"] == "current" and created["is_current"] is True
    assert created["source_package_id"] == package["id"]
    assert created["source_manifest_sha256"] == package["manifest_sha256"]
    assert created["item_count"] > 0
    assert created["supersedes_id"] is None

    listing = service(c).list(c.manager, c.book["id"])
    assert listing["can_archive"] is True
    assert listing["latest_package"]["id"] == package["id"]
    assert [row["id"] for row in listing["archives"]] == [created["id"]]

    detail = service(c).detail(c.manager, c.book["id"], created["id"])
    assert detail["statement"] == ARCHIVE_STATEMENT
    categories = {row["key"]: row for row in detail["categories"]}
    assert categories["delivery"]["captured"] == 1
    assert categories["report"]["captured"] == 1
    assert categories["voucher"]["captured"] >= 1
    assert categories["tax"]["missing"] >= 1
    missing = [item for item in detail["items"] if item["state"] == "missing"]
    assert any(item["category"] == "tax" and "未登记" in item["missing_reason"] for item in missing)
    captured = [item for item in detail["items"] if item["state"] == "captured"]
    assert all(item["sha256"] and len(item["sha256"]) == 64 for item in captured)
    assert all(item["category_label"] for item in captured)

    filtered = service(c).detail(
        c.manager, c.book["id"], created["id"], category="delivery"
    )
    assert filtered["filtered_count"] == 1
    assert filtered["items"][0]["kind"] == "monthly_delivery_package"
    screened = service(c).detail(c.manager, c.book["id"], created["id"], state="missing")
    assert screened["filtered_count"] == categories["tax"]["missing"]
    searched = service(c).detail(c.manager, c.book["id"], created["id"], q="formula-not-present")
    assert searched["filtered_count"] == 0
    with pytest.raises(AccountingError) as error:
        service(c).detail(c.manager, c.book["id"], created["id"], category="unknown")
    assert error.value.status == 400

    raw = service(c).download(c.manager, c.book["id"], created["id"])
    with ZipFile(io.BytesIO(raw)) as bundle:
        manifest_bytes = bundle.read("manifest.json")
        assert hashlib.sha256(manifest_bytes).hexdigest() == created["manifest_sha256"]
        manifest = json.loads(manifest_bytes)
        assert manifest["archive_id"] == created["id"]
        assert manifest["archive_no"] == created["archive_no"]
        assert manifest["book_id"] == c.book["id"]
        assert manifest["company_id"] == c.company["id"]
        assert manifest["version"] == 1
        assert manifest["source_package_id"] == package["id"]
        assert manifest["source_manifest_sha256"] == package["manifest_sha256"]
        assert manifest["basis_fingerprint"] == created["basis_fingerprint"]
        assert manifest["items_sha256"] == created["items_sha256"]
        assert manifest["item_count"] == created["item_count"]
        assert manifest["missing_count"] == created["missing_count"]
        assert "manifest_sha256" not in manifest
        items_bytes = bundle.read("items.json")
        assert hashlib.sha256(items_bytes).hexdigest() == created["items_sha256"]
        items = json.loads(items_bytes)
        assert len(items) == created["item_count"] + created["missing_count"]
        assert [item["ordinal"] for item in items] == list(range(1, len(items) + 1))
        assert hashlib.sha256(
            json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest() == created["items_sha256"]
        readme = bundle.read("README.html").decode("utf-8")
        assert "本归档仅冻结数据库内的清单、证据引用与哈希" in readme
        assert "PDF/A、OFD、电子签章或可信时间戳" in readme
        assert "<script>" not in readme
        names = set(bundle.namelist())
        assert {"README.html", "manifest.json", "items.json"} <= names
        assert "source/published_report.json" in names
        assert "source/tax_filings.json" in names

    with c.db.transaction(actor=c.manager) as conn:
        events = conn.execute(
            "SELECT action,object_id,company_id,details FROM audit_events "
            "WHERE action IN ('archive.create','archive.download') ORDER BY id"
        ).fetchall()
    assert [row["action"] for row in events] == ["archive.create", "archive.download"]
    assert events[0]["object_id"] == created["id"]
    assert events[0]["company_id"] == c.company["id"]
    create_details = json.loads(events[0]["details"])
    assert create_details["archive_no"] == created["archive_no"]
    assert create_details["manifest_sha256"] == created["manifest_sha256"]
    download_details = json.loads(events[1]["details"])
    assert download_details["sha256"] == hashlib.sha256(raw).hexdigest()
    assert download_details["size_bytes"] == len(raw)


def test_archive_create_is_idempotent_and_versions_are_append_only(ready_case):
    c = ready_case
    package = freeze(c)
    first = archive(c)
    assert archive(c)["id"] == first["id"]
    with pytest.raises(AccountingError) as error:
        archive(c, reason="不同理由不得重用幂等标识")
    assert error.value.status == 409

    second = archive(c, idempotency_key="d4-archive-2")
    assert second["version"] == 2
    assert second["archive_no"] == "ARC-202610-0002"
    assert second["supersedes_id"] == first["id"]
    assert second["source_package_id"] == package["id"]
    listing = service(c).list(c.manager, c.book["id"])
    assert [(row["version"], row["is_current"]) for row in listing["archives"]] == [
        (2, True),
        (1, False),
    ]
    old = service(c).detail(c.manager, c.book["id"], first["id"])
    assert old["archive"]["status"] == "superseded"
    assert old["archive"]["is_current"] is False

    for table in ("archive_packages", "archive_items"):
        for sql in (f"UPDATE {table} SET version=version", f"DELETE FROM {table}"):
            with pytest.raises(sqlite3.IntegrityError):
                with c.db.transaction(write=True) as conn:
                    conn.execute(sql)


def test_archive_requires_frozen_package_read_access_and_export_rights(ready_case):
    c = ready_case
    with pytest.raises(AccountingError) as error:
        archive(c)
    assert error.value.status == 409
    readiness = service(c).readiness(c.manager, c.book["id"])
    assert readiness["latest_archive"] is None
    assert {row["code"] for row in readiness["blockers"]} == {"no_frozen_package"}
    assert readiness["preview"] is None

    freeze(c)
    ready = service(c).readiness(c.manager, c.book["id"])
    assert ready["blockers"] == []
    assert ready["preview"]["item_count"] > 0
    assert ready["preview"]["missing_count"] == 1

    # 公司财务成员只有读/编辑授权，没有导出/归档权，必须在服务端被拒绝。
    with pytest.raises(AccountingError) as error:
        service(c).create(
            c.actors["finance"],
            c.book["id"],
            ArchiveCreate(idempotency_key="finance-1", reason="无归档权限不得创建"),
        )
    assert error.value.status == 403
    assert service(c).list(c.actors["finance"], c.book["id"])["can_archive"] is False

    # 无账套授权的账号连列表都不可见。
    with pytest.raises(AccountingError) as error:
        service(c).list(c.actors["employee"], c.book["id"])
    assert error.value.status == 404

    created = archive(c)
    with pytest.raises(AccountingError) as error:
        service(c).detail(c.manager, c.other_book["id"], created["id"])
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        service(c).download(c.manager, c.other_book["id"], created["id"])
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        service(c).download(c.actors["employee"], c.book["id"], created["id"])
    assert error.value.status == 404

    # 账套级 reviewer（非公司经理）保留下来的导出权限：可建、可下。
    reviewer = c.actors["accountant"]
    assert service(c).list(reviewer, c.book["id"])["can_archive"] is True
    other = service(c).create(
        reviewer,
        c.book["id"],
        ArchiveCreate(idempotency_key="d4-archive-reviewer", reason="账套复核人建立归档"),
    )
    assert other["version"] == 2
    assert service(c).download(reviewer, c.book["id"], other["id"])


def test_archive_list_period_filter_and_source_package_integrity(ready_case):
    c = ready_case
    package = freeze(c)
    created = archive(c)
    assert service(c).list(c.manager, c.book["id"], period="2026-10")["archives"][0][
        "id"
    ] == created["id"]
    assert service(c).list(c.manager, c.book["id"], q="ARC-202610")["archives"][0][
        "id"
    ] == created["id"]
    assert service(c).list(c.manager, c.book["id"], q="不存在")["archives"] == []
    with pytest.raises(AccountingError) as error:
        service(c).list(c.manager, c.book["id"], period="2026-13")
    assert error.value.status == 400

    # 冻结包在归档后仍不可变：源包被篡改时下载必须在服务端校验失败。
    with c.db.transaction(write=True) as conn:
        conn.execute("DROP TRIGGER monthly_delivery_packages_no_update")
        conn.execute(
            "UPDATE monthly_delivery_packages SET manifest_sha256=? WHERE id=?",
            ("0" * 64, package["id"]),
        )
    with pytest.raises(AccountingError) as error:
        service(c).download(c.manager, c.book["id"], created["id"])
    assert error.value.status == 409


def test_red_reversal_chain_is_archived_and_v1_stays_unchanged(close_case):
    """红冲替代全流程：真实单据链产生生成/红冲凭证，归档 V1/V2 冻结结果且不改写旧版。"""
    c = close_case
    demo = c.actors["finance"]
    voucher_reviewer = c.actors["accountant"]
    roles = DocumentVoucherRoleService(c.db)
    roles.grant(
        c.manager,
        c.book["id"],
        demo.user_id,
        role="voucher_maker",
        reason="D4 红冲替代测试授权制单",
    )
    roles.grant(
        c.manager,
        c.book["id"],
        voucher_reviewer.user_id,
        role="voucher_reviewer",
        reason="D4 红冲替代测试授权复核",
    )

    # 新增末级费用科目，使单据凭证不触碰银行/应付子账控制科目。
    with c.db.transaction(actor=c.manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (c.book["id"],)
        ).fetchone()["ledger_id"]
    OpeningService(c.db).create_account(
        c.manager,
        AccountCreate(
            ledger_id=ledger_id,
            code="6602.03",
            name="管理费用—红冲替代测试",
            category="expense",
            normal_balance="debit",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="D4 红冲替代测试新增末级科目",
        ),
    )

    docs = DocumentService(c.db)
    created = docs.create(
        demo,
        c.book["id"],
        DocumentCreate(
            document_type="accrual_amortization",
            document_date="2026-10-15",
            summary="红冲替代测试单据",
            counterparty="合成供应商",
            lines=[
                DocumentLineInput(
                    summary="费用", account_code="6602.03", amount="10.00", direction="debit"
                ),
                DocumentLineInput(
                    summary="费用转出", account_code="6602.02", amount="10.00", direction="credit"
                ),
            ],
        ),
    )
    submitted = docs.submit(
        demo,
        c.book["id"],
        created["id"],
        DocumentSubmit(expected_version=created["version"]),
    )
    approved = docs.approve(
        c.reviewer,
        c.book["id"],
        created["id"],
        DocumentApprove(expected_version=submitted["version"], note="核对无误"),
    )
    assert approved["status"] == "approved"

    requested = docs.generate_voucher(
        demo,
        c.book["id"],
        approved["id"],
        DocumentVoucherRequest(expected_version=approved["version"]),
    )
    posted = docs.review_voucher(
        voucher_reviewer,
        c.book["id"],
        approved["id"],
        DocumentVoucherReview(expected_version=requested["version"], reason="复核入账"),
    )
    assert posted["status"] == "approved"
    generation_voucher = posted["vouchers"]["generation"]["voucher"]

    reversal_requested = docs.request_reversal(
        demo,
        c.book["id"],
        approved["id"],
        DocumentReversalRequest(expected_version=posted["version"], reason="红冲替代测试"),
    )
    released = docs.review_reversal(
        voucher_reviewer,
        c.book["id"],
        approved["id"],
        DocumentVoucherReview(expected_version=reversal_requested["version"], reason="红冲复核"),
    )
    assert released["status"] == "reversed"
    reversal_voucher = released["vouchers"]["reversal"]["voucher"]
    assert generation_voucher["id"] != reversal_voucher["id"]

    # 普通红冲不改变单据的 reversal_of_id；凭证侧由红冲凭证记录 reversal_of。
    with c.db.transaction(actor=c.manager) as conn:
        document_row = conn.execute(
            "SELECT reversal_of_id FROM accounting_documents WHERE id=?", (approved["id"],)
        ).fetchone()
        generation_row = conn.execute(
            "SELECT reversal_of, relation_kind FROM vouchers WHERE id=?",
            (generation_voucher["id"],),
        ).fetchone()
        reversal_row = conn.execute(
            "SELECT reversal_of, relation_kind FROM vouchers WHERE id=?",
            (reversal_voucher["id"],),
        ).fetchone()
    assert document_row["reversal_of_id"] is None
    assert generation_row["reversal_of"] is None and generation_row["relation_kind"] is None
    assert reversal_row["reversal_of"] == generation_voucher["id"]
    assert reversal_row["relation_kind"] == "reversal"

    # 红冲完成后重新出表、独立复核报表、预检、复核关账、锁期并冻结新的月度交付包。
    reports = ReportService(c.db)
    report = reports.create(c.manager, c.book["id"], "2026-10")
    reports.validate(c.manager, report["report"]["id"])
    reviewed_report = reports.review(
        c.reviewer,
        report["report"]["id"],
        ReportCommand(expected_version=report["report"]["version"], reason="红冲后复核报表"),
    )
    close = CloseService(c.db)
    run = close.preflight(
        c.manager,
        ClosePreflight(
            book_id=c.book["id"],
            period="2026-10",
            report_id=reviewed_report["report"]["id"],
            idempotency_key="d4-reversal-preflight",
            reason="红冲后月结预检",
        ),
    )
    assert run["close"]["status"] == "preflight_passed", run["checks"]
    reviewed_close = close.review(
        c.reviewer,
        run["close"]["id"],
        CloseCommand(expected_version=run["close"]["version"], reason="复核红冲后月结"),
    )
    locked_close = close.lock(
        c.reviewer,
        run["close"]["id"],
        CloseCommand(expected_version=reviewed_close["close"]["version"], reason="红冲后复核锁期"),
    )
    assert locked_close["close"]["status"] == "locked"
    reports.publish(
        c.reviewer,
        reviewed_report["report"]["id"],
        ReportCommand(expected_version=reviewed_report["report"]["version"], reason="发布红冲后月结报表"),
    )
    ServicePlansService(c.db, c.ledger, c.service).save_plan(
        c.manager,
        c.book["id"],
        PlanSave(
            expected_version=0,
            contact_user_id="finance",
            due_on="2026-11-10",
            reason="明确客户签收人",
        ),
    )
    package = MonthlyPackageService(c.db).create(
        c.reviewer,
        c.book["id"],
        MonthlyPackageCreate(
            idempotency_key="d4-reversal-package",
            report_id=reviewed_report["report"]["id"],
            expected_report_version=reviewed_report["report"]["version"],
            reason="红冲后冻结月度交付包",
        ),
    )

    archives = ArchiveService(c.db)
    first = archives.create(
        c.manager,
        c.book["id"],
        ArchiveCreate(idempotency_key="d4-reversal-archive-1", reason="红冲替代后归档 V1"),
    )
    second = archives.create(
        c.manager,
        c.book["id"],
        ArchiveCreate(idempotency_key="d4-reversal-archive-2", reason="红冲替代后归档 V2"),
    )
    assert first["version"] == 1 and first["archive_no"] == "ARC-202610-0001"
    assert second["version"] == 2 and second["archive_no"] == "ARC-202610-0002"
    assert second["supersedes_id"] == first["id"]
    assert second["source_package_id"] == package["id"]
    assert second["manifest_sha256"] != first["manifest_sha256"]

    # V1 被 V2 取代但仍可下载，内容与哈希不变。
    raw_before = archives.download(c.manager, c.book["id"], first["id"])
    raw_again = archives.download(c.manager, c.book["id"], first["id"])
    assert raw_before == raw_again
    raw_v2_before = archives.download(c.manager, c.book["id"], second["id"])
    with ZipFile(io.BytesIO(raw_before)) as bundle:
        manifest_bytes = bundle.read("manifest.json")
        assert hashlib.sha256(manifest_bytes).hexdigest() == first["manifest_sha256"]
        manifest = json.loads(manifest_bytes)
        assert manifest["archive_id"] == first["id"] and manifest["version"] == 1
        v1_items = json.loads(bundle.read("items.json"))
    old_detail = archives.detail(c.manager, c.book["id"], first["id"])
    assert old_detail["archive"]["status"] == "superseded"
    assert old_detail["archive"]["is_current"] is False
    assert old_detail["archive"]["manifest_sha256"] == first["manifest_sha256"]
    assert [item["ordinal"] for item in v1_items] == list(range(1, len(v1_items) + 1))

    new_detail = archives.detail(c.manager, c.book["id"], second["id"])
    assert new_detail["archive"]["status"] == "current"
    assert new_detail["archive"]["is_current"] is True
    assert new_detail["archive"]["supersedes_id"] == first["id"]
    items = {(item["category"], item["ref_id"]): item for item in new_detail["items"]}

    doc_item = items[("document", approved["id"])]
    assert doc_item["state"] == "captured"
    doc_detail = doc_item["detail"]
    assert doc_detail["status"] == "reversed"
    assert doc_detail["reversal_of_id"] is None
    assert doc_detail["generation_voucher_id"] == generation_voucher["id"]
    assert doc_detail["reversal_voucher_id"] == reversal_voucher["id"]

    gen_item = items[("voucher", generation_voucher["id"])]
    assert gen_item["state"] == "captured"
    gen_detail = gen_item["detail"]
    assert gen_detail["reversal_of"] is None
    assert gen_detail["relation_kind"] is None
    assert gen_detail["document_ids"] == [approved["id"]]

    rev_item = items[("voucher", reversal_voucher["id"])]
    assert rev_item["state"] == "captured"
    rev_detail = rev_item["detail"]
    assert rev_detail["reversal_of"] == generation_voucher["id"]
    assert rev_detail["relation_kind"] == "reversal"
    assert rev_detail["source_kind"] == "reversal"
    assert rev_detail["source_id"] == generation_voucher["id"]
    assert rev_detail["document_ids"] == [approved["id"]]

    # 锁期门禁：归档后锁期期间产生的新单据（提交/复核可记录）在生成凭证时被 403 拒绝；
    # 月结重开被 409 拒绝，证明归档后无法通过红冲或重开改写已归档证据。
    late = docs.create(
        demo,
        c.book["id"],
        DocumentCreate(
            document_type="accrual_amortization",
            document_date="2026-10-20",
            summary="锁期后新单据",
            counterparty="合成供应商",
            lines=[
                DocumentLineInput(
                    summary="费用", account_code="6602.03", amount="5.00", direction="debit"
                ),
                DocumentLineInput(
                    summary="费用转出", account_code="6602.02", amount="5.00", direction="credit"
                ),
            ],
        ),
    )
    late_submitted = docs.submit(
        demo,
        c.book["id"],
        late["id"],
        DocumentSubmit(expected_version=late["version"]),
    )
    late_approved = docs.approve(
        c.reviewer,
        c.book["id"],
        late["id"],
        DocumentApprove(expected_version=late_submitted["version"], note="锁期后复核"),
    )
    assert late_approved["status"] == "approved"
    with pytest.raises(AccountingError) as locked_gate:
        docs.generate_voucher(
            demo,
            c.book["id"],
            late_approved["id"],
            DocumentVoucherRequest(expected_version=late_approved["version"]),
        )
    assert locked_gate.value.status == 403
    assert "已锁期" in str(locked_gate.value) or "当前期间已关闭" in str(locked_gate.value)
    with pytest.raises(AccountingError) as reopen:
        close.reopen(
            c.reviewer,
            run["close"]["id"],
            CloseCommand(expected_version=locked_close["close"]["version"], reason="尝试重开已锁期"),
        )
    assert reopen.value.status == 409

    # 归档 V1/V2 的下载内容不因锁期后新单据或再次读取而改变。
    assert archives.download(c.manager, c.book["id"], first["id"]) == raw_before
    assert archives.download(c.manager, c.book["id"], second["id"]) == raw_v2_before
