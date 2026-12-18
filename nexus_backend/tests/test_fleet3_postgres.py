from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
from test_opt02_ctrl01_writeoff_postgres import pytestmark, APP_URL, pg_migrated  # noqa: F401
from test_v2_fix02_layer2_authorization_postgres import _pg_business
from app.accounting.database import Database
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from types import SimpleNamespace
from test_fleet3 import run_flow, setup_case, args


def case():
    c = _pg_business(Database(APP_URL), uuid4().hex[:8])
    uid = uuid4().hex
    email = uid + "@example.invalid"
    c.directory.register_identity(SimpleNamespace(user_id=uid, email=email, display_name="核算岗"))
    c.directory.grant_firm_member(c.manager, FirmMemberGrant(email=email, role="operator"))
    c.directory.grant_book_member(c.manager, c.book["id"], uid, BookMemberGrant(role="editor"))
    c.actors["finance"] = Actor(uid, c.manager.firm_id)
    return c


def test_signed_special_and_cancel(pg_migrated):
    from test_fleet3 import (
        test_replacement_assignment,
        test_cancel_returned_case_closes_issue,
        test_normal_signed_submission,
    )

    test_replacement_assignment(case(), "swap", "V2", "C2", "V2")
    test_replacement_assignment(case(), "renew", "V1", "C2", "C2")
    test_cancel_returned_case_closes_issue(case())
    test_normal_signed_submission(case())


def test_return_and_sign(pg_migrated):
    run_flow(case())


def test_two_sessions_one_decision(pg_migrated):
    x = setup_case(case())
    a = x.attach("d", 1)
    x.act(x.maker, "request", 0, **args(a, signer="张师傅"))
    gate = Barrier(2)

    def decide(i):
        gate.wait(timeout=15)
        try:
            return x.act(x.reviewer, "review", 1)["state"]
        except AccountingError as exc:
            assert "刷新" in str(exc)
            return "blocked"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(decide, range(2))) == ["blocked", "leader"]
    with x.c.db.transaction(actor=x.c.actors["employee"]) as conn:
        assert not conn.execute(
            "SELECT id FROM ledger_audit_events WHERE entity_id=?", (x.doc["id"],)
        ).fetchall()


def test_maker_cannot_insert_review(pg_migrated):
    import psycopg
    import pytest
    from app.accounting.service import now

    x = setup_case(case())
    first = x.act(x.maker, "request", 0, **args(x.attach("d", 1), signer="张师傅"))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with x.c.db.transaction(
            write=True, actor=x.maker, company_id=x.c.book["company_id"], write_scope="company"
        ) as conn:
            x.service._audit(
                conn,
                dict(x.c.book, firm_id=x.maker.firm_id),
                x.doc["id"],
                "fleet_step",
                x.maker,
                dict(first, state="leader", step="review", reviewer=x.maker.user_id, revision=2),
                now(),
            )
