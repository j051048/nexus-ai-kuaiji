"""Exercise real source relations. Never infer links from the displayed text."""

import pytest
from app.accounting.domain import AccountingError
from app.automation.models import DocumentClassificationRequest
from app.automation.service import AutomationService
from app.connectors.models import ImportCreate
from app.connectors.service import ConnectorService
from app.exception_pool.service import ExceptionPoolService
from test_c1_connectors import INVOICE_HEADER, _company_id, _join_company
from test_p1_02_document_vouchers import docs  # noqa: F401
from test_opt07_writeoff import case as bank_case, _import_receipt  # noqa: F401


def verify_error(db, owner, cid, bid):
    batch = ConnectorService(db).create_import(
        owner,
        ImportCreate(
            company_id=cid,
            book_id=bid,
            channel="tax_invoice_list",
            filename="合成.csv",
            content=INVOICE_HEADER
            + "\n310001,BAD-T61,2026-10-17,合成销方,合成购方,abc,0.00,0.00,正常",
            idempotency_key="t61-connector-error",
        ),
    )
    error = batch["errors"][0]
    pool = ExceptionPoolService(db)
    item = pool.get(owner, error["exception_item_id"])
    trace = item["traces"][0]
    assert trace["trace_type"] == "connector_error"
    assert trace["book_id"] == bid
    assert trace["error_id"] == error["id"]
    assert trace["import_id"] == batch["id"] and trace["row_number"] == 2
    assert "raw" not in trace and "raw_json" not in trace
    return item


def test_import_error_scoped_to_book_after_access_revoked(docs):
    item = verify_error(docs.db, docs.manager, _company_id(docs), docs.book["id"])
    _join_company(docs, docs.editor, "finance")
    connector = ConnectorService(docs.db)
    trace = item["traces"][0]
    assert connector.get_error(docs.editor, trace["error_id"])["row_number"] == 2
    connector.create_import(
        docs.manager,
        ImportCreate(
            company_id=item["company_id"],
            book_id=docs.book["id"],
            channel="tax_invoice_list",
            filename="合成2.csv",
            content=INVOICE_HEADER
            + "\n310001,GOOD-T61,2026-10-17,合成销方,合成购方,1.00,0.00,1.00,正常",
            idempotency_key="t61-connector-record",
        ),
    )
    assert connector.list_records(docs.editor, item["company_id"])["total"] == 1
    pool = ExceptionPoolService(docs.db)
    assert pool.get(docs.editor, item["id"])["traces"][0]["available"]
    with docs.db.transaction(actor=docs.manager) as conn:
        conn.execute(
            "DELETE FROM book_access WHERE book_id=? AND user_id=?",
            (docs.book["id"], docs.editor.user_id),
        )
    with pytest.raises(AccountingError):
        connector.get_error(docs.editor, trace["error_id"])
    with pytest.raises(AccountingError):
        connector.get_import(docs.editor, trace["import_id"])
    assert connector.list_errors(docs.editor, item["company_id"])["total"] == 0
    assert connector.list_imports(docs.editor, item["company_id"])["total"] == 0
    assert connector.list_records(docs.editor, item["company_id"])["total"] == 0
    with pytest.raises(AccountingError):
        pool.get(docs.editor, item["id"])
    assert item["id"] not in {
        i["id"] for i in pool.list(docs.editor, company_id=item["company_id"])["items"]
    }


def test_reverse_link_uses_the_exact_source_even_if_titles_match(docs):
    from test_b8_b9_exception_pool_metrics import DocumentExceptionCreate, _approved_document

    company = _company_id(docs)
    _join_company(docs, docs.creator, "employee")
    ids = []
    for _ in range(2):
        original = _approved_document(docs, summary="T61逆向")
        exc = docs.service.add_exception(
            docs.creator,
            docs.book["id"],
            original["id"],
            DocumentExceptionCreate(category="amount_mismatch", reason="原件与单据金额不符"),
        )
        ids.append(exc["exceptions"][0]["id"])
    pool = ExceptionPoolService(docs.db)
    pool.sync(docs.manager, company_id=company)
    for source_id in ids:
        page = pool.list(
            docs.manager, company_id=company, source_type="document", source_id=source_id
        )
        assert page["total"] == 1 and page["items"][0]["source_id"] == source_id
    assert not pool.list(docs.manager, company_id=company, source_type="document", source_id="%")[
        "items"
    ]


def test_manual_review_opens_its_own_suggestion(docs):
    classification = AutomationService(docs.db).run_document_classification(
        docs.manager,
        DocumentClassificationRequest(
            book_id=docs.book["id"],
            source_text="收入确认：合成客户甲验收合格",
            document_type="income_confirmation",
            document_date="2026-10-15",
            counterparty="合成客户甲",
            summary="缺金额的收入确认",
            source_ref="doc-missing-amount",
        ),
    )
    suggestion = classification["suggestions"][0]
    item = ExceptionPoolService(docs.db).get(docs.manager, suggestion["exception_item_id"])
    trace = item["traces"][0]
    assert trace["trace_type"] == "automation"
    assert trace["suggestion_id"] == suggestion["id"]
    assert trace["task_type"] == "document_classification"


def test_writeoff_points_to_import_row_not_a_guessed_receipt(bank_case):
    result = _import_receipt(
        bank_case,
        "chengdu_bank",
        [
            "CD-CROSS,2026-09-30,收款,合成客户甲,622200001111,合成回单公司,622200009999,50.00,规费,跨期回单,HT-2026-01"
        ],
        key="t61-bank-test-0001",
        filename="chengdu-cross.csv",
    )
    issue = result["exceptions"][0]
    trace = ExceptionPoolService(bank_case.db).get(bank_case.manager, issue["pool_item_id"])[
        "traces"
    ][0]
    assert trace["trace_type"] == "writeoff"
    assert trace["exception_id"] == issue["exception_id"]
    assert trace["file_id"] == result["file"]["id"]
    assert trace["data_row"] == 1  # 专用银行导入按数据行计数，不包括表头
