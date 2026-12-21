"""AKR03: current cost status is independent of immutable investigation history."""

from app.operations.requests import ReconcileRequest
from test_kernel_planner import ai_case, chat_case, cost_case, setup


def check_reconciliation(rt, actor, rid, ops, manager, company, worker, requests):
    first = rt.get(actor, rid)
    assert first["state"] == "needs_reconciliation"
    assert rt.recent(actor)[0]["state"] == first["state"]
    trace = rt.replay(actor, rid)
    assert [a["state"] for a in trace["attempts"]] == ["uncertain"]
    (cost,) = ops.overview(manager, company)["costs"]
    assert cost["state"] == "uncertain"
    ops.reconcile(
        manager,
        cost["id"],
        ReconcileRequest(
            expected_version=cost["version"], confirmed_cost="0.02", reason="复核合成供应商回执"
        ),
    )
    assert not worker.run_once()
    assert len(requests) == 1
    updated = rt.replay(actor, rid)
    assert updated["events"] == trace["events"] and updated["state"] == trace["state"]
    assert [a["state"] for a in updated["attempts"]] == ["reconciled"]
    view = rt.get(actor, rid)
    assert not view["handoff"] and not view["finding"]
    assert view["state"] == "cost_reconciled"
    assert rt.recent(actor)[0]["state"] == view["state"]


def test_reconciled_charge_does_not_restart_or_complete_investigation(chat_case, monkeypatch):
    c = chat_case
    actor, rid, worker, rt, requests = setup(c, monkeypatch, "timeout")
    assert worker.run_once() == rid
    check_reconciliation(rt, actor, rid, c.operations, c.manager, c.company["id"], worker, requests)


def test_stop_company_after_mark_never_sends_or_retries(chat_case, monkeypatch):
    c = chat_case
    changed = []

    def pause(stage):
        if stage == "marked":
            changed.append(c.intelligence.company_settings(c.manager, c.company["id"], False))

    actor, rid, worker, rt, requests = setup(c, monkeypatch, hook=pause)
    assert worker.run_once() == rid
    assert len(changed) == 1 and not changed[0]["enabled"]
    assert not requests
    assert rt.get(actor, rid)["state"] == "needs_reconciliation"
    c.intelligence.company_settings(c.manager, c.company["id"], True)
    assert not worker.run_once() and not requests
    assert [a["state"] for a in rt.replay(actor, rid)["attempts"]] == ["uncertain"]
