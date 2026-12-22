"""Real PG worker attempts. No model, no worker autostart, isolated test logins only."""

import pytest

from app.accounting.domain import AccountingError
from app.agent_runtime.attempts import Attempts
from app.agent_runtime.store import Runtime, Start
from app.agent_runtime.worker import KernelWorker
from app.operations.meter import MeterService
from app.operations.pricing import Pricing, Rate
from app.operations.requests import PolicyRequest
from app.operations.service import OperationsService
from scripts import recovery_kernel_contract as contract
from scripts.release_recovery_hold import pending_inventory
from test_kernel_attempt_costs import USED, reserve, setup_attempt
from test_stage15_assistant_meter_postgres import (  # noqa: F401
    ADMIN_URL,
    billed_chat,
    business_case,
    business_postgres,
    chat_pg,
    pytestmark,
)


def seed_agent(app, worker, owner, reviewer, company, book):
    pricing = Pricing(ocr=Rate(), proposal=Rate(), chat=Rate("2.000000", "4.000000"))
    ops = OperationsService(app, MeterService(app, pricing=pricing))
    ops.policy(
        owner,
        company,
        PolicyRequest(
            expected_version=ops.policy(owner, company)["version"],
            quota_enabled=True,
            monthly_limit="10.00",
            ocr_reserve="0.10",
            proposal_reserve="0.10",
            chat_reserve="0.10",
        ),
    )
    a, job = setup_attempt(worker, reviewer, book, MeterService(worker, pricing=pricing))
    ticket = reserve(a, reviewer, job)
    a.mark(reviewer, job, ticket)
    queued = a.rt.start(
        reviewer, Start(book_id=book, period="2026-10", idempotency_key="t95r-queued")
    )
    return job, ticket, queued["id"]


def check_agent_copy(db, reviewer, book, seed, *, held):
    job, ticket, queued = seed
    rt = Runtime(db, enabled=lambda: {book}, require_worker=True)
    worker = KernelWorker(rt)
    assert not worker.heartbeat(job)
    assert not worker.execute(job)
    attempts = Attempts(rt, MeterService(db), "synthetic-chat", 1000000)
    assert not attempts.finish(reviewer, ticket, USED)
    with pytest.raises(AccountingError) as blocked:
        rt.start(reviewer, Start(book_id=book, period="2026-10", idempotency_key="t95r-new"))
    assert blocked.value.status == (409 if held else 503)
    assert worker.run_once() is None
    old = rt.replay(reviewer, job["id"])
    assert old["state"] == ("running" if held else "needs_reconciliation")
    assert [item["state"] for item in old["attempts"]] == ["sent"]
    assert rt.get(reviewer, queued)["state"] == ("queued" if held else "stale")
    if not held:
        assert old["events"][-1]["code"] == "restore_quarantine"
        assert (
            rt.start(reviewer, Start(book_id=book, period="2026-10", idempotency_key="t95r-new"))[
                "state"
            ]
            == "queued"
        )


@pytest.mark.parametrize("state", ["reserved", "sent", "uncertain"])
def test_kernel_cost_and_lease_fence_rolls_back_together(billed_chat, state):
    c = billed_chat
    a, job = setup_attempt(c.worker.db, c.actor, c.book, c.worker.meter.shared)
    ticket = reserve(a, c.actor, job)
    if state != "reserved":
        a.mark(c.actor, job, ticket)
    if state == "uncertain":
        assert a.finish(c.actor, ticket)
    with c.source.psycopg.connect(ADMIN_URL) as conn:
        # No release and no persistent changes to any other synthetic fixture.
        with conn.transaction(force_rollback=True):
            before = pending_inventory(conn)
            proof = contract.fence(conn, before["tables"], 1800000000000)
            assert proof["pending_costs"][state] >= 1
            assert proof["expired_signals"] >= 1
            after = pending_inventory(conn)
            assert not after["tables"]["kernel_consumer_signals"]
            for key in ("kernel_model_attempts", "model_costs"):
                assert after["tables"][key] == before["tables"][key]
            row = next(r for r in after["tables"]["kernel_runs"] if r["id"] == job["id"])
            assert row["state"] == "needs_reconciliation"
            assert row["lease_until"] == row["heartbeat"] == 0
            assert row["generation"] > job["generation"]
        assert pending_inventory(conn)["sha256"] == before["sha256"]
