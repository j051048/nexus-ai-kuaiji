"""Run the V2 consumer boundaries under the restricted role."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.accounting.database import Database
from app.accounting.domain import AccountingError
from test_business_postgres import business_case, business_postgres  # noqa: F401
from test_opt02_fix01_postgres import pg_case, pg_migrated, APP_URL, ADMIN_URL  # noqa: F401
import test_opt02_fix01_postgres as funds
import test_v2_fix02_layer2_authorization_postgres as scope
import test_fix03_tplus_postgres as batches
import test_fix04_fund_direction_postgres as tax
import test_v2_fix05_investigation_postgres as investigation
import test_fsc_v2_entry_integrity as integrity

pytestmark = pytest.mark.skipif(not APP_URL or not ADMIN_URL, reason="需独立的 PostgreSQL 集群")


def test_pg_legacy_approval_requires_current_actor_role(pg_case):
    import psycopg

    c = pg_case
    payments = funds.PaymentService(c.db)
    source = funds._source(c)
    order = funds._order(c, payments, c.cashier, source)
    payments.submit(c.cashier, order["id"])
    for granted in (False, True):
        if granted:
            funds.PaymentRoleService(c.db).grant(
                c.manager,
                c.book["id"],
                c.approver.user_id,
                role="treasury_approver",
                reason="仅批准本人独立审核",
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.db.transaction(
                actor=c.cashier, write=True, company_id=c.company["id"], write_scope="company"
            ) as conn:
                result = conn.execute(
                    "UPDATE payment_orders SET status='approved', approver_user_id=? WHERE id=?",
                    (c.approver.user_id, order["id"]),
                )
                assert result.rowcount == 1
    assert payments.approve(c.approver, order["id"])["status"] == "approved"


def test_pg_entry_funding(pg_case):
    c = pg_case
    svc, payments = funds._explicit(c)
    unknown = funds._source(c, key="no-period", period="")
    with pytest.raises(AccountingError) as denied:
        funds._order(c, payments, c.cashier, unknown, period="2026-11")
    assert denied.value.status == 409
    source = funds._source(c, key="known")
    with pytest.raises(AccountingError) as denied:
        svc.record_settlement(c.cashier, c.book["id"], source, kind="paid", amount_cents=100)
    assert denied.value.status == 422
    order = funds._order(c, payments, c.cashier, source)
    payments.submit(c.cashier, order["id"])
    with pytest.raises(AccountingError) as denied:
        payments.advance_external(c.cashier, order["id"], "approved")
    assert denied.value.status == 409
    assert payments.approve(c.approver, order["id"])["status"] == "approved"
    for target in ("queued_for_bank", "submitted", "bank_unknown"):
        payments.advance_external(c.cashier, order["id"], target)

    def manual():
        svc.record_settlement(
            c.cashier,
            c.book["id"],
            source,
            kind="paid",
            amount_cents=10000,
            request_key="pg-manual",
            receipt_key="pg-bank-ack",
        )

    with pytest.raises(AccountingError) as denied:
        manual()
    assert denied.value.status == 409
    payments.advance_external(c.cashier, order["id"], "succeeded", receipt_key="pg-bank-ack")
    with pytest.raises(AccountingError) as denied:
        manual()
    assert denied.value.status == 409


def test_pg_racing_takeovers(pg_migrated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    i = investigation
    suffix = uuid4().hex[:10]
    c = i._pg_case(Database(APP_URL), suffix)
    svc = i.AgentOrchestratorService(c.db)
    key = f"find-active-{suffix}"
    barrier = Barrier(2)
    seen = []

    def take(actor):
        other = i.AgentOrchestratorService(Database(APP_URL))
        barrier.wait(timeout=10)
        try:
            return other.takeover_run(
                actor, seen[0], i.RunTakeoverRequest(reason="人工接管在途调查")
            )["run"]["status"]
        except AccountingError as error:
            return error.status

    outcomes = []

    def hook(stage, ctx):
        if stage == "load_target" and not seen:
            seen.append(ctx["run_id"])
            assert svc.list_runs(c.reviewer, c.book["id"], request_key=key)["total"] == 0
            assert svc.list_runs(c.maker, c.book["id"], request_key=key)["runs"][0]["id"] == seen[0]
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes.extend(pool.map(take, [c.maker, c.reviewer]))

    svc._investigation_hook = hook
    late = i._run(
        svc,
        c.maker,
        c.book["id"],
        "bank_match",
        {"investigation": i._inv("bank_unmatched", i._pg_bank_receipt(c, suffix))},
        key=key,
    )
    assert set(outcomes) == {"taken_over", 409}
    assert late["late_worker_discarded"] and late["findings"] == []


def test_pg_adjustment(pg_migrated):
    h4 = scope._pg_h4(Database(APP_URL), uuid4().hex[:10])
    # Use the fixture's operator with book access, not its summary-only operator.
    h4.preparer = h4.creator
    integrity.test_v06_group_adjustment_detail_requires_source_access(h4)


def test_pg_memory(pg_migrated):
    integrity.test_v07_no_book_no_case_history(
        scope._pg_business(Database(APP_URL), uuid4().hex[:10])
    )


def test_pg_caliber_overlap(pg_case):
    integrity.test_v05_partial_replacement_cannot_retire_other_months(pg_case)


def test_pg_tplus_receipt(business_case):
    c = business_case
    batches._posted(c)
    service = batches.TplusService(c.db)
    doc = SimpleNamespace(db=c.db, reviewer=c.owner, book={"id": c.book})
    batch = integrity.rules._matched_receipt(doc)["batch_id"]
    with pytest.raises(AccountingError) as denied:
        service.list_receipts(c.viewer, batch)
    assert denied.value.status == 403
    assert service.list_receipts(c.owner, batch)["receipts"][0]["items"]
    with c.db.transaction(actor=c.owner) as conn:
        book = service.access.book(conn, c.owner, c.book, "read")
        current = conn.execute("SELECT * FROM tplus_export_batches WHERE id=?", (batch,)).fetchone()
        assert service.current_voucher_export_matches(conn, book, current)


def test_pg_revocation(business_case):
    c = business_case
    wb, _, payments = tax._prepare_tax_state(c)
    a, b = [tax._insert_bank_line(c, -1500) for _ in range(2)]
    payload = dict(
        book_id=c.book,
        receipt_id=payments[0]["id"],
        bank_line_id=a,
        confirmed=True,
        note="缴款复验",
    )
    wb.verify_fund(c.owner, dict(payload, decision="verified"))
    with pytest.raises(AccountingError) as denied:
        wb.verify_fund(c.owner, dict(payload, decision="revoked", bank_line_id=b))
    assert denied.value.status == 409
    assert (
        wb.verify_fund(c.owner, dict(payload, decision="revoked"))["verification"]["bank_line_id"]
        == a
    )
