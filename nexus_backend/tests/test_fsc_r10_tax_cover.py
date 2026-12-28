"""Show filing duty conflicts BEFORE a clerk receives an unusable handoff."""

from uuid import uuid4

import pytest
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.accounting.duty_roles import DutyRoleService
from app.tax.filings import record, list_page
from app.tax.workpaper import TaxWorkpaperService
from test_business import business  # noqa: F401
from test_tax_workpaper import tax  # noqa: F401
from test_opt08_tax_external_facts import case, _prepare_vat_confirmed  # noqa: F401
from test_opt07_writeoff import _user
from test_t94d_staffing import _reserve


def exercise(db, owner, bid, reviewer, clerk, wb, ret, grant_independent):
    duties = DutyRoleService(db)
    duties.grant(owner, bid, clerk.user_id, role="tax_operator", reason="税务经办分岗测试")
    paper = TaxWorkpaperService(db)
    before = list_page(paper, reviewer, bid)["verification_coverage"]
    assert before["would_lack_verifier"] is True
    assert "独立核验" in before["guidance"]
    ref = "R10-" + uuid4().hex[:12]
    day = ret["confirmed_at"][:10]
    record(
        paper,
        reviewer,
        dict(
            book_id=bid,
            period="2026-10",
            kind="vat",
            status="filed",
            amount_cents=3000,
            external_ref=ref,
            occurred_at=day,
        ),
    )

    def coverage():
        return wb.list_receipts(clerk, bid)["verification_coverage"]

    assert coverage()["filings_at_risk"] == 1
    receipt = wb.register_receipt(
        clerk,
        dict(
            book_id=bid,
            return_id=ret["id"],
            receipt_type="filing",
            external_ref=ref,
            occurred_at=day,
            amount="30.00",
            confirmed=True,
            note="合成回执",
        ),
    )["receipt"]
    assert coverage()["pending_without_verifier"] == 1
    assert not any(x in str(coverage()) for x in (ref, reviewer.user_id, clerk.user_id))
    decision = dict(
        book_id=bid, receipt_id=receipt["id"], decision="verified", confirmed=True, note="独立核验"
    )
    for person in (owner, reviewer, clerk):
        with pytest.raises(AccountingError) as err:
            wb.verify_receipt(person, decision)
        assert err.value.status == 403
    other = grant_independent()
    assert not coverage()["pending_without_verifier"]
    assert not list_page(paper, reviewer, bid)["verification_coverage"]["would_lack_verifier"]
    wb.verify_receipt(other, decision)
    assert not coverage()["pending_without_verifier"]


def test_tax_registration_shows_assignment_risk(case):
    c = case
    bid = c.book["id"]
    ret = _prepare_vat_confirmed(c)
    user = _user(c.directory, "fsc-r10-C")
    c.directory.grant_firm_member(c.manager, FirmMemberGrant(email=user.email, role="operator"))
    c.directory.grant_book_member(c.manager, bid, user.user_id, BookMemberGrant(role="editor"))
    reserve, _ = _reserve(c)

    def grant():
        c.directory.grant_book_member(
            c.manager, bid, reserve.user_id, BookMemberGrant(role="reviewer")
        )
        return reserve

    exercise(
        c.db,
        c.manager,
        bid,
        c.actor_accountant,
        Actor(user.user_id, c.manager.firm_id),
        c.workbench,
        ret,
        grant,
    )
