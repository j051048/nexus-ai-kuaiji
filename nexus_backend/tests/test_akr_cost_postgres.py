"""AKR03: real restricted roles, synthetic data and in-process HTTP transport only."""

from types import SimpleNamespace

import pytest

import test_kernel_planner as planner_fixture
from app.intelligence.service import IntelligenceService
from test_akr_cost import check_reconciliation
from test_stage15_assistant_meter import SyntheticChat
from test_stage15_assistant_meter_postgres import (
    billed_chat,
    business_case,
    business_postgres,
    chat_pg,
    pytestmark,
)


def planner(c, monkeypatch, *, hook=None, answer="read"):
    # billed_chat has already configured a real company policy and worker tariff.
    monkeypatch.setattr(planner_fixture, "policy", lambda *args, **kwargs: None)
    case = SimpleNamespace(
        db=c.worker.db,
        book={"id": c.book},
        company={"id": c.company},
        actors={"accountant": c.actor},
        meter=c.worker.meter.shared,
        chat_provider=SyntheticChat(),
    )
    return planner_fixture.setup(case, monkeypatch, answer=answer, hook=hook)


@pytest.mark.parametrize("disable", [False, True])
def test_pg_planner_rechecks_company_at_transport(billed_chat, monkeypatch, disable):
    c = billed_chat
    intelligence = IntelligenceService(c.db, None, provider=SyntheticChat())
    marked = []

    def checkpoint(stage):
        if stage == "marked":
            if disable:
                settings = intelligence.company_settings(c.source.owner, c.company, False)
                assert not settings["enabled"]
            marked.append(stage)

    actor, rid, worker, rt, requests = planner(c, monkeypatch, hook=checkpoint)
    assert worker.run_once() == rid
    assert marked == ["marked"]
    assert len(requests) == int(not disable)
    if disable:
        assert rt.get(actor, rid)["state"] == "needs_reconciliation"
        intelligence.company_settings(c.source.owner, c.company, True)
        assert not worker.run_once() and not requests
        assert [a["state"] for a in rt.replay(actor, rid)["attempts"]] == ["uncertain"]
    else:
        assert [a["state"] for a in rt.replay(actor, rid)["attempts"]] == ["estimated"]


def test_pg_planner_reconciled_charge_visible_without_resend(billed_chat, monkeypatch):
    c = billed_chat
    actor, rid, worker, rt, requests = planner(c, monkeypatch, answer="timeout")
    assert worker.run_once() == rid
    check_reconciliation(rt, actor, rid, c.ops, c.source.owner, c.company, worker, requests)


@pytest.mark.parametrize("action", ["cancel", "revoke"])
def test_pg_stop_after_mark_does_not_send_or_resume(billed_chat, monkeypatch, action):
    from app.accounting.directory import DirectoryService
    from app.accounting.domain import AccountingError
    from app.agent_runtime.store import Command

    c = billed_chat
    actor, rid, worker, rt, requests = planner(c, monkeypatch)
    changes = []

    def stop(stage):
        if stage != "marked":
            return
        if action == "cancel":
            rt.command(actor, rid, "cancel", Command(expected_version=3, idempotency_key="stop"))
        else:
            DirectoryService(c.db).revoke_book_member(c.source.owner, c.book, actor.user_id)
        changes.append(action)

    rt.planner.checkpoint = stop
    assert worker.run_once() == rid
    assert changes == [action]
    assert not requests and not worker.run_once() and not requests
    if action == "revoke":
        with pytest.raises(AccountingError):
            rt.get(actor, rid)
    else:
        assert rt.get(actor, rid)["state"] == "cancelled"
