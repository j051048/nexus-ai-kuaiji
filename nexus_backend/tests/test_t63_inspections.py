"""Live inspection and periodic rechecks use the same evidence and pool identities."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from types import SimpleNamespace

import pytest

from app.accounting.domain import AccountingError
from app.exception_pool.models import PoolResolve
from app.exception_pool.service import ExceptionPoolService
from app.uploads import UploadCreate
from test_t59_followups import staged_invoice, docs, _base_docs, _company_id  # noqa: F401
from test_t60_bank_recheck import case, _receipt, _statement, mapped  # noqa: F401
from test_c7c8_automation import INVOICE_HEADER
from test_business import business  # noqa: F401
from test_stage25_service_plans import generated, no_activity, review, ServicePlansService


def by_code(report, code):
    return next(row for row in report["checks"] if row["code"] == code)


def duplicate_batch(db, actor, company, book, tmp_path, manager=None):
    service, upload = staged_invoice(db, actor, company, tmp_path, manager=manager)
    service.create(actor, book, upload)
    tax_id = "91" + hashlib.sha256(company.encode()).hexdigest()[:16].upper()
    data = (
        INVOICE_HEADER
        + "\n数电票（增值税专用发票）,,25442000000000000101,2026-10-05,合成销方企业,"
        + tax_id
        + ",合成购方企业,91320100BUYER001,1000.00,130.00,1130.00,正常\n\n"
    ).encode("utf-8-sig")
    intent = service.uploads.create(
        actor,
        UploadCreate(
            purpose="invoice_import",
            filename="合成发票复查.csv",
            media_type="text/csv",
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        ),
    )
    service.uploads.store_content(actor, intent["id"], data)
    return service.create(actor, book, intent["id"])


def check_duplicate(db, worker_db, actor, company, book, tmp_path):
    batch = duplicate_batch(db, actor, company, book, tmp_path)
    assert batch["duplicates"] == 1
    from app.exception_pool.inspections import inspect_one, inspections

    pool = ExceptionPoolService(db)
    initial = inspections(db, actor, book)
    assert initial["background_state"] == "pending"
    assert by_code(initial, "invoice")["count"] == 1
    assert not by_code(initial, "invoice")["pool_ids"]  # GET cannot create work
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sum(workers.map(lambda _: inspect_one(worker_db, book_id=book), range(2))) == 1
    fresh = inspections(db, actor, book)
    assert fresh["last_background_at"] and fresh["background_state"] == "scheduled"
    assert by_code(fresh, "invoice")["checked"] == 2
    (item_id,) = by_code(fresh, "invoice")["pool_ids"]
    assert not inspect_one(worker_db, book_id=book)
    assert by_code(inspections(db, actor, book, refresh=True), "invoice")["pool_ids"] == [item_id]
    detail = pool.get(actor, item_id)
    assert detail["source_type_label"] == "主动检查"
    assert batch["id"] in detail["source_ref"] and "第 2 行" in detail["source_ref"]
    assert "合成发票复查" not in detail["source_ref"]
    assert "25442000000000000101" not in str(detail)
    assert len(detail["events"]) == 1
    pool.resolve(
        actor,
        item_id,
        PoolResolve(
            expected_version=1, resolution_code="duplicate", resolution_note="已确认重复行，未制单"
        ),
    )
    invoice = by_code(inspections(db, actor, book, refresh=True), "invoice")
    assert invoice["count"] == 0 and invoice["resolved"] == 1 and invoice["pool_ids"] == []
    with db.transaction(actor=actor) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM drafts WHERE book_id=?", (book,)).fetchone()[0] == 0
        )


def test_worker_repeated_inspection_does_not_duplicate_or_reopen(docs, tmp_path):
    check_duplicate(docs.db, docs.db, docs.manager, _company_id(docs), docs.book["id"], tmp_path)


def test_material_and_month_end_check_uses_current_evidence(business, monkeypatch):
    import app.exception_pool.inspections as scanner

    c = SimpleNamespace(
        db=business.db,
        owner=business.manager,
        employee=business.actors["employee"],
        reviewer=business.actors["accountant"],
        book=business.book["id"],
        plans=ServicePlansService(business.db, business.ledger, business.service),
    )
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-30T15:59:59.000000+00:00")
    _, item = generated(c)
    assert scanner.inspect_one(c.db, book_id=c.book)
    first = scanner.inspections(c.db, c.owner, c.book)
    assert by_code(first, "close")["unexamined"]
    (item_id,) = by_code(first, "materials")["pool_ids"]
    with pytest.raises(AccountingError):
        scanner.inspections(c.db, c.employee, c.book)
    other = scanner.inspections(c.db, c.owner, business.other_book["id"], refresh=True)
    assert by_code(other, "materials")["pool_ids"] == []
    assert item_id not in str(other)
    assert (
        by_code(scanner.inspections(c.db, business.actors["cashier"], c.book), "materials")[
            "checked"
        ]
        == 0
    )
    with pytest.raises(AccountingError):
        scanner.inspections(c.db, business.actors["cashier"], c.book, refresh=True)
    with pytest.raises(AccountingError):
        ExceptionPoolService(c.db).get(business.actors["cashier"], item_id)
    limited = ExceptionPoolService(c.db).list(business.actors["cashier"], book_id=c.book)
    assert item_id not in str(limited)
    from app.exception_pool.metrics import AutomationMetricsService

    metrics = AutomationMetricsService(c.db)
    for who, expected in ((business.actors["cashier"], 0), (c.owner, 1)):
        report = metrics.compute(who, book_id=c.book)
        assert report["metrics"]["pending_count"]["components"]["pool_open"] == expected
    with c.db.transaction(actor=c.owner) as conn:
        for table, column in (
            ("exception_pool_items", "id"),
            ("exception_pool_sources", "item_id"),
            ("exception_pool_events", "item_id"),
        ):
            rows = conn.execute(f"SELECT * FROM {table} WHERE {column}=?", (item_id,)).fetchall()
            assert rows and all(item["title"] not in str(dict(row)) for row in rows)
    assert item["title"] in str(ExceptionPoolService(c.db).get(c.owner, item_id)["traces"])
    c.plans.submit(c.employee, item["id"], no_activity())
    c.plans.review(c.reviewer, item["id"], review())
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-30T16:01:00.000000+00:00")
    assert scanner.inspect_one(c.db, book_id=c.book)
    current = scanner.inspections(c.db, c.owner, c.book)
    assert by_code(current, "materials")["count"] == 0
    assert by_code(current, "close")["checked"] > 0
    c.plans.review(c.reviewer, item["id"], review(3, "return"))
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-30T16:08:00.000000+00:00")
    assert scanner.inspect_one(c.db, book_id=c.book)
    reopened = scanner.inspections(c.db, c.owner, c.book)
    assert by_code(reopened, "materials")["pool_ids"] == [item_id]
    c.plans.submit(c.employee, item["id"], no_activity(4))
    c.plans.review(c.reviewer, item["id"], review(5))
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-30T16:14:00.000000+00:00")
    assert scanner.inspect_one(c.db, book_id=c.book)
    item = ExceptionPoolService(c.db).get(c.owner, item_id)
    assert item["status"] == "resolved" and "自动复查" in item["resolution_note"]
    assert [event["action"] for event in item["events"]] == [
        "collected",
        "resolved",
        "reopened",
        "resolved",
    ]


def test_receipts_use_existing_candidates_and_no_auto_writeoff(case):
    from app.exception_pool.inspections import inspections

    _receipt(case, "T63-R1")
    get = lambda: by_code(inspections(case.db, case.manager, case.book["id"], refresh=True), "bank")
    (item_id,) = get()["pool_ids"]
    _statement(case, "T63-L1")
    assert get()["count"] == 0
    pool = ExceptionPoolService(case.db)
    assert pool.get(case.manager, item_id)["status"] == "resolved"
    with case.db.transaction(actor=case.manager) as conn:
        assert (
            conn.execute(
                "SELECT state FROM writeoff_receipts WHERE book_id=?", (case.book["id"],)
            ).fetchone()[0]
            == "unmatched"
        )
        assert not conn.execute(
            "SELECT id FROM writeoff_orders WHERE book_id=?", (case.book["id"],)
        ).fetchall()
    mapped(case, "bank_receipt", ["62220001,BS-001,2026-10-15,收入,500.00,合成客户甲,HD-001"])
    with case.db.transaction(actor=case.manager) as conn:
        linked = conn.execute(
            "SELECT exception_item_id FROM connector_bank_matches WHERE book_id=?",
            (case.book["id"],),
        ).fetchone()[0]
    assert get()["pool_ids"] == [linked]
    mapped(
        case, "bank_statement", ["62220001,BS-001,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"]
    )
    assert get()["count"] == 0


def test_tplus_reuses_receipt_exception_and_ignores_superseded_result(docs):
    from app.exception_pool.inspections import inspections
    from test_d1d3_tplus import (
        TplusService,
        _approved_document,
        _generate_and_post,
        ExportBatchCreate,
        cents_to_money,
        _receipt_csv,
        ReceiptSubmit,
    )

    service = TplusService(docs.db)
    bid = docs.book["id"]
    _generate_and_post(docs, _approved_document(docs))
    created = service.create_batch(
        docs.manager,
        ExportBatchCreate(book_id=bid, dataset="vouchers", idempotency_key="t63-tplus-batch"),
    )
    batch = created["batch"]
    (item,) = created["items"]

    def submit(reference, offset):
        rows = [
            {
                "key": item["item_key"],
                "ref": "T63-V-001",
                "debit": cents_to_money(item["debit_cents"] + offset),
                "credit": cents_to_money(item["credit_cents"]),
                "status": "成功",
                "note": "合成回执",
            }
        ]
        content = _receipt_csv(batch["id"], batch["current_version"], batch["content_sha256"], rows)
        return service.submit_receipt(
            docs.manager, batch["id"], ReceiptSubmit(receipt_ref=reference, content=content)
        )

    assert by_code(inspections(docs.db, docs.manager, bid), "tplus")["unexamined"]
    difference = submit("TEST-63-A", 1)
    from app.exception_pool.inspections import inspect_one

    assert inspect_one(docs.db, book_id=bid)
    linked = difference["receipt"]["items"][0]["exception_item_id"]
    assert by_code(inspections(docs.db, docs.manager, bid), "tplus")["pool_ids"] == [linked]
    submit("TEST-63-B", 0)
    assert inspect_one(docs.db, book_id=bid)
    assert by_code(inspections(docs.db, docs.manager, bid, refresh=True), "tplus")["count"] == 0
    assert ExceptionPoolService(docs.db).get(docs.manager, linked)["status"] == "open"


def test_human_comment_is_not_closed_by_late_candidate(case):
    from app.exception_pool.inspections import inspections
    from app.exception_pool.models import PoolComment

    bid = case.book["id"]
    _receipt(case, "T63-R2")
    (item_id,) = by_code(inspections(case.db, case.manager, bid, refresh=True), "bank")["pool_ids"]
    pool = ExceptionPoolService(case.db)
    pool.comment(
        case.manager, item_id, PoolComment(expected_version=1, note="另有异常须人工联系核对")
    )
    _statement(case, "T63-L2")
    inspections(case.db, case.manager, bid, refresh=True)
    assert pool.get(case.manager, item_id)["status"] == "open"


def test_fee_draft_and_close_notice_do_not_cross_companies(business, monkeypatch):
    import app.exception_pool.inspections as scanner
    from test_postgres_integration import request

    bid = business.book["id"]
    actor = business.manager
    business.ledger.import_sources(actor, bid, request())
    business.ledger.suggestions(actor, bid)
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-31T16:00:00.000000+00:00")
    current = by_code(scanner.inspections(business.db, actor, bid, refresh=True), "close")
    (alert,) = current["pool_ids"]
    assert "凭证待复核" in ExceptionPoolService(business.db).get(actor, alert)["title"]
    other = by_code(
        scanner.inspections(business.db, actor, business.other_book["id"], refresh=True), "close"
    )
    assert other["count"] == 0
    assert business.ledger.get_book(actor, bid)["drafts"][0]["status"] == "draft"


@pytest.mark.parametrize("special", [True, False])
def test_bank_statement_without_receipt_then_late_receipt(case, special):
    from app.exception_pool.inspections import inspections

    bid = case.book["id"]
    if special:
        _statement(case, "T63-L3")
    else:
        mapped(
            case,
            "bank_statement",
            ["62220001,BS-003,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"],
        )

    def check():
        return by_code(inspections(case.db, case.manager, bid, refresh=True), "bank")

    (alert,) = check()["pool_ids"]
    assert check()["pool_ids"] == [alert]
    pool = ExceptionPoolService(case.db)
    assert "流水" in pool.get(case.manager, alert)["title"]
    if special:
        _receipt(case, "T63-R3")
    else:
        mapped(case, "bank_receipt", ["62220001,BS-003,2026-10-15,收入,500.00,合成客户甲,HD-003"])
    assert check()["count"] == 0
    assert pool.get(case.manager, alert)["status"] == "resolved"
