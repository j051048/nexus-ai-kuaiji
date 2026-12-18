"""P2 C2–C4 出管模板/API 适配、银行流水回单与泛微 OA 单据导入业务联动。

覆盖：
- C2 出管合同、应收、实收、结算、付款台账通道：业务登记、来源关联校验、逐行回执；
- C3 银行流水/回单：按账号+流水号防重、落库银行流水行、五字段精确匹配自动登记匹配关系、
  未匹配/歧义转人工并进入异常池、后到流水自动重试人工匹配（异常项仍需人工确认）、
  人工确认核销时复用既有 subledger.match_bank_line（须复核权限与正式凭证分录，不自动过账）；
- C4 泛微 OA 已付款清单与审批结果：挂接付款台账、缺审批/金额不一致进入异常池；
- 日增量/月末全量、幂等、重复导入、错误重试、隔离、权限、审计、HTTP 路由与口径。
"""

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import CompanyCreate, CompanyMemberGrant
from app.connectors.models import BankWriteoffConfirm, ErrorRetry, ImportCreate
from app.connectors.service import ConnectorService
from app.documents.models import (
    DocumentApprove,
    DocumentCreate,
    DocumentLineInput,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import docs  # noqa: F401

CONTRACT_HEADER = "合同编号,客户名称,合同名称,签订日期,开始日期,结束日期,合同金额,合同状态"
RECEIVABLE_HEADER = "应收单号,合同编号,客户名称,应收日期,到期日期,应收金额,收款状态"
RECEIPT_HEADER = "收款单号,应收单号,合同编号,客户名称,收款日期,收款金额,银行流水号,收款方式"
SETTLEMENT_HEADER = "结算单号,合同编号,客户名称,结算日期,结算金额,发票号码,备注"
PAYMENT_HEADER = (
    "付款单号,供应商名称,供应商编码,收款账户,付款金额,付款日期,发票状态,发票号码,"
    "发票金额,预算编码,预算金额,核算科目编码,对方科目编码,来源链接"
)
BANK_STATEMENT_HEADER = "账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要"
BANK_RECEIPT_HEADER = "账号,流水号,交易日期,收付方向,回单金额,对方户名,回单编号"
OA_PAID_HEADER = (
    "付款单号,审批单号,供应商名称,供应商编码,收款账户,付款金额,付款日期,发票状态,"
    "发票号码,发票金额,预算编码,预算金额,核算科目编码,对方科目编码,来源链接"
)
OA_APPROVAL_HEADER = "审批单号,申请人,部门,审批金额,提交日期,审批日期,审批状态,事由"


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


def _service(docs):
    service = ConnectorService(docs.db)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    return service


def _import(
    service,
    actor,
    *,
    company_id,
    channel,
    filename,
    header,
    rows,
    book_id=None,
    sync_mode="incremental",
    idempotency_key=None,
    auto_run=True,
):
    payload = ImportCreate(
        company_id=company_id,
        channel=channel,
        book_id=book_id,
        sync_mode=sync_mode,
        filename=filename,
        content=_csv(header, rows),
        idempotency_key=idempotency_key,
        auto_run=auto_run,
    )
    return service.create_import(actor, payload)


def _pool_items_for(service, actor, company_id, channel):
    with service.db.transaction(actor=actor) as conn:
        return conn.execute(
            "SELECT * FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
            "AND source_type = 'manual' ORDER BY created_at, id",
            (actor.firm_id, company_id),
        ).fetchall()


def _channel_pool_rows(service, actor, company_id):
    with service.db.transaction(actor=actor) as conn:
        return conn.execute(
            "SELECT * FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
            "ORDER BY created_at, id",
            (actor.firm_id, company_id),
        ).fetchall()


def test_linked_channel_contract_and_adapter_validation():
    from app.connectors.adapters import BOOK_CHANNELS, LINKED_CHANNELS, get_adapter

    assert LINKED_CHANNELS == {
        "chuguan_contract",
        "chuguan_receivable",
        "chuguan_receipt",
        "chuguan_settlement",
        "chuguan_payment",
        "bank_statement",
        "bank_receipt",
        "weaver_oa_paid",
        "weaver_oa_approval",
    }
    assert BOOK_CHANNELS == {
        "chuguan_payment",
        "weaver_oa_paid",
        "bank_statement",
        "bank_receipt",
    }
    contract = get_adapter("chuguan_contract")
    parsed = contract.parse_row(
        {
            "contract_no": "HT-001",
            "customer_name": "合成客户",
            "contract_name": "合成合同",
            "signed_date": "2026-10-01",
            "start_date": "2026-10-01",
            "end_date": "2026-12-31",
            "amount": "1000.00",
            "status": "有效",
        }
    )
    assert parsed["external_key"] == "HT-001"
    assert parsed["record"]["amount_cents"] == 100000
    with pytest.raises(ValueError, match="合同金额须大于"):
        contract.parse_row(
            {"contract_no": "HT-BAD", "customer_name": "合成客户", "amount": "0"}
        )
    with pytest.raises(ValueError, match="结束日期不能早于开始日期"):
        contract.parse_row(
            {
                "contract_no": "HT-BAD2",
                "customer_name": "合成客户",
                "amount": "10.00",
                "start_date": "2026-10-02",
                "end_date": "2026-10-01",
            }
        )
    receipt = get_adapter("bank_receipt")
    with pytest.raises(ValueError, match="收付方向"):
        receipt.parse_row(
            {
                "account_no": "62220001",
                "serial_no": "S1",
                "trade_date": "2026-10-15",
                "direction": "其他",
                "amount": "10.00",
                "counterparty_name": "合成对方",
            }
        )
    approval = get_adapter("weaver_oa_approval")
    with pytest.raises(ValueError, match="审批通过的记录须填写审批日期"):
        approval.parse_row(
            {"approval_no": "SP-1", "amount": "10.00", "status": "已通过"}
        )
    parsed = approval.parse_row(
        {
            "approval_no": "SP-2",
            "amount": "10.00",
            "status": "待审批",
        }
    )
    assert parsed["record"]["status"] == "pending"


def test_chuguan_contracts_receivables_receipts_and_settlements_linkage(docs):
    company_id = _company_id(docs)
    service = _service(docs)

    contract = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_contract",
        filename="contracts.csv",
        header=CONTRACT_HEADER,
        rows=[
            "HT-001,合成客户,合成合同,2026-10-01,2026-10-01,2026-12-31,1000.00,有效",
        ],
    )
    assert contract["state"] == "completed"
    assert contract["accepted_rows"] == 1
    records = service.list_records(
        docs.manager, company_id, channel="chuguan_contract"
    )["records"]
    assert records[0]["external_key"] == "HT-001"
    assert records[0]["engine"] == "contract_register"
    assert records[0]["engine_status"] == "registered"

    receivable = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_receivable",
        filename="receivables.csv",
        header=RECEIVABLE_HEADER,
        rows=["YS-001,HT-001,合成客户,2026-10-05,2026-11-05,1000.00,未收"],
    )
    assert receivable["state"] == "completed"
    rows = service.list_records(
        docs.manager, company_id, channel="chuguan_receivable"
    )["records"]
    assert rows[0]["record"]["amount_cents"] == 100000
    assert rows[0]["record"]["status"] == "unpaid"
    assert {link["engine"] for link in rows[0]["links"]} >= {"contract_register"}

    receipt = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_receipt",
        filename="receipts.csv",
        header=RECEIPT_HEADER,
        rows=["SK-001,YS-001,HT-001,合成客户,2026-10-10,300.00,BANK-1,转账"],
    )
    assert receipt["state"] == "completed"
    settlement = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_settlement",
        filename="settlements.csv",
        header=SETTLEMENT_HEADER,
        rows=["JS-001,HT-001,合成客户,2026-10-12,300.00,FP-1,月结合同"],
    )
    assert settlement["state"] == "completed"
    receipt_rows = service.list_records(
        docs.manager, company_id, channel="chuguan_receipt"
    )["records"]
    engines = {link["engine"] for link in receipt_rows[0]["links"]}
    assert {"contract_register", "receivable_register"} <= engines

    missing = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_receivable",
        filename="receivables-missing.csv",
        header=RECEIVABLE_HEADER,
        rows=["YS-009,HT-404,合成客户,2026-10-05,2026-11-05,100.00,未收"],
    )
    assert missing["state"] == "completed"
    detail = service.get_import(docs.manager, missing["id"])
    assert detail["rows"][0]["state"] == "accepted"
    assert detail["rows"][0]["code"] == "exception"
    assert "合同号 HT-404 未在已登记出管合同中找到" in detail["rows"][0]["message"]
    pool = _channel_pool_rows(service, docs.manager, company_id)
    assert pool[0]["category"] == "source_missing"
    assert pool[0]["status"] == "open"

    bad = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_receivable",
        filename="receivables-bad.csv",
        header=RECEIVABLE_HEADER,
        rows=["YS-010,HT-001,合成客户,not-a-date,,abc,未知"],
    )
    assert bad["state"] == "failed"
    detail = service.get_import(docs.manager, bad["id"])
    assert detail["rows"][0]["state"] == "rejected"
    assert detail["errors"][0]["exception_item_id"]


def test_chuguan_payment_ledger_import_and_duplicate_import(docs):
    company_id = _company_id(docs)
    book_id = docs.book["id"]
    service = _service(docs)

    with pytest.raises(AccountingError) as denied:
        _import(
            service,
            docs.manager,
            company_id=company_id,
            channel="chuguan_payment",
            filename="payments.csv",
            header=PAYMENT_HEADER,
            rows=["FK-001,,合成供应商,,,100.00,2026-10-15,,,,,,,,"],
        )
    assert denied.value.status == 422
    assert "必须指定账套" in denied.value.detail

    content_row = (
        "FK-001,合成供应商,SUP-1,6222 0001,100.00,2026-10-15,已核验,FP-001,100.00,"
        "YS-01,100.00,6602,1002,https://example.test/oa/fk-001"
    )
    first = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_payment",
        book_id=book_id,
        filename="payments.csv",
        header=PAYMENT_HEADER,
        rows=[content_row],
        idempotency_key="chuguan-payment-001",
    )
    assert first["state"] == "completed"
    assert first["book_id"] == book_id
    records = service.list_records(
        docs.manager, company_id, channel="chuguan_payment", book_id=book_id
    )["records"]
    assert records[0]["engine"] == "payment_ledger"
    assert records[0]["engine_status"] == "linked"
    links = records[0]["links"]
    entry_id = links[0]["entity_id"]
    with docs.db.transaction(actor=docs.manager) as conn:
        entry = conn.execute(
            "SELECT * FROM payment_ledger_entries WHERE id = ?", (entry_id,)
        ).fetchone()
        assert entry["status"] == "imported"
        assert entry["source_type"] == "oa_paid_list"
        assert entry["amount_cents"] == 10000
        assert entry["book_id"] == book_id
        assert entry["period"] == "2026-10"
        assert entry["source_url"] == "https://example.test/oa/fk-001"
        audit = conn.execute(
            "SELECT action FROM ledger_audit_events WHERE entity_id = ?", (entry_id,)
        ).fetchone()
        assert audit["action"] == "imported"

    again = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_payment",
        book_id=book_id,
        filename="payments.csv",
        header=PAYMENT_HEADER,
        rows=[content_row],
        idempotency_key="chuguan-payment-001",
    )
    assert again["id"] == first["id"]
    assert again["idempotent"] is True

    repeat = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_payment",
        book_id=book_id,
        filename="payments-again.csv",
        header=PAYMENT_HEADER,
        rows=[content_row],
        idempotency_key="chuguan-payment-002",
    )
    assert repeat["state"] == "completed"
    assert repeat["duplicate_rows"] == 1
    with docs.db.transaction(actor=docs.manager) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM payment_ledger_entries WHERE book_id = ?", (book_id,)
        ).fetchone()[0]
    assert count == 1

    missing_mapping = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_payment",
        book_id=book_id,
        filename="payments-missing.csv",
        header=PAYMENT_HEADER,
        rows=["FK-002,合成供应商,,,50.00,2026-10-16,none,,,FP-002,,,,"],
    )
    assert missing_mapping["state"] == "completed"
    detail = service.get_import(docs.manager, missing_mapping["id"])
    assert detail["rows"][0]["code"] == "exception"
    assert "缺少核算科目映射" in detail["rows"][0]["message"]
    pool = _channel_pool_rows(service, docs.manager, company_id)
    assert pool[0]["category"] == "incomplete"
    assert pool[0]["status"] == "open"
    with docs.db.transaction(actor=docs.manager) as conn:
        entry = conn.execute(
            "SELECT * FROM payment_ledger_entries WHERE source_ref LIKE '%FK-002%'"
        ).fetchone()
        assert entry["status"] == "exception"
        assert "缺少核算科目映射" in entry["exception_reason"]


def test_bank_statement_receipt_exact_match_and_manual_exception(docs):
    company_id = _company_id(docs)
    book_id = docs.book["id"]
    service = _service(docs)

    statement = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="bank-statement.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,BS-001,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"],
    )
    assert statement["state"] == "completed"
    with docs.db.transaction(actor=docs.manager) as conn:
        lines = conn.execute(
            "SELECT * FROM bank_statement_lines WHERE book_id = ?", (book_id,)
        ).fetchall()
    assert len(lines) == 1
    assert lines[0]["external_ref"] == "62220001|BS-001"
    assert lines[0]["amount_cents"] == 50000
    assert lines[0]["status"] == "unmatched"
    assert lines[0]["description"] == "合成客户甲 BS-001"
    records = service.list_records(
        docs.manager, company_id, channel="bank_statement", book_id=book_id
    )["records"]
    assert records[0]["engine"] == "bank_statement"
    assert records[0]["links"][0]["entity_id"] == lines[0]["id"]

    receipt = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="bank-receipt.csv",
        header=BANK_RECEIPT_HEADER,
        rows=["62220001,BS-001,2026-10-15,收入,500.00,合成客户甲,HD-001"],
    )
    assert receipt["state"] == "completed"
    matches = service.list_bank_matches(
        docs.manager, company_id, book_id=book_id, status="matched"
    )
    assert matches["total"] == 1
    assert matches["matches"][0]["status"] == "matched"
    assert matches["matches"][0]["statement_line_id"] == lines[0]["id"]
    assert matches["matches"][0]["reason"] == ""
    receipt_records = service.list_records(
        docs.manager, company_id, channel="bank_receipt", book_id=book_id
    )["records"]
    assert receipt_records[0]["engine"] == "bank_receipt_match"
    assert receipt_records[0]["engine_status"] == "matched"

    manual = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="bank-receipt-manual.csv",
        header=BANK_RECEIPT_HEADER,
        rows=["62220001,BS-999,2026-10-16,支出,80.00,合成供应商乙,HD-002"],
    )
    assert manual["state"] == "completed"
    detail = service.get_import(docs.manager, manual["id"])
    assert detail["rows"][0]["code"] == "exception"
    assert "回单未能自动匹配（no_candidate）" in detail["rows"][0]["message"]
    manual_matches = service.list_bank_matches(
        docs.manager, company_id, book_id=book_id, status="manual"
    )
    assert manual_matches["total"] == 1
    assert manual_matches["matches"][0]["reason"] == "no_candidate"
    pool_before = _channel_pool_rows(service, docs.manager, company_id)
    assert pool_before[0]["category"] == "source_missing"
    assert pool_before[0]["status"] == "open"
    item_id = pool_before[0]["id"]
    assert manual_matches["matches"][0]["exception_item_id"] == item_id

    late_statement = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="bank-statement-late.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,BS-999,2026-10-16,支出,80.00,500.00,合成供应商乙,付款"],
    )
    assert late_statement["state"] == "completed"
    matched_after = service.list_bank_matches(
        docs.manager, company_id, book_id=book_id, status="matched"
    )
    assert matched_after["total"] == 2
    assert any(
        item["receipt_external_key"] == "62220001|BS-999"
        for item in matched_after["matches"]
    )
    with docs.db.transaction(actor=docs.manager) as conn:
        item = conn.execute(
            "SELECT * FROM exception_pool_items WHERE id = ?", (item_id,)
        ).fetchone()
        assert item["status"] == "open"
        event = conn.execute(
            "SELECT * FROM exception_pool_events WHERE item_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        assert event["action"] == "commented"
        assert "精确匹配" in event["note"]

    wrong_period = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="bank-statement-period.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,BS-777,2026-09-30,收入,10.00,,合成客户丙,跨期"],
    )
    assert wrong_period["state"] == "completed"
    detail = service.get_import(docs.manager, wrong_period["id"])
    assert detail["rows"][0]["code"] == "exception"
    assert "不属于账套期间 2026-10" in detail["rows"][0]["message"]
    with docs.db.transaction(actor=docs.manager) as conn:
        line_count = conn.execute(
            "SELECT COUNT(*) FROM bank_statement_lines WHERE external_ref = '62220001|BS-777'"
        ).fetchone()[0]
    assert line_count == 0


def test_weaver_oa_approval_and_paid_list_exceptions(docs):
    company_id = _company_id(docs)
    book_id = docs.book["id"]
    service = _service(docs)

    approval = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="weaver_oa_approval",
        filename="oa-approvals.csv",
        header=OA_APPROVAL_HEADER,
        rows=[
            "SP-001,张合成,财务部,100.00,2026-10-01,2026-10-02,已通过,付款审批",
            "SP-002,李合成,采购部,200.00,2026-10-01,,已驳回,付款审批",
            "SP-003,张合成,财务部,300.00,2026-10-01,2026-10-02,已通过,付款审批",
        ],
    )
    assert approval["state"] == "completed"
    records = service.list_records(
        docs.manager, company_id, channel="weaver_oa_approval"
    )["records"]
    assert {item["external_key"] for item in records} == {"SP-001", "SP-002", "SP-003"}
    assert records[0]["engine"] == "oa_approval"
    assert records[0]["engine_status"] == "registered"

    mapped = (
        ",,合成供应商,SUP-1,,100.00,2026-10-15,none,,,YS-01,100.00,6602,1002,"
        "https://example.test/oa/paid-1"
    )
    missing_approval = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="weaver_oa_paid",
        book_id=book_id,
        filename="oa-paid-missing-approval.csv",
        header=OA_PAID_HEADER,
        rows=[f"FK-101{ mapped}"],
    )
    assert missing_approval["state"] == "failed"
    detail = service.get_import(docs.manager, missing_approval["id"])
    assert detail["rows"][0]["state"] == "rejected"
    assert "审批单号不能为空" in detail["rows"][0]["message"]
    assert detail["errors"][0]["exception_item_id"]

    mismatch = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="weaver_oa_paid",
        book_id=book_id,
        filename="oa-paid-mismatch.csv",
        header=OA_PAID_HEADER,
        rows=["FK-102,SP-001,合成供应商,SUP-1,,200.00,2026-10-15,none,,,YS-01,200.00,6602,1002,"],
    )
    assert mismatch["state"] == "completed"
    detail = service.get_import(docs.manager, mismatch["id"])
    assert detail["rows"][0]["code"] == "exception"
    assert "OA 审批金额" in detail["rows"][0]["message"]
    assert "不一致" in detail["rows"][0]["message"]

    not_approved = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="weaver_oa_paid",
        book_id=book_id,
        filename="oa-paid-rejected.csv",
        header=OA_PAID_HEADER,
        rows=["FK-103,SP-002,合成供应商,SUP-1,,200.00,2026-10-15,none,,,YS-01,200.00,6602,1002,"],
    )
    assert not_approved["state"] == "completed"
    detail = service.get_import(docs.manager, not_approved["id"])
    assert "未通过审批" in detail["rows"][0]["message"]

    unknown = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="weaver_oa_paid",
        book_id=book_id,
        filename="oa-paid-unknown.csv",
        header=OA_PAID_HEADER,
        rows=["FK-104,SP-999,合成供应商,SUP-1,,100.00,2026-10-15,none,,,YS-01,100.00,6602,1002,"],
    )
    detail = service.get_import(docs.manager, unknown["id"])
    assert "OA 审批结果尚未导入" in detail["rows"][0]["message"]

    ok = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="weaver_oa_paid",
        book_id=book_id,
        filename="oa-paid-ok.csv",
        header=OA_PAID_HEADER,
        rows=[
            "FK-105,SP-001,合成供应商,SUP-1,,100.00,2026-10-15,none,,,YS-01,100.00,6602,1002,",
            "FK-106,SP-003,独立供应商,SUP-3,,300.00,2026-10-16,none,,,YS-03,300.00,6602,1002,",
        ],
    )
    assert ok["state"] == "completed"
    detail = service.get_import(docs.manager, ok["id"])
    assert detail["rows"][0]["code"] == ""
    pool = _channel_pool_rows(service, docs.manager, company_id)
    categories = {row["category"] for row in pool}
    assert "approval_missing" in categories
    assert "amount_mismatch" in categories
    assert all(row["status"] == "open" for row in pool)
    with docs.db.transaction(actor=docs.manager) as conn:
        entry = conn.execute(
            "SELECT * FROM payment_ledger_entries WHERE source_ref = 'weaver_oa_paid:FK-105'"
        ).fetchone()
        assert entry["status"] == "imported"
        assert entry["exception_reason"] == ""
        source = conn.execute(
            "SELECT approved_period,source_status FROM payment_sources WHERE id=?",
            (entry["funding_source_id"],),
        ).fetchone()
        assert source["approved_period"] == "2026-10"
        # SP-001 was already flagged by FK-102. A later import must not clear it.
        assert source["source_status"] == "manual_review"
        clean = conn.execute(
            "SELECT * FROM payment_sources WHERE book_id=? AND source_key='oa_approval:SP-003'",
            (book_id,),
        ).fetchone()
        assert clean["approved_period"] == "2026-10"
        assert clean["source_status"] == "already_paid"
        assert clean["paid_amount_cents"] == 30000
        rejected = conn.execute(
            "SELECT * FROM payment_ledger_entries WHERE source_ref = 'weaver_oa_paid:FK-102'"
        ).fetchone()
        assert rejected["status"] == "exception"
        assert "OA 审批金额" in rejected["exception_reason"]


def test_full_mode_summary_and_retry_corrections(docs):
    company_id = _company_id(docs)
    service = _service(docs)

    first = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_contract",
        filename="contracts-full-1.csv",
        header=CONTRACT_HEADER,
        rows=[
            "HT-001,合成客户,合同一,2026-10-01,2026-10-01,2026-12-31,100.00,有效",
            "HT-002,合成客户,合同二,2026-10-01,2026-10-01,2026-12-31,200.00,有效",
        ],
        sync_mode="full",
    )
    assert first["state"] == "completed"
    summary = service.get_import(docs.manager, first["id"])["summary"]
    assert summary["mode"] == "full"
    assert summary["current_key_count"] == 2
    assert summary["added_count"] == 2
    assert summary["missing_count"] == 0

    second = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_contract",
        filename="contracts-full-2.csv",
        header=CONTRACT_HEADER,
        rows=[
            "HT-002,合成客户,合同二,2026-10-01,2026-10-01,2026-12-31,200.00,有效",
            "HT-003,合成客户,合同三,2026-10-01,2026-10-01,2026-12-31,300.00,有效",
        ],
        sync_mode="full",
    )
    assert second["state"] == "completed"
    summary = service.get_import(docs.manager, second["id"])["summary"]
    assert summary["previous_import_id"] == first["id"]
    assert summary["added_count"] == 1
    assert summary["added_keys"] == ["HT-003"]
    assert summary["missing_count"] == 1
    assert summary["missing_keys"] == ["HT-001"]

    bad = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="chuguan_receivable",
        filename="receivables-bad-row.csv",
        header=RECEIVABLE_HEADER,
        rows=["YS-020,HT-001,合成客户,2026-10-05,2026-11-05,abc,未收"],
    )
    assert bad["state"] == "failed"
    detail = service.get_import(docs.manager, bad["id"])
    error = detail["errors"][0]
    assert error["state"] == "open"
    retried = service.retry_error(
        docs.manager,
        error["id"],
        ErrorRetry(
            expected_version=error["version"],
            corrections={"amount": "100.00"},
        ),
    )
    assert retried["resolved"] is True
    assert retried["error"]["state"] == "resolved"
    assert retried["error"]["resolution_code"] == "corrected"
    assert retried["import"]["accepted_rows"] == 1
    records = service.list_records(
        docs.manager, company_id, channel="chuguan_receivable"
    )["records"]
    assert any(item["external_key"] == "YS-020" for item in records)


def test_connector_business_isolation_permissions_and_overview(docs):
    company_id = _company_id(docs)
    service = _service(docs)
    _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=docs.book["id"],
        filename="iso.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,ISO-1,2026-10-15,收入,10.00,,合成对方,货款"],
    )
    overview = service.overview(docs.manager, company_id)
    assert overview["rows"]["accepted"] >= 1
    assert overview["rows"]["rejected"] == 0
    assert overview["exception_rate"]["value"] == 0.0
    assert overview["exception_rate"]["display"] == "0.00%"

    with pytest.raises(AccountingError) as denied:
        _import(
            service,
            docs.creator,
            company_id=company_id,
            channel="bank_statement",
            book_id=docs.book["id"],
            filename="deny.csv",
            header=BANK_STATEMENT_HEADER,
            rows=["62220001,DENY-1,2026-10-15,收入,10.00,,合成对方,货款"],
        )
    assert denied.value.status == 403

    other = DirectoryService(docs.db).create_company(
        docs.manager, CompanyCreate(name="合成隔离企业")
    )
    # 新公司没有业务记录，返回空列表；对非成员访问应被拒绝
    empty = service.list_records(docs.manager, other["id"])
    assert empty["total"] == 0
    with pytest.raises(AccountingError) as member_denied:
        service.list_records(docs.creator, other["id"])
    assert member_denied.value.status == 404

    with pytest.raises(AccountingError) as wrong_book:
        _import(
            service,
            docs.manager,
            company_id=company_id,
            channel="bank_statement",
            book_id="not-a-book",
            filename="wrong-book.csv",
            header=BANK_STATEMENT_HEADER,
            rows=["62220001,WB-1,2026-10-15,收入,10.00,,合成对方,货款"],
        )
    assert wrong_book.value.status in (403, 404)


def test_http_c2c4_business_routes(tmp_path):
    app = create_app(
        tmp_path / "connectors-c2c4-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        reviewer = _http_auth(client, "reviewer")
        workbench = client.get("/api/workbench", headers=accountant).json()
        books = workbench["books"]
        company_id = books[0]["company_id"]
        book_id = books[0]["id"]

        adapters = client.get("/api/connectors/adapters", headers=accountant).json()
        by_channel = {item["channel"]: item for item in adapters["adapters"]}
        assert by_channel["chuguan_payment"]["business_linkage"] is True
        assert by_channel["chuguan_payment"]["requires_book"] is True
        assert by_channel["bank_receipt"]["business_linkage"] is True
        assert by_channel["chuguan_contract"]["business_linkage"] is True
        assert by_channel["chuguan_contract"]["requires_book"] is False

        denied = client.post(
            "/api/connectors/imports",
            headers=accountant,
            json={
                "company_id": company_id,
                "channel": "bank_statement",
                "filename": "denied.csv",
                "content": _csv(
                    BANK_STATEMENT_HEADER,
                    ["62220001,H-1,2026-10-15,收入,10.00,,合成对方,货款"],
                ),
                "idempotency_key": "http-c3-nobook-001",
            },
        )
        assert denied.status_code == 422, denied.text

        created = client.post(
            "/api/connectors/imports",
            headers=accountant,
            json={
                "company_id": company_id,
                "channel": "bank_statement",
                "book_id": book_id,
                "filename": "http-statement.csv",
                "content": _csv(
                    BANK_STATEMENT_HEADER,
                    ["62220001,H-2,2026-10-15,收入,10.00,,合成对方,货款"],
                ),
                "idempotency_key": "http-c3-statement-001",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["state"] == "completed"
        assert body["book_id"] == book_id
        assert body["rows"][0]["state"] == "accepted"

        records = client.get(
            "/api/connectors/records",
            params={"company_id": company_id, "channel": "bank_statement"},
            headers=reviewer,
        )
        assert records.status_code == 200, records.text
        assert records.json()["total"] == 1
        assert records.json()["records"][0]["engine"] == "bank_statement"
        matches = client.get(
            "/api/connectors/bank-matches",
            params={"company_id": company_id, "book_id": book_id},
            headers=reviewer,
        )
        assert matches.status_code == 200, matches.text
        assert matches.json()["total"] == 0
        bad_status = client.get(
            "/api/connectors/bank-matches",
            params={"company_id": company_id, "status": "bogus"},
            headers=reviewer,
        )
        assert bad_status.status_code == 422
        missing_match = client.post(
            "/api/connectors/bank-matches/not-a-match/confirm-writeoff",
            headers=reviewer,
            json={"voucher_line_id": "voucher-line-x"},
        )
        assert missing_match.status_code == 404, missing_match.text
        empty_line = client.post(
            "/api/connectors/bank-matches/not-a-match/confirm-writeoff",
            headers=reviewer,
            json={"voucher_line_id": ""},
        )
        assert empty_line.status_code == 422, empty_line.text


def _posted_voucher_for(docs, *, lines, summary):
    created = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary=summary,
            counterparty="合成客户甲",
            lines=lines,
        ),
    )
    submitted = docs.service.submit(
        docs.creator,
        docs.book["id"],
        created["id"],
        DocumentSubmit(expected_version=created["version"]),
    )
    approved = docs.service.approve(
        docs.reviewer,
        docs.book["id"],
        created["id"],
        DocumentApprove(expected_version=submitted["version"], note="核对无误"),
    )
    docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        created["id"],
        DocumentVoucherRequest(expected_version=approved["version"]),
    )
    posted = docs.service.review_voucher(
        docs.reviewer,
        docs.book["id"],
        created["id"],
        DocumentVoucherReview(expected_version=approved["version"], reason="凭证核对无误"),
    )
    return posted["vouchers"]["generation"]["voucher"]["id"]


def test_bank_receipt_writeoff_confirmation_reuses_subledger_and_preserves_review(docs):
    company_id = _company_id(docs)
    book_id = docs.book["id"]
    service = _service(docs)

    income_voucher_id = _posted_voucher_for(
        docs,
        summary="合成银行回单核销收入凭证",
        lines=[
            DocumentLineInput(
                summary="银行存款", account_code="1002", amount="500.00", direction="debit"
            ),
            DocumentLineInput(
                summary="主营业务收入", account_code="6001", amount="500.00", direction="credit"
            ),
        ],
    )
    expense_voucher_id = _posted_voucher_for(
        docs,
        summary="合成银行回单核销费用凭证",
        lines=[
            DocumentLineInput(
                summary="管理费用", account_code="6602", amount="80.00", direction="debit"
            ),
            DocumentLineInput(
                summary="银行存款", account_code="1002", amount="80.00", direction="credit"
            ),
        ],
    )
    with docs.db.transaction(actor=docs.manager) as conn:
        income_bank_line = conn.execute(
            "SELECT * FROM voucher_lines WHERE voucher_id = ? AND code_snapshot = '1002'",
            (income_voucher_id,),
        ).fetchone()
        income_other_line = conn.execute(
            "SELECT * FROM voucher_lines WHERE voucher_id = ? AND code_snapshot = '6001'",
            (income_voucher_id,),
        ).fetchone()
        expense_bank_line = conn.execute(
            "SELECT * FROM voucher_lines WHERE voucher_id = ? AND code_snapshot = '1002'",
            (expense_voucher_id,),
        ).fetchone()
    assert income_bank_line["debit_cents"] == 50000
    assert expense_bank_line["credit_cents"] == 8000

    statement = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="writeoff-statement.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,BS-101,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"],
    )
    assert statement["state"] == "completed"
    manual_receipt = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="writeoff-receipt-manual.csv",
        header=BANK_RECEIPT_HEADER,
        rows=["62220001,BS-202,2026-10-16,支出,80.00,合成供应商乙,HD-202"],
    )
    assert manual_receipt["state"] == "completed"
    late_statement = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_statement",
        book_id=book_id,
        filename="writeoff-statement-late.csv",
        header=BANK_STATEMENT_HEADER,
        rows=["62220001,BS-202,2026-10-16,支出,80.00,920.00,合成供应商乙,付款"],
    )
    assert late_statement["state"] == "completed"
    receipt = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="writeoff-receipt.csv",
        header=BANK_RECEIPT_HEADER,
        rows=["62220001,BS-101,2026-10-15,收入,500.00,合成客户甲,HD-101"],
    )
    assert receipt["state"] == "completed"

    matches = service.list_bank_matches(
        docs.manager, company_id, book_id=book_id, status="matched"
    )
    assert matches["total"] == 2
    by_key = {item["receipt_external_key"]: item for item in matches["matches"]}
    income_match = by_key["62220001|BS-101"]
    expense_match = by_key["62220001|BS-202"]
    assert income_match["writeoff_confirmed"] is False
    assert income_match["writeoff"] is None
    pool_item_id = expense_match["exception_item_id"]
    assert pool_item_id
    with docs.db.transaction(actor=docs.manager) as conn:
        for match in (income_match, expense_match):
            line = conn.execute(
                "SELECT * FROM bank_statement_lines WHERE id = ?",
                (match["statement_line_id"],),
            ).fetchone()
            assert line["status"] == "unmatched"
            assert line["matched_voucher_line_id"] is None
        item = conn.execute(
            "SELECT status FROM exception_pool_items WHERE id = ?", (pool_item_id,)
        ).fetchone()
        assert item["status"] == "open"

    # No review permission: cannot confirm write-off.
    with pytest.raises(AccountingError) as denied:
        service.confirm_bank_writeoff(
            docs.creator,
            income_match["id"],
            BankWriteoffConfirm(voucher_line_id=income_bank_line["id"]),
        )
    assert denied.value.status == 403
    # A non bank/cash formal voucher line is rejected by the existing subledger rule.
    with pytest.raises(AccountingError) as wrong_line:
        service.confirm_bank_writeoff(
            docs.reviewer,
            income_match["id"],
            BankWriteoffConfirm(voucher_line_id=income_other_line["id"]),
        )
    assert wrong_line.value.status == 422
    # An amount mismatch is rejected and the statement line stays unmatched.
    with pytest.raises(AccountingError) as wrong_amount:
        service.confirm_bank_writeoff(
            docs.reviewer,
            expense_match["id"],
            BankWriteoffConfirm(voucher_line_id=income_bank_line["id"]),
        )
    assert wrong_amount.value.status == 409
    with docs.db.transaction(actor=docs.manager) as conn:
        line = conn.execute(
            "SELECT status FROM bank_statement_lines WHERE id = ?",
            (expense_match["statement_line_id"],),
        ).fetchone()
        assert line["status"] == "unmatched"
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM connector_record_links WHERE engine = 'subledger'"
            ).fetchone()[0]
            == 0
        )

    confirmed = service.confirm_bank_writeoff(
        docs.reviewer,
        income_match["id"],
        BankWriteoffConfirm(
            voucher_line_id=income_bank_line["id"], note="核对正式凭证后确认核销"
        ),
    )
    assert confirmed["status"] == "writeoff_confirmed"
    assert confirmed["idempotent"] is False
    assert confirmed["writeoff"]["voucher_line_id"] == income_bank_line["id"]
    with docs.db.transaction(actor=docs.manager) as conn:
        line = conn.execute(
            "SELECT * FROM bank_statement_lines WHERE id = ?",
            (income_match["statement_line_id"],),
        ).fetchone()
        assert line["status"] == "matched"
        assert line["matched_voucher_line_id"] == income_bank_line["id"]
        links = conn.execute(
            "SELECT * FROM connector_record_links WHERE engine = 'subledger' "
            "AND entity_type = 'bank_statement_line' AND entity_id = ?",
            (income_match["statement_line_id"],),
        ).fetchall()
        assert len(links) == 1
        audit = conn.execute(
            "SELECT * FROM connector_audit_events WHERE action = 'bank_writeoff.confirmed'"
        ).fetchall()
        assert len(audit) == 1
        assert audit[0]["channel"] == "bank_receipt"
        assert audit[0]["object_id"] == income_match["id"]

    refreshed = service.list_bank_matches(
        docs.manager, company_id, book_id=book_id, status="matched"
    )
    target = next(item for item in refreshed["matches"] if item["id"] == income_match["id"])
    assert target["writeoff_confirmed"] is True
    assert target["writeoff"]["voucher_line_id"] == income_bank_line["id"]

    repeated = service.confirm_bank_writeoff(
        docs.reviewer,
        income_match["id"],
        BankWriteoffConfirm(voucher_line_id=income_bank_line["id"]),
    )
    assert repeated["idempotent"] is True
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM connector_record_links WHERE engine = 'subledger'"
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM connector_audit_events WHERE action = 'bank_writeoff.confirmed'"
            ).fetchone()[0]
            == 1
        )
    with pytest.raises(AccountingError) as rebound:
        service.confirm_bank_writeoff(
            docs.reviewer,
            income_match["id"],
            BankWriteoffConfirm(voucher_line_id=expense_bank_line["id"]),
        )
    assert rebound.value.status == 409

    # A fuzzy/manual match cannot be confirmed; it stays for exception pool handling.
    manual = _import(
        service,
        docs.manager,
        company_id=company_id,
        channel="bank_receipt",
        book_id=book_id,
        filename="writeoff-receipt-manual-only.csv",
        header=BANK_RECEIPT_HEADER,
        rows=["62220001,BS-909,2026-10-17,收入,12.00,合成客户丁,HD-909"],
    )
    assert manual["state"] == "completed"
    manual_matches = service.list_bank_matches(
        docs.manager, company_id, book_id=book_id, status="manual"
    )
    assert manual_matches["total"] == 1
    with pytest.raises(AccountingError) as manual_error:
        service.confirm_bank_writeoff(
            docs.reviewer,
            manual_matches["matches"][0]["id"],
            BankWriteoffConfirm(voucher_line_id=income_bank_line["id"]),
        )
    assert manual_error.value.status == 409
    assert "模糊匹配" in manual_error.value.detail

    # A retried manual match that was later exact-matched can be confirmed, and
    # the exception item gets a comment but stays open for human handling.
    expense_confirmed = service.confirm_bank_writeoff(
        docs.reviewer,
        expense_match["id"],
        BankWriteoffConfirm(voucher_line_id=expense_bank_line["id"], note="费用付款核对"),
    )
    assert expense_confirmed["status"] == "writeoff_confirmed"
    with docs.db.transaction(actor=docs.manager) as conn:
        line = conn.execute(
            "SELECT * FROM bank_statement_lines WHERE id = ?",
            (expense_match["statement_line_id"],),
        ).fetchone()
        assert line["status"] == "matched"
        assert line["matched_voucher_line_id"] == expense_bank_line["id"]
        item = conn.execute(
            "SELECT * FROM exception_pool_items WHERE id = ?", (pool_item_id,)
        ).fetchone()
        assert item["status"] == "open"
        event = conn.execute(
            "SELECT * FROM exception_pool_events WHERE item_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (pool_item_id,),
        ).fetchone()
        assert event["action"] == "commented"
        assert "人工确认核销" in event["note"]
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM connector_record_links WHERE engine = 'subledger'"
            ).fetchone()[0]
            == 2
        )

    audit_view = service.list_audit(docs.manager, company_id, channel="bank_receipt")
    assert any(
        item["action"] == "bank_writeoff.confirmed" for item in audit_view["events"]
    )
