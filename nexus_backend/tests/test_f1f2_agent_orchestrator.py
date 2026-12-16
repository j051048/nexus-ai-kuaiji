"""F1/F2 Agent 编排器、工具注册与六类任务。

验证范围：
- 工具注册表与策略：六类任务、模型关闭、L2 默认 / L3 白名单默认关闭、无自动执行；
- 单据分类/模板匹配复用 automation：运行只出建议、预览 + 明确人工确认才生成草稿，
  不提交、不审批、不生成凭证、不过账；低置信/缺字段转人工并进入异常池；
- 银行流水精确匹配复用 automation/连接器：唯一五字段精确匹配才自动建议，
  确认只接受建议，不改连接器匹配表、不改流水状态、不核销、不生成凭证；
- 报销比对、月结归因、税率政策问答：只读/带出处，意见为人工复核，不写业务表；
- 幂等重放、失败不重发、审计事件、复核、人工接管、评测口径、权限隔离与双迁移；
- 全部使用合成数据，不调用真实模型、银行、发票或客户数据。
"""

from types import SimpleNamespace

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, CompanyMemberGrant, FirmMemberGrant
from app.agent.baseline import (
    BASELINE_ID,
    SYNTHETIC_CASES,
    confusion_metrics,
    synthetic_baseline_report,
)
from app.agent.models import (
    ActionConfirm,
    ActionPreview,
    AgentRunCreate,
    FindingReviewRequest,
    RunTakeoverRequest,
)
from app.agent.model_gateway import ModelBudget, ModelGateway, ModelGatewayError
from app.agent.service import AgentOrchestratorService
from app.connectors.models import ImportCreate
from app.connectors.service import ConnectorService
from app.documents.accrual_ledger import AccrualLedgerService, MappingTemplateCreate
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import docs as _base_docs  # noqa: F401

AGENT_ACCOUNTS = (
    ("1122", "应收账款"),
    ("6001", "主营业务收入"),
    ("2221", "应交税费"),
    ("2202", "应付账款"),
    ("6602", "管理费用"),
    ("6601", "销售费用"),
)
BANK_STATEMENT_HEADER = "账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要"
BANK_RECEIPT_HEADER = "账号,流水号,交易日期,收付方向,回单金额,对方户名,回单编号"


@pytest.fixture
def docs(_base_docs):
    book_id = _base_docs.book["id"]
    with _base_docs.db.transaction(write=True, actor=_base_docs.manager) as conn:
        for code, name in AGENT_ACCOUNTS:
            conn.execute(
                "INSERT OR IGNORE INTO accounts(book_id,code,name,active) VALUES(?,?,?,1)",
                (book_id, code, name),
            )
    return _base_docs


def _company_id(docs):
    with docs.db.transaction(actor=docs.manager) as conn:
        return conn.execute(
            "SELECT company_id FROM books WHERE id = ?", (docs.book["id"],)
        ).fetchone()[0]


def _join_company(docs, actor, role):
    DirectoryService(docs.db).grant_company_member(
        docs.manager,
        _company_id(docs),
        CompanyMemberGrant(
            email=f"{actor.user_id}@example.test", role=role, department_id=None
        ),
    )


def _outsider(docs):
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="agent_outsider",
        display_name="agent_outsider",
        email="agent_outsider@example.test",
    )
    directory.register_identity(identity)
    return Actor(identity.user_id, docs.manager.firm_id)


def _viewer(docs):
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="agent_viewer",
        display_name="agent_viewer",
        email="agent_viewer@example.test",
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=identity.email, role="operator")
    )
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        identity.user_id,
        BookMemberGrant(role="viewer"),
    )
    return Actor(identity.user_id, docs.manager.firm_id)


def _csv(header, rows):
    return "\n".join([header, *rows])


def _connector_import(
    service, actor, *, company_id, channel, filename, header, rows, book_id
):
    return service.create_import(
        actor,
        ImportCreate(
            company_id=company_id,
            channel=channel,
            book_id=book_id,
            sync_mode="incremental",
            filename=filename,
            content=_csv(header, rows),
            auto_run=True,
        ),
    )


def _run(service, actor, book_id, task_type, payload=None, key=None):
    data = {
        "book_id": book_id,
        "task_type": task_type,
        "input": payload or {},
    }
    if key:
        data["idempotency_key"] = key
    return service.run(actor, AgentRunCreate(**data))


def _doc_input(**changes):
    data = {
        "source_text": "收入确认：客户验收合格，合成客户甲 2026-10-15 提供服务",
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "counterparty": "合成客户甲",
        "summary": "合成收入确认",
        "amount": "100.00",
        "tax_amount": "13.00",
        "source_ref": "agent-doc-1",
    }
    data.update(changes)
    return data


def _agent_events(db, actor, book_id, run_id=None):
    with db.transaction(actor=actor) as conn:
        if run_id:
            rows = conn.execute(
                "SELECT event_type FROM agent_events WHERE book_id=? AND run_id=? "
                "ORDER BY created_at,id",
                (book_id, run_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT event_type FROM agent_events WHERE book_id=? ORDER BY created_at,id",
                (book_id,),
            ).fetchall()
    return [row["event_type"] for row in rows]


def _audit_actions(db, actor, book_id):
    with db.transaction(actor=actor) as conn:
        return [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE book_id=? ORDER BY created_at,id",
                (book_id,),
            ).fetchall()
        ]


def _count(db, actor, table, book_id):
    with db.transaction(actor=actor) as conn:
        return conn.execute(
            f"SELECT COUNT(*) AS total FROM {table} WHERE book_id=?", (book_id,)
        ).fetchone()["total"]


def test_tools_registry_policy_and_overview(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)

    tools = service.list_tools()
    assert [tool["name"] for tool in tools["tools"]] == [
        "document_classification",
        "template_matching",
        "bank_match",
        "expense_reconciliation",
        "close_attribution",
        "tax_policy_qa",
    ]
    assert tools["model_used"] is False
    assert tools["auto_execution"] is False
    assert tools["human_gate"] is True
    assert tools["principles"]
    for tool in tools["tools"]:
        assert tool["model_used"] is False
        assert tool["auto_approval"] is False
        assert tool["auto_posting"] is False
    by_name = {tool["name"]: tool for tool in tools["tools"]}
    assert by_name["document_classification"]["write_action"] == "create_draft"
    assert by_name["template_matching"]["write_action"] == "create_draft"
    assert by_name["bank_match"]["write_action"] == "accept_match"
    assert by_name["expense_reconciliation"]["write_action"] is None
    assert by_name["close_attribution"]["write_action"] is None
    assert by_name["tax_policy_qa"]["write_action"] is None
    assert by_name["close_attribution"]["requires_capability"] == "read"

    overview = service.overview(docs.manager, book_id)
    policy = overview["policy"]
    assert policy["default_level"] == "L2"
    assert policy["l3_enabled"] is False
    assert policy["l3_whitelist"] == []
    assert policy["human_gate"] is True
    assert policy["model_used"] is False
    assert "bank_write_off" in policy["forbidden_auto_actions"]
    assert "voucher_post" in policy["forbidden_auto_actions"]
    assert "auto_retry_confirm" in policy["forbidden_auto_actions"]
    assert overview["counts"] == {"runs": 0, "open_findings": 0, "prepared_actions": 0}
    assert overview["model_used"] is False
    assert overview["human_gate"] is True

    evaluation = service.evaluation(docs.manager, book_id)
    assert evaluation["model_used"] is False
    assert evaluation["runs"]["total"] == 0
    assert evaluation["findings"]["total"] == 0
    assert evaluation["reviews"]["reviewed"] == 0
    assert evaluation["reviews"]["accuracy"] is None
    assert evaluation["actions"]["confirmation_success_rate"] is None
    assert evaluation["definitions"]


def test_document_classification_preview_confirm_draft_only(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)

    result = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(),
        key="agent-doc-run-0001",
    )
    assert result["idempotent_replay"] is False
    assert result["run"]["status"] == "completed"
    assert result["run"]["model_used"] is False
    assert result["run"]["writes_performed"] == 0
    assert result["run"]["human_gate"] is True
    assert result["policy"]["default_level"] == "L2"
    assert result["summary"]["model_used"] is False
    assert result["summary"]["findings_created"] == 1
    finding = result["findings"][0]
    assert finding["status"] == "suggested", finding["evidence"]
    assert finding["action_kind"] == "create_draft"
    assert finding["requires_confirmation"] is True
    assert finding["confidence_band"] == "high"
    assert finding["automation_suggestion_id"] is not None
    assert finding["exception_item_id"] is None
    assert finding["model_used"] is False
    assert any(link["kind"] == "automation_suggestion" for link in finding["evidence"]["links"])
    assert finding["payload"]["document"]["lines"][0]["account_code"] == "1122"
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 0
    assert _count(docs.db, docs.manager, "accounting_document_vouchers", book_id) == 0

    # 预览写动作：不执行任何写业务操作，仅生成带指纹的预览
    preview = service.preview_action(
        docs.manager, finding["id"], ActionPreview(note="先看预览")
    )
    assert preview["status"] == "prepared"
    assert preview["confirmable"] is True
    assert preview["action_kind"] == "create_draft"
    assert len(preview["fingerprint"]) == 64
    assert preview["preview"]["human_confirmation_required"] is True
    assert preview["preview"]["model_used"] is False
    assert preview["preview"]["payload"]["document"]["document_type"] == "income_confirmation"
    assert any(
        "不提交" in item or "不审批" in item
        for item in [
            preview["preview"]["what_it_will_not_do"],
            *preview["preview"]["warnings"],
        ]
    )
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 0

    # 未明确确认 / 指纹错误：不执行
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            docs.manager,
            preview["id"],
            ActionConfirm(
                fingerprint=preview["fingerprint"],
                confirmed=False,
                idempotency_key="agent-confirm-0001",
            ),
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            docs.manager,
            preview["id"],
            ActionConfirm(
                fingerprint="0" * 64,
                confirmed=True,
                idempotency_key="agent-confirm-0002",
            ),
        )
    assert error.value.status == 409
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 0

    confirmed = service.confirm_action(
        docs.manager,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="agent-confirm-0003",
            note="人工核对后确认生成草稿",
        ),
    )
    assert confirmed["replayed"] is False
    assert confirmed["action"]["status"] == "confirmed"
    assert confirmed["receipt"]["status"] == "succeeded"
    assert confirmed["finding"]["status"] == "confirmed"
    assert confirmed["finding"]["action_kind"] == "create_draft"
    assert confirmed["result"]["status"] == "draft"
    document_id = confirmed["result"]["document_id"]
    with docs.db.transaction(actor=docs.manager) as conn:
        document = conn.execute(
            "SELECT status, version FROM accounting_documents WHERE id=?", (document_id,)
        ).fetchone()
        assert document["status"] == "draft"
        assert document["version"] == 1
        suggestion_status = conn.execute(
            "SELECT status FROM automation_suggestions WHERE id=?",
            (finding["automation_suggestion_id"],),
        ).fetchone()["status"]
        assert suggestion_status == "confirmed"
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 1
    assert _count(docs.db, docs.manager, "accounting_document_vouchers", book_id) == 0

    # 同一幂等键重放：返回原回执，不重复生成单据，不重复写审计
    replay = service.confirm_action(
        docs.manager,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="agent-confirm-0003",
        ),
    )
    assert replay["replayed"] is True
    assert replay["receipt"]["id"] == confirmed["receipt"]["id"]
    assert replay["result"]["document_id"] == document_id
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 1

    # 换幂等键重复确认已完成的动作：被拒绝，不重复执行
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            docs.manager,
            preview["id"],
            ActionConfirm(
                fingerprint=preview["fingerprint"],
                confirmed=True,
                idempotency_key="agent-confirm-0004",
            ),
        )
    assert error.value.status == 409

    events = _agent_events(docs.db, docs.manager, book_id, result["run"]["id"])
    assert "run_planned" in events
    assert "tool_invoked" in events
    assert "finding_created" in events
    assert "run_completed" in events
    assert "action_previewed" in events
    assert "action_confirming" in events
    assert "action_confirmed" in events
    actions = _audit_actions(docs.db, docs.manager, book_id)
    assert "agent.task.run" in actions
    assert "agent.action.preview" in actions
    assert "agent.action.confirm" in actions

    # 重新预览被拒绝：建议已处理
    with pytest.raises(AccountingError) as error:
        service.preview_action(docs.manager, finding["id"])
    assert error.value.status == 409


def test_run_idempotency_conflict_and_finding_reuse(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)

    first = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(),
        key="agent-idem-0001",
    )
    replay = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(),
        key="agent-idem-0001",
    )
    assert replay["idempotent_replay"] is True
    assert replay["run"]["id"] == first["run"]["id"]
    assert replay["findings"][0]["id"] == first["findings"][0]["id"]
    assert service.list_runs(docs.manager, book_id)["total"] == 1

    # 同一幂等键不同请求：409，不重发
    with pytest.raises(AccountingError) as error:
        _run(
            service,
            docs.manager,
            book_id,
            "document_classification",
            _doc_input(summary="被修改的请求"),
            key="agent-idem-0001",
        )
    assert error.value.status == 409

    # 不同幂等键同一内容：新运行，发现按去重键复用，不重复建 discovery/异常
    second = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(),
        key="agent-idem-0002",
    )
    assert second["idempotent_replay"] is False
    assert second["run"]["id"] != first["run"]["id"]
    assert second["findings"][0]["id"] == first["findings"][0]["id"]
    assert second["summary"]["findings_created"] == 0
    assert second["summary"]["findings_reused"] == 1
    assert _count(docs.db, docs.manager, "agent_findings", book_id) == 1
    events = _agent_events(docs.db, docs.manager, book_id, second["run"]["id"])
    assert "finding_reused" in events

    # input 中携带 book_id 被拒绝（防止越权/混淆）
    with pytest.raises(AccountingError) as error:
        _run(
            service,
            docs.manager,
            book_id,
            "document_classification",
            {**_doc_input(), "book_id": book_id},
        )
    assert error.value.status == 422


def test_template_matching_confirm_draft_and_missing_template_manual(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)
    ledger = AccrualLedgerService(docs.db, docs.service)
    created = ledger.create_mapping_template(
        docs.manager,
        book_id,
        MappingTemplateCreate(
            code="AGENT-TMP-LEASE-01",
            name="合成租赁摊销模板",
            source_kind="lease",
            debit_account_code="6602",
            credit_account_code="2202",
        ),
    )
    template_id = created["template"]["id"]
    payload = {
        "source_text": "计提租赁摊销：出租方 合成出租方 2026-10-15 当月租金摊销",
        "document_type": "accrual_amortization",
        "document_date": "2026-10-15",
        "counterparty": "合成出租方",
        "summary": "租赁摊销",
        "amount": "100.00",
        "template_id": template_id,
    }
    result = _run(
        service,
        docs.manager,
        book_id,
        "template_matching",
        payload,
        key="agent-tpl-run-0001",
    )
    finding = result["findings"][0]
    assert finding["status"] == "suggested", finding["evidence"]
    assert finding["action_kind"] == "create_draft"
    assert finding["payload"]["template"]["code"] == "AGENT-TMP-LEASE-01"
    assert finding["evidence"]["template_id"] == template_id

    preview = service.preview_action(docs.manager, finding["id"])
    confirmed = service.confirm_action(
        docs.manager,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="agent-tpl-confirm-0001",
        ),
    )
    assert confirmed["result"]["document_type"] == "accrual_amortization"
    assert confirmed["result"]["status"] == "draft"
    with docs.db.transaction(actor=docs.manager) as conn:
        document = conn.execute(
            "SELECT document_type, status FROM accounting_documents WHERE id=?",
            (confirmed["result"]["document_id"],),
        ).fetchone()
        assert document["document_type"] == "accrual_amortization"
        assert document["status"] == "draft"
    assert _count(docs.db, docs.manager, "accounting_document_vouchers", book_id) == 0

    # 无唯一模板：不猜科目，转人工并进入异常池
    missing = _run(
        service,
        docs.manager,
        book_id,
        "template_matching",
        {
            "source_text": "计提费用：合成供应商 2026-10-16 当月费用",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-16",
            "counterparty": "合成供应商",
            "summary": "无模板计提",
            "amount": "50.00",
        },
        key="agent-tpl-run-0002",
    )
    missing_finding = missing["findings"][0]
    assert missing_finding["status"] == "manual_review"
    assert missing_finding["action_kind"] is None
    assert missing_finding["confidence_band"] == "low"
    assert missing_finding["exception_item_id"] is not None
    with pytest.raises(AccountingError) as error:
        service.preview_action(docs.manager, missing_finding["id"])
    assert error.value.status == 409
    with docs.db.transaction(actor=docs.manager) as conn:
        item = conn.execute(
            "SELECT source_type, status FROM exception_pool_items WHERE id=?",
            (missing_finding["exception_item_id"],),
        ).fetchone()
        assert item["source_type"] == "automation"
        assert item["status"] == "open"


def test_low_confidence_document_escalates_and_review_rejection(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)

    # 缺金额：低置信转人工并进入异常池
    result = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        {
            "source_text": "收入确认：客户验收合格，合成客户乙 2026-10-15 提供服务",
            "document_type": "income_confirmation",
            "document_date": "2026-10-15",
            "counterparty": "合成客户乙",
            "summary": "缺金额收入确认",
        },
        key="agent-low-0001",
    )
    finding = result["findings"][0]
    assert finding["status"] == "manual_review"
    assert finding["confidence_band"] == "low"
    assert finding["exception_item_id"] is not None
    assert finding["action_kind"] is None
    assert finding["automation_suggestion_id"] is not None
    assert any(
        reason.get("code") == "amount_missing"
        for reason in finding["payload"].get("reasons", [])
    )

    # 带写动作的 suggested 发现不能仅「知悉」或直接修正
    high_result = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-doc-2"),
        key="agent-high-0001",
    )
    high_finding = high_result["findings"][0]
    assert high_finding["status"] == "suggested"
    with pytest.raises(AccountingError) as error:
        service.review_finding(
            docs.manager,
            high_finding["id"],
            FindingReviewRequest(expected_version=1, decision="acknowledged"),
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.review_finding(
            docs.manager,
            high_finding["id"],
            FindingReviewRequest(expected_version=1, decision="corrected", note="直接修正"),
        )
    assert error.value.status == 409

    # 版本不匹配 → 409
    with pytest.raises(AccountingError) as error:
        service.review_finding(
            docs.manager,
            finding["id"],
            FindingReviewRequest(
                expected_version=99, decision="rejected", note="版本过时"
            ),
        )
    assert error.value.status == 409

    # 驳回：同步驳回对应自动化建议，且不生成任何单据
    rejected = service.review_finding(
        docs.manager,
        high_finding["id"],
        FindingReviewRequest(
            expected_version=1, decision="rejected", note="合成内容不符，退回补全"
        ),
    )
    assert rejected["replayed"] is False
    assert rejected["finding"]["status"] == "rejected"
    assert rejected["finding"]["review_decision"] == "rejected"
    assert rejected["finding"]["review_note"] == "合成内容不符，退回补全"
    assert rejected["finding"]["human_gate"] is False
    assert rejected["review"]["decision"] == "rejected"
    with docs.db.transaction(actor=docs.manager) as conn:
        suggestion = conn.execute(
            "SELECT status, rejection_reason FROM automation_suggestions WHERE id=?",
            (high_finding["automation_suggestion_id"],),
        ).fetchone()
        assert suggestion["status"] == "rejected"
        assert suggestion["rejection_reason"] == "合成内容不符，退回补全"
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 0
    assert "agent.finding.review" in _audit_actions(docs.db, docs.manager, book_id)

    # 已结束的发现不能再复核
    with pytest.raises(AccountingError) as error:
        service.review_finding(
            docs.manager,
            high_finding["id"],
            FindingReviewRequest(expected_version=2, decision="rejected", note="再次驳回"),
        )
    assert error.value.status == 409

    # 人工发现：可「知悉」，可携带 correction 修正
    manual_result = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        {
            "source_text": "付款申请：合成供应商 2026-10-16 金额 10.00",
            "document_type": "payment_request",
            "document_date": "2026-10-16",
            "counterparty": "合成供应商",
            "summary": "不支持的显式类型",
        },
        key="agent-manual-0001",
    )
    manual = manual_result["findings"][0]
    assert manual["status"] == "manual_review"
    assert manual["action_kind"] is None
    acknowledged = service.review_finding(
        docs.manager,
        manual["id"],
        FindingReviewRequest(expected_version=1, decision="acknowledged", note="已知悉"),
    )
    assert acknowledged["finding"]["status"] == "acknowledged"

    second_manual = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        {
            "source_text": "付款申请：合成供应商 2026-10-17 金额 20.00",
            "document_type": "payment_request",
            "document_date": "2026-10-17",
            "counterparty": "合成供应商",
            "summary": "不支持的类型二",
        },
        key="agent-manual-0002",
    )
    second = second_manual["findings"][0]
    corrected = service.review_finding(
        docs.manager,
        second["id"],
        FindingReviewRequest(
            expected_version=1,
            decision="corrected",
            note="人工补充字段",
            correction={"document_type": "payment_request", "note": "合成补充"},
        ),
    )
    assert corrected["finding"]["status"] == "corrected"
    assert corrected["finding"]["correction"]["note"] == "合成补充"
    assert corrected["review"]["correction"] == {
        "document_type": "payment_request",
        "note": "合成补充",
    }


def test_bank_exact_match_confirm_accepts_only_and_never_writes_off(docs):
    book_id = docs.book["id"]
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    connectors = ConnectorService(docs.db)
    _connector_import(
        connectors,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="statement.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,BS-001,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"],
    )
    _connector_import(
        connectors,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="receipt.csv",
        header=BANK_RECEIPT_HEADER,
        rows=["62220001,BS-001,2026-10-15,收入,500.00,合成客户甲,HD-001"],
    )
    with docs.db.transaction(actor=docs.manager) as conn:
        before_matches = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM connector_bank_matches WHERE book_id=?", (book_id,)
            ).fetchall()
        ]
        before_lines = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM bank_statement_lines WHERE book_id=?", (book_id,)
            ).fetchall()
        ]
    assert len(before_matches) == 1 and before_matches[0]["status"] == "matched"

    service = AgentOrchestratorService(docs.db)
    result = _run(
        service, docs.manager, book_id, "bank_match", {}, key="agent-bank-run-0001"
    )
    assert result["run"]["status"] == "completed"
    finding = result["findings"][0]
    assert finding["status"] == "suggested"
    assert finding["action_kind"] == "accept_match"
    assert finding["confidence_band"] == "high"
    assert finding["payload"]["write_off"] is False
    assert finding["payload"]["matched_fields"] == [
        "account",
        "serial",
        "traded_on",
        "amount_cents",
        "counterparty",
    ]
    assert finding["evidence"]["auto_eligible"] is True
    assert finding["evidence"]["candidate_count"] == 1
    assert finding["evidence"]["write_off_performed"] is False
    assert finding["model_used"] is False
    assert result["summary"]["write_off_performed"] is False

    preview = service.preview_action(docs.manager, finding["id"])
    assert preview["preview"]["payload"]["write_off"] is False
    assert "不自动核销" in preview["preview"]["what_it_will_not_do"]
    confirmed = service.confirm_action(
        docs.manager,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="agent-bank-confirm-0001",
        ),
    )
    assert confirmed["replayed"] is False
    assert confirmed["action"]["status"] == "confirmed"
    assert confirmed["receipt"]["status"] == "succeeded"
    assert confirmed["finding"]["status"] == "confirmed"
    assert confirmed["result"]["accepted"] is True
    assert confirmed["result"]["write_off"] is False
    assert confirmed["result"]["receipt_record_id"]
    assert confirmed["result"]["statement_line_id"]

    # 确认只接受建议：不改连接器匹配表、不改流水状态、不生成凭证
    with docs.db.transaction(actor=docs.manager) as conn:
        after_matches = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM connector_bank_matches WHERE book_id=?", (book_id,)
            ).fetchall()
        ]
        after_lines = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM bank_statement_lines WHERE book_id=?", (book_id,)
            ).fetchall()
        ]
        assert conn.execute(
            "SELECT COUNT(*) AS total FROM accounting_document_vouchers WHERE book_id=?",
            (book_id,),
        ).fetchone()["total"] == 0
    assert after_matches == before_matches
    assert after_lines == before_lines
    assert after_lines[0]["status"] == "unmatched"

    events = _agent_events(docs.db, docs.manager, book_id, result["run"]["id"])
    assert "action_confirmed" in events
    actions = _audit_actions(docs.db, docs.manager, book_id)
    assert "agent.action.confirm" in actions


def test_bank_no_unique_partial_or_duplicate_goes_manual(docs):
    book_id = docs.book["id"]
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    connectors = ConnectorService(docs.db)
    # 只有回单，没有可以唯一匹配的流水 → 转人工，不自动核销
    _connector_import(
        connectors,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="receipt-only.csv",
        header=BANK_RECEIPT_HEADER,
        rows=["62229999,BS-777,2026-10-16,收入,300.00,合成客户丙,HD-777"],
    )
    with docs.db.transaction(actor=docs.manager) as conn:
        before_matches = conn.execute(
            "SELECT COUNT(*) AS total FROM connector_bank_matches WHERE book_id=?",
            (book_id,),
        ).fetchone()["total"]
    service = AgentOrchestratorService(docs.db)
    result = _run(
        service, docs.manager, book_id, "bank_match", {}, key="agent-bank-run-0002"
    )
    assert result["summary"]["write_off_performed"] is False
    findings = result["findings"]
    assert findings, result["summary"]
    manual = [item for item in findings if item["status"] == "manual_review"]
    assert manual, findings
    for item in manual:
        assert item["action_kind"] is None
        assert item["confidence_band"] == "low"
        assert item["exception_item_id"] is not None
        assert item["model_used"] is False
        with pytest.raises(AccountingError) as error:
            service.preview_action(docs.manager, item["id"])
        assert error.value.status == 409
    with docs.db.transaction(actor=docs.manager) as conn:
        after_matches = conn.execute(
            "SELECT COUNT(*) AS total FROM connector_bank_matches WHERE book_id=?",
            (book_id,),
        ).fetchone()["total"]
    assert after_matches == before_matches
    assert _count(docs.db, docs.manager, "accounting_document_vouchers", book_id) == 0


def test_expense_reconciliation_stub_read_only_and_findings(docs):
    book_id = docs.book["id"]

    class StubAnalytics:
        def __init__(self):
            self.calls = []

        def reimbursement_recon(self, actor, target_book, period, as_of=None, batch_id=None):
            self.calls.append((target_book, period, as_of, batch_id))
            return {
                "book_id": target_book,
                "period": period,
                "as_of": as_of or "2026-10-31",
                "differences": {
                    "items": [
                        {
                            "id": "e2:duplicate:aaa",
                            "category": "duplicate",
                            "type": "duplicate",
                            "blocking": True,
                            "amount_cents": 12300,
                            "description": "合成重复报销：发票号出现两次",
                        },
                        {
                            "id": "e2:ambiguous:bbb",
                            "category": "ambiguous",
                            "type": "ambiguous",
                            "blocking": False,
                            "amount_cents": 500,
                            "description": "合成歧义：缺少唯一候选",
                        },
                    ],
                    "blocking_count": 1,
                    "by_category": {"duplicate": 1, "ambiguous": 1},
                },
                "rules": {
                    "definitions": {
                        "duplicate": "同一发票号在期间内出现多次",
                        "ambiguous": "存在多个候选匹配，需人工确认",
                    }
                },
                "totals": {"records": 3},
                "checks": [{"code": "records", "status": "ok"}],
                "read_only": True,
            }

    analytics = StubAnalytics()
    service = AgentOrchestratorService(docs.db, analytics=analytics)
    result = _run(
        service,
        docs.manager,
        book_id,
        "expense_reconciliation",
        {"period": "2026-10", "as_of": "2026-10-31"},
        key="agent-expense-0001",
    )
    assert analytics.calls == [(book_id, "2026-10", "2026-10-31", None)]
    assert result["run"]["status"] == "completed"
    assert result["summary"]["read_only"] is True
    assert result["summary"]["difference_total"] == 2
    assert result["summary"]["blocking_count"] == 1
    findings = {item["source_ref"]: item for item in result["findings"]}
    duplicate = findings["e2:duplicate:aaa"]
    ambiguous = findings["e2:ambiguous:bbb"]
    assert duplicate["status"] == "manual_review"
    assert duplicate["confidence"] == 0.95
    assert duplicate["action_kind"] is None
    assert duplicate["exception_item_id"] is not None
    assert duplicate["evidence"]["explanation"] == "同一发票号在期间内出现多次"
    assert any(
        link["kind"] == "analytics_reimbursement_difference"
        for link in duplicate["evidence"]["links"]
    )
    assert ambiguous["confidence"] == 0.6
    assert ambiguous["confidence_band"] == "low"
    assert ambiguous["model_used"] is False
    assert _count(docs.db, docs.manager, "accounting_document_vouchers", book_id) == 0

    # 人工复核：修正并留痕
    reviewed = service.review_finding(
        docs.manager,
        ambiguous["id"],
        FindingReviewRequest(
            expected_version=1,
            decision="corrected",
            note="人工判定为同一笔报销",
            correction={"category": "duplicate"},
        ),
    )
    assert reviewed["finding"]["status"] == "corrected"


def test_close_attribution_stub_blocked_checks_and_owner_actions(docs):
    book_id = docs.book["id"]
    report_id = "clr_report_0001"

    class StubClose:
        def __init__(self, report):
            self.report = report

        def get(self, actor, rid):
            return {"close": dict(self.report)}

        def list(self, actor, target_book):
            return [dict(self.report)]

        def _snapshot(self, conn, actor, book_row, period, rid):
            checks = [
                {
                    "code": "unapproved_drafts",
                    "status": "blocked",
                    "detail": "存在 2 张未复核草稿单据",
                    "owner_role": "reviewer",
                    "next_action": "完成草稿复核",
                    "action_target": f"/api/documents?book_id={book_id}",
                },
                {
                    "code": "trial_balance",
                    "status": "pass",
                    "detail": "试算平衡",
                    "owner_role": "accountant",
                    "next_action": "无需处理",
                    "action_target": None,
                },
            ]
            return checks, [{"code": "documents"}, {"code": "vouchers"}], "fp-close-0001"

    close = StubClose(
        {
            "id": report_id,
            "book_id": book_id,
            "period": "2026-10",
            "status": "reviewed",
        }
    )
    service = AgentOrchestratorService(docs.db, close=close)
    result = _run(
        service,
        docs.manager,
        book_id,
        "close_attribution",
        {"report_id": report_id},
        key="agent-close-0001",
    )
    assert result["run"]["status"] == "completed"
    assert result["summary"]["report_found"] is True
    assert result["summary"]["checks_total"] == 2
    assert result["summary"]["blocked_count"] == 1
    assert result["summary"]["fingerprint"] == "fp-close-0001"
    assert result["summary"]["read_only"] is True
    finding = result["findings"][0]
    assert finding["status"] == "manual_review"
    assert finding["rule_id"] == "close.unapproved_drafts"
    assert finding["confidence"] == 0.99
    assert finding["source_type"] == "close_report"
    assert finding["action_kind"] is None
    assert finding["exception_item_id"] is not None
    assert finding["payload"]["owner_role"] == "reviewer"
    assert finding["payload"]["next_action"] == "完成草稿复核"
    assert finding["evidence"]["fingerprint"] == "fp-close-0001"
    assert finding["evidence"]["dependencies_count"] == 2
    assert any(
        link["kind"] == "close_report" for link in finding["evidence"]["links"]
    )
    assert _count(docs.db, docs.manager, "accounting_document_vouchers", book_id) == 0

    # 未复核/未发布报告：转人工但不提升为异常
    unreviewed_close = StubClose(
        {"id": "clr_report_0002", "book_id": book_id, "period": "2026-10", "status": "draft"}
    )
    service_unreviewed = AgentOrchestratorService(docs.db, close=unreviewed_close)
    unreviewed = _run(
        service_unreviewed,
        docs.manager,
        book_id,
        "close_attribution",
        {"report_id": "clr_report_0002"},
        key="agent-close-0002",
    )
    item = unreviewed["findings"][0]
    assert item["rule_id"] == "close.report_unreviewed"
    assert item["status"] == "manual_review"
    assert item["exception_item_id"] is None

    # 无报告：转人工，不编造归因
    class EmptyClose:
        def list(self, actor, target_book):
            return []

        def get(self, actor, rid):
            raise AccountingError("月结报告不存在", 404)

    service_empty = AgentOrchestratorService(docs.db, close=EmptyClose())
    empty = _run(
        service_empty,
        docs.manager,
        book_id,
        "close_attribution",
        {"period": "2026-10"},
        key="agent-close-0003",
    )
    assert empty["findings"][0]["rule_id"] == "close.report_missing"
    assert empty["summary"]["report_found"] is False


def test_tax_policy_qa_grounded_and_refused_with_citations(docs):
    book_id = docs.book["id"]

    grounded_answer = {
        "code": "matched",
        "status": "grounded",
        "answer": "小规模纳税人月销售额 10 万元以下免征增值税（合成示例条目）。",
        "citations": [{"entry_id": "tp-001", "title": "小规模纳税人免征增值税"}],
        "matched_entry": {"id": "tp-001", "title": "小规模纳税人免征增值税"},
        "period": "2026-10",
        "taxpayer_type": "small_scale",
        "taxpayer_label": "小规模纳税人",
        "kind": "exemption",
        "deterministic": True,
        "model_used": False,
        "calculation_performed": False,
        "disclaimer": "仅提供政策出处，不计算税额。",
    }

    class StubTax:
        def __init__(self, result):
            self.result = result
            self.calls = []

        def answer(self, actor, payload):
            self.calls.append(payload)
            return dict(self.result)

    tax = StubTax(grounded_answer)
    service = AgentOrchestratorService(docs.db, tax_qa=tax)
    result = _run(
        service,
        docs.manager,
        book_id,
        "tax_policy_qa",
        {"question": "小规模纳税人月销售额多少免征增值税？", "period": "2026-10"},
        key="agent-tax-0001",
    )
    assert tax.calls[0] == {
        "question": "小规模纳税人月销售额多少免征增值税？",
        "book_id": book_id,
        "period": "2026-10",
    }
    assert result["run"]["status"] == "completed"
    assert result["summary"]["grounded"] is True
    assert result["summary"]["model_used"] is False
    assert result["summary"]["calculation_performed"] is False
    finding = result["findings"][0]
    assert finding["status"] == "manual_review"
    assert finding["rule_id"] == "tax_policy.grounded"
    assert finding["confidence"] == 0.95
    assert finding["confidence_band"] == "high"
    assert finding["exception_item_id"] is None
    assert finding["action_kind"] is None
    assert finding["payload"]["citations"] == grounded_answer["citations"]
    assert finding["payload"]["matched_entry"] == grounded_answer["matched_entry"]
    assert finding["payload"]["model_used"] if "model_used" in finding["payload"] else True
    assert finding["payload"]["calculation_performed"] is False
    assert finding["evidence"]["model_used"] is False
    assert any(
        link["kind"] == "tax_policy_entry" and link["id"] == "tp-001"
        for link in finding["evidence"]["links"]
    )
    assert finding["evidence"]["explanation"] == grounded_answer["answer"]

    refused_answer = {
        "code": "policy_not_calculation",
        "status": "refused",
        "answer": "问答不计算税额，请使用计税引擎。",
        "citations": [],
        "matched_entry": None,
        "period": "2026-10",
        "taxpayer_type": "general",
        "kind": "calculation",
        "deterministic": True,
        "model_used": False,
        "calculation_performed": False,
        "disclaimer": "不执行税额计算。",
    }
    refused = _run(
        AgentOrchestratorService(docs.db, tax_qa=StubTax(refused_answer)),
        docs.manager,
        book_id,
        "tax_policy_qa",
        {"question": "帮我算出本月应纳增值税额", "period": "2026-10"},
        key="agent-tax-0002",
    )
    refused_finding = refused["findings"][0]
    assert refused_finding["status"] == "manual_review"
    assert refused_finding["confidence_band"] == "low"
    assert refused_finding["rule_id"] == "tax_policy.policy_not_calculation"
    assert refused_finding["exception_item_id"] is not None
    assert refused_finding["action_kind"] is None
    assert refused_finding["evidence"]["calculation_performed"] is False
    assert refused["summary"]["grounded"] is False


def test_action_expiry_and_failure_no_auto_retry(docs, monkeypatch):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)
    result = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-doc-expire"),
        key="agent-expire-0001",
    )
    finding = result["findings"][0]
    preview = service.preview_action(docs.manager, finding["id"])
    with monkeypatch.context() as patch:
        patch.setattr(
            "app.agent.service.now", lambda: "2099-01-01T00:00:00+00:00"
        )
        with pytest.raises(AccountingError) as error:
            service.confirm_action(
                docs.manager,
                preview["id"],
                ActionConfirm(
                    fingerprint=preview["fingerprint"],
                    confirmed=True,
                    idempotency_key="agent-expire-confirm-0001",
                ),
            )
    assert error.value.status == 409
    assert service.get_action(docs.manager, preview["id"])["status"] == "expired"
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 0

    # 失败不重发：预览后自动化建议被驳回，确认执行失败 → 失败回执；同幂等键重放原失败；换键重试被拒绝
    second = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-doc-fail"),
        key="agent-fail-0001",
    )
    failing_finding = second["findings"][0]
    failing_preview = service.preview_action(docs.manager, failing_finding["id"])
    # 通过既有 automation 服务直接驳回该建议（模拟在别处已处理）
    service.automation.reject(
        docs.manager,
        failing_finding["automation_suggestion_id"],
        __import__("app.automation.models", fromlist=["SuggestionReject"]).SuggestionReject(
            expected_version=failing_preview["expected_suggestion_version"],
            reason="他处已驳回",
        ),
    )
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            docs.manager,
            failing_preview["id"],
            ActionConfirm(
                fingerprint=failing_preview["fingerprint"],
                confirmed=True,
                idempotency_key="agent-fail-confirm-0001",
            ),
        )
    assert error.value.status == 409
    failed_action = service.get_action(docs.manager, failing_preview["id"])
    assert failed_action["status"] == "confirm_failed"
    assert failed_action["error"]
    assert service.get_finding(docs.manager, failing_finding["id"])["status"] == "action_failed"
    replay = service.confirm_action(
        docs.manager,
        failing_preview["id"],
        ActionConfirm(
            fingerprint=failing_preview["fingerprint"],
            confirmed=True,
            idempotency_key="agent-fail-confirm-0001",
        ),
    )
    assert replay["replayed"] is True
    assert replay["receipt"]["status"] == "failed"
    assert replay["receipt"]["error"]
    assert replay["result"] is None
    with pytest.raises(AccountingError) as error:
        service.confirm_action(
            docs.manager,
            failing_preview["id"],
            ActionConfirm(
                fingerprint=failing_preview["fingerprint"],
                confirmed=True,
                idempotency_key="agent-fail-confirm-0002",
            ),
        )
    assert error.value.status == 409
    assert _count(docs.db, docs.manager, "accounting_documents", book_id) == 0
    assert "action_failed" in _agent_events(docs.db, docs.manager, book_id)
    assert any(
        action == "agent.action.confirm"
        for action in _audit_actions(docs.db, docs.manager, book_id)
    )

    # 新预览被旧预览取代：再次预览使旧 prepared 过期
    third = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-doc-supersede"),
        key="agent-supersede-0001",
    )
    third_finding = third["findings"][0]
    first_preview = service.preview_action(docs.manager, third_finding["id"])
    second_preview = service.preview_action(docs.manager, third_finding["id"])
    assert second_preview["preview"]["human_confirmation_required"] is True
    assert service.get_action(docs.manager, first_preview["id"])["status"] == "expired"
    assert service.get_action(docs.manager, second_preview["id"])["status"] == "prepared"


def test_degraded_tool_turns_manual_and_is_not_retried(docs):
    book_id = docs.book["id"]

    class BrokenAnalytics:
        def reimbursement_recon(self, *args, **kwargs):
            raise RuntimeError("合成下游故障")

    service = AgentOrchestratorService(docs.db, analytics=BrokenAnalytics())
    result = _run(
        service,
        docs.manager,
        book_id,
        "expense_reconciliation",
        {"period": "2026-10"},
        key="agent-degrade-0001",
    )
    assert result["run"]["status"] == "degraded"
    assert result["run"]["degraded_reason"]
    assert "合成下游故障" in result["run"]["degraded_reason"]
    assert result["summary"]["tool_degraded"] is True
    assert result["summary"]["auto_retry"] is False
    finding = result["findings"][0]
    assert finding["status"] == "manual_review"
    assert finding["rule_id"] == "agent.degraded"
    assert finding["exception_item_id"] is not None
    assert finding["confidence"] == 0.0
    assert finding["confidence_band"] == "low"
    assert "tool_degraded" in _agent_events(docs.db, docs.manager, book_id, result["run"]["id"])
    # 使用同一幂等键不会重发已完成的降级运行，而是幂等重放
    replay = _run(
        service,
        docs.manager,
        book_id,
        "expense_reconciliation",
        {"period": "2026-10"},
        key="agent-degrade-0001",
    )
    assert replay["idempotent_replay"] is True
    assert replay["run"]["status"] == "degraded"


def test_permissions_isolation_and_takeover(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)
    outsider = _outsider(docs)

    # 外部无权限用户：不能运行、不能读发现/动作/评测
    with pytest.raises(AccountingError) as error:
        _run(service, outsider, book_id, "document_classification", _doc_input())
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.overview(outsider, book_id)
    assert error.value.status in (403, 404)
    assert isinstance(service.list_tools(), dict)

    result = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-doc-perm"),
        key="agent-perm-0001",
    )
    finding = result["findings"][0]
    with pytest.raises(AccountingError) as error:
        service.get_finding(outsider, finding["id"])
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.preview_action(outsider, finding["id"])
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.evaluation(outsider, book_id)
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.takeover_run(
            outsider, result["run"]["id"], RunTakeoverRequest(reason="恶意接管")
        )
    assert error.value.status in (403, 404)

    # 只有读权限的成员不能运行写类任务（单据分类/模板匹配/银行匹配需要 edit）
    viewer = _viewer(docs)
    with pytest.raises(AccountingError) as error:
        _run(
            service,
            viewer,
            book_id,
            "document_classification",
            _doc_input(source_ref="agent-doc-perm-2"),
            key="agent-perm-0002",
        )
    assert error.value.status == 403

    # 人工接管：已完成的运行可接管一次，不能重复
    takeover = service.takeover_run(
        docs.manager,
        result["run"]["id"],
        RunTakeoverRequest(reason="人工复核接管运行"),
    )
    assert takeover["run"]["status"] == "taken_over"
    assert takeover["run"]["taken_over_by"] == docs.manager.user_id
    assert takeover["run"]["takeover_reason"] == "人工复核接管运行"
    with pytest.raises(AccountingError) as error:
        service.takeover_run(
            docs.manager,
            result["run"]["id"],
            RunTakeoverRequest(reason="重复接管"),
        )
    assert error.value.status == 409
    assert "agent.run.takeover" in _audit_actions(docs.db, docs.manager, book_id)


def test_evaluation_metrics_from_facts(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)

    high = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-doc-eval-1"),
        key="agent-eval-0001",
    )
    high_finding = high["findings"][0]
    preview = service.preview_action(docs.manager, high_finding["id"])
    service.confirm_action(
        docs.manager,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="agent-eval-confirm-0001",
        ),
    )
    low = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        {
            "source_text": "付款申请：合成供应商 2026-10-18 金额 30.00",
            "document_type": "payment_request",
            "document_date": "2026-10-18",
            "counterparty": "合成供应商",
            "summary": "不支持类型",
        },
        key="agent-eval-0002",
    )
    low_finding = low["findings"][0]
    service.review_finding(
        docs.manager,
        low_finding["id"],
        FindingReviewRequest(
            expected_version=1, decision="rejected", note="合成类型不在支持范围"
        ),
    )

    evaluation = service.evaluation(docs.manager, book_id)
    assert evaluation["model_used"] is False
    assert evaluation["metrics_source"] == "agent_facts"
    assert evaluation["runs"]["total"] == 2
    assert evaluation["runs"]["completed"] == 2
    assert evaluation["findings"]["total"] == 2
    assert evaluation["findings"]["suggested"] == 0
    assert evaluation["findings"]["manual_review"] == 0
    assert evaluation["findings"]["confirmed"] == 1
    assert evaluation["findings"]["rejected"] == 1
    assert evaluation["reviews"]["total"] == 1
    assert evaluation["reviews"]["rejected"] == 1
    assert evaluation["reviews"]["reviewed"] == 1
    assert evaluation["reviews"]["accuracy"] == 0.0
    assert evaluation["reviews"]["rejection_rate"] == 1.0
    assert evaluation["actions"]["total"] == 1
    assert evaluation["actions"]["confirmed"] == 1
    assert evaluation["actions"]["confirm_failed"] == 0
    assert evaluation["actions"]["confirmation_success_rate"] == 1.0
    assert evaluation["human_correction_rate"] == {
        "value": 0.0,
        "numerator": 0,
        "denominator": 1,
        "source": "agent_reviews_fact_table",
        "definition": "已修正 ÷ 已复核（已知悉+驳回+修正）；分母为 0 返回 null；"
        "合成标注基线不含人工修正记录，不参与该指标计算",
    }
    baseline = evaluation["synthetic_baseline"]
    assert baseline["baseline_id"] == BASELINE_ID
    assert baseline["synthetic"] is True
    assert baseline["real_data"] is False
    assert baseline["model_used"] is False
    assert baseline["deterministic"] is True
    assert baseline["case_count"] == len(SYNTHETIC_CASES) == 42
    assert baseline["confusion_matrix"] == {"tp": 13, "fp": 0, "fn": 0, "tn": 29}
    assert "definitions" in evaluation and evaluation["definitions"]
    assert "recall" in evaluation["definitions"]
    assert "false_block_rate" in evaluation["definitions"]
    assert "human_correction_rate" in evaluation["definitions"]
    assert evaluation["generated_at"]

    # 只读任务：无业务写入
    assert _count(docs.db, docs.manager, "accounting_document_vouchers", book_id) == 0


def test_synthetic_labeled_baseline_metrics_and_zero_denominators(docs):
    """F2 合成标注基线：TP/FP/FN/TN、六类任务细分、分母 0 返回 null、确定性可复现。"""

    # 四类混淆计数的真实计算：正类为 auto，反类为 manual。
    tp, fn, fp, tn = 3, 1, 1, 2
    pairs = (
        [("auto", "auto")] * tp
        + [("auto", "manual")] * fn
        + [("manual", "auto")] * fp
        + [("manual", "manual")] * tn
    )
    computed = confusion_metrics(pairs)
    assert computed["sample_size"] == 7
    assert computed["confusion_matrix"] == {"tp": 3, "fp": 1, "fn": 1, "tn": 2}
    assert computed["accuracy"] == {
        "value": round(5 / 7, 4),
        "numerator": 5,
        "denominator": 7,
        "null_when_zero_denominator": True,
    }
    assert computed["recall"]["value"] == 0.75
    assert computed["recall"]["numerator"] == 3
    assert computed["recall"]["denominator"] == 4
    assert computed["false_block_rate"]["value"] == 0.25
    assert computed["false_block_rate"]["numerator"] == 1
    assert computed["false_block_rate"]["denominator"] == 4
    assert computed["false_accept_rate"]["value"] == round(1 / 3, 4)
    assert computed["precision"]["value"] == 0.75

    # 零分母：不以 0 冒充指标，返回 null；分子/分母仍如实给出。
    empty = confusion_metrics([])
    assert empty["sample_size"] == 0
    for name in (
        "accuracy",
        "recall",
        "false_block_rate",
        "false_accept_rate",
        "precision",
    ):
        assert empty[name]["value"] is None
        assert empty[name]["null_when_zero_denominator"] is True
    only_positive = confusion_metrics([("auto", "auto")])
    assert only_positive["accuracy"]["value"] == 1.0
    assert only_positive["recall"]["value"] == 1.0
    assert only_positive["false_block_rate"]["value"] == 0.0
    assert only_positive["false_accept_rate"]["value"] is None
    assert only_positive["precision"]["value"] == 1.0
    only_negative = confusion_metrics([("manual", "manual")])
    assert only_negative["recall"]["value"] is None
    assert only_negative["false_block_rate"]["value"] is None
    assert only_negative["false_accept_rate"]["value"] == 0.0
    assert only_negative["precision"]["value"] is None

    report = synthetic_baseline_report()
    assert report["synthetic"] is True and report["real_data"] is False
    assert report["model_used"] is False and report["deterministic"] is True
    assert report["reproducible"] is True
    assert report["case_count"] == 42
    assert report["positive_count"] == 13
    assert report["negative_count"] == 29
    assert report["confusion_matrix"] == {"tp": 13, "fp": 0, "fn": 0, "tn": 29}
    assert report["metrics"]["accuracy"] == {
        "value": 1.0,
        "numerator": 42,
        "denominator": 42,
        "null_when_zero_denominator": True,
    }
    assert report["metrics"]["recall"]["value"] == 1.0
    assert report["metrics"]["recall"]["numerator"] == 13
    assert report["metrics"]["recall"]["denominator"] == 13
    assert report["metrics"]["false_block_rate"]["value"] == 0.0
    assert report["metrics"]["false_block_rate"]["numerator"] == 0
    assert report["metrics"]["false_block_rate"]["denominator"] == 13
    assert report["metrics"]["false_accept_rate"]["value"] == 0.0
    assert report["metrics"]["false_accept_rate"]["denominator"] == 29
    assert report["metrics"]["precision"]["value"] == 1.0

    # 六类任务都有标注正/反例与按任务细分，全部确定性一致。
    expected_tasks = {
        "document_classification": (2, 4),
        "template_matching": (3, 4),
        "bank_match": (2, 5),
        "expense_reconciliation": (1, 5),
        "close_attribution": (2, 4),
        "tax_policy_qa": (3, 7),
    }
    assert set(report["by_task"]) == set(expected_tasks)
    assert all(case["matched"] for case in report["cases"])
    for task_type, (positive, negative) in expected_tasks.items():
        task = report["by_task"][task_type]
        assert task["positive_count"] == positive
        assert task["negative_count"] == negative
        assert task["sample_size"] == positive + negative
        assert task["confusion_matrix"] == {
            "tp": positive,
            "fp": 0,
            "fn": 0,
            "tn": negative,
        }
        assert task["accuracy"]["numerator"] == positive + negative
        assert task["accuracy"]["denominator"] == positive + negative
        assert task["recall"]["value"] == 1.0
        assert task["false_block_rate"]["value"] == 0.0
        assert task["task_label"]
    assert report["definitions"]["false_block_rate"].endswith("分母为 0 返回 null")
    assert "manual_review_rate" in report["definitions"]["false_block_rate"]
    assert report["definitions"]["human_correction_rate"].startswith("人工修正率仅从")
    assert report["definitions"]["data"].startswith("全部为合成标注样本")
    assert any(
        case["task_type"] == "document_classification"
        and case["expected"] == "manual"
        and "tax_missing" in case["reason_codes"]
        for case in report["cases"]
    )
    assert any(
        case["task_type"] == "bank_match"
        and case["expected"] == "manual"
        and "ambiguous" in case["reason_codes"]
        for case in report["cases"]
    )
    assert any(
        case["task_type"] == "tax_policy_qa"
        and case["expected"] == "manual"
        for case in report["cases"]
    )
    # 同一输入两次重算完全一致（确定性、无随机、无模型）。
    assert synthetic_baseline_report() == report

    # 空事实表：人工修正率分母为 0 返回 null；评测报告通过服务/API 可得。
    service = AgentOrchestratorService(docs.db)
    evaluation = service.evaluation(docs.manager, docs.book["id"])
    assert evaluation["human_correction_rate"]["value"] is None
    assert evaluation["human_correction_rate"]["numerator"] == 0
    assert evaluation["human_correction_rate"]["denominator"] == 0
    assert evaluation["human_correction_rate"]["source"] == "agent_reviews_fact_table"
    assert evaluation["reviews"]["accuracy"] is None
    assert evaluation["actions"]["confirmation_success_rate"] is None
    assert evaluation["synthetic_baseline"] == report
    assert evaluation["baseline_metrics_source"] == "synthetic_labeled_baseline"


def test_sqlite_agent_migration_guards_and_consistency(docs):
    """SQLite 261 迁移的防删除/只追加/状态流转守卫真实生效。"""
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)
    result = _run(
        service,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-doc-sql"),
        key="agent-sql-0001",
    )
    run_id = result["run"]["id"]
    finding_id = result["findings"][0]["id"]

    import sqlite3

    with docs.db.transaction(actor=docs.manager) as conn:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM agent_runs WHERE id=?", (run_id,))
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM agent_findings WHERE id=?", (finding_id,))
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_findings SET title='被篡改' WHERE id=?", (finding_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_events SET note='被篡改' WHERE run_id=?", (run_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "INSERT INTO agent_run_steps(id,firm_id,company_id,book_id,run_id,"
                "sequence,tool_name,action,status,detail_json,created_at) "
                "SELECT 'bad-step',firm_id,company_id,book_id,'agr_missing',99,"
                "'bad','route_tool',"
                "'ok','{}',created_at FROM agent_runs WHERE id=?",
                (run_id,),
            )
        # 非法的状态流转被守卫拒绝（suggested 不能直接变回 manual_review）
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_findings SET status='manual_review' WHERE id=?",
                (finding_id,),
            )
        # 禁止删除审计事件
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM agent_events WHERE run_id=?", (run_id,))


def test_http_agent_routes(docs, tmp_path):
    app = create_app(
        tmp_path / "agent-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        headers = _http_auth(client, "accountant")
        workbench = client.get("/api/workbench", headers=headers)
        assert workbench.status_code == 200, workbench.text
        books = workbench.json()["books"]
        assert books
        book_id = books[0]["id"]

        tools = client.get("/api/agent/tools", headers=headers)
        assert tools.status_code == 200, tools.text
        tools_body = tools.json()
        assert tools_body["model_used"] is False
        assert len(tools_body["tools"]) == 6
        assert tools_body["human_gate"] is True

        overview = client.get(
            "/api/agent/overview", params={"book_id": book_id}, headers=headers
        )
        assert overview.status_code == 200, overview.text
        overview_body = overview.json()
        assert overview_body["policy"]["default_level"] == "L2"
        assert overview_body["policy"]["l3_enabled"] is False
        assert overview_body["model_used"] is False

        evaluation = client.get(
            "/api/agent/evaluation", params={"book_id": book_id}, headers=headers
        )
        assert evaluation.status_code == 200, evaluation.text
        evaluation_body = evaluation.json()
        assert evaluation_body["model_used"] is False
        assert evaluation_body["human_correction_rate"]["value"] is None
        assert evaluation_body["human_correction_rate"]["denominator"] == 0
        assert evaluation_body["synthetic_baseline"]["case_count"] == 42
        assert evaluation_body["synthetic_baseline"]["metrics"]["recall"][
            "numerator"
        ] == 13
        assert evaluation_body["synthetic_baseline"]["metrics"]["recall"][
            "denominator"
        ] == 13
        assert "false_block_rate" in evaluation_body["definitions"]

        findings = client.get(
            "/api/agent/findings", params={"book_id": book_id}, headers=headers
        )
        assert findings.status_code == 200, findings.text
        assert findings.json()["total"] == 0


def test_model_gateway_boundary_and_budget_guard(docs):
    book_id = docs.book["id"]
    service = AgentOrchestratorService(docs.db)
    gateway = service.model_gateway
    assert gateway.enabled is False
    status = gateway.status()
    assert status["mode"] == "deterministic_only"
    assert status["enabled"] is False
    assert status["usage"] == {"calls": 0, "tokens": 0, "cost_micros": 0}
    assert status["budget"]["max_calls"] == 0

    # 默认边界：任何模型调用被拒绝，不发送请求，不产生用量。
    with pytest.raises(ModelGatewayError) as error:
        gateway.invoke("classify", {"text": "合成单据"}, expected_tokens=8)
    assert error.value.status == 409
    assert error.value.code == "model_gateway_disabled"
    assert gateway.usage() == {"calls": 0, "tokens": 0, "cost_micros": 0}

    # 显式注入提供方并设置预算：调用前按次数/token/成本拦截。
    dispatched = []

    def provider(purpose, payload):
        dispatched.append(purpose)
        return {"text": "合成解释", "tokens": 12, "cost_micros": 30}

    bounded = ModelGateway(
        provider=provider,
        enabled=True,
        budget=ModelBudget(max_calls=1, max_tokens=20, max_cost_micros=100),
    )
    allowed = bounded.invoke(
        "explain",
        {"text": "合成"},
        expected_tokens=10,
        expected_cost_micros=20,
    )
    assert allowed["model_used"] is True
    assert allowed["text"] == "合成解释"
    assert bounded.usage() == {"calls": 1, "tokens": 12, "cost_micros": 30}
    with pytest.raises(ModelGatewayError) as error:
        bounded.invoke("explain", {"text": "合成"})
    assert error.value.status == 409
    assert error.value.code == "model_budget_calls_exceeded"
    assert dispatched == ["explain"]

    token_bounded = ModelGateway(
        provider=provider,
        enabled=True,
        budget=ModelBudget(max_calls=2, max_tokens=5, max_cost_micros=100),
    )
    with pytest.raises(ModelGatewayError) as error:
        token_bounded.invoke("explain", {"text": "合成"}, expected_tokens=10)
    assert error.value.code == "model_budget_tokens_exceeded"
    assert token_bounded.usage()["calls"] == 0

    cost_bounded = ModelGateway(
        provider=provider,
        enabled=True,
        budget=ModelBudget(max_calls=2, max_tokens=100, max_cost_micros=5),
    )
    with pytest.raises(ModelGatewayError) as error:
        cost_bounded.invoke(
            "explain", {"text": "合成"}, expected_cost_micros=10
        )
    assert error.value.code == "model_budget_cost_exceeded"
    assert dispatched == ["explain"]

    # 启用标志缺少提供方时仍为确定性模式，不会隐式调用模型。
    unconfigured = ModelGateway(enabled=True, budget=ModelBudget(max_calls=3))
    assert unconfigured.enabled is False
    assert unconfigured.status()["mode"] == "deterministic_only"

    tools = service.list_tools()
    assert tools["model_gateway"]["mode"] == "deterministic_only"
    assert tools["cost"]["model_calls"] == 0
    assert tools["cost"]["budget"]["max_calls"] == 0
    overview = service.overview(docs.manager, book_id)
    assert overview["model_gateway"]["enabled"] is False
    assert overview["cost"]["model_calls"] == 0
    assert overview["cost"]["within_budget"] is True
    evaluation = service.evaluation(docs.manager, book_id)
    assert evaluation["cost"]["model_calls"] == 0
    assert evaluation["model_gateway"]["mode"] == "deterministic_only"
