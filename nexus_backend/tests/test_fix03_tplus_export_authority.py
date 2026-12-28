"""FIX03：演练来源、T+ 导出权限、来源谱系与撤权下载边界。

覆盖：
- 演练账套不能创建正式导出批次、登记回执或重建；历史批次元数据仍可只读查看，
  但文件正文不随详情返回，专用读取接口同样被拒绝。
- 正式账套的批次由具备复核与导出权限的成员生成；无导出权成员可看元数据，
  不能读取正文、不能创建/重建/登记回执。
- 撤权立即生效（含历史版本），重新授权后恢复；历史批次与版本不被改写。
- 混合合成工资来源、账套用途未知回退正式等场景不能绕过来源谱系约束。
- 跨事务所、跨企业/账套、跨期间以及被篡改归属的批次按对象不存在拒绝。
"""

from __future__ import annotations

import csv
import io
import json
from types import SimpleNamespace

import pytest

from app.accounting.invariants import signed_cents_to_money
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.duty_roles import DutyRoleService
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.purpose import (
    book_has_payroll_lineage,
    normalized_purpose,
    require_book_not_rehearsal,
)
from app.accounting.service import AccountingService
from app.posting.manual_review import ManualReviewService
from app.posting.models import ManualLine, ManualVoucher
from app.tplus.models import ExportBatchCreate, ExportBatchRebuild, ReceiptSubmit
from app.tplus.service import RECEIPT_HEADERS, TplusService
from test_p1_02_document_vouchers import (
    _approved_document,
    _generate_and_post,
    docs,  # noqa: F401
)


def _set_purpose(docs, purpose):
    with docs.db.transaction() as conn:
        conn.execute("UPDATE books SET purpose=? WHERE id=?", (purpose, docs.book["id"]))


def _receipt_csv(batch_id, version, sha, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(RECEIPT_HEADERS)
    for row in rows:
        writer.writerow(
            [
                batch_id,
                str(version),
                sha,
                row["key"],
                "TP-BAL-FIX03",
                "",
                "",
                row["closing"],
                "成功",
                "",
            ]
        )
    return out.getvalue()


def _count(docs, sql, params=()):
    with docs.db.transaction(actor=docs.manager) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _version_text(docs, batch_id, version=1):
    with docs.db.transaction(actor=docs.manager) as conn:
        row = conn.execute(
            "SELECT content_text FROM tplus_export_versions WHERE batch_id=? AND version=?",
            (batch_id, version),
        ).fetchone()
    assert row is not None
    return row["content_text"]


def _member(docs, name, firm_role, book_role):
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
    directory.register_identity(identity)
    directory.grant_firm_member(docs.manager, FirmMemberGrant(email=identity.email, role=firm_role))
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        identity.user_id,
        BookMemberGrant(role=book_role),
    )
    return Actor(identity.user_id, docs.manager.firm_id)


def _receipt_payload():
    return ReceiptSubmit(receipt_ref="fix03-ref-1", content="not-a-valid-receipt")


def _create_both(service, docs, actor, prefix):
    vouchers = service.create_batch(
        actor,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="vouchers",
            idempotency_key=f"{prefix}-vouchers",
        ),
    )
    balances = service.create_batch(
        actor,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="trial_balance",
            idempotency_key=f"{prefix}-balances",
        ),
    )
    return vouchers, balances


def test_rehearsal_book_blocks_tplus_formal_export_and_hides_legacy_content(docs):
    service = TplusService(docs.db)
    document = _approved_document(docs, summary="演练前合成收入")
    _generate_and_post(docs, document)
    assert _count(docs, "SELECT COUNT(*) FROM books WHERE id=?", (docs.book["id"],)) == 1

    _set_purpose(docs, "rehearsal")
    for dataset in ("vouchers", "trial_balance"):
        with pytest.raises(AccountingError) as denied:
            service.create_batch(
                docs.manager,
                ExportBatchCreate(
                    book_id=docs.book["id"],
                    dataset=dataset,
                    idempotency_key=f"rehearsal-{dataset}",
                ),
            )
        assert denied.value.status == 409
        assert "演练" in denied.value.detail
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_batches WHERE book_id=?",
            (docs.book["id"],),
        )
        == 0
    )
    overview = service.overview(docs.manager, docs.book["id"])
    assert overview["can_export"] is False
    assert "演练" in overview["export_blocked_reason"]

    # 先按合法方式生成真实批次，再切换为演练用途，模拟修复前已存在的历史批次。
    _set_purpose(docs, "formal")
    voucher_batch, balance_batch = _create_both(service, docs, docs.manager, "rehearsal")
    texts = {
        batch["batch"]["id"]: _version_text(docs, batch["batch"]["id"])
        for batch in (voucher_batch, balance_batch)
    }
    for batch_id, text in texts.items():
        assert text
        before_versions = _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_versions WHERE batch_id=?",
            (batch_id,),
        )
        before_receipts = _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_receipts WHERE batch_id=?",
            (batch_id,),
        )
        before_status = _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_batches WHERE id=? AND status='exported'",
            (batch_id,),
        )
        assert before_versions == 1
        assert before_receipts == 0
        assert before_status == 1
        _set_purpose(docs, "rehearsal")

        detail = service.get_batch(docs.manager, batch_id)
        assert detail["batch"]["id"] == batch_id
        assert detail["items"] == []
        assert detail["content"]["version"] == 1
        assert detail["content"]["content"] is None
        assert detail["content_available"] is False
        assert "演练" in detail["content_restricted_reason"]
        serialized = json.dumps(detail, ensure_ascii=False)
        assert text not in serialized

        readable = service.get_batch(docs.editor, batch_id)
        assert readable["batch"]["id"] == batch_id
        assert readable["items"] == []
        assert readable["content"]["content"] is None
        assert readable["content_available"] is False

        for version in (None, 1):
            with pytest.raises(AccountingError) as denied:
                service.get_batch_content(docs.manager, batch_id, version=version)
            assert denied.value.status == 409
            assert "演练" in denied.value.detail

        with pytest.raises(AccountingError) as denied:
            service.rebuild_batch(
                docs.manager,
                batch_id,
                ExportBatchRebuild(expected_version=1, reason="演练账套不应重建正式文件"),
            )
        assert denied.value.status == 409
        assert "演练" in denied.value.detail
        with pytest.raises(AccountingError) as denied:
            service.submit_receipt(docs.manager, batch_id, _receipt_payload())
        assert denied.value.status == 409
        assert "演练" in denied.value.detail

        assert (
            _count(
                docs,
                "SELECT COUNT(*) FROM tplus_export_versions WHERE batch_id=?",
                (batch_id,),
            )
            == before_versions
        )
        assert (
            _count(
                docs,
                "SELECT COUNT(*) FROM tplus_export_receipts WHERE batch_id=?",
                (batch_id,),
            )
            == before_receipts
        )
        assert (
            _count(
                docs,
                "SELECT COUNT(*) FROM tplus_export_batches WHERE id=? AND status='exported'",
                (batch_id,),
            )
            == 1
        )
        assert _version_text(docs, batch_id) == text
        _set_purpose(docs, "formal")


def test_formal_export_permissions_revocation_and_old_versions(docs):
    service = TplusService(docs.db)
    document = _approved_document(docs, summary="权限分离合成收入")
    _generate_and_post(docs, document)
    assert _count(docs, "SELECT COUNT(*) FROM books WHERE id=?", (docs.book["id"],)) == 1

    # 未设置档案管理岗时，事务所复核员（book role reviewer）本身有复核与导出权。
    voucher_batch, balance_batch = _create_both(service, docs, docs.reviewer, "perm")
    voucher_id = voucher_batch["batch"]["id"]
    balance_id = balance_batch["batch"]["id"]
    voucher_text = service.get_batch_content(docs.reviewer, voucher_id)["content"]
    balance_text = service.get_batch_content(docs.reviewer, balance_id)["content"]
    assert voucher_text
    assert balance_text
    assert voucher_text != balance_text
    manager_balance = service.get_batch(docs.manager, balance_id)
    matched_receipt = service.submit_receipt(
        docs.reviewer,
        balance_id,
        ReceiptSubmit(
            receipt_ref="FIX03-BAL-001",
            content=_receipt_csv(
                balance_id,
                manager_balance["content"]["version"],
                manager_balance["content"]["content_sha256"],
                [
                    {
                        "key": item["item_key"],
                        "closing": signed_cents_to_money(item["amount_cents"]),
                    }
                    for item in manager_balance["items"]
                ],
            ),
        ),
    )
    assert matched_receipt["receipt"]["result_status"] == "matched"
    for batch_id, text in ((voucher_id, voucher_text), (balance_id, balance_text)):
        assert service.get_batch_content(docs.reviewer, batch_id, version=1)["content"] == text
        for low in (docs.editor, docs.creator):
            detail = service.get_batch(low, batch_id)
            assert detail["batch"]["id"] == batch_id
            assert detail["items"] == []
            assert detail["content"]["content"] is None
            assert detail["content_available"] is False
            assert "导出" in detail["content_restricted_reason"]
            for receipt in detail["receipts"]:
                assert "items" not in receipt
                assert "differences" not in receipt
            assert text not in json.dumps(detail, ensure_ascii=False)
            with pytest.raises(AccountingError) as denied:
                service.get_batch_content(low, batch_id)
            assert denied.value.status == 403
            assert "导出" in denied.value.detail
            with pytest.raises(AccountingError) as denied:
                service.create_batch(
                    low,
                    ExportBatchCreate(
                        book_id=docs.book["id"],
                        dataset="vouchers",
                        idempotency_key=f"denied-{batch_id[:8]}-{low.user_id}",
                    ),
                )
            assert denied.value.status == 403
            with pytest.raises(AccountingError) as denied:
                service.rebuild_batch(
                    low,
                    batch_id,
                    ExportBatchRebuild(expected_version=1, reason="无导出权不应重建"),
                )
            assert denied.value.status == 403
            with pytest.raises(AccountingError) as denied:
                service.submit_receipt(low, batch_id, _receipt_payload())
            assert denied.value.status == 403

    # 撤权立即生效：元数据与正文均不可再读；历史批次本身保持不变。
    directory = DirectoryService(docs.db)
    directory.revoke_book_member(docs.manager, docs.book["id"], docs.reviewer.user_id)
    for call in (
        lambda: service.get_batch(docs.reviewer, voucher_id),
        lambda: service.get_batch_content(docs.reviewer, voucher_id),
        lambda: service.get_batch_content(docs.reviewer, voucher_id, version=1),
        lambda: service.rebuild_batch(
            docs.reviewer,
            voucher_id,
            ExportBatchRebuild(expected_version=1, reason="撤权后不应重建"),
        ),
    ):
        with pytest.raises(AccountingError) as denied:
            call()
        assert denied.value.status == 404
    assert service.get_batch_content(docs.manager, voucher_id)["content"] == voucher_text
    assert _version_text(docs, voucher_id) == voucher_text
    assert (
        _count(docs, "SELECT COUNT(*) FROM tplus_export_receipts WHERE batch_id=?", (voucher_id,))
        == 0
    )

    # 重新授权后恢复；旧版本内容与指纹保持不变。
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        docs.reviewer.user_id,
        BookMemberGrant(role="reviewer"),
    )
    assert service.get_batch_content(docs.reviewer, voucher_id)["content"] == voucher_text
    second = _approved_document(docs, summary="权限测试新增收入")
    _generate_and_post(docs, second)
    rebuilt = service.rebuild_batch(
        docs.reviewer,
        voucher_id,
        ExportBatchRebuild(expected_version=1, reason="新增凭证后重新导出"),
    )
    assert rebuilt["batch"]["current_version"] == 2
    assert len(rebuilt["versions"]) == 2
    old = service.get_batch_content(docs.reviewer, voucher_id, version=1)
    new = service.get_batch_content(docs.reviewer, voucher_id)
    assert _version_text(docs, voucher_id, version=1) == voucher_text
    assert old["content"] is None
    assert old["content_sha256"] == next(
        v["content_sha256"] for v in rebuilt["versions"] if v["version"] == 1
    )
    assert not service.get_batch(docs.reviewer, voucher_id, version=1)["content_available"]
    assert old["batch_version"] == 1
    assert new["batch_version"] == 2
    assert new["content"] != voucher_text
    with pytest.raises(AccountingError) as missing:
        service.get_batch_content(docs.manager, voucher_id, version=99)
    assert missing.value.status == 404
    with pytest.raises(AccountingError) as stale:
        service.rebuild_batch(
            docs.reviewer,
            voucher_id,
            ExportBatchRebuild(expected_version=1, reason="旧版本并发重建"),
        )
    assert stale.value.status == 409

    # 设置档案管理岗后，复核权不再隐含导出权：复核员不能下载或创建，只可读元数据。
    archivist = _member(docs, "fix03-archivist", "reviewer", "viewer")
    duty = DutyRoleService(docs.db).grant(
        docs.manager,
        docs.book["id"],
        archivist.user_id,
        role="archive_manager",
        reason="固定测试：设置档案导出岗",
    )
    reviewer_detail = service.get_batch(docs.reviewer, voucher_id)
    assert reviewer_detail["batch"]["id"] == voucher_id
    assert reviewer_detail["content"]["content"] is None
    assert reviewer_detail["content_available"] is False
    assert "导出" in reviewer_detail["content_restricted_reason"]
    assert new["content"] not in json.dumps(reviewer_detail, ensure_ascii=False)
    for version in (None, 1, 2):
        with pytest.raises(AccountingError) as denied:
            service.get_batch_content(docs.reviewer, voucher_id, version=version)
        assert denied.value.status == 403
    with pytest.raises(AccountingError) as denied:
        service.create_batch(
            docs.reviewer,
            ExportBatchCreate(
                book_id=docs.book["id"],
                dataset="trial_balance",
                idempotency_key="reviewer-without-export",
            ),
        )
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as denied:
        service.rebuild_batch(
            docs.reviewer,
            voucher_id,
            ExportBatchRebuild(expected_version=2, reason="无导出权不应重建"),
        )
    assert denied.value.status == 403
    reviewer_overview = service.overview(docs.reviewer, docs.book["id"])
    assert reviewer_overview["can_export"] is False
    assert "导出" in reviewer_overview["export_blocked_reason"]

    # 档案管理岗（仅导出、无复核）可查历史摘要与下载当前版本，但不能创建或重建批次。
    for version in (None, 1, 2):
        arc = service.get_batch_content(archivist, voucher_id, version=version)
        if version in (None, 2):
            assert arc["content"] == new["content"]
        else:
            assert arc["content"] is None
            assert arc["content_sha256"] == old["content_sha256"]
            assert _version_text(docs, voucher_id) == voucher_text
    arc_detail = service.get_batch(archivist, voucher_id)
    assert arc_detail["content"]["content"] == new["content"]
    assert arc_detail["content_available"] is True
    assert not arc_detail["voucher_trace"]
    with pytest.raises(AccountingError) as denied:
        service.create_batch(
            archivist,
            ExportBatchCreate(
                book_id=docs.book["id"],
                dataset="trial_balance",
                idempotency_key="archivist-without-review",
            ),
        )
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as denied:
        service.rebuild_batch(
            archivist,
            voucher_id,
            ExportBatchRebuild(expected_version=2, reason="无复核权不应重建"),
        )
    assert denied.value.status == 403
    archivist_overview = service.overview(archivist, docs.book["id"])
    assert archivist_overview["can_export"] is False
    assert "复核" in archivist_overview["export_blocked_reason"]
    assert service.overview(docs.manager, docs.book["id"])["can_export"] is True

    DutyRoleService(docs.db).revoke(docs.manager, docs.book["id"], duty["id"], reason="档案员离岗")
    for actor in (docs.reviewer, archivist):
        with pytest.raises(AccountingError) as denied:
            service.get_batch_content(actor, voucher_id, version=2)
        assert denied.value.status == 403
    assert service.get_batch(docs.reviewer, voucher_id)["content_available"] is False
    assert not service.overview(docs.reviewer, docs.book["id"])["can_export"]


def test_mixed_payroll_lineage_blocks_tplus_outputs_without_rewriting_history(docs):
    service = TplusService(docs.db)
    document = _approved_document(docs, summary="混合谱系测试收入")
    _generate_and_post(docs, document)
    voucher_batch, balance_batch = _create_both(service, docs, docs.manager, "lineage")
    texts = {
        batch_id: _version_text(docs, batch_id)
        for batch_id in (voucher_batch["batch"]["id"], balance_batch["batch"]["id"])
    }
    assert _count(docs, "SELECT COUNT(*) FROM books WHERE id=?", (docs.book["id"],)) == 1

    with docs.db.transaction(actor=docs.manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (docs.book["id"],)
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT a.id AS account_id, v.code, v.version FROM ledger_accounts a "
            "JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version "
            "WHERE a.ledger_id=? AND v.code IN ('6602','2202')",
            (ledger_id,),
        ).fetchall()
        accounts = {row["code"]: (row["account_id"], row["version"]) for row in rows}
    assert set(accounts) == {"6602", "2202"}

    # 只在演练用途下生成真实合成工资来源记录，随后切回正式用途，形成历史混合谱系。
    _set_purpose(docs, "rehearsal")
    ManualReviewService(docs.db).prepare(
        docs.manager,
        ManualVoucher(
            command_key="payroll:fix03-lineage",
            book_id=docs.book["id"],
            voucher_date="2026-10-31",
            voucher_type="记",
            description="合成工资计提（固定测试谱系）",
            lines=[
                ManualLine(
                    account_id=accounts["6602"][0],
                    account_version=accounts["6602"][1],
                    debit="1.00",
                ),
                ManualLine(
                    account_id=accounts["2202"][0],
                    account_version=accounts["2202"][1],
                    credit="1.00",
                ),
            ],
            reason="固定测试：制造合成工资来源谱系",
        ),
    )
    _set_purpose(docs, "formal")
    with docs.db.transaction(actor=docs.manager) as conn:
        assert book_has_payroll_lineage(conn, docs.book["id"]) is True
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM manual_review_requests WHERE book_id=? AND command_key='payroll:fix03-lineage'",
            (docs.book["id"],),
        )
        == 1
    )
    before_voucher_count = _count(
        docs, "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (docs.book["id"],)
    )

    # 未知用途按正式处理，不能成为绕过路径。
    assert normalized_purpose("training") == "formal"
    assert normalized_purpose(" payment ") == "formal"
    require_book_not_rehearsal({"purpose": "training"}, action="导出测试")

    overview = service.overview(docs.manager, docs.book["id"])
    assert overview["can_export"] is False
    assert "合成工资" in overview["export_blocked_reason"]
    with pytest.raises(AccountingError) as denied:
        service.create_batch(
            docs.manager,
            ExportBatchCreate(
                book_id=docs.book["id"],
                dataset="vouchers",
                idempotency_key="lineage-new-batch",
            ),
        )
    assert denied.value.status == 409
    assert "合成工资" in denied.value.detail
    assert "只读盘点" in denied.value.detail

    for batch_id, text in texts.items():
        detail = service.get_batch(docs.manager, batch_id)
        assert detail["batch"]["id"] == batch_id
        assert detail["items"] == []
        assert detail["content"]["content"] is None
        assert detail["content_available"] is False
        assert "合成工资" in detail["content_restricted_reason"]
        assert text not in json.dumps(detail, ensure_ascii=False)
        for version in (None, 1):
            with pytest.raises(AccountingError) as denied:
                service.get_batch_content(docs.manager, batch_id, version=version)
            assert denied.value.status == 409
            assert "合成工资" in denied.value.detail
        with pytest.raises(AccountingError) as denied:
            service.rebuild_batch(
                docs.manager,
                batch_id,
                ExportBatchRebuild(expected_version=1, reason="混合谱系不应重建"),
            )
        assert denied.value.status == 409
        assert "合成工资" in denied.value.detail
        with pytest.raises(AccountingError) as denied:
            service.submit_receipt(docs.manager, batch_id, _receipt_payload())
        assert denied.value.status == 409
        assert "合成工资" in denied.value.detail
        assert _version_text(docs, batch_id) == text
        assert (
            _count(
                docs,
                "SELECT COUNT(*) FROM tplus_export_versions WHERE batch_id=?",
                (batch_id,),
            )
            == 1
        )
        assert (
            _count(
                docs,
                "SELECT COUNT(*) FROM tplus_export_receipts WHERE batch_id=?",
                (batch_id,),
            )
            == 0
        )

    # 重新切回演练用途同样拒绝；历史申请与凭证不被自动改写。
    _set_purpose(docs, "rehearsal")
    with pytest.raises(AccountingError) as denied:
        service.get_batch_content(docs.manager, voucher_batch["batch"]["id"])
    assert denied.value.status == 409
    assert "演练" in denied.value.detail
    _set_purpose(docs, "formal")
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM manual_review_requests WHERE book_id=? AND command_key='payroll:fix03-lineage'",
            (docs.book["id"],),
        )
        == 1
    )
    assert (
        _count(docs, "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (docs.book["id"],))
        == before_voucher_count
    )


def test_cross_firm_company_and_period_tplus_batch_access_is_denied(docs):
    service = TplusService(docs.db)
    document = _approved_document(docs, summary="跨主体范围测试收入")
    _generate_and_post(docs, document)
    batch = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="vouchers",
            idempotency_key="scope-vouchers",
        ),
    )
    batch_id = batch["batch"]["id"]
    text = service.get_batch_content(docs.manager, batch_id)["content"]
    assert text

    directory = DirectoryService(docs.db)
    outsider_identity = SimpleNamespace(
        user_id="fix03-outsider",
        display_name="fix03-outsider",
        email="fix03-outsider@example.test",
    )
    directory.register_identity(outsider_identity)
    outsider_firm = directory.create_firm(
        outsider_identity.user_id, FirmCreate(name="FIX03 外部虚构事务所")
    )
    outsider = Actor(outsider_identity.user_id, outsider_firm["id"])
    for version in (None, 1):
        with pytest.raises(AccountingError) as denied:
            service.get_batch(outsider, batch_id, version=version)
        assert denied.value.status == 404
        with pytest.raises(AccountingError) as denied:
            service.get_batch_content(outsider, batch_id, version=version)
        assert denied.value.status == 404
    with pytest.raises(AccountingError) as denied:
        service.rebuild_batch(
            outsider,
            batch_id,
            ExportBatchRebuild(expected_version=1, reason="外部事务所不应重建批次"),
        )
    assert denied.value.status == 404
    with pytest.raises(AccountingError) as denied:
        service.submit_receipt(outsider, batch_id, _receipt_payload())
    assert denied.value.status == 404

    # 同一事务所的第二企业/第二账套：仅有第二企业账套授权的复核员不能越级访问第一企业批次。
    company2 = directory.create_company(docs.manager, CompanyCreate(name="FIX03 第二虚构企业"))
    book2 = AccountingService(docs.db).create_book(
        docs.manager,
        BookCreate(name="FIX03 第二账套", period="2026-10", company_id=company2["id"]),
    )
    other_identity = SimpleNamespace(
        user_id="fix03-company2-reviewer",
        display_name="fix03-company2-reviewer",
        email="fix03-company2-reviewer@example.test",
    )
    directory.register_identity(other_identity)
    directory.grant_firm_member(
        docs.manager,
        FirmMemberGrant(email=other_identity.email, role="reviewer"),
    )
    directory.grant_book_member(
        docs.manager,
        book2["id"],
        other_identity.user_id,
        BookMemberGrant(role="reviewer"),
    )
    company2_actor = Actor(other_identity.user_id, docs.manager.firm_id)
    for version in (None, 1):
        with pytest.raises(AccountingError) as denied:
            service.get_batch(company2_actor, batch_id, version=version)
        assert denied.value.status in (403, 404)
        with pytest.raises(AccountingError) as denied:
            service.get_batch_content(company2_actor, batch_id, version=version)
        assert denied.value.status in (403, 404)
    with pytest.raises(AccountingError) as denied:
        service.rebuild_batch(
            company2_actor,
            batch_id,
            ExportBatchRebuild(expected_version=1, reason="跨企业账套不应重建批次"),
        )
    assert denied.value.status in (403, 404)
    with pytest.raises(AccountingError) as denied:
        service.submit_receipt(company2_actor, batch_id, _receipt_payload())
    assert denied.value.status in (403, 404)

    # 不存在的版本对管理者同样按对象不存在拒绝。
    with pytest.raises(AccountingError) as denied:
        service.get_batch_content(docs.manager, batch_id, version=99)
    assert denied.value.status == 404
    with pytest.raises(AccountingError) as denied:
        service.get_batch(docs.manager, batch_id, version=99)
    assert denied.value.status == 404

    # 原批次不受跨主体拒绝影响，正文与历史指纹保持一致。
    assert service.get_batch_content(docs.manager, batch_id)["content"] == text
    assert _version_text(docs, batch_id) == text
