from dataclasses import replace
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from app.accounting.domain import AccountingError
from app.agent_runtime import readers, memory, notices
from app.agent_runtime.store import Runtime, Start
from app.agent_runtime.worker import KernelWorker
from app.exception_pool import inspections as scanner
from test_business import business
from test_t63_inspections import generated, no_activity, review, ServicePlansService, by_code


def dual(monkeypatch):
    def close(*a):
        return (
            "ok",
            dict(
                state="preflight_failed",
                version=3,
                blockers=["unapproved_drafts", "unposted_manual"],
            ),
            ["客户原文不得用于模板"],
            list(memory.PAIR),
            [],
        )

    def pending(*a):
        return "ok", dict(pending=1, posting_backlog=2), [], [], []

    monkeypatch.setattr(
        readers,
        "TOOLS",
        {
            **readers.TOOLS,
            "close.blockers": replace(readers.TOOLS["close.blockers"], handler=close),
            "review.pending": replace(readers.TOOLS["review.pending"], handler=pending),
        },
    )


def exercise(db, b, proposer, manager, monkeypatch, worker_db=None):
    at = [100000]
    dual(monkeypatch)
    rt = Runtime(db, enabled=lambda: {b}, clock=lambda: at[0])
    w = KernelWorker(Runtime(worker_db, enabled=rt.enabled, clock=rt.clock) if worker_db else rt)

    def start(key):
        run = rt.start(proposer, Start(book_id=b, period="2026-10", idempotency_key=key))
        while w.run_once():
            pass
        assert rt.get(proposer, run["id"])["finding"]["code"] == "pending_review"
        return rt.replay(proposer, run["id"])

    source = start("before")
    with pytest.raises(ValidationError):
        memory.Correction(prefer="voucher.status", script="post", acknowledged=True)

    def propose(src, name, previous=None):
        return memory.propose(
            rt,
            proposer,
            src["id"],
            memory.Correction(prefer=name, days=1, previous_id=previous, acknowledged=True),
        )

    def decide(t, op, owner=manager):
        return memory.decide(
            rt, owner, b, t["id"], memory.Decision(operation=op, revision=t["revision"])
        )

    monkeypatch.setenv("ACCOUNTING_KERNEL_MEMORY", "0")
    with pytest.raises(AccountingError):
        propose(source, "voucher.status")
    monkeypatch.setenv("ACCOUNTING_KERNEL_MEMORY", "1")
    t = propose(source, "voucher.status")
    assert "客户原文" not in str(t) and len(t["evaluation"]) == 5
    assert start("pending")["template"] is None
    with pytest.raises(AccountingError):
        decide(t, "approve", proposer)
    first = decide(t, "approve")
    pinned = start("pinned")
    assert pinned["template"]["version"] == 1 and pinned["steps"][2]["tool"] == "voucher.status"
    second = decide(propose(pinned, "review.pending", t["id"]), "approve")
    assert start("active")["steps"][2]["tool"] == "review.pending"
    decide(second, "rollback")
    assert start("restored")["template"]["version"] == 1
    third = decide(propose(start("second-source"), "review.pending"), "approve")
    assert start("conflict")["template"]["status"] == "conflict"
    decide(third, "revoke")
    assert memory.catalog(rt, manager, b)["selection"]["version"] == 1
    with pytest.raises(AccountingError):
        decide(first, "revoke")
    current = memory.catalog(rt, manager, b)["items"][-1]
    decide(current, "revoke")
    assert start("after-revoke")["template"] is None
    assert rt.replay(proposer, pinned["id"])["template"]["version"] == 1
    decide(propose(start("expire"), "voucher.status"), "approve")
    at[0] += 86400000
    assert start("expired")["template"] is None
    return rt


def test_reviewed_hints(business, monkeypatch):
    c = business
    rt = exercise(c.db, c.book["id"], c.actors["accountant"], c.manager, monkeypatch)
    rt.enabled = lambda: {c.book["id"], c.other_book["id"]}
    assert memory.catalog(rt, c.manager, c.other_book["id"])["items"] == []
    with pytest.raises(AccountingError):
        memory.catalog(rt, c.actors["cashier"], c.book["id"])


def test_ten_rechecks_and_manual_start_only(business, monkeypatch):
    x = business
    c = SimpleNamespace(
        db=x.db,
        owner=x.manager,
        employee=x.actors["employee"],
        reviewer=x.actors["accountant"],
        book=x.book["id"],
        plans=ServicePlansService(x.db, x.ledger, x.service),
    )
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-30T15:59:59.000000+00:00")
    _, item = generated(c)
    rt = Runtime(
        x.db,
        enabled=lambda: {c.book},
        planner=SimpleNamespace(available=lambda s: pytest.fail("no model")),
    )
    monkeypatch.setenv("ACCOUNTING_KERNEL_INSPECTIONS", "1")
    ids = set()
    for _ in range(10):
        report = scanner.inspections(c.db, c.owner, c.book, refresh=True)
        (notice,) = by_code(report, "materials")["pool_ids"]
        ids.add(notices.launch(rt, c.owner, c.book, notice)["id"])
    assert len(ids) == 1
    rid = ids.pop()
    with pytest.raises(AccountingError):
        notices.launch(rt, c.employee, c.book, notice)
    w = KernelWorker(rt)
    while w.run_once():
        pass
    assert rt.replay(c.owner, rid)["inspection"] and not rt.replay(c.owner, rid)["attempts"]
    c.plans.submit(c.employee, item["id"], no_activity())
    c.plans.review(c.reviewer, item["id"], review())
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-30T16:01:00.000000+00:00")
    assert scanner.inspect_one(c.db, book_id=c.book)
    assert by_code(scanner.inspections(c.db, c.owner, c.book), "materials")["count"] == 0
    with pytest.raises(AccountingError):
        notices.launch(rt, c.owner, c.book, notice)
    assert rt.get(c.owner, rid)["state"] == "stale"
    with c.db.transaction(actor=c.owner) as conn:
        assert conn.execute("SELECT COUNT(*) FROM kernel_runs").fetchone()[0] == 1
        assert (
            conn.execute(
                "SELECT state FROM material_request_actions WHERE request_id=? ORDER BY version DESC LIMIT 1",
                (item["id"],),
            ).fetchone()[0]
            == "accepted"
        )
