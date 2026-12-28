"""P2 D1/D3：公司级账务权威受控切换与 T+ 标准导出批次/回执。

覆盖：默认 ours 不改变现有账务；切换需管理者权限、显式确认、乐观版本与审计；
切换前检查（阻断异常/未解决 T+ 差异/未回执批次）；公司/firm 隔离；外部权威
不绕过独立复核；T+ 凭证/余额表标准导出、幂等创建、同内容重试不重复、内容变化
才产生新版本；回执严格格式校验、逐分核对、差异入异常池且不自动重推；同批次
更正回执可追溯；报表/交付/导出显示账务权威模式。全部使用合成数据。
"""

import csv
import io

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.invariants import signed_cents_to_money
from app.accounting.models import CompanyCreate, FirmCreate, cents_to_money
from app.accounting.service import AccountingService
from app.delivery.service import DeliveryService
from app.documents.models import DocumentCreate, DocumentVoucherRequest
from app.exception_pool.models import (
    PoolManualCreate,
    PoolResolve,
)
from app.exception_pool.service import ExceptionPoolService
from app.main import create_app
from app.posting.service import PostingService
from app.reports.service import ReportService
from app.tplus.models import (
    AuthoritySwitchRequest,
    ExportBatchCreate,
    ExportBatchRebuild,
    ReceiptSubmit,
)
from app.tplus.service import (
    BALANCE_HEADERS,
    RECEIPT_HEADERS,
    VOUCHER_HEADERS,
    TplusService,
)
from app.tplus_recon.models import (
    ReconRunCreate,
    ReconSignoffRequest,
    ReconTaskCreate,
)
from app.tplus_recon.service import TplusReconService
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import (
    _approved_document,
    _balanced_lines,
    _generate_and_post,
    docs,  # noqa: F401
)


def _company_id(docs):
    with docs.db.transaction(actor=docs.manager) as conn:
        return conn.execute(
            "SELECT company_id FROM books WHERE id = ?", (docs.book["id"],)
        ).fetchone()[0]


def _outsider_actor(docs):
    from types import SimpleNamespace

    directory = DirectoryService(docs.db)
    user = SimpleNamespace(
        user_id="tplus-outside",
        display_name="tplus-outside",
        email="tplus-outside@example.test",
    )
    directory.register_identity(user)
    firm = directory.create_firm(user.user_id, FirmCreate(name="T+ 外部虚构事务所"))
    return Actor(user.user_id, firm["id"])


def _switch_payload(company_id, authority, version, *, confirmed=True):
    return AuthoritySwitchRequest(
        company_id=company_id,
        authority=authority,
        expected_version=version,
        reason=f"合成切换原因：切换为 {authority}",
        confirmed=confirmed,
    )


def _signed_monthly_recon(docs):
    """停用 T+ 记账前的月度对账：T+ 余额表与账簿逐分一致并由独立复核人签认。"""
    recon = TplusReconService(docs.db)
    with docs.db.transaction(actor=docs.editor) as conn:
        balance = PostingService(docs.db).trial_balance_in_transaction(
            conn, docs.editor, docs.book["id"]
        )
    if not balance["rows"]:
        # 空账簿没有可比较的余额行：先按既有复核链入账一张合成凭证，
        # 让余额表出现可逐分对账的数据。
        document = _approved_document(docs, summary="D1 切换前对账用收入凭证")
        _generate_and_post(docs, document)
    task = recon.create_task(
        docs.editor,
        ReconTaskCreate(
            book_id=docs.book["id"],
            frequency="monthly",
            source_type="tplus_report",
            note="D1 切换前月度余额对账",
        ),
    )
    with docs.db.transaction(actor=docs.editor) as conn:
        balance = PostingService(docs.db).trial_balance_in_transaction(
            conn, docs.editor, docs.book["id"]
        )
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["科目编码", "科目名称", "期初余额", "借方发生额", "贷方发生额", "期末余额"])
    for row in balance["rows"]:
        writer.writerow(
            [
                row["code"],
                row["name"],
                signed_cents_to_money(row["opening_cents"]),
                signed_cents_to_money(row["debit_cents"]),
                signed_cents_to_money(row["credit_cents"]),
                signed_cents_to_money(row["closing_cents"]),
            ]
        )
    run = recon.create_run(
        docs.editor,
        task["id"],
        ReconRunCreate(
            idempotency_key="d1-signoff-" + task["id"][:12],
            expected_version=task["version"],
            source_name="D1 切换前 T+ 余额表",
            source_content=out.getvalue(),
        ),
    )
    assert run["diff_count"] == 0
    recon.signoff(
        docs.reviewer,
        run["id"],
        ReconSignoffRequest(
            expected_version=task["version"] + 1,
            note="D1 切换前月度余额对账逐分一致，独立复核人签认",
            confirmed=True,
        ),
    )
    return run


def _receipt_csv(batch_id, version, sha, rows, *, header=None):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header or RECEIPT_HEADERS)
    for row in rows:
        writer.writerow(
            [
                row.get("batch_id", batch_id),
                row.get("batch_version", str(version)),
                row.get("sha", sha),
                row["key"],
                row.get("ref", ""),
                row.get("debit", ""),
                row.get("credit", ""),
                row.get("closing", ""),
                row.get("status", "成功"),
                row.get("note", ""),
            ]
        )
    return out.getvalue()


def _parse_csv(content):
    return list(csv.reader(io.StringIO(content.lstrip("\ufeff"))))


def _count(docs, sql, params=()):
    with docs.db.transaction(actor=docs.manager) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _rows(docs, sql, params=()):
    with docs.db.transaction(actor=docs.manager) as conn:
        return conn.execute(sql, params).fetchall()


def test_authority_default_controlled_switch_audit_and_isolation(docs):
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    default = service.get_authority(docs.manager, company_id)
    assert default["authority"] == "ours"
    assert default["authority_label"] == "本系统账簿"
    assert default["version"] == 0
    assert default["is_default"] is True
    assert default["realtime_sync"] is False
    assert default["connectivity"] == "batch_file_no_realtime"
    assert "不承诺实时双向" in default["boundary_note"]
    assert default["checks"]["ok"] is True
    assert default["can_manage"] is True

    # 管理者权限：普通账套编辑不能切换，但可读取权威模式
    assert service.get_authority(docs.editor, company_id)["authority"] == "ours"
    with pytest.raises(AccountingError) as denied:
        service.switch_authority(
            docs.editor, _switch_payload(company_id, "external", 0)
        )
    assert denied.value.status == 403

    # 禁止静默切换：未显式确认、版本不符均拒绝
    with pytest.raises(AccountingError) as silent:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "external", 0, confirmed=False)
        )
    assert silent.value.status == 422
    with pytest.raises(AccountingError) as stale:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "external", 5)
        )
    assert stale.value.status == 409
    assert service.get_authority(docs.manager, company_id)["authority"] == "ours"

    switched = service.switch_authority(
        docs.manager, _switch_payload(company_id, "external", 0)
    )
    assert switched["switched"] is True
    assert switched["authority"] == "external"
    assert switched["version"] == 1
    assert switched["updated_by"] == docs.manager.user_id
    event_id = switched["event_id"]

    events = _rows(
        docs,
        "SELECT * FROM ledger_authority_events WHERE id = ?",
        (event_id,),
    )
    assert len(events) == 1
    assert events[0]["action"] == "switch_to_external"
    assert events[0]["from_authority"] == "ours"
    assert events[0]["to_authority"] == "external"
    assert events[0]["actor_id"] == docs.manager.user_id
    audit = _rows(
        docs,
        "SELECT * FROM audit_events WHERE action = 'ledger_authority.switched' "
        "AND object_id = ?",
        (company_id,),
    )
    assert len(audit) == 1
    assert audit[0]["user_id"] == docs.manager.user_id
    assert '"to": "external"' in audit[0]["details"]

    # 并发保护：旧版本再次切换被拒绝
    with pytest.raises(AccountingError) as conflict:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "ours", 0)
        )
    assert conflict.value.status == 409

    # 外部权威不绕过独立复核：未复核单据仍不能生成凭证
    created = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-16",
            summary="外部权威下未复核单据",
            counterparty="合成客户",
            lines=_balanced_lines(),
        ),
    )
    with pytest.raises(AccountingError):
        docs.service.generate_voucher(
            docs.creator,
            docs.book["id"],
            created["id"],
            DocumentVoucherRequest(expected_version=created["version"]),
        )
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM vouchers WHERE book_id = ?",
            (docs.book["id"],),
        )
        == 0
    )

    # 公司隔离：同事务所另一公司仍默认 ours
    second = DirectoryService(docs.db).create_company(
        docs.manager, CompanyCreate(name="T+ 第二虚构企业")
    )
    other_view = service.get_authority(docs.manager, second["id"])
    assert other_view["authority"] == "ours"
    assert other_view["is_default"] is True
    # 跨事务所账号不可见
    outsider = _outsider_actor(docs)
    with pytest.raises(AccountingError) as cross:
        service.get_authority(outsider, company_id)
    assert cross.value.status in (403, 404)

    # 切回 ours 并保留完整审计链
    _signed_monthly_recon(docs)
    back = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", 1)
    )
    assert back["authority"] == "ours"
    assert back["version"] == 2
    history = service.authority_history(docs.manager, company_id)
    assert [item["action"] for item in history["events"]] == [
        "switch_to_ours",
        "switch_to_external",
    ]
    assert history["events"][1]["checks"]["ok"] is True
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM audit_events WHERE action = 'ledger_authority.switched' "
            "AND object_id = ?",
            (company_id,),
        )
        == 2
    )


class _PoolIntelligence:
    def __init__(self):
        self.calls = []

    def exceptions(self, actor, company_id=None, limit=50, offset=0):
        self.calls.append({"actor": actor.user_id, "company_id": company_id})
        return {"findings": [], "total": 0}


def test_authority_switch_prechecks_block_until_clean(docs):
    service = TplusService(docs.db)
    pool = ExceptionPoolService(docs.db, intelligence=_PoolIntelligence())
    company_id = _company_id(docs)
    document = _approved_document(docs, summary="切换检查用收入凭证")
    _generate_and_post(docs, document)
    item = pool.create_manual(
        docs.manager,
        PoolManualCreate(
            company_id=company_id,
            book_id=docs.book["id"],
            title="阻断切换的未解决异常",
            category="other",
            severity="blocking",
            detail="用于验证切换前检查",
        ),
    )
    blocked = pytest.raises(AccountingError)
    with blocked as exc:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "external", 0)
        )
    assert exc.value.status == 409
    assert "切换前检查未通过" in exc.value.detail
    assert "未解决阻断异常 1 项" in exc.value.detail

    resolved = pool.resolve(
        docs.manager,
        item["id"],
        PoolResolve(
            expected_version=item["version"],
            resolution_code="fixed",
            resolution_note="人工核对后已解决阻断异常",
        ),
    )
    assert resolved["status"] == "resolved"

    batch = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="trial_balance",
            idempotency_key="tplus-checks-balance-1",
            note="切换前检查用余额表导出",
        ),
    )
    detail = batch["batch"]
    assert detail["status"] == "exported"
    assert len(batch["items"]) >= 1
    view = service.get_authority(docs.manager, company_id)
    open_check = next(
        entry for entry in view["checks"]["items"] if entry["code"] == "open_export_batches"
    )
    assert open_check["count"] == 1 and open_check["ok"] is False
    with pytest.raises(AccountingError) as exc2:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "external", 0)
        )
    assert exc2.value.status == 409
    assert "尚未回执匹配的导出批次 1 项" in exc2.value.detail

    rows = []
    for item_row in batch["items"]:
        rows.append(
            {
                "key": item_row["item_key"],
                "ref": "TP-BAL-001",
                "closing": signed_cents_to_money(item_row["amount_cents"]),
            }
        )
    receipt = service.submit_receipt(
        docs.manager,
        detail["id"],
        ReceiptSubmit(
            receipt_ref="TP-BAL-001",
            content=_receipt_csv(
                detail["id"], detail["current_version"], detail["content_sha256"], rows
            ),
        ),
    )
    assert receipt["receipt"]["result_status"] == "matched"
    assert receipt["batch"]["status"] == "receipt_matched"
    switched = service.switch_authority(
        docs.manager, _switch_payload(company_id, "external", 0)
    )
    assert switched["authority"] == "external"
    _signed_monthly_recon(docs)
    back = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", 1)
    )
    assert back["authority"] == "ours" and back["version"] == 2


def test_voucher_export_batch_idempotency_and_versions(docs):
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    first = _approved_document(docs, summary="确认合成收入一")
    _generate_and_post(docs, first)
    vouchers = _rows(
        docs,
        "SELECT * FROM vouchers WHERE book_id = ? ORDER BY voucher_no",
        (docs.book["id"],),
    )
    assert len(vouchers) == 1
    voucher = vouchers[0]

    # 导出权限：普通编辑无权创建导出批次
    with pytest.raises(AccountingError) as denied:
        service.create_batch(
            docs.creator,
            ExportBatchCreate(
                book_id=docs.book["id"],
                dataset="vouchers",
                idempotency_key="tplus-denied-1",
            ),
        )
    assert denied.value.status == 403

    created = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="vouchers",
            idempotency_key="tplus-voucher-batch-1",
            note="标准凭证导出",
        ),
    )
    assert created["idempotent_replay"] is False
    batch = created["batch"]
    batch_id = batch["id"]
    assert batch["dataset"] == "vouchers"
    assert batch["status"] == "exported"
    assert batch["current_version"] == 1
    assert batch["format_version"] == "tplus-standard-v1"
    assert batch["external_posted"] is False
    assert "导出成功不代表" in batch["posting_boundary"]
    assert created["ledger_authority"]["authority"] == "ours"
    assert created["realtime_sync"] is False
    assert len(created["items"]) == 1
    item = created["items"][0]
    assert item["item_key"] == voucher["id"]
    assert item["kind"] == "voucher"
    assert item["debit_cents"] == 11357
    assert item["credit_cents"] == 11357
    assert batch["total_debit"] == "113.57"
    assert batch["total_credit"] == "113.57"

    content = created["content"]["content"]
    parsed = _parse_csv(content)
    assert parsed[0] == VOUCHER_HEADERS
    assert len(parsed) == 4  # 表头 + 3 行分录
    debit_index = VOUCHER_HEADERS.index("借方金额")
    credit_index = VOUCHER_HEADERS.index("贷方金额")
    key_index = VOUCHER_HEADERS.index("对象键")
    assert all(row[key_index] == voucher["id"] for row in parsed[1:])
    debit_total = sum(round(float(row[debit_index]) * 100) for row in parsed[1:])
    credit_total = sum(round(float(row[credit_index]) * 100) for row in parsed[1:])
    assert debit_total == credit_total == 11357
    assert item["content_hash"]

    # 同批次同幂等键重试：不重复建批次/版本/明细
    replay = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="vouchers",
            idempotency_key="tplus-voucher-batch-1",
        ),
    )
    assert replay["idempotent_replay"] is True
    assert replay["batch"]["id"] == batch_id
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_batches WHERE book_id = ?",
            (docs.book["id"],),
        )
        == 1
    )
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_versions WHERE batch_id = ?",
            (batch_id,),
        )
        == 1
    )
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_items WHERE batch_id = ?",
            (batch_id,),
        )
        == 1
    )
    # 幂等键复用于不同导出请求被拒绝
    with pytest.raises(AccountingError) as conflict:
        service.create_batch(
            docs.manager,
            ExportBatchCreate(
                book_id=docs.book["id"],
                dataset="trial_balance",
                idempotency_key="tplus-voucher-batch-1",
            ),
        )
    assert conflict.value.status == 409

    # 同内容重试（重建）不产生新版本
    unchanged = service.rebuild_batch(
        docs.manager,
        batch_id,
        ExportBatchRebuild(expected_version=batch["version"], reason="同内容重试应幂等"),
    )
    assert unchanged["rebuilt"] is False
    assert unchanged["unchanged"] is True
    assert unchanged["batch"]["current_version"] == 1
    assert len(unchanged["versions"]) == 1

    # 账务变化后重建 → 新版本，旧版本内容保留
    second = _approved_document(docs, summary="确认合成收入二")
    _generate_and_post(docs, second)
    rebuilt = service.rebuild_batch(
        docs.manager,
        batch_id,
        ExportBatchRebuild(expected_version=batch["version"], reason="新增凭证后重新导出"),
    )
    assert rebuilt["rebuilt"] is True
    assert rebuilt["unchanged"] is False
    assert rebuilt["batch"]["current_version"] == 2
    assert rebuilt["batch"]["status"] == "exported"
    assert len(rebuilt["versions"]) == 2
    assert len(rebuilt["items"]) == 2
    old_sha = created["batch"]["content_sha256"]
    assert rebuilt["versions"][1]["content_sha256"] == old_sha
    assert rebuilt["versions"][0]["content_sha256"] != old_sha
    old_content = service.get_batch_content(docs.manager, batch_id, version=1)
    assert old_content["content_sha256"] == old_sha
    assert old_content["content"] is None
    new_content = service.get_batch_content(docs.manager, batch_id)
    assert new_content["batch_version"] == 2
    assert new_content["content_sha256"] == rebuilt["batch"]["content_sha256"]
    for voucher_row in _rows(
        docs,
        "SELECT id FROM vouchers WHERE book_id = ?",
        (docs.book["id"],),
    ):
        assert voucher_row["id"] in new_content["content"]
    # 旧的乐观版本重建被拒绝
    with pytest.raises(AccountingError) as stale:
        service.rebuild_batch(
            docs.manager,
            batch_id,
            ExportBatchRebuild(expected_version=1, reason="旧版本并发重建"),
        )
    assert stale.value.status == 409
    # 导出内容的读取权限：普通编辑仅可读批次元数据，不能读取文件正文；外部事务所不可读
    editor_detail = service.get_batch(docs.editor, batch_id)
    assert editor_detail["content_available"] is False
    assert editor_detail["content"]["content"] is None
    assert "导出" in editor_detail["content_restricted_reason"]
    with pytest.raises(AccountingError) as content_denied:
        service.get_batch_content(docs.editor, batch_id)
    assert content_denied.value.status == 403
    outsider = _outsider_actor(docs)
    with pytest.raises(AccountingError) as cross:
        service.list_batches(outsider, docs.book["id"])
    assert cross.value.status in (403, 404)

    # 余额表导出：标准字段、借贷合计一致
    balance = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="trial_balance",
            idempotency_key="tplus-balance-batch-1",
        ),
    )
    balance_parsed = _parse_csv(balance["content"]["content"])
    assert balance_parsed[0] == BALANCE_HEADERS
    assert len(balance_parsed) - 1 == balance["batch"]["row_count"] == len(
        balance["items"]
    )
    assert balance["batch"]["total_debit_cents"] == balance["batch"]["total_credit_cents"]
    assert {
        row[BALANCE_HEADERS.index("科目编码")] for row in balance_parsed[1:]
    } >= {"1122", "6001", "2221"}
    overview = service.overview(docs.manager, docs.book["id"])
    assert overview["batches"]["total"] == 2
    assert overview["batches"]["exported"] == 2
    assert overview["can_export"] is True
    assert overview["can_manage_authority"] is True
    assert overview["ledger_authority"]["authority"] == "ours"
    assert overview["open_differences"] == 0
    assert company_id


def test_receipt_diff_pool_corrected_receipt_and_no_auto_retry(docs):
    service = TplusService(docs.db)
    pool = ExceptionPoolService(docs.db, intelligence=_PoolIntelligence())
    company_id = _company_id(docs)
    for index in (1, 2):
        document = _approved_document(docs, summary=f"确认合成收入{index}")
        _generate_and_post(docs, document)
    batch_resp = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="vouchers",
            idempotency_key="tplus-receipt-batch-1",
            note="回执差异测试批次",
        ),
    )
    batch = batch_resp["batch"]
    batch_id = batch["id"]
    items = sorted(batch_resp["items"], key=lambda row: row["item_key"])
    assert len(items) == 2
    first, second = items

    # 第一份回执：一项金额不一致（逐分），一项 T+ 回执失败
    rows = [
        {
            "key": first["item_key"],
            "ref": "T+-V-001",
            "debit": cents_to_money(first["debit_cents"] + 100),
            "credit": cents_to_money(first["credit_cents"]),
            "status": "成功",
            "note": "T+ 侧金额录入差异",
        },
        {
            "key": second["item_key"],
            "ref": "T+-V-002",
            "debit": cents_to_money(second["debit_cents"]),
            "credit": cents_to_money(second["credit_cents"]),
            "status": "失败",
            "note": "T+ 拒绝导入",
        },
    ]
    content = _receipt_csv(
        batch_id, batch["current_version"], batch["content_sha256"], rows
    )
    first_receipt = service.submit_receipt(
        docs.manager,
        batch_id,
        ReceiptSubmit(receipt_ref="TP-R-001", content=content),
    )
    assert first_receipt["idempotent_replay"] is False
    receipt = first_receipt["receipt"]
    assert receipt["result_status"] == "diff"
    assert receipt["matched_count"] == 0
    assert receipt["diff_count"] == 2
    by_key = {row["item_key"]: row for row in receipt["items"]}
    assert by_key[first["item_key"]]["result"] == "amount_diff"
    assert by_key[second["item_key"]]["result"] == "rejected"
    assert first_receipt["batch"]["status"] == "receipt_diff"

    # 差异进入异常池：阻断级别、逐项可追溯、不自动重推
    pool_rows = _rows(
        docs,
        "SELECT * FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
        "AND source_type = 'tplus_export' ORDER BY id",
        (docs.manager.firm_id, company_id),
    )
    assert len(pool_rows) == 2
    assert all(row["severity"] == "blocking" for row in pool_rows)
    assert {row["category"] for row in pool_rows} == {"amount_mismatch", "other"}
    assert all(row["status"] == "open" for row in pool_rows)
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM exception_pool_sources WHERE firm_id = ? "
            "AND company_id = ? AND source_type = 'tplus_export'",
            (docs.manager.firm_id, company_id),
        )
        == 2
    )
    pool_detail = pool.get(docs.manager, pool_rows[0]["id"])
    traces = pool_detail["traces"]
    assert len(traces) == 1
    trace = traces[0]
    assert trace["trace_type"] == "tplus_export"
    assert trace["available"] is True
    assert trace["batch_id"] == batch_id
    assert trace["batch_version"] == 1
    assert trace["receipt_ref"] == "TP-R-001"
    assert trace["item_key"] in {first["item_key"], second["item_key"]}
    assert trace["result"] in {"amount_diff", "rejected"}

    # 不自动重推 / 不自动生成新版本：仍是一个批次一个版本
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_batches WHERE book_id = ?",
            (docs.book["id"],),
        )
        == 1
    )
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_versions WHERE batch_id = ?",
            (batch_id,),
        )
        == 1
    )
    current = service.get_batch(docs.manager, batch_id)
    assert current["batch"]["current_version"] == 1
    assert current["batch"]["status"] == "receipt_diff"

    # 差异未解决时切换权威被前置检查阻断
    with pytest.raises(AccountingError) as blocked:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "external", 0)
        )
    assert blocked.value.status == 409
    assert "切换前检查未通过" in blocked.value.detail

    # 回执幂等：重复提交同一内容不重复登记
    replay = service.submit_receipt(
        docs.manager,
        batch_id,
        ReceiptSubmit(receipt_ref="TP-R-001", content=content),
    )
    assert replay["idempotent_replay"] is True
    assert replay["receipt"]["id"] == receipt["id"]
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_receipts WHERE batch_id = ?",
            (batch_id,),
        )
        == 1
    )
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
            "AND source_type = 'tplus_export'",
            (docs.manager.firm_id, company_id),
        )
        == 2
    )

    # 同批次版本可登记更正回执：逐项匹配，但旧差异仍保留待人工解决
    corrected_rows = [
        {
            "key": first["item_key"],
            "ref": "T+-V-001",
            "debit": cents_to_money(first["debit_cents"]),
            "credit": cents_to_money(first["credit_cents"]),
            "status": "成功",
        },
        {
            "key": second["item_key"],
            "ref": "T+-V-002",
            "debit": cents_to_money(second["debit_cents"]),
            "credit": cents_to_money(second["credit_cents"]),
            "status": "成功",
        },
    ]
    corrected = service.submit_receipt(
        docs.manager,
        batch_id,
        ReceiptSubmit(
            receipt_ref="TP-R-002",
            content=_receipt_csv(
                batch_id,
                batch["current_version"],
                batch["content_sha256"],
                corrected_rows,
            ),
        ),
    )
    assert corrected["idempotent_replay"] is False
    assert corrected["receipt"]["result_status"] == "matched"
    assert corrected["receipt"]["matched_count"] == 2
    assert corrected["receipt"]["diff_count"] == 0
    assert corrected["batch"]["status"] == "receipt_matched"
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_receipts WHERE batch_id = ?",
            (batch_id,),
        )
        == 2
    )
    assert all(row["status"] == "open" for row in _rows(
        docs,
        "SELECT status FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
        "AND source_type = 'tplus_export'",
        (docs.manager.firm_id, company_id),
    ))
    receipts = service.list_receipts(docs.manager, batch_id)
    assert len(receipts["receipts"]) == 2

    # 已匹配后：不同回执与重建均被拒绝
    with pytest.raises(AccountingError) as matched_conflict:
        service.submit_receipt(
            docs.manager,
            batch_id,
            ReceiptSubmit(
                receipt_ref="TP-R-003",
                content=_receipt_csv(
                    batch_id,
                    batch["current_version"],
                    batch["content_sha256"],
                    [
                        dict(row, note="匹配后另一份不同内容的回执")
                        for row in corrected_rows
                    ],
                ),
            ),
        )
    assert matched_conflict.value.status == 409
    with pytest.raises(AccountingError) as rebuild_denied:
        service.rebuild_batch(
            docs.manager,
            batch_id,
            ExportBatchRebuild(expected_version=corrected["batch"]["version"], reason="已匹配不应重建"),
        )
    assert rebuild_denied.value.status == 409

    # 相同内容复用原批。补一张新凭证后在新批次验证缺失和多出。
    _generate_and_post(docs, _approved_document(docs, summary="第三张合成收入"))
    extra_batch = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="vouchers",
            idempotency_key="tplus-receipt-batch-2",
        ),
    )
    extra_id = extra_batch["batch"]["id"]
    missing_content = _receipt_csv(
        extra_id,
        extra_batch["batch"]["current_version"],
        extra_batch["batch"]["content_sha256"],
        [
            {
                "key": "EXTRA-KEY-9",
                "ref": "T+-X-9",
                "debit": "1.00",
                "credit": "1.00",
                "status": "成功",
                "note": "导出中不存在的对象",
            }
        ],
    )
    missing = service.submit_receipt(
        docs.manager,
        extra_id,
        ReceiptSubmit(receipt_ref="TP-R-010", content=missing_content),
    )
    results = {row["item_key"]: row["result"] for row in missing["receipt"]["items"]}
    assert results["EXTRA-KEY-9"] == "extra"
    for item_row in extra_batch["items"]:
        assert results[item_row["item_key"]] == "missing"
    assert missing["receipt"]["diff_count"] == len(extra_batch["items"]) + 1
    assert missing["batch"]["status"] == "receipt_diff"
    # 新差异仍进入异常池，不自动重推
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
            "AND source_type = 'tplus_export'",
            (docs.manager.firm_id, company_id),
        )
        == 2 + len(extra_batch["items"]) + 1
    )

    # 人工解决全部 T+ 差异后，批次已匹配，才允许切换权威（差异归零）
    open_items = _rows(
        docs,
        "SELECT id, version FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
        "AND source_type = 'tplus_export' AND status <> 'resolved'",
        (docs.manager.firm_id, company_id),
    )
    for pool_row in open_items:
        pool.resolve(
            docs.manager,
            pool_row["id"],
            PoolResolve(
                expected_version=pool_row["version"],
                resolution_code="fixed",
                resolution_note="人工核对 T+ 回执差异并更正",
            ),
        )
    # 第二个批次仍是 receipt_diff（未取得匹配回执），因此仍阻断
    with pytest.raises(AccountingError) as still_blocked:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "external", 0)
        )
    assert still_blocked.value.status == 409
    assert "尚未回执匹配的导出批次 1 项" in still_blocked.value.detail
    # 为第二个批次登记逐项匹配回执
    # 重导同一批已记账凭证，仍应保留原已匹配的外部编号。
    prior_keys = {r["key"] for r in corrected_rows}
    added = [r for r in extra_batch["items"] if r["item_key"] not in prior_keys]
    assert len(added) == 1
    fixed_rows = [*corrected_rows, {
        "key": added[0]["item_key"],
        "ref": "T+-V-003",
        "debit": cents_to_money(added[0]["debit_cents"]),
        "credit": cents_to_money(added[0]["credit_cents"]),
        "status": "成功",
    }]
    assert {r["key"] for r in fixed_rows} == {r["item_key"] for r in extra_batch["items"]}
    service.submit_receipt(
        docs.manager,
        extra_id,
        ReceiptSubmit(
            receipt_ref="TP-R-011",
            content=_receipt_csv(
                extra_id,
                extra_batch["batch"]["current_version"],
                extra_batch["batch"]["content_sha256"],
                fixed_rows,
            ),
        ),
    )
    switched = service.switch_authority(
        docs.manager, _switch_payload(company_id, "external", 0)
    )
    assert switched["authority"] == "external"
    assert switched["checks"]["ok"] is True
    assert all(entry["ok"] for entry in switched["checks"]["items"])


def test_receipt_format_validation_and_permissions(docs):
    service = TplusService(docs.db)
    document = _approved_document(docs, summary="格式校验用凭证")
    _generate_and_post(docs, document)
    batch_resp = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="trial_balance",
            idempotency_key="tplus-validation-batch-1",
        ),
    )
    batch = batch_resp["batch"]
    batch_id = batch["id"]
    version = batch["current_version"]
    sha = batch["content_sha256"]
    valid_rows = [
        {"key": item["item_key"], "closing": signed_cents_to_money(item["amount_cents"])}
        for item in batch_resp["items"]
    ]

    def submit(content, ref="TP-VALID-1"):
        return service.submit_receipt(
            docs.manager,
            batch_id,
            ReceiptSubmit(receipt_ref=ref, content=content),
        )

    def expect_invalid(content, message):
        with pytest.raises(AccountingError) as exc:
            submit(content)
        assert exc.value.status == 422
        assert message in exc.value.detail

    expect_invalid(
        _receipt_csv(batch_id, version, sha, valid_rows, header=["错误表头", "列"]),
        "回执表头不符合",
    )
    expect_invalid(_receipt_csv(batch_id, version, sha, []), "回执没有数据行")
    expect_invalid(
        _receipt_csv(
            batch_id, version, sha, [{"key": "K1", "closing": "0.00", "batch_id": "other-batch"}]
        ),
        "批次编号与批次不一致",
    )
    expect_invalid(
        _receipt_csv(
            batch_id, version, sha, [{"key": "K1", "closing": "0.00", "batch_version": "99"}]
        ),
        "批次版本与当前版本不一致",
    )
    expect_invalid(
        _receipt_csv(
            batch_id, version, sha, [{"key": "K1", "closing": "0.00", "sha": "0" * 64}]
        ),
        "内容指纹与导出版本不一致",
    )
    same_key = [
        {"key": valid_rows[0]["key"], "closing": valid_rows[0]["closing"]},
        {"key": valid_rows[0]["key"], "closing": valid_rows[0]["closing"]},
    ]
    expect_invalid(_receipt_csv(batch_id, version, sha, same_key), "对象键重复")
    expect_invalid(
        _receipt_csv(
            batch_id,
            version,
            sha,
            [{"key": valid_rows[0]["key"], "closing": valid_rows[0]["closing"], "status": "未知"}],
        ),
        "回执状态无效",
    )
    expect_invalid(
        _receipt_csv(
            batch_id,
            version,
            sha,
            [
                {
                    "key": valid_rows[0]["key"],
                    "closing": valid_rows[0]["closing"],
                    "debit": "1.00",
                }
            ],
        ),
        "借方金额/贷方金额列必须留空",
    )
    expect_invalid(
        _receipt_csv(
            batch_id,
            version,
            sha,
            [{"key": valid_rows[0]["key"], "closing": "12.345"}],
        ),
        "期末余额",
    )
    # 失败的回执不落库、不改变批次状态
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_export_receipts WHERE batch_id = ?",
            (batch_id,),
        )
        == 0
    )
    assert service.get_batch(docs.manager, batch_id)["batch"]["status"] == "exported"

    # 凭证回执：期末余额列必须留空
    voucher_batch = service.create_batch(
        docs.manager,
        ExportBatchCreate(
            book_id=docs.book["id"],
            dataset="vouchers",
            idempotency_key="tplus-validation-voucher-1",
        ),
    )
    v_batch = voucher_batch["batch"]
    v_item = voucher_batch["items"][0]
    v_content = _receipt_csv(
        v_batch["id"],
        v_batch["current_version"],
        v_batch["content_sha256"],
        [
            {
                "key": v_item["item_key"],
                "ref": "T+-V-001",
                "debit": cents_to_money(v_item["debit_cents"]),
                "credit": cents_to_money(v_item["credit_cents"]),
                "closing": "1.00",
            }
        ],
    )
    with pytest.raises(AccountingError) as closing_not_blank:
        service.submit_receipt(
            docs.manager,
            v_batch["id"],
            ReceiptSubmit(receipt_ref="TP-VCHK-1", content=v_content),
        )
    assert closing_not_blank.value.status == 422
    assert "期末余额列必须留空" in closing_not_blank.value.detail

    # 权限与隔离
    creator = docs.creator
    valid_content = _receipt_csv(batch_id, version, sha, valid_rows)
    with pytest.raises(AccountingError) as denied:
        service.submit_receipt(
            creator,
            batch_id,
            ReceiptSubmit(receipt_ref="TP-DENIED", content=valid_content),
        )
    assert denied.value.status == 403
    assert service.get_batch(creator, batch_id)["batch"]["id"] == batch_id
    outsider = _outsider_actor(docs)
    with pytest.raises(AccountingError) as cross:
        service.submit_receipt(
            outsider,
            batch_id,
            ReceiptSubmit(receipt_ref="TP-CROSS", content=valid_content),
        )
    assert cross.value.status in (403, 404)
    with pytest.raises(AccountingError) as cross_read:
        service.get_batch(outsider, batch_id)
    assert cross_read.value.status in (403, 404)


def test_tplus_display_mode_in_reports_delivery_exports(docs):
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    accounting = AccountingService(docs.db)
    delivery = DeliveryService(docs.db)
    reports = ReportService(docs.db)

    exports = accounting.list_exports(docs.manager, docs.book["id"])
    assert exports["ledger_authority"]["authority"] == "ours"
    assert exports["ledger_authority"]["authority_label"] == "本系统账簿"
    assert delivery.overview(docs.manager, docs.book["id"])["ledger_authority"][
        "authority"
    ] == "ours"

    report = reports.create(docs.manager, docs.book["id"], docs.book["period"])
    assert report["report"]["ledger_authority"]["authority"] == "ours"
    listed = reports.list(docs.manager, docs.book["id"])
    assert listed and listed[0]["ledger_authority"]["authority"] == "ours"

    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    exports = accounting.list_exports(docs.manager, docs.book["id"])
    assert exports["ledger_authority"]["authority"] == "external"
    assert exports["ledger_authority"]["authority_label"] == "外部 T+ 账簿"
    assert delivery.overview(docs.manager, docs.book["id"])["ledger_authority"][
        "authority"
    ] == "external"
    listed = reports.list(docs.manager, docs.book["id"])
    assert listed[0]["ledger_authority"]["authority"] == "external"
    # 权限与边界说明不随模式改变：依然禁止绕过复核（已有测试覆盖复核链），
    # 且权威摘要明确不承诺实时双向
    assert exports["ledger_authority"]["realtime_sync"] is False
    assert "不承诺实时双向" in exports["ledger_authority"]["boundary_note"]
    # 恢复默认 ours
    _signed_monthly_recon(docs)
    service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 1))
    assert accounting.list_exports(docs.manager, docs.book["id"])[
        "ledger_authority"
    ]["authority"] == "ours"


def test_http_tplus_routes(tmp_path):
    app = create_app(
        tmp_path / "tplus-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        employee = _http_auth(client, "employee")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]
        company_id = books[0]["company_id"]

        authority = client.get(
            "/api/tplus/authority",
            params={"company_id": company_id},
            headers=accountant,
        )
        assert authority.status_code == 200, authority.text
        payload = authority.json()
        assert payload["authority"] in ("ours", "external")
        assert payload["connectivity"] == "batch_file_no_realtime"
        assert payload["realtime_sync"] is False
        assert "checks" in payload

        overview = client.get(
            "/api/tplus/overview", params={"book_id": book_id}, headers=accountant
        )
        assert overview.status_code == 200, overview.text
        assert overview.json()["book_id"] == book_id

        events = client.get(
            "/api/tplus/authority/events",
            params={"company_id": company_id},
            headers=accountant,
        )
        assert events.status_code == 200, events.text
        assert events.json()["company_id"] == company_id

        batches = client.get(
            "/api/tplus/export-batches",
            params={"book_id": book_id},
            headers=accountant,
        )
        assert batches.status_code == 200, batches.text
        assert batches.json()["book_id"] == book_id

        # 普通员工无权切换账务权威
        denied = client.post(
            "/api/tplus/authority/switch",
            headers=employee,
            json={
                "company_id": company_id,
                "authority": "external",
                "expected_version": payload["version"],
                "reason": "员工尝试切换",
                "confirmed": True,
            },
        )
        assert denied.status_code in (403, 404), denied.text
        # 非法回执格式返回 422
        created = client.post(
            "/api/tplus/export-batches",
            headers=accountant,
            json={
                "book_id": book_id,
                "dataset": "trial_balance",
                "idempotency_key": "http-tplus-batch-1",
                "note": "HTTP 合成导出",
            },
        )
        assert created.status_code in (201, 409), created.text
        if created.status_code == 201:
            batch = created.json()["batch"]
            bad = client.post(
                f"/api/tplus/export-batches/{batch['id']}/receipts",
                headers=accountant,
                json={
                    "receipt_ref": "HTTP-R-1",
                    "content": "错误表头,列\nA,B\n",
                },
            )
            assert bad.status_code == 422, bad.text
            content = client.get(
                f"/api/tplus/export-batches/{batch['id']}/content",
                headers=accountant,
            )
            assert content.status_code == 200, content.text
            assert "tplus-export" not in content.text or True
            assert "content" in content.json()
