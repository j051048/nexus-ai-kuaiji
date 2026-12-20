"""Automatic observations are separate from explicit, server-certified work sessions."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.accounting.domain import AccountingError
from app.accounting.seed import LOCAL_ACTOR
from app.operations.efficiency import EfficiencyService
from app.operations import efficiency_models as models
from test_accounting import add_actor, service, book  # noqa: F401


def pulse(book_id, stream, sequence=0, **values):
    return models.Observation(
        **dict(
            {
                "book_id": book_id,
                "stream": stream,
                "sequence": sequence,
                "source": "bank",
                "activity": "prepare",
                "complexity": "standard",
                "touches": 1,
                "active_ms": 0 if not sequence else 20_000,
            },
            **values,
        )
    )


def test_clock_is_bounded_by_server_manual_timer_and_last_tab(service, book):
    when = [datetime(2026, 12, 19, tzinfo=timezone.utc)]
    s = EfficiencyService(service.db, clock=lambda: when[0])
    a, b = uuid4().hex, uuid4().hex
    assert s.overview(LOCAL_ACTOR, book)["observed"]["active_ms"] is None
    first = pulse(book, a)
    assert s.observe(LOCAL_ACTOR, first)["active_ms"] == 0
    when[0] += timedelta(seconds=20)
    second = pulse(book, a, 1, active_ms=15_000, wait_ms=5_000)
    result = s.observe(LOCAL_ACTOR, second)
    assert result["active_ms"] == 15_000 and result["wait_ms"] == 5_000
    assert s.observe(LOCAL_ACTOR, second) == result
    with pytest.raises(AccountingError):
        s.observe(LOCAL_ACTOR, pulse(book, a, 1, source="invoice"))
    s.observe(LOCAL_ACTOR, pulse(book, b))
    when[0] += timedelta(seconds=10)
    assert s.observe(LOCAL_ACTOR, pulse(book, b, 1))["active_ms"] == 10_000
    assert s.observe(LOCAL_ACTOR, pulse(book, a, 2))["active_ms"] == 0
    when[0] += timedelta(minutes=10)
    # An idle tab may flush time, but did not receive a seventh input.
    assert s.observe(LOCAL_ACTOR, pulse(book, a, 3, touches=0))["active_ms"] == 0
    session = s.start(LOCAL_ACTOR, models.SessionStart(book_id=book, idempotency_key="manual"))
    when[0] += timedelta(seconds=10)
    assert s.observe(LOCAL_ACTOR, pulse(book, a, 4))["active_ms"] == 0
    s.command(
        LOCAL_ACTOR,
        session["id"],
        models.SessionCommand(action="complete", expected_version=1, idempotency_key="finish"),
    )
    snap = s.overview(LOCAL_ACTOR, book)
    assert snap["observed"]["active_ms"] == 25_000
    assert snap["observed"]["wait_ms"] == 5_000
    assert snap["human"]["credited_seconds"] == 10
    assert snap["observed"]["groups"][0]["touches"] == 6
    totals = s.workload(LOCAL_ACTOR, "2026-10")["items"][0]["observed"]
    assert totals["active_ms"] == 25_000
    assert totals["groups"][0]["source"] == "bank"


def test_supplement_is_distinct_and_offline_needs_evidence(service, book):
    s = EfficiencyService(service.db)
    note = {
        "book_id": book,
        "stream": uuid4().hex,
        "source": "invoice",
        "complexity": "exception",
        "activity": "supplement",
        "offline_minutes": 13,
    }
    for reason in ("", "   "):
        with pytest.raises(ValidationError):
            models.Observation(**note, basis=reason)
    with pytest.raises(ValidationError):
        models.Observation(**note, basis="补件登记", active_ms=100)
    req = models.Observation(**note, basis="按线下补件登记簿补录")
    assert s.observe(LOCAL_ACTOR, req) == s.observe(LOCAL_ACTOR, req)
    metrics = s.overview(LOCAL_ACTOR, book)["observed"]
    assert metrics["offline_minutes"] == 13
    assert metrics["active_ms"] is None
    assert metrics["groups"][0]["complexity"] == "exception"
    assert "登记簿" not in str(metrics)
    assert s.overview(LOCAL_ACTOR, book)["pilot"]["human_seconds"] is None


def test_recheck_authorization_even_for_duplicate(service, book):
    s = EfficiencyService(service.db)
    operator = add_actor(service, "acct", LOCAL_ACTOR.firm_id, "operator", book)
    req = pulse(book, uuid4().hex)
    s.observe(operator, req)
    with pytest.raises(AccountingError):
        s.overview(operator, book)
    with service.db.transaction(write=True) as conn:
        conn.execute(
            "DELETE FROM book_access WHERE book_id=? AND user_id=?", (book, operator.user_id)
        )
    with pytest.raises(AccountingError):
        s.observe(operator, req)
    other = add_actor(service)
    with pytest.raises(AccountingError):
        s.observe(other, req)


def test_out_of_order_or_rebound_stream_rejected(service, book):
    s = EfficiencyService(service.db)
    stream = uuid4().hex
    for seq in [0, 2]:
        s.observe(LOCAL_ACTOR, pulse(book, stream, seq))
    with pytest.raises(AccountingError):
        s.observe(LOCAL_ACTOR, pulse(book, stream, 1))
    with pytest.raises(AccountingError):
        s.observe(LOCAL_ACTOR, pulse(book, stream, 3, activity="review"))
