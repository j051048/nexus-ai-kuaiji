"""Additional controls complement the integration tests mapped in kernel_eval.py."""

import pytest
from app.accounting.domain import AccountingError
from app.agent_runtime.attempts import usage
from app.agent_runtime.store import Runtime, Command
from app.agent_runtime.worker import KernelWorker
from app.operations.meter import BudgetError
from test_business import business
from test_kernel_runtime import start
from test_kernel_attempt_costs import setup_attempt, reserve
from test_stage15_assistant_meter import chat_case, policy, ai_case, cost_case


def test_scoped_cursor_and_unique_step(business):
    c = business
    rt = Runtime(c.db, enabled=lambda: {c.book["id"]})
    actor = c.actors["accountant"]
    rid = rt.start(actor, start(c))["id"]
    w = KernelWorker(rt)
    claim = w.claim()
    assert w.execute(claim) and not w.execute(claim)
    assert len(rt.replay(actor, rid)["steps"]) == 1
    for principal, cursor in [(c.manager, 1), (actor, 100), (actor, -1)]:
        with pytest.raises(AccountingError):
            rt.events(principal, rid, cursor)
    assert rt.recent(actor, c.other_book["id"]) == []
    with pytest.raises(AccountingError):
        rt.command(actor, rid, "cancel", Command(expected_version=1, idempotency_key="late"))
    assert (
        rt.command(
            actor,
            rid,
            "takeover",
            Command(expected_version=2, idempotency_key="take", reason="来源有误"),
        )["state"]
        == "taken_over"
    )
    assert rt.replay(actor, rid)["reason"] == "source_issue"


def test_revoke_after_first_read_and_disable(business):
    c = business
    allowed = {c.book["id"]}
    rt = Runtime(c.db, enabled=lambda: allowed)
    actor = c.actors["accountant"]
    rid = rt.start(actor, start(c))["id"]
    w = KernelWorker(rt)
    assert w.run_once() == rid
    allowed.clear()
    assert not w.run_once() and rt.recent(actor) == []
    allowed.add(c.book["id"])
    c.directory.revoke_book_member(c.manager, c.book["id"], actor.user_id)
    w.run_once()
    with pytest.raises(AccountingError):
        rt.replay(actor, rid)
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM kernel_steps WHERE run_id=?", (rid,)).fetchone()[0]
            == 1
        )
        assert (
            conn.execute("SELECT state FROM kernel_runs WHERE id=?", (rid,)).fetchone()[0]
            == "revoked"
        )


def test_double_reserve_stops_before_send(chat_case):
    c = chat_case
    policy(c, chat_reserve="0.10", monthly_limit="0.50")
    a, job = setup_attempt(c.db, c.manager, c.book["id"], c.meter)
    ticket = reserve(a, c.manager, job)
    with pytest.raises(BudgetError):
        reserve(a, c.manager, job)
    with c.db.transaction(actor=c.manager) as conn:
        assert len(usage(c.db, conn, job["id"])) == 1
    a.finish(c.manager, ticket, unsent=True)
    assert c.chat_provider.calls == 0
