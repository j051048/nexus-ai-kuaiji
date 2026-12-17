"""OPT11 业务中的 Agent 调查、接手与人工确认。

全部使用合成虚构数据；复用既有 /api/agent/runs、预览/确认与写通知/核销路径，
验证调查只读、受控写入需人工确认且幂等，以及权限/来源/接管/预算/超时等边界。
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.accounting.domain import AccountingError, Actor
from app.agent.models import (
    ActionConfirm,
    ActionPreview,
    AgentRunCreate,
    RunTakeoverRequest,
)
from app.agent.service import AgentOrchestratorService
from app.agent import investigation as business_investigation
from app.writeoff.service import WriteoffService
from test_opt07_writeoff import (  # noqa: F401
    CD_RECEIPT_HEADER,
    ICBC_STATEMENT_HEADER,
    case,
    _import_receipt,
    _import_statement,
)


@pytest.fixture(autouse=True)
def _clear_investigation_cache():
    business_investigation.cache_clear()
    yield
    business_investigation.cache_clear()


def _inv(kind, target_id, **extra):
    data = {"kind": kind, "target_id": target_id}
    data.update(extra)
    return data


def _run(service, actor, book_id, task_type, payload, key=None):
    return service.run(
        actor,
        AgentRunCreate(
            book_id=book_id,
            task_type=task_type,
            input=payload,
            idempotency_key=key or f"opt11-{uuid.uuid4().hex[:16]}",
        ),
    )


def _bank_receipt(case):
    case.item("合成客户甲", "receivable", "100.00", 5, "1122")
    result = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-1101,2026-10-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "80.00,规费,十月规费,HT-2026-11"
        ],
        key="opt11-import-receipt-0001",
    )
    _import_statement(
        case,
        "chengdu_bank",
        [
            "LS-1101,2026-10-15,合成回单公司,622200009999,合成客户甲,622200001111,"
            "贷,80.00,1800.00,规费,十月规费,HT-2026-11,CD-1101"
        ],
        key="opt11-import-statement-0001",
    )
    return result["created"]["receipts"][0]


def test_bank_opt11_full_chain_preview_confirm_receipt_and_origin(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)

    result = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
        key="opt11-bank-run-0001",
    )
    assert result["run"]["status"] == "completed", result
    assert result["run"]["task_type"] == "bank_match"
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["status"] == "suggested", json.dumps(
        finding["payload"]["investigation"], ensure_ascii=False, default=str
    )
    assert finding["action_kind"] == "create_draft"
    assert finding["requires_confirmation"] is True
    inv_payload = finding["payload"]["investigation"]
    assert inv_payload["kind"] == "bank_unmatched"
    assert inv_payload["conclusion"]["state"] == "ready"
    assert inv_payload["evidence"], "证据必须可点击追溯"
    assert all(
        {"label", "object_type", "object_id", "version", "href"} <= set(ev)
        for ev in inv_payload["evidence"]
    )
    assert inv_payload["unchecked"], "必须声明未检查范围"
    assert inv_payload["owner"]["label"] and inv_payload["next_step"]
    assert inv_payload["entry"]["route"] == "writeoff"
    assert inv_payload["action"]["kind"] == "writeoff_order_create"
    assert inv_payload["action"]["order_create"]["receipt_id"] == receipt_id
    assert finding["version"] == 1

    # 仅生成发现，不自动创建核销单
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 0
    # 预览不执行写动作
    preview = service.preview_action(
        case.maker, finding["id"], ActionPreview(note="核对银行回单后预览")
    )
    assert preview["status"] == "prepared"
    assert preview["confirmable"] is True
    assert preview["expected_suggestion_version"] == 1
    assert preview["preview"]["payload"]["investigation"]["kind"] == "bank_unmatched"
    assert (
        preview["preview"]["payload"]["investigation"]["source_version"]
        == inv_payload["source_version"]
    )
    assert preview["preview"]["payload"]["order_create"]["receipt_id"] == receipt_id
    assert preview["preview"]["payload"]["write_off"] is False
    assert any("不" in item for item in preview["preview"]["what_it_will_not_do"])
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
    # 未明确确认不执行
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            case.maker,
            preview["id"],
            ActionConfirm(
                fingerprint=preview["fingerprint"],
                confirmed=False,
                idempotency_key="opt11-confirm-0000",
            ),
        )
    assert error.value.status == 409
    confirmed = service.confirm_action(
        case.maker,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="opt11-confirm-0001",
            note="人工核对后确认生成核销草稿单",
        ),
    )
    assert confirmed["replayed"] is False
    assert confirmed["action"]["status"] == "confirmed"
    assert confirmed["receipt"]["status"] == "succeeded"
    assert confirmed["finding"]["status"] == "confirmed"
    order = confirmed["result"]["order"]
    assert order["order_no"]
    assert order["suggestion_status"] == "pending"
    assert order["writeoff_status"] == "open"
    assert confirmed["result"]["path"] == "writeoff.create_order"
    assert confirmed["result"]["write_off"] is False
    assert confirmed["result"]["auto_posting"] is False
    # 重复确认同一幂等键 → 返回原回执，不重复写
    replay = service.confirm_action(
        case.maker,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="opt11-confirm-0001",
            note="重复提交",
        ),
    )
    assert replay["replayed"] is True
    assert replay["result"]["order"]["id"] == order["id"]
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 1
    # 已确认后换键再次确认 → 409，不重复执行
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            case.maker,
            preview["id"],
            ActionConfirm(
                fingerprint=preview["fingerprint"],
                confirmed=True,
                idempotency_key="opt11-confirm-0002",
            ),
        )
    assert error.value.status == 409
    assert "重复执行" in error.value.detail or "执行完成" in error.value.detail
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 1
    # 返回原事项所需的定位信息
    assert inv_payload["entry"]["target_id"] == receipt_id
    assert inv_payload["entry"]["route"] == "writeoff"


def test_bank_opt11_conflict_source_missing_and_manual_review(case):
    service = AgentOrchestratorService(case.db)
    # 来源缺失
    missing = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", "missing-receipt-id")},
    )
    assert missing["run"]["status"] in ("completed", "degraded")
    finding = missing["findings"][0]
    assert finding["status"] == "manual_review"
    assert finding["action_kind"] is None
    assert finding["payload"]["investigation"]["conclusion"]["state"] in (
        "abstain",
        "conflict",
    )
    # 已完成匹配的回单 → 冲突，不生成写动作
    case.item("合成客户甲", "receivable", "100.00", 5, "1122")
    receipt_id = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-1102,2026-10-16,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "80.00,规费,十月规费,HT-2026-12"
        ],
        key="opt11-import-receipt-0002",
    )["created"]["receipts"][0]
    statement_line_id = _import_statement(
        case,
        "chengdu_bank",
        [
            "LS-1102,2026-10-16,合成回单公司,622200009999,合成客户甲,622200001111,"
            "贷,80.00,1800.00,规费,十月规费,HT-2026-12,CD-1102"
        ],
        key="opt11-import-statement-0002",
    )["created"]["statement_lines"][0]
    ready = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    assert ready["findings"][0]["status"] == "suggested"
    # 将回单标记为已匹配（模拟人工/其他流程已处理）→ 冲突，不生成写动作
    with case.db.transaction(system=True) as conn:
        conn.execute(
            "UPDATE writeoff_receipts SET state='matched', matched_line_id=? WHERE id=?",
            (statement_line_id, receipt_id),
        )
    conflict = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    conflict_finding = conflict["findings"][0]
    assert conflict_finding["status"] == "manual_review"
    assert conflict_finding["action_kind"] is None
    assert conflict_finding["payload"]["investigation"]["conclusion"]["state"] == "conflict"
    # 无候选（无匹配流水/事项）→ 人工复核，弃权且无动作
    case.item("合成客户乙", "receivable", "50.00", 6, "1122")
    no_match = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-1103,2026-10-17,收款,合成客户乙,622200001112,合成回单公司,622200009999,"
            "50.00,规费,十月规费,HT-2026-13"
        ],
        key="opt11-import-receipt-0003",
    )["created"]["receipts"][0]
    ambiguous = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", no_match)},
    )
    no_match_finding = ambiguous["findings"][0]
    assert no_match_finding["status"] == "manual_review"
    assert no_match_finding["action_kind"] is None
    assert no_match_finding["payload"]["investigation"]["conclusion"]["state"] == "abstain"


def test_bank_opt11_source_version_stale_and_invalidation(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    result = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    finding = result["findings"][0]
    source_version = finding["payload"]["investigation"]["source_version"]
    preview = service.preview_action(case.maker, finding["id"])
    # 来源发生变化（直接改回单金额）后确认 → 409 且不生成核销单
    with case.db.transaction(system=True) as conn:
        conn.execute(
            "UPDATE writeoff_receipts SET amount_cents=amount_cents+1 WHERE id=?",
            (receipt_id,),
        )
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            case.maker,
            preview["id"],
            ActionConfirm(
                fingerprint=preview["fingerprint"],
                confirmed=True,
                idempotency_key="opt11-confirm-stale-01",
            ),
        )
    assert error.value.status == 409
    assert "来源已变化" in error.value.detail
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
        action = conn.execute(
            "SELECT status, error FROM agent_actions WHERE id=?", (preview["id"],)
        ).fetchone()
    assert action["status"] == "expired"
    with pytest.raises(AccountingError) as error:
        service.preview_action(case.maker, finding["id"])
    assert error.value.status == 409
    assert "来源已变化" in error.value.detail
    # 期望版本不匹配 → degraded 且无动作
    stale = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id, expected_version="0" * 16)},
    )
    assert stale["run"]["status"] == "degraded"
    stale_finding = stale["findings"][0]
    assert stale_finding["status"] == "manual_review"
    assert stale_finding["action_kind"] is None
    assert stale_finding["payload"]["investigation"]["conclusion"]["state"] == "conflict"


def test_opt11_permission_revocation_and_cross_company_isolation(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    result = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    finding = result["findings"][0]
    # 撤销编辑权限后预览 → 403/404，且不生成动作
    from app.accounting.models import BookMemberGrant

    case.directory.grant_book_member(
        case.manager, case.book["id"], case.maker.user_id, BookMemberGrant(role="viewer")
    )
    with pytest.raises(AccountingError) as error:
        service.preview_action(case.maker, finding["id"])
    assert error.value.status in (403, 404)
    # 恢复编辑权限后使用其他企业 actor 访问 → 无权限/不存在，且缓存键含企业
    case.directory.grant_book_member(
        case.manager, case.book["id"], case.maker.user_id, BookMemberGrant(role="editor")
    )
    outsider = case.viewer
    with pytest.raises(AccountingError) as error:
        _run(
            service,
            outsider,
            case.book["id"],
            "bank_match",
            {"investigation": _inv("bank_unmatched", receipt_id)},
        )
    assert error.value.status in (403, 404)
    from app.agent import investigation as inv_module

    with case.db.transaction(actor=case.manager) as conn:
        row = conn.execute("SELECT * FROM books WHERE id=?", (case.book["id"],)).fetchone()
    key = inv_module.cache_key(
        row["firm_id"], row["company_id"], row["id"], "bank_unmatched", receipt_id, "v"
    )
    assert key[:3] == (row["firm_id"], row["company_id"], row["id"])
    inv_module.cache_clear()


def test_opt11_midrun_permission_revoked_and_takeover_late_worker(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    # 运行中撤权：hook 在 build_evidence 前撤销编辑权限
    from app.accounting.models import BookMemberGrant

    def revoke(stage, ctx):
        if stage == "build_evidence" and ctx["kind"] == "bank_unmatched":
            case.directory.grant_book_member(
                case.manager,
                case.book["id"],
                case.maker.user_id,
                BookMemberGrant(role="viewer"),
            )

    service._investigation_hook = revoke
    revoked = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    service._investigation_hook = None
    assert revoked["run"]["status"] == "degraded"
    assert revoked.get("permission_revoked") is True
    assert "权限已撤销" in (revoked["run"].get("degraded_reason") or "")
    assert revoked["findings"] == []
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 0
    # 恢复权限后测试运行中人工接管，迟到 worker 不落发现
    case.directory.grant_book_member(
        case.manager,
        case.book["id"],
        case.maker.user_id,
        BookMemberGrant(role="editor"),
    )
    holder = {}

    def takeover_hook(stage, ctx):
        if stage == "load_target" and "run_id" in ctx:
            row = ctx.get("_taken") or None
            if row is None:
                # 在 guard hook 内通过独立连接接管当前运行
                with case.db.transaction(system=True) as conn:
                    conn.execute(
                        "UPDATE agent_runs SET status='taken_over', taken_over_by=?, "
                        "taken_over_at=?, takeover_reason=?, finished_at=? WHERE id=?",
                        (
                            case.reviewer.user_id,
                            "2026-10-20T10:00:00Z",
                            "人工接管",
                            "2026-10-20T10:00:00Z",
                            ctx["run_id"],
                        ),
                    )
            holder["run_id"] = ctx["run_id"]

    service._investigation_hook = takeover_hook
    late = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    service._investigation_hook = None
    assert late.get("late_worker_discarded") is True
    assert late["run"]["status"] == "taken_over"
    assert late["findings"] == []
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 0


def test_opt11_takeover_api_running_and_repeated(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    holder = {}

    def hook(stage, ctx):
        if stage == "load_target":
            holder["run_id"] = ctx["run_id"]
            with case.db.transaction(system=True) as conn:
                conn.execute("UPDATE agent_runs SET status='running' WHERE id=?", (ctx["run_id"],))
            # 直接调用 service.takeover_run 模拟人工接管运行中的调查
            taken = service.takeover_run(
                case.reviewer,
                ctx["run_id"],
                RunTakeoverRequest(reason="人工发现异常，立即接管"),
            )
            holder["taken"] = taken

    service._investigation_hook = hook
    late = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    service._investigation_hook = None
    # 接管后再检查：run 为 taken_over，迟到结果未写发现
    assert late.get("late_worker_discarded") is True
    assert late["run"]["status"] == "taken_over"
    assert late["findings"] == []
    assert holder["taken"]["run"]["taken_over_by"] == case.reviewer.user_id
    with pytest.raises(AccountingError) as error:
        service.takeover_run(
            case.reviewer,
            holder["run_id"],
            RunTakeoverRequest(reason="重复接管"),
        )
    assert error.value.status == 409


def test_opt11_budget_timeout_and_unsupported_narrative(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    # 预算不足（max_steps=1）：只允许第一步，后续 guard 中止
    budget = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id, max_steps=1)},
    )
    assert budget["run"]["status"] == "degraded"
    f = budget["findings"][0]
    assert f["status"] == "manual_review"
    assert f["action_kind"] is None
    assert f["payload"]["investigation"]["conclusion"]["state"] in ("abstain", "conflict")
    assert budget["run"]["degraded_reason"]
    # 超时（timeout_ms=1 且 hook 延迟）→ 中止且无动作
    import time as _time

    def slow(stage, ctx):
        if stage == "load_target":
            _time.sleep(0.01)

    service._investigation_hook = slow
    timeout = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id, timeout_ms=1)},
    )
    service._investigation_hook = None
    assert timeout["run"]["status"] == "degraded"
    tf = timeout["findings"][0]
    assert tf["action_kind"] is None
    # 模型/调用方叙述含无依据金额 → 弃权，无写动作
    narrative = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {
            "investigation": _inv(
                "bank_unmatched",
                receipt_id,
                narrative="已核对，建议核销 99999.99 元并立即过账。",
            )
        },
    )
    nf = narrative["findings"][0]
    assert nf["status"] == "manual_review"
    assert nf["action_kind"] is None
    assert nf["payload"]["investigation"]["conclusion"]["state"] == "abstain"
    assert nf["payload"]["investigation"].get("narrative_guard")
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 0


def test_opt11_other_kinds_invoice_close_revenue_tax(case):
    service = AgentOrchestratorService(case.db)
    book_id = case.book["id"]
    with case.db.transaction(actor=case.manager) as conn:
        book_row = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    # 发票异常：写入异常池事项（带来源引用）
    with case.db.transaction(system=True) as conn:
        conn.execute(
            "INSERT INTO exception_pool_items(id,firm_id,company_id,book_id,dedup_key,source_type,"
            "source_id,source_ref,title,category,severity,status,priority,first_seen_at,last_seen_at,"
            "version,created_by,created_at,updated_by,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "ep-opt11-001",
                book_row["firm_id"],
                book_row["company_id"],
                book_id,
                "opt11-invoice-001",
                "document",
                "doc-opt11-001",
                "发票号码 FP-OPT11-001",
                "发票金额与报销单不一致",
                "amount_mismatch",
                "blocking",
                "open",
                "normal",
                "2026-10-16T08:00:00Z",
                "2026-10-16T08:00:00Z",
                1,
                case.manager.user_id,
                "2026-10-16T08:00:00Z",
                case.manager.user_id,
                "2026-10-16T08:00:00Z",
            ),
        )
    inv = _run(
        service,
        case.maker,
        book_id,
        "expense_reconciliation",
        {"investigation": _inv("invoice_exception", "ep-opt11-001")},
    )
    assert inv["run"]["status"] == "completed", inv
    f = inv["findings"][0]
    assert f["status"] == "manual_review"
    assert f["action_kind"] is None
    assert f["payload"]["investigation"]["conclusion"]["state"] == "ready"
    assert f["payload"]["investigation"]["evidence"]
    assert f["payload"]["investigation"]["entry"]["route"] == "exceptions"
    # 发票异常冲突：已办结事项
    with case.db.transaction(system=True) as conn:
        conn.execute(
            "UPDATE exception_pool_items SET status='resolved', resolved_at=?, resolved_by=?, "
            "resolution_code='fixed', resolution_note='已更正', version=2 WHERE id='ep-opt11-001'",
            ("2026-10-17T08:00:00Z", case.manager.user_id),
        )
    inv_conflict = _run(
        service,
        case.maker,
        book_id,
        "expense_reconciliation",
        {"investigation": _inv("invoice_exception", "ep-opt11-001")},
    )
    fc = inv_conflict["findings"][0]
    assert fc["payload"]["investigation"]["conclusion"]["state"] == "conflict"
    assert fc["action_kind"] is None
    # 月结阻断：internal_close_runs 插入受复核/报表依赖触发器约束，此处以只读来源桩
    # 注入已复核月结快照（含 1 项阻断），验证引擎对阻断项的读取与冲突结论；
    # 真实缺来源路径随后以数据库空结果验证。
    checks = [
        {"code": "unposted_periodic", "label": "未过账周期性凭证", "status": "pass"},
        {"code": "unapproved_drafts", "label": "未审批草稿", "status": "pass"},
        {"code": "subledger_control", "label": "往来控制科目", "status": "pass"},
        {
            "code": "bank_reconciliation",
            "label": "银行对账",
            "status": "blocked",
            "detail": "2 笔未达",
        },
        {"code": "trial_balance", "label": "试算平衡", "status": "pass"},
        {"code": "report_checks", "label": "报表检查", "status": "pass"},
        {"code": "unposted_manual", "label": "未过账手工凭证", "status": "pass"},
        {"code": "fee_variance_pending", "label": "费用差异待处理", "status": "pass"},
    ]
    synthetic_close = {
        "id": "close-opt11-001",
        "book_id": book_id,
        "period": "2026-10",
        "status": "reviewed",
        "version": 1,
        "inputs_fingerprint": "a" * 64,
        "checks_json": json.dumps(checks, ensure_ascii=False),
        "reviewed_by": case.reviewer.user_id,
    }
    real_loader = business_investigation._load_close_run

    def _fake_close_loader(conn, target_book_id, target_id):
        if target_id == "close-opt11-001" and target_book_id == book_id:
            return dict(synthetic_close)
        return real_loader(conn, target_book_id, target_id)

    business_investigation._load_close_run = _fake_close_loader
    try:
        close = _run(
            service,
            case.maker,
            book_id,
            "close_attribution",
            {"investigation": _inv("close_blocker", "close-opt11-001")},
        )
        assert close["run"]["status"] == "completed", close
        cf = close["findings"][0]
        assert cf["payload"]["investigation"]["conclusion"]["state"] == "conflict"
        assert cf["status"] == "manual_review"
        assert cf["payload"]["investigation"]["differences"]
        assert cf["action_kind"] is None
        assert cf["payload"]["investigation"]["entry"]["route"] == "month-end"
        # 月结来源缺失→弃权
        close_missing = _run(
            service,
            case.maker,
            book_id,
            "close_attribution",
            {"investigation": _inv("close_blocker", "close-not-exist")},
        )
        assert (
            close_missing["findings"][0]["payload"]["investigation"]["conclusion"]["state"]
            == "abstain"
        )
    finally:
        business_investigation._load_close_run = real_loader
    # 收入异常：运行只读对账，使用列表目标/汇总目标
    revenue = _run(
        service,
        case.maker,
        book_id,
        "expense_reconciliation",
        {"investigation": _inv("revenue_anomaly", "all", period="2026-10")},
    )
    assert revenue["run"]["status"] == "completed", revenue
    rf = revenue["findings"][0]
    assert rf["payload"]["investigation"]["kind"] == "revenue_anomaly"
    assert rf["payload"]["investigation"]["evidence"]
    # 无依据金额叙述 → 弃权
    revenue_bad = _run(
        service,
        case.maker,
        book_id,
        "expense_reconciliation",
        {
            "investigation": _inv(
                "revenue_anomaly", "all", period="2026-10", narrative="差异金额 123456.78 元。"
            )
        },
    )
    assert revenue_bad["findings"][0]["payload"]["investigation"]["conclusion"]["state"] == (
        "abstain"
    )
    # 税务缺件：增值税等税种
    tax = _run(
        service,
        case.maker,
        book_id,
        "tax_policy_qa",
        {"investigation": _inv("tax_missing", "vat", period="2026-10")},
    )
    assert tax["run"]["status"] == "completed", tax
    tf = tax["findings"][0]
    assert tf["payload"]["investigation"]["kind"] == "tax_missing"
    assert tf["payload"]["investigation"]["conclusion"]["state"] in (
        "ready",
        "abstain",
        "conflict",
        "blocked",
    )
    assert tf["action_kind"] is None
    assert tf["payload"]["investigation"]["entry"]["route"] == "tax"
    # 税务冲突/缺件：不存在的税种 → 来源缺失弃权
    tax_missing = _run(
        service,
        case.maker,
        book_id,
        "tax_policy_qa",
        {"investigation": _inv("tax_missing", "unknown-kind", period="2026-10")},
    )
    assert (
        tax_missing["findings"][0]["payload"]["investigation"]["conclusion"]["state"] == "abstain"
    )
    # kind 与 task_type 不匹配 → 422
    with pytest.raises(AccountingError) as error:
        _run(
            service,
            case.maker,
            book_id,
            "tax_policy_qa",
            {"investigation": _inv("bank_unmatched", "x")},
        )
    assert error.value.status == 422
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 0


def test_opt11_cache_lru_capacity_and_ttl(monkeypatch):
    inv_module = business_investigation
    monkeypatch.setattr(inv_module, "INVESTIGATION_CACHE_MAX_ENTRIES", 2)
    monkeypatch.setattr(inv_module, "INVESTIGATION_CACHE_TTL_SECONDS", 30.0)
    clock = {"now": 100.0}
    monkeypatch.setattr(inv_module, "_cache_now", lambda: clock["now"])
    keys = [
        inv_module.cache_key("firm-1", "company-1", "book-1", "bank_unmatched", f"target-{i}", "v1")
        for i in range(3)
    ]
    inv_module._cache_put(keys[0], {"n": 0})
    clock["now"] = 101.0
    inv_module._cache_put(keys[1], {"n": 1})
    assert set(inv_module.cache_snapshot()) == {keys[0], keys[1]}
    # 命中刷新 LRU：k0 成为最近使用，再插入 k2 时淘汰 k1
    assert inv_module._cache_get(keys[0]) == {"n": 0}
    clock["now"] = 102.0
    inv_module._cache_put(keys[2], {"n": 2})
    assert set(inv_module.cache_snapshot()) == {keys[0], keys[2]}
    assert inv_module._cache_get(keys[1]) is None
    assert len(inv_module.cache_snapshot()) <= 2
    # TTL：k0 于 130 过期，k2 于 132 过期；过期读取返回 None 并从缓存移除
    clock["now"] = 130.0
    assert inv_module._cache_get(keys[0]) is None
    assert inv_module._cache_get(keys[2]) == {"n": 2}
    clock["now"] = 132.0
    assert inv_module._cache_get(keys[2]) is None
    assert inv_module.cache_snapshot() == {}
    # 容量 <= 0 或 TTL <= 0 时不保留快照
    monkeypatch.setattr(inv_module, "INVESTIGATION_CACHE_MAX_ENTRIES", 0)
    inv_module._cache_put(keys[0], {"n": 9})
    assert inv_module.cache_snapshot() == {}


def test_opt11_cache_ttl_expiry_eviction_rereads_source_and_checks_version(case, monkeypatch):
    inv_module = business_investigation
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    with case.db.transaction(actor=case.manager) as conn:
        book_row = conn.execute("SELECT * FROM books WHERE id=?", (case.book["id"],)).fetchone()
    firm_id = book_row["firm_id"]
    company_id = book_row["company_id"]
    book_id = book_row["id"]
    calls = {"count": 0}
    original_suggestions = WriteoffService.suggestions

    def counted_suggestions(self, actor, query):
        calls["count"] += 1
        return original_suggestions(self, actor, query)

    monkeypatch.setattr(WriteoffService, "suggestions", counted_suggestions)
    clock = {"now": 200.0}
    monkeypatch.setattr(inv_module, "_cache_now", lambda: clock["now"])
    monkeypatch.setattr(inv_module, "INVESTIGATION_CACHE_TTL_SECONDS", 10.0)
    monkeypatch.setattr(inv_module, "INVESTIGATION_CACHE_MAX_ENTRIES", 4)
    first = _run(
        service,
        case.maker,
        book_id,
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
        key="opt11-cache-run-0001",
    )
    assert first["run"]["status"] == "completed"
    version = first["findings"][0]["payload"]["investigation"]["source_version"]
    entry_key = inv_module.cache_key(
        firm_id, company_id, book_id, "bank_unmatched", receipt_id, version
    )
    assert calls["count"] == 1
    snapshot = inv_module.cache_snapshot()
    assert set(snapshot) == {entry_key}
    assert snapshot[entry_key]["proposal"]["receipt_id"] == receipt_id
    first_proposal = snapshot[entry_key]["proposal"]

    # 同源重复命中：仍重新校验版本；期望版本不匹配时返回来源失效且不写快照
    stale = _run(
        service,
        case.maker,
        book_id,
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id, expected_version="0" * 16)},
        key="opt11-cache-run-stale",
    )
    assert stale["run"]["status"] == "degraded"
    stale_finding = stale["findings"][0]
    assert stale_finding["payload"]["investigation"]["conclusion"]["state"] == "conflict"
    assert stale_finding["action_kind"] is None
    assert calls["count"] == 1
    assert inv_module.cache_snapshot()[entry_key]["proposal"] == first_proposal

    # TTL 过期后不返回旧快照，重新运行会再次读取来源并重建快照
    clock["now"] = 211.0
    assert inv_module._cache_get(entry_key) is None
    assert inv_module.cache_snapshot() == {}
    second = _run(
        service,
        case.maker,
        book_id,
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
        key="opt11-cache-run-0002",
    )
    assert second["run"]["status"] == "completed"
    assert calls["count"] == 2
    assert set(inv_module.cache_snapshot()) == {entry_key}

    # 来源版本变化产生新 key；容量淘汰后不保留旧快照，且来源被重新读取
    monkeypatch.setattr(inv_module, "INVESTIGATION_CACHE_MAX_ENTRIES", 1)
    clock["now"] = 212.0
    with case.db.transaction(system=True) as conn:
        conn.execute(
            "UPDATE writeoff_receipts SET source_row=source_row+1 WHERE id=?", (receipt_id,)
        )
    third = _run(
        service,
        case.maker,
        book_id,
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
        key="opt11-cache-run-0003",
    )
    assert third["run"]["status"] == "completed"
    assert calls["count"] == 3
    new_version = third["findings"][0]["payload"]["investigation"]["source_version"]
    assert new_version != version
    new_key = inv_module.cache_key(
        firm_id, company_id, book_id, "bank_unmatched", receipt_id, new_version
    )
    assert set(inv_module.cache_snapshot()) == {new_key}
    assert inv_module._cache_get(entry_key) is None


def test_opt11_cache_cross_firm_company_book_and_version_isolation(monkeypatch):
    inv_module = business_investigation
    base = ("firm-a", "company-a", "book-a", "bank_unmatched", "receipt-1", "v1")
    assert inv_module.cache_key(*base) == base
    variants = {
        base,
        ("firm-b", "company-a", "book-a", "bank_unmatched", "receipt-1", "v1"),
        ("firm-a", "company-b", "book-a", "bank_unmatched", "receipt-1", "v1"),
        ("firm-a", "company-a", "book-b", "bank_unmatched", "receipt-1", "v1"),
        ("firm-a", "company-a", "book-a", "bank_unmatched", "receipt-1", "v2"),
    }
    assert len(variants) == 5
    for index, key in enumerate(sorted(variants)):
        inv_module._cache_put(key, {"marker": index})
    for index, key in enumerate(sorted(variants)):
        assert inv_module._cache_get(key) == {"marker": index}
    assert (
        inv_module._cache_get(
            inv_module.cache_key(
                "firm-a", "company-a", "book-a", "bank_unmatched", "receipt-1", "v3"
            )
        )
        is None
    )
    assert len(inv_module.cache_snapshot()) == 5
