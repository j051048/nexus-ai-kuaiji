"""Regression at the consumer boundaries of V01–09."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounting.domain import AccountingError
from app.fsc.external_gate import external_completion_gate
from app.treasury.funding_router import build_funding_router
from app.treasury.service import PaymentService
from test_business import business  # noqa: F401
from test_p1_02_document_vouchers import docs  # noqa: F401
from test_fix04_fund_direction import case, tax, invoices, profile, row  # noqa: F401
from test_h4_group_consolidation import h4  # noqa: F401
import test_b05_payment_roles as roles
import test_opt02_funding_controls as funds
import test_v2_p0_01_caliber_contract as rules
import test_h4_group_consolidation as group
import test_v2_fix02_layer2_authorization as scope
import test_opt12_memory_governance as mem
import test_fix03_tplus_export_authority as batches
import test_fix04_fund_direction as fund_tax


def test_v01_second_cashier_cannot_approve_by_external_transition(business):
    a, b = [roles._user(business, book_role="viewer") for _ in range(2)]
    for user in (a, b):
        roles._roles(business).grant(
            business.manager,
            business.book["id"],
            user.user_id,
            role="cashier",
            reason="出纳岗位授权",
        )
    service = PaymentService(business.db)
    order = roles._order(business, a)
    service.submit(a, order["id"])
    with pytest.raises(AccountingError) as denied:
        service.advance_external(b, order["id"], "approved")
    assert denied.value.status in (403, 409, 422)


def test_v02_http_receipt_replay(business):
    funding, _, maker, _ = funds._explicit(business)
    source = funds._source(business)
    app = FastAPI()
    app.state.funding = funding
    app.include_router(build_funding_router(lambda: maker))
    url = f"/api/treasury/funding/sources/{source}/settlement?book_id={business.book['id']}"
    with TestClient(app) as http:
        payload = {"kind": "paid", "amount_cents": 10000}
        assert http.post(url, json=payload).status_code == 422
        for kind, ref, total in [
            ("paid", "A", 10000),
            ("paid", "B", 20000),
            ("refund", "C", 10000),
        ]:
            for n in (1, 2):
                r = http.post(
                    url,
                    json={
                        **payload,
                        "kind": kind,
                        "request_key": f"req-{ref}-{n}",
                        "receipt_key": f"bank-{ref}",
                    },
                )
                assert r.status_code == 200, r.text
                assert r.json()["paid_amount_cents"] == total


def test_v02_inflight_then_external_and_manual_receipt(business):
    funding, payments, maker, approver = funds._explicit(business)
    source = funds._source(business, approved=30000)
    order = funds._order(business, payments, maker, source)
    payments.submit(maker, order["id"])
    payments.approve(approver, order["id"])
    for target in ("queued_for_bank", "submitted", "bank_unknown"):
        payments.advance_external(maker, order["id"], target)

    def manual():
        return funding.record_settlement(
            maker,
            business.book["id"],
            source,
            kind="paid",
            amount_cents=10000,
            request_key="manual:paid:ack-01",
            receipt_key="ack-01",
        )

    with pytest.raises(AccountingError) as blocked:
        manual()
    assert blocked.value.status == 409
    payments.advance_external(maker, order["id"], "succeeded", receipt_key="ack-01")
    with pytest.raises(AccountingError) as blocked:
        manual()
    assert blocked.value.status == 409
    with business.db.transaction(actor=maker) as conn:
        assert (
            conn.execute(
                "SELECT paid_amount_cents FROM payment_sources WHERE id=?", (source,)
            ).fetchone()[0]
            == 10000
        )


def test_v03_legacy_unknown_period_is_not_authority(business):
    _, service, maker, _ = funds._explicit(business)
    source = funds._source(business, period="")
    with pytest.raises(AccountingError) as denied:
        funds._order(business, service, maker, source, period="2026-11")
    assert denied.value.status == 409


def test_v04_current_voucher_batch_required(docs):
    b = batches
    service = b.TplusService(docs.db)
    b._generate_and_post(docs, b._approved_document(docs, summary="外账回执校验"))
    company = rules._company_id(docs)
    rules._activate(
        rules.FscCaliberService(docs.db),
        docs.manager,
        rules._second_manager(docs.db, docs.manager),
        company,
        rules._external_report_rule(),
    )

    def receipt():
        with docs.db.transaction(actor=docs.manager) as conn:
            book = dict(
                conn.execute("SELECT * FROM books WHERE id=?", (docs.book["id"],)).fetchone()
            )
            return external_completion_gate(conn, book, stage="report")["receipt"]

    matched = rules._matched_receipt(docs)
    assert receipt()["id"] == matched["id"]
    b._generate_and_post(docs, b._approved_document(docs, summary="新增凭证后回执应过期"))
    assert receipt() is None
    b._create_both(service, docs, docs.reviewer, "entry-check")
    assert receipt() is None


def test_v05_partial_replacement_cannot_retire_other_months(docs):
    svc = rules.FscCaliberService(docs.db)
    args = (
        svc,
        docs.manager,
        rules._second_manager(docs.db, docs.manager),
        rules._company_id(docs),
    )
    rules._activate(*args, rules._rule_payload(period_to="2026-11"))
    with pytest.raises(AccountingError) as denied:
        rules._activate(*args, rules._rule_payload(authority_ref="新口径"))
    assert denied.value.status == 409


def test_v05_document_period_cannot_be_overridden(docs):
    svc = rules.FscCaliberService(docs.db)
    rules._activate(
        svc,
        docs.manager,
        rules._second_manager(docs.db, docs.manager),
        rules._company_id(docs),
        rules._rule_payload(period_to="2026-11"),
    )
    doc = rules._approved_document(docs, summary="不可错期")
    with pytest.raises(AccountingError) as denied:
        svc.bind_document(
            docs.creator,
            docs.book["id"],
            doc["id"],
            rules.CaliberBindRequest(subject="income_confirmation", period="2026-11"),
        )
    assert denied.value.status == 409


def test_v06_replaying_draft_after_losing_book_cannot_read_detail(h4):
    g, _ = group._group_with_scope(h4)
    h4.preparer = scope._book_reader(h4, "draftop", [h4.sub_b.book["id"]], firm_role="operator")
    company = h4.sub_b.company["id"]
    payload = group.AdjustmentCreate(
        period="2026-10",
        kind="elimination",
        description="抵消往来",
        basis_type="intercompany_balance",
        basis_ref="draft-replay",
        lines=[
            group.AdjustmentLineInput(
                statement="balance_sheet",
                section="asset",
                line_code="1122",
                line_name="应收账款",
                credit_cents=5000,
            ),
            group.AdjustmentLineInput(
                statement="balance_sheet",
                section="liability",
                line_code="2202",
                line_name="应付账款",
                debit_cents=5000,
            ),
        ],
        sources=[
            group.AdjustmentSourceInput(
                company_id=company, voucher_id=group._first_voucher(h4, company)
            )
        ],
        idempotency_key="revoked-source-entry",
    )

    def create():
        return h4.service.create_adjustment(h4.preparer, g["id"], payload)

    assert create()["sources"]
    assert create()["idempotent_replay"]
    h4.directory.revoke_book_member(h4.manager, h4.sub_b.book["id"], h4.preparer.user_id)
    with pytest.raises(AccountingError) as denied:
        create()
    assert denied.value.status in (403, 404, 422)


def test_v06_group_adjustment_detail_requires_source_access(h4):
    if not hasattr(h4, "creator"):
        group._grant_adjustment_books(h4, h4.sub_b)
    g, _ = group._group_with_scope(h4)
    company = h4.sub_b.company["id"]
    row = group._opt06_approved_adjustment(
        h4,
        g,
        voucher_company=company,
        voucher_id=group._first_voucher(h4, company),
        key="scope-test-entry-01",
    )
    viewer = scope._book_reader(h4, "onlyA", [h4.sub_a.book["id"]])
    assert h4.service.get_adjustment(h4.manager, row["id"])["sources"]
    full = scope._book_reader(h4, "hasB", [h4.sub_b.book["id"]])
    assert h4.service.get_adjustment(full, row["id"])["sources"]
    h4.directory.revoke_book_member(h4.manager, h4.sub_b.book["id"], full.user_id)
    with pytest.raises(AccountingError):
        h4.service.get_adjustment(full, row["id"])
    assert h4.service.list_adjustments(viewer, g["id"])["adjustments"] == []
    with pytest.raises(AccountingError) as denied:
        h4.service.get_adjustment(viewer, row["id"])
    assert denied.value.status in (403, 404)


def test_v07_no_book_no_case_history(business):
    c = business
    mem.bank_sample(c.ledger, mem.LearningService(c.db), c.book["id"], c.manager)

    def history(book):
        return mem.memory.governance_overview(
            c.manager, c.company["id"], db=c.db, book_id=book, period=c.book["period"], now=mem.NOW
        )["categories"]["historical_cases"]

    assert history(c.book["id"])["total"] > 0
    for book in (None, "missing-book"):
        assert history(book)["total"] == 0
        assert history(book)["items"] == []


def test_v08_receipts_read_requires_export(docs):
    batches._generate_and_post(docs, batches._approved_document(docs, summary="核验明细权限"))
    batch = rules._matched_receipt(docs)["batch_id"]
    service = batches.TplusService(docs.db)
    assert service.list_receipts(docs.reviewer, batch)["receipts"][0]["items"]
    reader = batches._member(docs, "仅可读", "viewer", "viewer")
    with pytest.raises(AccountingError) as denied:
        service.list_receipts(reader, batch)
    assert denied.value.status == 403


def test_v09_revoke_requires_exact_line(case):
    _, payment = fund_tax._confirmed_payment(case)
    a = fund_tax._bank_line(case, "rev-a", -3000)
    b = fund_tax._bank_line(case, "rev-b", -3000)
    fund_tax._verify_fund(case, payment, a)
    with pytest.raises(AccountingError) as denied:
        fund_tax._verify_fund(case, payment, b, decision="revoked", note="撤销绑定不符")
    assert denied.value.status == 409
    assert (
        fund_tax._verify_fund(case, payment, a, decision="revoked", note="撤销核验更正")[
            "verification"
        ]["bank_line_id"]
        == a
    )
