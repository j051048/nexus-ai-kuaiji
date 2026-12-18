import pytest
from app.accounting.domain import AccountingError
from app.connectors.models import ImportCreate
from test_c2c4_connectors_business import _service, _company_id, docs, CONTRACT_HEADER  # noqa: F401


def test_cannot_replay_changed_amount_and_preview_does_not_register(docs):
    svc = _service(docs)
    p = ImportCreate(
        company_id=_company_id(docs),
        book_id=docs.book["id"],
        channel="chuguan_contract",
        filename="合同.csv",
        idempotency_key="original-contract",
        content=CONTRACT_HEADER
        + "\nHT-1,张三,车辆合同,2026-10-01,2026-10-01,2026-12-31,800.00,有效",
    )
    result = svc.preview_import(docs.editor, p)
    assert not result["errors"]
    with docs.db.transaction(actor=docs.manager) as conn:
        assert not conn.execute("SELECT 1 FROM connector_imports").fetchone()
    changed = p.model_copy(update={"content": p.content.replace("800.", "900.")})
    with pytest.raises(AccountingError):
        svc.create_import(docs.editor, changed, preview=result["fingerprint"])
    first = svc.create_import(docs.editor, p, preview=result["fingerprint"])
    assert first["accepted_rows"] == 1
    with pytest.raises(AccountingError):
        svc.create_import(docs.editor, changed)


def test_receivable_income_is_one_traced_draft_only(docs):
    from app.connectors.income import Income
    from test_c2c4_connectors_business import RECEIVABLE_HEADER

    book = docs.book["id"]
    svc = _service(docs)
    service = Income(docs.db)

    def load(channel, content):
        svc.create_import(
            docs.editor,
            ImportCreate(
                company_id=_company_id(docs),
                book_id=book,
                channel=channel,
                filename="清单.csv",
                idempotency_key="intake-" + channel,
                content=content,
            ),
        )

    load(
        "chuguan_contract",
        CONTRACT_HEADER + "\nHT-1,张三,车辆合同,2026-10-01,2026-10-01,2026-12-31,800.00,有效",
    )
    load(
        "chuguan_receivable",
        RECEIVABLE_HEADER
        + "\nYS-1,HT-1,张三,2026-10-15,2026-10-31,800.00,未收\nYS-2,HT-2,其他客户,2026-10-15,2026-10-31,50.00,未收",
    )
    rows = service.pending(docs.editor, book)
    assert len(rows) == 2
    one, two = sorted(rows, key=lambda r: r["number"])
    assert two["problem"] and not one["problem"]
    with pytest.raises(AccountingError):
        service.prepare(docs.editor, book, two["id"], two["fingerprint"])
    with pytest.raises(AccountingError):
        service.prepare(docs.editor, book, one["id"], "0" * 64)
    order = service.prepare(docs.editor, book, one["id"], one["fingerprint"])
    assert (
        order["total_amount_cents"] == 80000
        and order["status"] == "draft"
        and not order["vouchers"]
    )
    assert order["id"] == service.prepare(docs.editor, book, one["id"], one["fingerprint"])["id"]
    assert service.pending(docs.editor, book)[0]["document_id"] == order["id"]
    from app.documents.models import DocumentSubmit, DocumentUpdate

    with pytest.raises(AccountingError, match="补齐"):
        service.docs.submit(docs.editor, book, order["id"], DocumentSubmit(expected_version=1))
    with pytest.raises(AccountingError, match="来源"):
        service.docs.update(
            docs.editor,
            book,
            order["id"],
            DocumentUpdate(expected_version=1, counterparty="换一个人"),
        )
