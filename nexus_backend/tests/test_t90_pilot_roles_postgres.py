"""Isolated role-boundary rehearsal. Requires the disposable accounting application login."""

from uuid import uuid4
import pytest
from test_t77_handoffs import prepare
from test_fix04_fund_direction_postgres import _prepare_tax_state, business_case, business_postgres
from app.tax.filings import record
from app.tax.workpaper import TaxWorkpaperService
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark
from test_opt07_writeoff import make_book, _user
from app.accounting.domain import Actor, AccountingError
from app.accounting.database import Database
from app.accounting.models import BookMemberGrant, FirmMemberGrant, ImportRequest
from app.accounting.duty_roles import DutyRoleService
from app.cases.models import CaseAssign, CaseCreate, CaseRespond, CaseReviewResponse, CaseCommand


def test_collector_reassign_close_and_role_revoke(pg_migrated):
    db = Database(APP_URL)
    try:
        c = make_book(db)
        book = prepare(c)
        ids = uuid4().hex
        u = _user(c.directory, "next-" + ids)
        c.directory.grant_firm_member(c.manager, FirmMemberGrant(email=u.email, role="operator"))
        c.directory.grant_book_member(c.manager, book, u.user_id, BookMemberGrant(role="editor"))
        alternate = Actor(u.user_id, c.manager.firm_id)
        duties = DutyRoleService(db)
        role = duties.grant(
            c.manager, book, u.user_id, role="accounting_operator", reason="模拟授权第二核算经办"
        )
        c.accounting.import_sources(
            c.maker,
            book,
            ImportRequest(
                source_name="模拟来源",
                rows=[
                    dict(
                        external_id=ids,
                        date="2026-10-04",
                        description="测试代付",
                        counterparty="模拟对方",
                        amount="168.24",
                        direction="expense",
                        evidence_ref="",
                    )
                ],
            ),
        )
        c.accounting.suggestions(c.maker, book)
        draft = c.accounting.get_book(c.maker, book)["drafts"][0]
        case = c.cases.create(
            c.reviewer,
            CaseCreate(
                book_id=book,
                draft_id=draft["id"],
                title="限定主管查看的内部标题",
                reason="仅主管查看的内部意见",
                idempotency_key=uuid4().hex,
            ),
        )
        key = case["id"]

        def denied(actor):
            with pytest.raises(AccountingError) as ref:
                c.cases.get(actor, key)
            assert ref.value.status in (403, 404)
            with db.transaction(actor=actor) as conn:
                assert not conn.execute("SELECT accounting.case_collector(?)", (key,)).fetchone()[0]
                assert not conn.execute(
                    "SELECT id FROM accounting.case_collector_tasks() WHERE id=?", (key,)
                ).fetchall()

        def check(actor):
            info = c.cases.get(actor, key)
            assert not info["permissions"]["manage"] and "仅主管查看的内部意见" not in str(info)
            assert "限定主管查看的内部标题" not in str(info)
            with db.transaction(actor=actor) as conn:
                assert not conn.execute(
                    "SELECT id FROM accounting.case_tasks WHERE id=?", (key,)
                ).fetchall()
                assert conn.execute("SELECT accounting.case_collector(?)", (key,)).fetchone()[0]
                row = conn.execute(
                    "SELECT * FROM accounting.case_collector_tasks() WHERE id=?", (key,)
                ).fetchone()
                assert row and "仅主管查看的内部意见" not in str(dict(row))
                assert all(
                    x["audience"] == "requester"
                    for x in conn.execute(
                        "SELECT audience FROM accounting.case_history WHERE case_id=?", (key,)
                    )
                )
            return info

        def act(actor, op, model, why="请核实代付", **kw):
            view = c.cases.get(actor, key)
            return c.cases.command(
                actor,
                key,
                op,
                model(
                    expected_version=view["version"], reason=why, idempotency_key=uuid4().hex, **kw
                ),
            )

        denied(c.maker)
        denied(alternate)
        act(c.reviewer, "assign", CaseAssign, "第一轮公开补件说明", assignee_id=c.maker.user_id)
        assert check(c.maker)["permissions"]["upload"]
        denied(c.tax)
        denied(alternate)
        with db.transaction(actor=Actor(c.maker.user_id, "different-" + ids)) as conn:
            assert not conn.execute("SELECT accounting.case_collector(?)", (key,)).fetchone()[0]
        act(c.reviewer, "assign", CaseAssign, "第二轮公开补件说明", assignee_id=u.user_id)
        denied(c.maker)
        info = check(alternate)
        assert "第一轮公开补件说明" in str(info)
        act(alternate, "respond", CaseRespond)
        with pytest.raises(AccountingError) as ref:
            act(alternate, "review-response", CaseReviewResponse, decision="accept")
        assert ref.value.status == 403
        act(c.reviewer, "review-response", CaseReviewResponse, decision="accept")
        act(c.reviewer, "close", CaseCommand)
        closed = check(alternate)
        assert not any(closed["permissions"].values())
        assert closed["state"] == "closed"
        duties.revoke(c.manager, book, role["id"], reason="模拟职责离岗撤销授权")
        denied(alternate)
        assert c.accounting.get_book(c.maker, book)["drafts"][0]["status"] == "draft"
    finally:
        db.close()


def test_non_admin_tax_registration_receipt_and_independent_verification(business_case):
    case = business_case
    workbench, confirmed, _ = _prepare_tax_state(case)
    tax = case.person(firm_role="operator", book_role="editor")
    secondary = case.person(firm_role="reviewer", book_role="reviewer")
    filing = TaxWorkpaperService(case.db)
    data = dict(
        book_id=case.book,
        period=workbench.get_facts(case.reviewer, case.book)["period"],
        kind="vat",
        status="filed",
        amount_cents=3000,
        external_ref="T90-" + uuid4().hex[:10],
        occurred_at=confirmed["confirmed_at"][:10],
    )
    with pytest.raises(AccountingError):
        record(filing, tax, data)
    record(filing, case.reviewer, data)
    receipt = workbench.register_receipt(
        tax,
        dict(
            book_id=case.book,
            return_id=confirmed["id"],
            receipt_type="filing",
            external_ref=data["external_ref"],
            occurred_at=data["occurred_at"],
            amount="30.00",
            confirmed=True,
            note="试点模拟回执",
        ),
    )["receipt"]
    decision = dict(
        book_id=case.book,
        receipt_id=receipt["id"],
        decision="verified",
        confirmed=True,
        note="独立核验",
    )
    for actor in (tax, case.reviewer, case.viewer):
        with pytest.raises(AccountingError):
            workbench.verify_receipt(actor, decision)
    workbench.verify_receipt(secondary, decision)
    assert workbench.get_facts(case.reviewer, case.book)["kinds"]["vat"]["handling"] == "verified"
