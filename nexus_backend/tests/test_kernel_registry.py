from dataclasses import replace

import pytest
from pydantic import ValidationError

from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, FirmCreate, CompanyCreate
from app.agent.service import AgentOrchestratorService
from app.agent_runtime.contracts import Effect, Observation
from app.agent_runtime.readers import TOOLS, read, verify
from app.agent_runtime.registry import register
from app.agent_runtime.scope import bind
from app.assistant.investigation import READERS
from app.delivery.monthly_models import MonthlyPackageAcknowledge
from test_business import business
from test_monthly_delivery_package import ready_case, freeze
from test_p0_close_dependencies import close_case
from test_stage12_workspace import bank


def test_registry_fails_closed(business):
    legacy = AgentOrchestratorService(business.db)._legacy
    assert len(legacy) == 6 and not legacy.keys() & TOOLS.keys()
    entry = TOOLS["review.pending"]
    for specs in (
        [entry, entry],
        [replace(entry, handler=None)],
        [replace(entry, capability="")],
        [replace(entry, effect=Effect.LEGACY)],
        [replace(entry, fields=())],
        [],
    ):
        with pytest.raises(ValueError):
            register(specs, Effect.READ, [entry.name])
    with pytest.raises(TypeError):
        TOOLS["other"] = entry


def test_read_equivalence_no_changes_and_tamper(business):
    c = business
    actor = c.actors["accountant"]
    bank(c)
    with c.db.transaction(actor=actor) as conn:
        s = bind(conn, actor, c.book["id"], "2026-10")
        count = conn.total_changes
        facts = {name: read(c.db, conn, actor, s, name) for name in TOOLS}
        assert facts["close.blockers"].status == "unknown"
        assert facts["delivery.status"].facts["signed"] is None
        assert facts["voucher.status"].facts == READERS["voucher_status"](conn, s.book_id, s.period)
        assert facts["review.pending"].facts == {"pending": 1, "posting_backlog": 1}
        for item in facts.values():
            verify(c.db, conn, actor, s, Observation.model_validate_json(item.model_dump_json()))
        item = facts["voucher.status"]
        for bad in (
            item.model_copy(update={"facts": {"unknown": 1}}),
            item.model_copy(update={"evidence_refs": ()}),
            item.model_copy(update={"version": 3}),
        ):
            with pytest.raises(AccountingError):
                verify(c.db, conn, actor, s, bad)
        with pytest.raises(ValidationError):
            read(c.db, conn, actor, s, "voucher.status", {"book_id": "foreign"})
        with pytest.raises(AccountingError):
            read(c.db, conn, actor, s, "bank_match")
        assert conn.total_changes == count
    bank(c)
    with c.db.transaction(actor=actor) as conn:
        with pytest.raises(AccountingError):
            verify(c.db, conn, actor, s, item)


def test_scopes_and_revocation(business):
    c = business
    actor = c.actors["accountant"]
    second = c.ledger.create_book(
        c.manager, BookCreate(name="第二本", period="2026-10", company_id=c.company["id"])
    )
    other = c.directory.create_firm(c.manager.user_id, FirmCreate(name="隔离测试中心"))
    foreign = Actor(c.manager.user_id, other["id"])
    company = c.directory.create_company(foreign, CompanyCreate(name="第一客户企业"))
    foreign_book = c.ledger.create_book(
        foreign, BookCreate(name="第一客户账套", period="2026-10", company_id=company["id"])
    )
    for principal, bid, period in [
        (actor, second["id"], "2026-10"),
        (actor, foreign_book["id"], "2026-10"),
        (actor, c.book["id"], "2026-11"),
        (actor, c.other_book["id"], "2026-10"),
        (c.actors["cashier"], c.book["id"], "2026-10"),
    ]:
        with c.db.transaction(actor=principal) as conn, pytest.raises(AccountingError):
            bind(conn, principal, bid, period)
    with c.db.transaction(actor=actor) as conn:
        s = bind(conn, actor, c.book["id"], "2026-10")
        for change in (
            {"company_id": company["id"]},
            {"firm_id": foreign.firm_id},
            {"actor_id": foreign.user_id},
        ):
            with pytest.raises(AccountingError):
                read(c.db, conn, actor, s.model_copy(update=change), "review.pending")
    c.directory.revoke_book_member(c.manager, c.book["id"], actor.user_id)
    with c.db.transaction(actor=actor) as conn, pytest.raises(AccountingError):
        read(c.db, conn, actor, s, "review.pending")


def test_signature_requires_current_ack_and_version(ready_case):
    c = ready_case
    p = freeze(c)
    with c.db.transaction(actor=c.reviewer) as conn:
        s = bind(conn, c.reviewer, c.book["id"], "2026-10")
        old = read(c.db, conn, c.reviewer, s, "delivery.status")
        assert old.facts["signed"] is False
        assert read(c.db, conn, c.reviewer, s, "close.blockers").status == "ok"
        with pytest.raises(AccountingError):
            read(c.db, conn, c.reviewer, s, "delivery.status", {"package_id": "other"})
    c.packages.acknowledge(
        c.actors["finance"],
        s.book_id,
        p["id"],
        MonthlyPackageAcknowledge(manifest_sha256=p["manifest_sha256"], reason="客户确认收到本版"),
    )
    with c.db.transaction(actor=c.reviewer) as conn:
        assert read(c.db, conn, c.reviewer, s, "delivery.status").facts["signed"] is True
        with pytest.raises(AccountingError):
            verify(c.db, conn, c.reviewer, s, old)


def test_current_close_and_post_read_recheck(close_case, monkeypatch):
    c = close_case
    with c.db.transaction(actor=c.reviewer) as conn:
        scope = bind(conn, c.reviewer, c.book["id"], "2026-10")
        changed = conn.total_changes
        current = read(c.db, conn, c.reviewer, scope, "close.blockers")
        assert current.status == "ok" and current.facts["state"] == "preflight_passed"
        assert conn.total_changes == changed
        from app.agent_runtime import readers

        original = readers.authorize
        calls = []

        def check(*args):
            calls.append(1)
            if len(calls) > 1:
                raise AccountingError("撤权", 403)
            original(*args)

        monkeypatch.setattr(readers, "authorize", check)
        with pytest.raises(AccountingError, match="撤权"):
            read(c.db, conn, c.reviewer, scope, "voucher.status")
