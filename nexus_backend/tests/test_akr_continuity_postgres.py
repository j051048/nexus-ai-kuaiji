"""Restricted dispatcher heartbeat and terminal events on both PG versions."""

import pytest
from app.accounting.domain import AccountingError
from app.agent_runtime import worker
from app.agent_runtime.store import Start
from test_akr_access_postgres import case, postgres, pytestmark, pair


def test_dispatch_signals_and_atomic_failure(case, monkeypatch):
    rt, w = pair(case)
    rt.require_worker = True
    request = Start(book_id=case.book, period="2026-10", idempotency_key="availability")
    with pytest.raises(AccountingError) as exc:
        rt.start(case.reviewer, request)
    assert exc.value.status == 503
    assert not w.run_once()
    rid = rt.start(case.reviewer, request)["id"]

    def fail(*args):
        raise TimeoutError

    monkeypatch.setattr(worker, "read", fail)
    assert w.run_once() == rid
    assert rt.get(case.reviewer, rid)["state"] == "failed"
    assert [r["code"] for r in rt.events(case.reviewer, rid, 0)] == ["created", "timeout"]
