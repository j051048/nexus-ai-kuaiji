import pytest
from app.accounting.domain import AccountingError
from app.documents.arrears import ArrearsCreate, ArrearsService
from app.documents.service import DocumentService
from app.documents.models import DocumentSubmit
from app.subledger.service import SubledgerService
from test_tax06_fees import (
    business,
    _bank,
    _masters,
    _source,
    TaxFeeService,
    LedgersService,
    TransportAssignmentCreate,
    POLICY,
)  # noqa: F401


def test_driver_arrears_only_residual_and_no_unsigned_settlement(business):
    c = business
    book = c.book["id"]
    _, _, driver, vehicle = _masters(c)
    LedgersService(c.db).create_transport_assignment(
        c.manager,
        book,
        TransportAssignmentCreate(
            vehicle_id=vehicle["id"],
            driver_id=driver["id"],
            shift="full",
            contract_external_id="C1",
            valid_from="2026-10-05",
            valid_to="2026-10-05",
        ),
    )
    fees = TaxFeeService(c.db)
    batch = fees.generate(
        c.manager, book, period="2026-10", source_file_ids=[_source(c)["id"]], policy=POLICY
    )
    actor = c.actors["accountant"]
    fees.review(actor, book, batch["id"], expected_version=1, reason="独立复核")
    r = fees.list_receivables(actor, book)["items"][0]
    docs = DocumentService(c.db)
    service = ArrearsService(c.db, docs, SubledgerService(c.db), fees)
    rid = r["receivable_id"]

    def pay(key):
        fees.allocate_receivable(
            actor,
            book,
            rid,
            bank_source_id=_bank(c, "income", 100, key, counterparty=r["driver_name"]),
            amount_cents=100,
            idempotency_key=key,
        )

    pay("test-driver-001")
    row = next(
        i
        for i in service.sources(actor, book, "2026-10-31")["fee_receivables"]
        if i["receivable_id"] == rid
    )
    assert row["amount_cents"] == r["amount_cents"] - 100
    params = ArrearsCreate(
        as_of_date="2026-10-31",
        customer_name=r["driver_name"],
        fee_receivable_ids=[rid],
        debit_account_code="1122",
        credit_account_code="6001",
    )
    with pytest.raises(AccountingError, match="驾驶员"):
        service.create(c.manager, book, params.model_copy(update={"customer_name": "其他人"}))
    doc = service.create(c.manager, book, params)
    assert doc["total_amount_cents"] == r["amount_cents"] - 100
    submit = DocumentSubmit(expected_version=doc["version"])
    with pytest.raises(AccountingError, match="签"):
        docs.submit(c.manager, book, doc["id"], submit)
    from app.documents.arrears import CollectionRecord

    tracked = service.add_collection(
        c.manager,
        book,
        doc["id"],
        CollectionRecord(
            record_date="2026-10-31",
            channel="pending_signature",
            contact="业务经办人",
            note="驾驶员离岗，待补签",
            promise_date="2026-11-02",
        ),
    )
    assert tracked["status"] == "draft" and not tracked["vouchers"]
    with pytest.raises(AccountingError, match="签"):
        docs.submit(c.manager, book, doc["id"], submit)
    pay("test-driver-002")
    with pytest.raises(AccountingError, match="余额"):
        docs.submit(c.manager, book, doc["id"], submit)
