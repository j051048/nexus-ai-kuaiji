import os
import pytest
from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.agent_runtime.store import Runtime, Start
from app.agent_runtime.worker import KernelWorker
from test_postgres_integration import case, postgres, peer, pytestmark, create_draft


def test_kernel_pg_bound_actor_and_restricted_worker(case):
    c = case
    worker_db = Database(os.environ["ACCOUNTING_TEST_WORKER_DATABASE_URL"])
    rt = Runtime(c.db, enabled=lambda: {c.book})
    worker = KernelWorker(Runtime(worker_db, enabled=rt.enabled))
    run = rt.start(c.reviewer, Start(book_id=c.book, period="2026-10", idempotency_key="pg01"))
    assert run["state"] == "queued"
    assert worker.run_once() == run["id"]
    for principal in [
        c.actor,
        peer(c, other_firm=True),
        peer(c, firm_role="operator", book_role="viewer"),
    ]:
        with pytest.raises(AccountingError):
            rt.get(principal, run["id"])
        with c.db.transaction(actor=principal) as conn:
            for table in ("kernel_runs", "kernel_steps", "kernel_events", "kernel_evidence_refs"):
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    while worker.run_once():
        pass
    assert rt.get(c.reviewer, run["id"])["state"] == "partial"
    assert rt.get(c.reviewer, run["id"])["finding"]["code"] == "unchecked"
    assert len(rt.replay(c.reviewer, run["id"])["steps"]) == 2
    goals = lambda: {"delivery_blocker", "tplus_report"}
    rt.goals = worker.rt.goals = goals
    report = rt.start(
        c.reviewer,
        Start(book_id=c.book, period="2026-10", goal="tplus_report", idempotency_key="pg02"),
    )
    while worker.run_once():
        pass
    assert rt.get(c.reviewer, report["id"])["state"] == "partial"
    assert rt.replay(c.reviewer, report["id"])["steps"][0]["tool"] == "tplus.report"
    assert len(rt.events(c.reviewer, run["id"], 0)) == 4
    assert create_draft(c)["status"] == "draft"


def test_two_pg_workers_compete_and_late_write_is_fenced(case):
    from concurrent.futures import ThreadPoolExecutor
    from app.agent_runtime.worker import LEASE_MS

    c = case
    at = [100000]
    rt = Runtime(c.db, enabled=lambda: {c.book}, clock=lambda: at[0])

    def begin(n):
        return rt.start(c.actor, Start(book_id=c.book, period="2026-10", idempotency_key="same"))[
            "id"
        ]

    with ThreadPoolExecutor(5) as executor:
        assert len(set(executor.map(begin, range(20)))) == 1
        db = Database(os.environ["ACCOUNTING_TEST_WORKER_DATABASE_URL"])
        workers = [KernelWorker(Runtime(db, enabled=rt.enabled, clock=rt.clock)) for _ in range(2)]
        tickets = list(executor.map(lambda w: w.claim(), workers))
    assert tickets.count(None) == 1
    ticket = next(t for t in tickets if t)
    at[0] += LEASE_MS + 1
    assert workers[1].run_once()
    assert not workers[0].execute(ticket)
    assert rt.get(c.actor, ticket["id"])["reads"] == 1
