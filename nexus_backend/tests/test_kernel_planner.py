"""Real queue + billing + transport parser against scripted HTTP. No real endpoint."""

from dataclasses import replace
import json

import httpx
import pytest
from pydantic import ValidationError

from app.accounting.domain import AccountingError
from app.agent_runtime import readers
from app.agent_runtime.planner import Decision, choices, project, resolve
from app.agent_runtime.provider import Planner
from app.agent_runtime.store import Command, Runtime, Start
from app.agent_runtime.worker import KernelWorker
from app.intelligence.provider import OpenAICompatibleProvider
from test_stage15_assistant_meter import chat_case, policy, ai_case, cost_case


class LostProcess(BaseException):
    pass


def setup(c, monkeypatch, answer="read", hook=None, cap=500000, allowed=True):
    policy(c, chat_reserve="0.10")
    sent = []

    def respond(request):
        payload = json.loads(request.content)
        sent.append(payload)
        content = json.loads(payload["messages"][1]["content"])
        assert set(content) == {"goal", "known", "candidates"}
        assert c.book["id"] not in str(payload) and c.company["id"] not in str(payload)
        assert "tools" not in payload and "history" not in content and not payload["store"]
        if answer == "timeout":
            raise httpx.ReadTimeout("local")
        candidate = content["candidates"][1 if answer == "read" else 2 if answer == "finish" else 3]
        message = {
            "content": json.dumps(
                {
                    "decision": candidate["decision"],
                    "candidate_id": candidate["id"] if answer != "bad" else "C0-99",
                    "reason_code": candidate["reason_code"],
                }
            )
        }
        if answer == "native":
            message["tool_calls"] = [{"name": "export"}]
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": message}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
            },
        )

    transport = OpenAICompatibleProvider(
        c.chat_provider.settings, client=httpx.Client(transport=httpx.MockTransport(respond))
    )
    planner = Planner(
        transport, c.meter, cap_micro=cap, allowed=lambda scope: allowed, checkpoint=hook
    )
    rt = Runtime(c.db, enabled=lambda: {c.book["id"]}, planner=planner)

    def close(*args):
        return (
            "ok",
            {
                "state": "preflight_failed",
                "version": 2,
                "blockers": ["unapproved_drafts", "unposted_manual"],
            },
            ["secret-data"],
            ["review.pending", "voucher.status"],
            [],
        )

    monkeypatch.setattr(
        readers,
        "TOOLS",
        {
            **readers.TOOLS,
            "close.blockers": replace(readers.TOOLS["close.blockers"], handler=close),
            "review.pending": replace(
                readers.TOOLS["review.pending"],
                handler=lambda *_: ("ok", {"pending": 1, "posting_backlog": 1}, [1], [], []),
            ),
        },
    )
    actor = c.actors["accountant"]
    run = rt.start(actor, Start(book_id=c.book["id"], period="2026-10", idempotency_key="planner"))
    w = KernelWorker(rt)
    w.run_once()
    w.run_once()
    return actor, run["id"], w, rt, sent


@pytest.mark.parametrize(
    ("answer", "expected", "first"),
    [
        ("read", "completed", "voucher.status"),
        ("finish", "completed", "review.pending"),
        ("handoff", "needs_review", None),
        ("bad", "needs_review", None),
        ("native", "needs_review", None),
        ("timeout", "needs_reconciliation", None),
    ],
)
def test_planning_paths_and_faults(chat_case, monkeypatch, answer, expected, first):
    actor, rid, w, rt, sent = setup(chat_case, monkeypatch, answer)
    for _ in range(7):
        w.run_once()
    assert len(sent) == 1
    assert "secret-data" not in str(sent)
    view = rt.get(actor, rid)
    assert view["state"] == expected
    events = rt.events(actor, rid, 0)
    if first:
        assert events[3]["code"] == first and view["reads"] == 4
    else:
        assert view["reads"] == 2


@pytest.mark.parametrize("stage", ["reserved", "marked", "received", "settled", "publishing"])
@pytest.mark.parametrize("op", ["cancel", "takeover", "revoke"])
def test_interruption_never_publishes_or_resends(chat_case, monkeypatch, stage, op):
    c = chat_case
    actor, rid, w, rt, sent = setup(c, monkeypatch)
    hit = []

    def hook(when):
        if when != stage:
            return
        hit.append(when)
        if op == "revoke":
            c.directory.revoke_book_member(c.manager, c.book["id"], actor.user_id)
        else:
            rt.command(
                actor,
                rid,
                op,
                Command(expected_version=3, idempotency_key="stop", reason="测试接管"),
            )

    rt.planner.checkpoint = hook
    w.run_once()
    assert hit == [stage]
    assert not w.run_once()
    assert len(sent) == int(stage not in {"reserved", "marked"})
    if op == "revoke":
        with pytest.raises(AccountingError):
            rt.get(actor, rid)
    else:
        assert rt.get(actor, rid)["state"] == ("cancelled" if op == "cancel" else "taken_over")
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM kernel_steps WHERE run_id=?", (rid,)).fetchone()[0]
            == 2
        )
        costs = conn.execute("SELECT state FROM model_costs").fetchall()
        assert len(costs) == 1
        assert costs[0]["state"] == {"reserved": "released", "marked": "uncertain"}.get(
            stage, "estimated"
        )


@pytest.mark.parametrize("kind", ["disabled", "cap", "company", "pricing"])
def test_disabled_or_unpriced_uses_rules_without_send(chat_case, monkeypatch, kind):
    from app.operations.pricing import Pricing, Rate

    c = chat_case
    actor, rid, w, rt, sent = setup(
        c, monkeypatch, allowed=kind != "disabled", cap=0 if kind == "cap" else 500000
    )
    if kind == "company":
        c.intelligence.company_settings(c.manager, c.company["id"], enabled=False)
    if kind == "pricing":
        c.meter.pricing = Pricing(ocr=Rate(), proposal=Rate(), chat=Rate())
    for _ in range(6):
        w.run_once()
    assert not sent
    assert rt.get(actor, rid)["state"] == "completed"


def test_ask_and_strict_candidate_contract():
    from types import SimpleNamespace

    point = SimpleNamespace(tool="delivery.status", status="unknown", missing=["delivery_batch"])
    request = project([point], choices([point]))
    output = {"decision": "ask", "candidate_id": "C1-0", "reason_code": "missing_batch"}
    assert resolve(request, Decision(**output)) == "ask"
    assert resolve(request, Decision(**{**output, "candidate_id": "C3-0"})) == "handoff"
    for key in ("book_id", "sql", "tool", "url", "approval", "arguments"):
        with pytest.raises(ValidationError):
            Decision(**output, **{key: "x"})


@pytest.mark.parametrize("stage", ["reserved", "marked", "received", "settled", "publishing"])
def test_crash_does_not_reissue_same_decision(chat_case, monkeypatch, stage):
    actor, rid, w, rt, sent = setup(chat_case, monkeypatch)

    def crash(when):
        if when == stage:
            raise LostProcess()

    rt.planner.checkpoint = crash
    with pytest.raises(LostProcess):
        w.run_once()
    expected = int(stage not in {"reserved", "marked"})
    assert len(sent) == expected
    rt.planner.checkpoint = lambda stage: None
    from app.agent_runtime.worker import LEASE_MS

    at = rt.clock() + LEASE_MS + 1
    rt.clock = lambda: at
    replacement = KernelWorker(rt)
    assert replacement.run_once() == rid
    assert len(sent) == expected
    state = rt.get(actor, rid)["state"]
    assert state == (
        "needs_review" if stage in {"settled", "publishing"} else "needs_reconciliation"
    )
    with rt.db.transaction(actor=actor) as conn:
        assert conn.execute("SELECT COUNT(*) FROM model_costs").fetchone()[0] == 1
