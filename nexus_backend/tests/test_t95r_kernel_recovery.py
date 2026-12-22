"""Agent recovery must fence the copy without dispatching or settling an old request."""

import json

import pytest

from app.agent_runtime.worker import KernelWorker
from app.accounting.domain import AccountingError
from app.agent_runtime.store import Start
from app.operations.meter import BudgetError
from scripts import release_recovery_hold as release
from test_kernel_attempt_costs import USED, reserve, setup_attempt
from test_kernel_planner import setup
from test_n03_recovery import InventoryConnection
from test_stage15_assistant_meter import ai_case, chat_case, cost_case, policy  # noqa: F401


def hold(db):
    with db.transaction(write=True) as conn:
        conn.execute(
            "INSERT INTO restore_state(instance_id,hold,restore_id,reason,updated_by,updated_at) "
            "VALUES('restored',TRUE,'copy','synthetic','tester','2026-12-21')"
        )


def test_inventory_binds_attempt_run_charge_and_consumer():
    tables = release.pending_inventory(InventoryConnection())["tables"]
    assert {"kernel_runs", "kernel_model_attempts", "kernel_consumer_signals"} <= tables.keys()
    assert "kernel_attempt_id" in release.REQUIRED_COLUMNS["model_costs"]


def bound_inventory():
    conn = InventoryConnection()
    for name in release.kernel.TABLE_FIELDS:
        conn.tables[name] = [dict.fromkeys(release.REQUIRED_COLUMNS[name], None)]
    conn.tables["kernel_runs"][0].update(
        id="run",
        actor_id="owner",
        generation=1,
        reads=2,
        mode="planner",
        heartbeat=22,
        lease_until=99,
        state="running",
        request_key="private-key",
        selectors="private-selector",
    )
    conn.tables["kernel_model_attempts"][0].update(
        id="attempt",
        run_id="run",
        created_by="owner",
        generation=1,
        step=2,
    )
    conn.tables["model_costs"][0].update(
        id="attempt",
        kernel_attempt_id="attempt",
        created_by="owner",
        state="sent",
        kind="chat",
        charge_token="private-token",
        manual_reason="private-note",
    )
    conn.tables["kernel_steps"][0].update(observation="private-evidence")
    return conn


@pytest.mark.parametrize(
    "table,field",
    [
        ("kernel_runs", "heartbeat"),
        ("kernel_runs", "lease_until"),
        ("kernel_runs", "state"),
        ("kernel_consumer_signals", "at_ms"),
        ("kernel_steps", "observation"),
        ("kernel_model_attempts", "generation"),
        ("kernel_model_attempts", "policy_hash"),
        ("kernel_model_attempts", "run_id"),
        ("model_costs", "kernel_attempt_id"),
        ("model_costs", "state"),
        ("model_costs", "charge_token"),
    ],
)
def test_agent_inventory_tamper_and_schema_loss(table, field):
    conn = bound_inventory()
    before = release.pending_inventory(conn)
    assert "private-" not in json.dumps(before)
    assert release.kernel.outstanding(before["tables"]) == ({"sent": 1}, ["run"])
    conn.tables[table][0][field] = "modified"
    assert before["sha256"] != release.pending_inventory(conn)["sha256"]
    del conn.tables[table][0][field]
    with pytest.raises(ValueError, match=field):
        release.pending_inventory(conn)


def test_recomputed_digest_cannot_authorize_missing_or_wrong_cost():
    conn = bound_inventory()
    conn.tables["model_costs"][0]["company_id"] = "other"
    with pytest.raises(ValueError, match="绑定"):
        release.kernel.outstanding(release.pending_inventory(conn)["tables"])
    conn.tables["model_costs"].clear()
    with pytest.raises(ValueError, match="费用"):
        release.kernel.outstanding(release.pending_inventory(conn)["tables"])


def test_hold_blocks_dispatch_even_with_already_claimed_job(chat_case, monkeypatch):
    actor, rid, worker, rt, sent = setup(chat_case, monkeypatch)
    job = worker.claim()
    assert job["id"] == rid
    hold(rt.db)
    assert not worker.execute(job)
    assert not sent
    assert rt.replay(actor, rid)["attempts"] == []
    assert not worker.heartbeat(job)


def test_hold_arriving_after_mark_blocks_mock_http(chat_case, monkeypatch):
    actor, rid, worker, rt, sent = setup(chat_case, monkeypatch)
    rt.planner.checkpoint = lambda stage: hold(rt.db) if stage == "marked" else None
    worker.run_once()
    assert not sent
    assert [r["state"] for r in rt.replay(actor, rid)["attempts"]] == ["sent"]


def test_hold_blocks_old_mark_and_settlement(chat_case):
    c = chat_case
    policy(c, chat_reserve="0.10")
    attempts, job = setup_attempt(c.db, c.manager, c.book["id"], c.meter)
    ticket = reserve(attempts, c.manager, job)
    hold(c.db)
    with pytest.raises(BudgetError):
        attempts.mark(c.manager, job, ticket)
    assert not attempts.finish(c.manager, ticket, USED)
    assert KernelWorker(attempts.rt).claim() is None
    with pytest.raises(AccountingError, match="恢复隔离"):
        attempts.rt.start(
            c.manager, Start(book_id=c.book["id"], period="2026-10", idempotency_key="copy")
        )
    with c.db.transaction(write=True) as conn:
        conn.execute("UPDATE restore_state SET hold=FALSE WHERE instance_id='restored'")
    assert not KernelWorker(attempts.rt).heartbeat(job)
    assert not attempts.finish(c.manager, ticket, unsent=True)
    with pytest.raises(BudgetError):
        attempts.mark(c.manager, job, ticket)
