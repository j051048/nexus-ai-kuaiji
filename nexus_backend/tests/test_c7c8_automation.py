"""P2 C7/C8 首批 L2 自动化任务（单据分类字段补全/计提模板、银行流水精确匹配、发票转凭证建议）。

覆盖：
- 规则只做分类/抽取/映射/匹配并给出建议，金额与税额仅来自显式字面或结构化输入（整数分）；
- 标准场景生成草稿建议（仅草稿，不提交/审批/过账），低置信与缺字段转人工并进入异常池；
- 计提摊销模板唯一匹配与非唯一/缺失转人工；
- L3 白名单默认关闭、需管理权限与乐观版本、开启后仅自动生成草稿；
- 银行回单五字段精确匹配建议（精确/部分/拆分/重复/异常），确认仅接受建议不自动核销；
- 发票转凭证建议（销项自动、进项缺科目转人工），确认仅生成挂账草稿；
- 幂等重放、审计事件、权限隔离、评测基线报告；不使用真实模型或真实客户/银行/发票数据。
"""

import hashlib
from types import SimpleNamespace

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import CompanyMemberGrant
from app.automation.models import (
    BankMatchRequest,
    DocumentClassificationRequest,
    InvoiceVoucherRequest,
    SettingsUpdate,
    SuggestionConfirm,
    SuggestionReject,
)
from app.automation.service import AutomationService
from app.business.storage import AttachmentStore
from app.connectors.models import ImportCreate
from app.connectors.service import ConnectorService
from app.documents.accrual_ledger import AccrualLedgerService, MappingTemplateCreate
from app.invoices.service import InvoiceImportService
from app.main import create_app
from app.uploads import UploadCreate, UploadIntentService
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import docs as _base_docs  # noqa: F401

AUTOMATION_ACCOUNTS = (
    ("1122", "应收账款"),
    ("6001", "主营业务收入"),
    ("2221", "应交税费"),
    ("2202", "应付账款"),
    ("6602", "管理费用"),
)


@pytest.fixture
def docs(_base_docs):
    """The shared P1 fixture plus the flat chart rows the automation task checks."""
    book_id = _base_docs.book["id"]
    with _base_docs.db.transaction(write=True, actor=_base_docs.manager) as conn:
        for code, name in AUTOMATION_ACCOUNTS:
            conn.execute(
                "INSERT OR IGNORE INTO accounts(book_id,code,name,active) VALUES(?,?,?,1)",
                (book_id, code, name),
            )
    return _base_docs

COMPANY_TAX = "91320100MA1TEST01X"
INVOICE_HEADER = (
    "发票种类,发票代码,发票号码,开票日期,销方名称,销方纳税人识别号,"
    "购方名称,购方纳税人识别号,金额,税额,价税合计,发票状态"
)
BANK_STATEMENT_HEADER = "账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要"
BANK_RECEIPT_HEADER = "账号,流水号,交易日期,收付方向,回单金额,对方户名,回单编号"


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


def _income_request(book_id, **changes):
    data = {
        "book_id": book_id,
        "source_text": "收入确认：客户验收合格，合成客户甲 2026-10-15 提供服务",
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "counterparty": "合成客户甲",
        "summary": "合成收入确认",
        "amount": "100.00",
        "tax_amount": "13.00",
        "source_ref": "doc-1",
    }
    data.update(changes)
    return DocumentClassificationRequest(**data)


def _audit_actions(db, actor, book_id):
    with db.transaction(actor=actor) as conn:
        return [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE book_id=? ORDER BY created_at,id",
                (book_id,),
            ).fetchall()
        ]


def test_document_classification_auto_suggestion_confirms_to_draft_only(docs):
    book_id = docs.book["id"]
    service = AutomationService(docs.db)

    result = service.run_document_classification(
        docs.manager, _income_request(book_id, idempotency_key="doc-run-0001")
    )
    assert result["idempotent_replay"] is False
    assert result["policy"]["default_level"] == "L2"
    assert result["policy"]["l3_default"] == "off"
    assert "document_approve" in result["policy"]["forbidden_auto_actions"]
    summary = result["summary"]
    assert summary["auto_eligible"] is True, result["suggestions"][0]["evidence"]["reasons"]
    assert summary["suggested_count"] == 1
    assert summary["manual_count"] == 0
    assert summary["model_used"] is False
    suggestion = result["suggestions"][0]
    assert suggestion["status"] == "suggested", suggestion["evidence"]["reasons"]
    assert suggestion["level"] == "L2"
    assert suggestion["confidence_band"] == "high"
    assert suggestion["rule_id"] == "document-classification.v1"
    document = suggestion["payload"]["document"]
    assert document["document_type"] == "income_confirmation"
    assert document["document_date"] == "2026-10-15"
    assert document["lines"] == [
        {
            "summary": "应收账款",
            "account_code": "1122",
            "direction": "debit",
            "amount": "113.00",
        },
        {
            "summary": "主营业务收入",
            "account_code": "6001",
            "direction": "credit",
            "amount": "100.00",
        },
        {
            "summary": "应交税费-应交增值税（销项税额）",
            "account_code": "2221",
            "direction": "credit",
            "amount": "13.00",
        },
    ]
    assert suggestion["evidence"]["auto_eligible"] is True
    assert suggestion["evidence"]["fields"]["amount_cents"] == 10000
    assert suggestion["evidence"]["fields"]["tax_cents"] == 1300
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM accounting_documents WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM accounting_document_vouchers WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )

    confirmed = service.confirm(
        docs.manager,
        suggestion["id"],
        SuggestionConfirm(expected_version=1, note="人工确认生成草稿"),
    )
    assert confirmed["status"] == "confirmed"
    assert confirmed["confirmation_replayed"] is False
    assert confirmed["result"]["status"] == "draft"
    assert confirmed["result"]["recovered"] is False
    assert confirmed["confirmable"] is False
    document_id = confirmed["result"]["document_id"]
    with docs.db.transaction(actor=docs.manager) as conn:
        document_row = conn.execute(
            "SELECT status,version FROM accounting_documents WHERE id=?", (document_id,)
        ).fetchone()
        assert document_row["status"] == "draft" and document_row["version"] == 1
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM accounting_document_vouchers WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )
    # 重复确认幂等：不重复生成单据
    replayed = service.confirm(
        docs.manager, suggestion["id"], SuggestionConfirm(expected_version=1)
    )
    assert replayed["confirmation_replayed"] is True
    assert replayed["result"]["document_id"] == document_id
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM accounting_documents WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 1
        )
    # 幂等重放任务运行：不新增建议
    again = service.run_document_classification(
        docs.manager, _income_request(book_id, idempotency_key="doc-run-0001")
    )
    assert again["idempotent_replay"] is True
    assert again["run"]["id"] == result["run"]["id"]
    assert service.list_suggestions(docs.manager, book_id)["total"] == 1
    actions = _audit_actions(docs.db, docs.manager, book_id)
    assert "automation.task.run" in actions
    assert "automation.suggestion.confirm" in actions
    detail = service.get_suggestion(docs.manager, suggestion["id"])
    assert [event["action"] for event in detail["events"]] == [
        "suggestion_created",
        "confirm_attempt",
        "confirm_succeeded",
    ]
    assert detail["attempt"]["status"] == "succeeded"


def test_confirmation_on_same_clock_tick_preserves_causal_order(docs, monkeypatch):
    from uuid import UUID
    from app.automation import service as automation

    # A coarse clock and reverse-sorted random UUIDs used to show success
    # before the confirmation attempt. Keep the original wall time visible.
    stamp = automation.now()
    ids = (UUID(int=n << 96) for n in range(1000, 0, -1))
    monkeypatch.setattr(automation, "now", lambda: stamp)
    monkeypatch.setattr(automation, "uuid4", lambda: next(ids))
    service = AutomationService(docs.db)
    result = service.run_document_classification(
        docs.manager, _income_request(docs.book["id"], idempotency_key="same-tick-0001")
    )
    key = result["suggestions"][0]["id"]
    service.confirm(docs.manager, key, SuggestionConfirm(expected_version=1))
    expected = ["suggestion_created", "confirm_attempt", "confirm_succeeded"]
    detail = service.get_suggestion(docs.manager, key)
    assert [event["action"] for event in detail["events"]] == expected
    with docs.db.transaction(actor=docs.manager) as conn:
        rows = conn.execute(
            "SELECT action,created_at FROM automation_events WHERE suggestion_id=? "
            "ORDER BY created_at,id",
            (key,),
        ).fetchall()
    assert [(r["action"], r["created_at"]) for r in rows] == [(a, stamp) for a in expected]


def test_document_classification_low_confidence_goes_manual_and_exception_pool(docs):
    book_id = docs.book["id"]
    service = AutomationService(docs.db)

    result = service.run_document_classification(
        docs.manager,
        DocumentClassificationRequest(
            book_id=book_id,
            source_text="收入确认：合成客户甲验收合格",
            document_type="income_confirmation",
            document_date="2026-10-15",
            counterparty="合成客户甲",
            summary="缺金额的收入确认",
            source_ref="doc-missing-amount",
        ),
    )
    summary = result["summary"]
    assert summary["auto_eligible"] is False
    assert "amount_missing" in summary["reasons"]
    assert "tax_missing" in summary["reasons"]
    suggestion = result["suggestions"][0]
    assert suggestion["status"] == "manual_review"
    assert suggestion["confidence_band"] == "low"
    assert suggestion["confirmable"] is False
    assert suggestion["payload"]["document"] is None
    assert suggestion["exception_item_id"] is not None
    assert summary["exception_linked"] == 1
    with docs.db.transaction(actor=docs.manager) as conn:
        item = conn.execute(
            "SELECT * FROM exception_pool_items WHERE id=?",
            (suggestion["exception_item_id"],),
        ).fetchone()
        assert item["status"] == "open"
        assert item["category"] == "incomplete"
        source = conn.execute(
            "SELECT * FROM exception_pool_sources WHERE source_type='automation' "
            "AND source_id=?",
            (suggestion["id"],),
        ).fetchone()
        assert source["item_id"] == item["id"]

    with pytest.raises(AccountingError) as error:
        service.confirm(
            docs.manager, suggestion["id"], SuggestionConfirm(expected_version=1)
        )
    assert error.value.status == 409
    assert "低置信" in str(error.value)

    rejected = service.reject(
        docs.manager,
        suggestion["id"],
        SuggestionReject(expected_version=1, reason="缺少金额，退回业务补全"),
    )
    assert rejected["status"] == "rejected"
    assert rejected["rejection_reason"] == "缺少金额，退回业务补全"

    # 不支持的显式类型转人工，不臆造分类
    unsupported = service.run_document_classification(
        docs.manager,
        DocumentClassificationRequest(
            book_id=book_id,
            source_text="付款申请：供应商 2026-10-16 金额 10.00",
            document_type="payment_request",
            document_date="2026-10-16",
            counterparty="合成供应商",
            summary="付款申请",
        ),
    )
    unsupported_suggestion = unsupported["suggestions"][0]
    assert unsupported_suggestion["status"] == "manual_review"
    assert any(
        reason["code"] == "unsupported_document_type"
        for reason in unsupported_suggestion["payload"]["reasons"]
    )
    assert unsupported_suggestion["exception_item_id"] is not None


def test_accrual_template_unique_match_and_missing_or_ambiguous_template(docs):
    book_id = docs.book["id"]
    service = AutomationService(docs.db)
    ledger = AccrualLedgerService(docs.db, docs.service)
    created = ledger.create_mapping_template(
        docs.manager,
        book_id,
        MappingTemplateCreate(
            code="TMP-LEASE-01",
            name="租赁摊销模板",
            source_kind="lease",
            debit_account_code="6602",
            credit_account_code="2202",
        ),
    )
    template_id = created["template"]["id"]

    request = DocumentClassificationRequest(
        book_id=book_id,
        source_text="计提租赁摊销：出租方 合成出租方 2026-10-15 当月租金摊销",
        document_type="accrual_amortization",
        document_date="2026-10-15",
        counterparty="合成出租方",
        summary="租赁摊销",
        amount="100.00",
        template_id=template_id,
    )
    result = service.run_document_classification(docs.manager, request)
    suggestion = result["suggestions"][0]
    assert suggestion["status"] == "suggested", suggestion["evidence"]["reasons"]
    assert suggestion["payload"]["template"]["code"] == "TMP-LEASE-01"
    lines = suggestion["payload"]["document"]["lines"]
    assert lines == [
        {
            "summary": "计提摊销",
            "account_code": "6602",
            "direction": "debit",
            "amount": "100.00",
        },
        {
            "summary": "计提摊销",
            "account_code": "2202",
            "direction": "credit",
            "amount": "100.00",
        },
    ]
    confirmed = service.confirm(
        docs.manager, suggestion["id"], SuggestionConfirm(expected_version=1)
    )
    assert confirmed["status"] == "confirmed"
    assert confirmed["result"]["document_type"] == "accrual_amortization"
    assert confirmed["result"]["status"] == "draft"
    with docs.db.transaction(actor=docs.manager) as conn:
        document = conn.execute(
            "SELECT status FROM accounting_documents WHERE id=?",
            (confirmed["result"]["document_id"],),
        ).fetchone()
        assert document["status"] == "draft"
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM accounting_document_vouchers WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )

    # 无唯一模板：转人工，不猜测科目
    missing = service.run_document_classification(
        docs.manager,
        DocumentClassificationRequest(
            book_id=book_id,
            source_text="计提费用：合成供应商 2026-10-16 当月费用",
            document_type="accrual_amortization",
            document_date="2026-10-16",
            counterparty="合成供应商",
            summary="无模板计提",
            amount="50.00",
        ),
    )
    missing_suggestion = missing["suggestions"][0]
    assert missing_suggestion["status"] == "manual_review"
    assert any(
        reason["code"] == "template_not_matched"
        for reason in missing_suggestion["payload"]["reasons"]
    )
    assert missing_suggestion["exception_item_id"] is not None
    with pytest.raises(AccountingError) as error:
        service.confirm(
            docs.manager, missing_suggestion["id"], SuggestionConfirm(expected_version=1)
        )
    assert error.value.status == 409

    # 第二个租赁模板 → 描述同时匹配两个模板 → 非唯一转人工
    ledger.create_mapping_template(
        docs.manager,
        book_id,
        MappingTemplateCreate(
            code="TMP-LEASE-02",
            name="租赁摊销模板二",
            source_kind="lease",
            debit_account_code="6602",
            credit_account_code="2202",
        ),
    )
    ambiguous = service.run_document_classification(
        docs.manager,
        DocumentClassificationRequest(
            book_id=book_id,
            source_text="计提租赁费用：合成出租方 2026-10-17 租赁摊销",
            document_type="accrual_amortization",
            document_date="2026-10-17",
            counterparty="合成出租方",
            summary="租赁摊销二",
            amount="60.00",
        ),
    )
    ambiguous_suggestion = ambiguous["suggestions"][0]
    assert ambiguous_suggestion["status"] == "manual_review"
    assert any(
        reason["code"] == "template_not_unique"
        for reason in ambiguous_suggestion["payload"]["reasons"]
    )


def test_l3_whitelist_default_off_permission_and_draft_only(docs):
    book_id = docs.book["id"]
    service = AutomationService(docs.db)

    default = service.settings(docs.manager, book_id)
    assert default["default_level"] == "L2"
    assert default["l3_enabled"] is False
    assert default["effective_levels"]["document_classification"] == "L2"
    assert default["effective_levels"]["bank_match"] == "L2"
    assert default["effective_levels"]["invoice_voucher"] == "L2"

    # 非管理权限（仅编辑单据）不能修改自动化级别
    with pytest.raises(AccountingError) as error:
        service.update_settings(
            docs.creator,
            SettingsUpdate(
                book_id=book_id,
                l3_enabled=True,
                l3_whitelist=["income_confirmation"],
                reason="尝试越权开启 L3",
            ),
        )
    assert error.value.status == 403

    # 非法白名单
    with pytest.raises(AccountingError) as error:
        service.update_settings(
            docs.manager,
            SettingsUpdate(
                book_id=book_id,
                l3_enabled=True,
                l3_whitelist=["payment_request"],
                reason="非法白名单",
            ),
        )
    assert error.value.status == 422

    from test_t62_draft_control import prime,trial_id
    prime(service,docs.creator,docs.reviewer,_income_request(book_id))
    enabled = service.update_settings(
        docs.manager,
        SettingsUpdate(
            book_id=book_id,
            l3_enabled=True,
            l3_whitelist=["income_confirmation"],
            reason="开启收入确认单 L3 白名单自动草稿",
            trial_ids=trial_id(service,docs.manager,book_id),
            expected_version=0,
        ),
    )
    assert enabled["l3_enabled"] is True
    assert enabled["version"] == 1
    assert enabled["effective_levels"]["document_classification"] == "L3"

    # 版本冲突
    with pytest.raises(AccountingError) as error:
        service.update_settings(
            docs.manager,
            SettingsUpdate(
                book_id=book_id,
                l3_enabled=False,
                l3_whitelist=[],
                reason="旧版本更新",
                expected_version=0,
            ),
        )
    assert error.value.status == 409

    result = service.run_document_classification(docs.manager, _income_request(book_id))
    assert result["summary"]["level"] == "L3"
    assert result["summary"]["l3_auto_draft_count"] == 1
    auto = result["l3_auto_drafts"][0]
    assert auto["status"] == "confirmed"
    assert auto["result"]["status"] == "draft"
    suggestion = result["suggestions"][0]
    assert suggestion["status"] == "confirmed"
    assert suggestion["level"] == "L3"
    with docs.db.transaction(actor=docs.manager) as conn:
        document = conn.execute(
            "SELECT status FROM accounting_documents WHERE id=?",
            (auto["result"]["document_id"],),
        ).fetchone()
        assert document["status"] == "draft"
        events = [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM automation_events WHERE suggestion_id=? "
                "ORDER BY created_at,id",
                (suggestion["id"],),
            ).fetchall()
        ]
        assert events == ["suggestion_created", "confirm_attempt", "confirm_succeeded"]
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM accounting_document_vouchers WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )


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

    service = AutomationService(docs.db)
    result = service.run_bank_match(
        docs.manager,
        BankMatchRequest(book_id=book_id, idempotency_key="bank-run-0001"),
    )
    assert result["summary"]["write_off_performed"] is False
    assert result["summary"]["receipts_total"] == 1
    suggestion = result["suggestions"][0]
    assert suggestion["status"] == "suggested"
    assert suggestion["rule_id"] == "bank-exact-five-fields.v1"
    payload = suggestion["payload"]
    assert payload["write_off"] is False
    assert payload["matched_fields"] == [
        "account",
        "serial",
        "traded_on",
        "amount_cents",
        "counterparty",
    ]
    evidence = suggestion["evidence"]
    assert evidence["auto_eligible"] is True
    assert evidence["candidate_count"] == 1
    assert evidence["write_off_performed"] is False
    assert (
        evidence["comparison"]["amount_cents"]["receipt"]
        == evidence["comparison"]["amount_cents"]["statement"]
        == 50000
    )
    # 低置信/非唯一不在此测试；确认只接受建议
    confirmed = service.confirm(
        docs.manager, suggestion["id"], SuggestionConfirm(expected_version=1)
    )
    assert confirmed["status"] == "confirmed"
    assert confirmed["result"]["accepted"] is True
    assert confirmed["result"]["write_off"] is False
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
        assert after_matches == before_matches
        assert after_lines == before_lines
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM accounting_document_vouchers WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )
    # 幂等重放
    replayed = service.confirm(
        docs.manager, suggestion["id"], SuggestionConfirm(expected_version=1)
    )
    assert replayed["confirmation_replayed"] is True


def test_bank_partial_split_duplicate_and_missing_candidates_go_manual(docs):
    book_id = docs.book["id"]
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    connectors = ConnectorService(docs.db)
    # 部分金额（1 分差异）与拆分（两张流水合计=回单）均无唯一精确匹配
    _connector_import(
        connectors,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="statement-partial.csv",
        header=BANK_STATEMENT_HEADER,
        rows=[
            "62220001,BS-010,2026-10-15,收入,499.99,1000.00,合成客户乙,货款",
            "62220001,BS-011,2026-10-15,收入,300.00,1000.00,合成客户丙,货款",
            "62220001,BS-012,2026-10-15,收入,200.00,1000.00,合成客户丙,货款",
        ],
    )
    _connector_import(
        connectors,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="receipt-partial.csv",
        header=BANK_RECEIPT_HEADER,
        rows=[
            "62220001,BS-010,2026-10-15,收入,500.00,合成客户乙,HD-010",
            "62220001,BS-011,2026-10-15,收入,500.00,合成客户丙,HD-011",
        ],
    )
    service = AutomationService(docs.db)
    result = service.run_bank_match(docs.manager, BankMatchRequest(book_id=book_id))
    by_key = {item["source_ref"]: item for item in result["suggestions"]}
    assert len(by_key) == 2
    for external_key, reason in (
        ("62220001|BS-010", "no_candidate"),
        ("62220001|BS-011", "no_candidate"),
    ):
        suggestion = by_key[external_key]
        assert suggestion["status"] == "manual_review"
        assert suggestion["evidence"]["auto_eligible"] is False
        assert suggestion["evidence"]["reason"] == reason
        assert suggestion["payload"]["write_off"] is False
        assert suggestion["exception_item_id"] is not None
    with pytest.raises(AccountingError) as error:
        service.confirm(
            docs.manager,
            by_key["62220001|BS-010"]["id"],
            SuggestionConfirm(expected_version=1),
        )
    assert error.value.status == 409

    # 重复回单：同一五字段存在两条不同外部键的回单记录；流水只有一条，
    # 只有一条回单能唯一匹配，另一条无候选流水 → 转人工。
    _connector_import(
        connectors,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="statement-dup.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,BS-020,2026-10-18,收入,700.00,1000.00,合成客户丁,货款"],
    )
    with docs.db.transaction(write=True, actor=docs.manager) as conn:
        anchor = conn.execute(
            "SELECT i.id AS import_id, r.id AS row_id FROM connector_imports i "
            "JOIN connector_import_rows r ON r.import_id=i.id WHERE i.book_id=? "
            "AND i.channel='bank_receipt' "
            "ORDER BY i.created_at, i.id LIMIT 1",
            (book_id,),
        ).fetchone()
        for index, external_key in enumerate(("62220001|BS-020", "62220001|BS-020B")):
            conn.execute(
                "INSERT INTO connector_records(id,firm_id,company_id,channel,external_key,"
                "record_json,first_import_id,first_row_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    f"dup-receipt-{index}",
                    docs.manager.firm_id,
                    company_id,
                    "bank_receipt",
                    external_key,
                    '{"account_no":"62220001","serial_no":"BS-020",'
                    '"trade_date":"2026-10-18","amount_cents":70000,'
                    '"counterparty_name":"合成客户丁"}',
                    anchor["import_id"],
                    anchor["row_id"],
                    "2026-10-18T00:00:00Z",
                ),
            )
    dup = service.run_bank_match(docs.manager, BankMatchRequest(book_id=book_id))
    dup_items = [
        item
        for item in dup["suggestions"]
        if item["source_ref"] in {"62220001|BS-020", "62220001|BS-020B"}
    ]
    assert len(dup_items) == 2
    by_dup_key = {item["source_ref"]: item for item in dup_items}
    assert by_dup_key["62220001|BS-020"]["status"] == "suggested"
    manual = by_dup_key["62220001|BS-020B"]
    assert manual["status"] == "manual_review"
    assert manual["evidence"]["auto_eligible"] is False
    assert manual["evidence"]["reason"] == "no_candidate"
    assert manual["exception_item_id"] is not None


def test_invoice_voucher_suggestion_confirm_creates_draft_only(docs, tmp_path):
    book_id = docs.book["id"]
    company_id = _company_id(docs)
    with docs.db.transaction(write=True, actor=docs.manager) as conn:
        conn.execute(
            "UPDATE companies SET tax_id=?, version=version+1 WHERE id=?",
            (COMPANY_TAX, company_id),
        )
    store = AttachmentStore(tmp_path / "invoice-originals")
    uploads = UploadIntentService(docs.db, store)
    invoices = InvoiceImportService(docs.db, store, uploads)

    def upload_csv(rows):
        data = ("\n".join([INVOICE_HEADER, *rows]) + "\n").encode("utf-8-sig")
        created = uploads.create(
            docs.manager,
            UploadCreate(
                purpose="invoice_import",
                filename="全量发票查询导出表.csv",
                media_type="text/csv",
                size_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            ),
        )
        uploads.store_content(docs.manager, created["id"], data)
        return invoices.create(docs.manager, book_id, created["id"])

    def row(number, seller, seller_tax, buyer, buyer_tax):
        return (
            f"数电票（增值税专用发票）,,{number},2026-10-05,{seller},{seller_tax},"
            f"{buyer},{buyer_tax},1000.00,130.00,1130.00,正常"
        )

    output_batch = upload_csv(
        [
            row(
                "25442000000000000101",
                "合成销方企业",
                COMPANY_TAX,
                "合成购方企业",
                "91320100BUYER001",
            )
        ]
    )
    service = AutomationService(docs.db, documents=docs.service, invoices=invoices)
    result = service.run_invoice_voucher(
        docs.manager,
        InvoiceVoucherRequest(book_id=book_id, batch_id=output_batch["id"]),
    )
    assert result["summary"]["suggested_count"] == 1
    suggestion = result["suggestions"][0]
    assert suggestion["status"] == "suggested"
    assert suggestion["rule_id"] == "invoice-standard-mapping.v1"
    accrual = suggestion["payload"]["accrual"]
    assert accrual["settlement_account"] == "1122"
    assert accrual["profit_account"] == "6001"
    assert accrual["tax_account"] == "2221"
    assert suggestion["evidence"]["auto_eligible"] is True
    # 确认前无草稿
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM drafts WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )
    confirmed = service.confirm(
        docs.manager, suggestion["id"], SuggestionConfirm(expected_version=1)
    )
    assert confirmed["status"] == "confirmed"
    assert confirmed["result"]["batch_id"] == output_batch["id"]
    assert confirmed["result"]["created"] == 1
    item = confirmed["result"]["items"][0]
    assert item["status"] == "draft"
    with docs.db.transaction(actor=docs.manager) as conn:
        draft = conn.execute(
            "SELECT status FROM drafts WHERE id=?", (item["draft_id"],)
        ).fetchone()
        assert draft["status"] == "draft"
        lines = conn.execute(
            "SELECT account_code,debit_cents,credit_cents FROM draft_lines "
            "WHERE draft_id=? ORDER BY ordinal",
            (item["draft_id"],),
        ).fetchall()
        assert [(line["account_code"], line["debit_cents"], line["credit_cents"]) for line in lines] == [
            ("1122", 113000, 0),
            ("6001", 0, 100000),
            ("2221", 0, 13000),
        ]
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM manual_review_requests WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 0
        )
    # 重复确认幂等，不重复生成草稿
    replayed = service.confirm(
        docs.manager, suggestion["id"], SuggestionConfirm(expected_version=1)
    )
    assert replayed["confirmation_replayed"] is True
    assert replayed["result"]["created"] == 1
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM drafts WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            == 1
        )

    # 进项发票：模板映射 6601 科目不存在 → 转人工并入异常池
    input_batch = upload_csv(
        [
            row(
                "25442000000000000102",
                "合成供应商",
                "91320100SUPPLIER01",
                "合成购方企业",
                COMPANY_TAX,
            )
        ]
    )
    manual = service.run_invoice_voucher(
        docs.manager,
        InvoiceVoucherRequest(book_id=book_id, batch_id=input_batch["id"]),
    )
    manual_suggestion = manual["suggestions"][0]
    assert manual_suggestion["status"] == "manual_review"
    assert any(
        "科目缺失" in reason["message"] or reason["code"] == "account_mapping_missing"
        for reason in manual_suggestion["payload"]["reasons"]
    )
    assert manual_suggestion["exception_item_id"] is not None
    with pytest.raises(AccountingError) as error:
        service.confirm(
            docs.manager,
            manual_suggestion["id"],
            SuggestionConfirm(expected_version=1),
        )
    assert error.value.status == 409


def test_permissions_isolation_and_evaluation_baseline(docs):
    book_id = docs.book["id"]
    service = AutomationService(docs.db)
    result = service.run_document_classification(docs.manager, _income_request(book_id))
    suggestion_id = result["suggestions"][0]["id"]

    # 其他事务所成员无法访问该账套与建议
    directory = DirectoryService(docs.db)
    outsider_identity = SimpleNamespace(
        user_id="outsider", display_name="outsider", email="outsider@example.test"
    )
    directory.register_identity(outsider_identity)
    outsider_firm = directory.create_firm(
        outsider_identity.user_id,
        type("FirmCreate", (), {"name": "外部合成事务所"})(),
    )
    from app.accounting.domain import Actor

    outsider = Actor(outsider_identity.user_id, outsider_firm["id"])
    with pytest.raises(AccountingError) as error:
        service.list_suggestions(outsider, book_id)
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.get_suggestion(outsider, suggestion_id)
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.run_document_classification(outsider, _income_request(book_id))
    assert error.value.status in (403, 404)

    # 编辑者（非管理）只读建议，不能确认？仅有 edit 权限即可确认，此处验证只读/无权限隔离由 outsider 覆盖。
    listing = service.list_suggestions(docs.manager, book_id, task_type="document_classification")
    assert listing["total"] == 1
    detail = service.get_suggestion(docs.manager, suggestion_id)
    assert detail["allowed_actions"] == ["confirm", "reject"]
    runs = service.list_runs(docs.manager, book_id)
    assert runs["total"] == 1
    assert runs["items"][0]["suggestion_count"] == 1

    # 评测基线报告：只从事实表计算，不使用模型
    evaluation = service.evaluation(docs.manager, book_id)
    assert evaluation["model_used"] is False
    assert evaluation["evaluation_mode"] == "rule_based_synthetic_baseline"
    assert evaluation["suggestions"]["total"] == 1
    assert evaluation["suggestions"]["auto_suggest"] == 1
    assert evaluation["suggestions"]["manual_review"] == 0
    assert evaluation["suggestions"]["auto_suggest_rate"] == 1.0
    assert evaluation["confirmations"]["attempted"] == 0
    assert evaluation["confirmations"]["success_rate"] is None
    assert evaluation["definitions"]["data_source"]
    assert evaluation["policy"]["default_level"] == "L2"
    assert evaluation["settings"]["l3_enabled"] is False


def test_http_automation_routes_and_permission_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCOUNTING_SEED_FORMAL", "1")
    app = create_app(
        tmp_path / "automation-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        employee = _http_auth(client, "employee")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]
        account = client.post(
            f"/api/books/{book_id}/catalog/accounts",
            headers=accountant,
            json={
                "code": "2221",
                "name": "应交税费",
                "category": "liability",
                "normal_balance": "credit",
            },
        )
        assert account.status_code in (201, 409), account.text

        overview = client.get(
            "/api/automation/overview", params={"book_id": book_id}, headers=accountant
        )
        assert overview.status_code == 200, overview.text
        overview = overview.json()
        assert overview["settings"]["default_level"] == "L2"
        assert overview["settings"]["l3_enabled"] is False
        assert overview["evaluation"]["model_used"] is False

        denied = client.put(
            "/api/automation/settings",
            headers=employee,
            json={
                "book_id": book_id,
                "l3_enabled": True,
                "l3_whitelist": ["income_confirmation"],
                "reason": "员工越权开启 L3",
            },
        )
        assert denied.status_code in (403, 404), denied.text

        run = client.post(
            "/api/automation/tasks/document-classification/runs",
            headers=accountant,
            json={
                "book_id": book_id,
                "source_text": "收入确认：客户验收合格 2026-10-15 服务完成",
                "document_type": "income_confirmation",
                "document_date": "2026-10-15",
                "counterparty": "合成客户甲",
                "summary": "HTTP 收入确认",
                "amount": "100.00",
                "tax_amount": "13.00",
                "source_ref": "http-doc-1",
                "idempotency_key": "http-doc-run-0001",
            },
        )
        assert run.status_code == 200, run.text
        run = run.json()
        assert run["summary"]["auto_eligible"] is True, run["summary"]
        suggestion = run["suggestions"][0]
        assert suggestion["status"] == "suggested"

        suggestion_id = suggestion["id"]
        detail = client.get(
            f"/api/automation/suggestions/{suggestion_id}", headers=accountant
        )
        assert detail.status_code == 200, detail.text
        assert detail.json()["allowed_actions"] == ["confirm", "reject"]

        listing = client.get(
            "/api/automation/suggestions",
            params={"book_id": book_id, "status": "suggested"},
            headers=accountant,
        )
        assert listing.status_code == 200
        assert listing.json()["total"] == 1

        confirmed = client.post(
            f"/api/automation/suggestions/{suggestion_id}/confirm",
            headers=accountant,
            json={"expected_version": 1, "note": "HTTP 确认草稿"},
        )
        assert confirmed.status_code == 200, confirmed.text
        confirmed = confirmed.json()
        assert confirmed["status"] == "confirmed"
        assert confirmed["result"]["status"] == "draft"

        runs = client.get(
            "/api/automation/runs", params={"book_id": book_id}, headers=accountant
        )
        assert runs.status_code == 200
        assert runs.json()["total"] == 1

        evaluation = client.get(
            "/api/automation/evaluation", params={"book_id": book_id}, headers=accountant
        )
        assert evaluation.status_code == 200
        assert evaluation.json()["suggestions"]["total"] == 1
        assert evaluation.json()["confirmations"]["succeeded"] == 1

        denied_run = client.post(
            "/api/automation/tasks/bank-match/runs",
            headers=employee,
            json={"book_id": book_id},
        )
        assert denied_run.status_code in (403, 404), denied_run.text

        # 幂等重放
        replay = client.post(
            "/api/automation/tasks/document-classification/runs",
            headers=accountant,
            json={
                "book_id": book_id,
                "source_text": "收入确认：客户验收合格 2026-10-15 服务完成",
                "document_type": "income_confirmation",
                "document_date": "2026-10-15",
                "counterparty": "合成客户甲",
                "summary": "HTTP 收入确认",
                "amount": "100.00",
                "tax_amount": "13.00",
                "source_ref": "http-doc-1",
                "idempotency_key": "http-doc-run-0001",
            },
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["idempotent_replay"] is True
