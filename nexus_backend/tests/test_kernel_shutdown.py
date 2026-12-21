"""A real lease expires while the original assistant and finance services stay up."""

import time
import pytest
from app.accounting.domain import AccountingError
from app.agent_runtime.store import Start
from app.agent_runtime.worker import LEASE_MS
from kernel_parallel_trial import TrialWorker
from app.assistant import investigation
from app.assistant.actions import AssistantActionService
from app.jobs.service import QueueService
from app.operations.requests import ReconcileRequest
from test_kernel_attempt_costs import setup_attempt, reserve
from test_stage15_assistant_actions import import_bank, conversation, prepare, confirm, counts
from test_stage15_assistant_meter import chat_case, policy, ai_case, cost_case, question


def test_shutdown_and_legacy_recovery(chat_case, monkeypatch, record_testsuite_property):
    c = chat_case
    actor = c.manager
    book = c.book["id"]
    c.assistant = c.chat_service
    c.actions = AssistantActionService(
        c.db, c.assistant, QueueService(c.db, c.intelligence), c.ledger
    )
    import_bank(c, number=2)
    thread = conversation(c, "accountant", books=[book])
    plan = prepare(c, thread, "bank_drafts", "accountant")
    receipt = confirm(c, thread, plan, "accountant", key="prior-receipt")
    before = counts(c)
    assert before["assistant_action_receipts"] == 1 and before["drafts"] == 2
    policy(c, chat_reserve="0.10", monthly_limit="0.50")
    attempts, job = setup_attempt(c.db, actor, book, c.meter)
    sent = reserve(attempts, actor, job)
    attempts.mark(actor, job, sent)
    rt = attempts.rt
    w = TrialWorker(rt, parallelism=lambda: 2)
    begin = time.monotonic()
    rt.planner = None
    w.parallelism = lambda: 1
    rt.enabled = set
    with pytest.raises(AccountingError):
        rt.start(actor, Start(book_id=book, period="2026-10", idempotency_key="new"))
    assert not w.run_once()
    attempts.finish(actor, sent)
    time.sleep(LEASE_MS / 1000 + 0.05)
    assert not w.heartbeat(job) and not w.execute(job)
    summary = c.operations.overview(actor, c.company["id"])
    old = summary["costs"][0]
    assert old["state"] == "uncertain" and old["source"] == "investigation"
    c.operations.reconcile(
        actor,
        sent.id,
        ReconcileRequest(
            expected_version=old["version"], confirmed_cost="0.02", reason="核对合成供应商回执"
        ),
    )
    assert confirm(c, thread, plan, "accountant", key="prior-receipt")["id"] == receipt["id"]
    assert counts(c) == before
    for did in receipt["draft_ids"]:
        assert c.ledger.get_draft(c.actors["accountant"], book, did)["status"] == "draft"
    monkeypatch.setenv(investigation.ENV_FLAG, "1")
    assert investigation.investigate(c.business, actor, book, "2026-10")["status"] == "complete"
    _, conv, turn = question(c)
    assert c.chat_worker.run_once() == turn["id"]
    assert c.chat_service.turn(actor, conv["id"], turn["id"])["turn"]["status"] == "succeeded"
    assert c.chat_provider.calls == 1
    assert c.operations.overview(actor, c.company["id"])["usage"]["exposure"] == "0.020022"
    assert not w.run_once()
    elapsed = time.monotonic() - begin
    record_testsuite_property("shutdown_seconds", round(elapsed, 3))
    assert elapsed < 600
