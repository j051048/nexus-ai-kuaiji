from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from threading import Barrier

import pytest

from app.accounting.domain import AccountingError
from app.agent_runtime.store import Runtime, Start, Command
from app.agent_runtime.worker import KernelWorker
from app.agent_runtime.attempts import Attempts, usage
from app.operations.meter import BudgetError
from app.intelligence.models import ProviderUsage
from test_stage15_assistant_meter import chat_case, policy, ai_case, cost_case, question

USED = ProviderUsage(prompt_tokens=3, completion_tokens=4, total_tokens=7)


def setup_attempt(db, actor, book, meter, cap=1000000):
    rt = Runtime(db, enabled=lambda: {book}, planner=SimpleNamespace(available=lambda s: True))
    rid = rt.start(actor, Start(book_id=book, period="2026-10", idempotency_key="cost"))["id"]
    job = KernelWorker(rt).claim()
    assert job["id"] == rid
    return Attempts(rt, meter, "synthetic-chat", cap), job


def reserve(a, actor, job):
    return a.reserve(actor, job, {"allowed": ["c1"]}, "f" * 64, 100, 50)


def three(a, actor, job):
    for _ in range(3):
        t = reserve(a, actor, job)
        a.mark(actor, job, t)
        with pytest.raises(BudgetError):
            a.mark(actor, job, t)
        assert a.finish(actor, t, USED)
        a.finish(actor, t, USED)
    with pytest.raises(BudgetError):
        reserve(a, actor, job)
    with a.rt.db.transaction(actor=actor) as conn:
        rows = usage(a.rt.db, conn, job["id"])
    assert len(rows) == 3 and sum(t["amount"] for t in rows) == 66
    assert a.rt.replay(actor, job["id"])["attempts"] == rows


def test_three_attempts_with_shared_company_costs(chat_case):
    c = chat_case
    policy(c, chat_reserve="0.10")
    a, job = setup_attempt(c.db, c.manager, c.book["id"], c.meter)
    three(a, c.manager, job)
    report = c.operations.overview(c.manager, c.company["id"])
    assert report["usage"]["exposure"] == "0.000066"
    assert report["usage"]["investigations"] == 1 and report["usage"]["investigation_requests"] == 3
    assert all(r["source"] == "investigation" for r in report["costs"])
    with c.db.transaction() as conn:
        assert not conn.execute("SELECT 1 FROM assistant_turns").fetchone()
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM model_costs WHERE kernel_attempt_id=id AND chat_turn_id IS NULL"
            ).fetchone()[0]
            == 3
        )


def test_unknown_held_next_month_and_cancel(chat_case):
    c = chat_case
    policy(c, chat_reserve="0.10", monthly_limit="0.20")
    a, job = setup_attempt(c.db, c.manager, c.book["id"], c.meter)
    one = reserve(a, c.manager, job)
    a.finish(c.manager, one, unsent=True)
    t = reserve(a, c.manager, job)
    a.mark(c.manager, job, t)
    a.rt.command(c.manager, job["id"], "cancel", Command(expected_version=1, idempotency_key="end"))
    a.finish(c.manager, t)
    c.clock.advance(32 * 86400)
    report = c.operations.overview(c.manager, c.company["id"])
    assert report["usage"]["carried_reserved_cost"] == "0.100000"
    assert a.rt.get(c.manager, job["id"])["state"] == "cancelled"
    with pytest.raises(BudgetError):
        reserve(a, c.manager, job)


def test_chat_and_attempt_compete_for_last_reservation(chat_case):
    c = chat_case
    policy(c, chat_reserve="0.20", monthly_limit="0.20")
    a, job = setup_attempt(c.db, c.manager, c.book["id"], c.meter)
    question(c)
    gate = Barrier(2)

    def try_kernel():
        gate.wait(timeout=10)
        try:
            reserve(a, c.manager, job)
        except BudgetError as exc:
            assert exc.code == "quota_exhausted"

    with ThreadPoolExecutor(2) as pool:
        f = pool.submit(try_kernel)
        gate.wait(timeout=10)
        c.chat_worker.run_once()
        f.result()
    with c.db.transaction() as conn:
        rows = conn.execute("SELECT kernel_attempt_id,chat_turn_id FROM model_costs").fetchall()
    assert len(rows) == 1 and c.chat_provider.calls == int(bool(rows[0]["chat_turn_id"]))


def test_overrun_and_manual_reconcile(chat_case):
    from app.operations.requests import ReconcileRequest

    c = chat_case
    policy(c, chat_reserve="0.10")
    a, job = setup_attempt(c.db, c.manager, c.book["id"], c.meter)
    t = reserve(a, c.manager, job)
    a.mark(c.manager, job, t)
    a.finish(
        c.manager, t, ProviderUsage(prompt_tokens=100000, completion_tokens=4, total_tokens=100004)
    )
    with pytest.raises(BudgetError) as error:
        reserve(a, c.manager, job)
    assert error.value.code == "quota_overrun"
    summary = c.operations.overview(c.manager, c.company["id"])
    cost = summary["costs"][0]
    c.operations.reconcile(
        c.manager,
        t.id,
        ReconcileRequest(
            expected_version=cost["version"], confirmed_cost="0.10", reason="复核测试供应商回执"
        ),
    )
    assert c.operations.overview(c.manager, c.company["id"])["usage"]["overrun_count"] == 0
