"""T94-D under the restricted role of an isolated PostgreSQL test cluster."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.accounting.duty_roles import DutyRoleService
from app.accounting.review_delegations import ReviewDelegationService, ReviewDelegationWrite
from app.tax.filings import record
from app.tax.workpaper import TaxWorkpaperService
from test_fix04_fund_direction_postgres import _prepare_tax_state, business_case, business_postgres  # noqa: F401
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_opt07_writeoff import make_book
from test_t94d_staffing import _actions, check_bank


def test_bank_handoff_postgres(pg_migrated):
    db = Database(APP_URL)
    try:
        check_bank(make_book(db))
    finally:
        db.close()


def test_tax_registration_and_receipt_both_excluded_postgres(business_case):
    c = business_case
    wb, ret, _ = _prepare_tax_state(c)
    tax = c.person(firm_role="operator", book_role="editor")
    archive = c.person(firm_role="reviewer", book_role="viewer")
    duties = DutyRoleService(c.db)
    duties.grant(
        c.owner, c.book, archive.user_id, role="archive_manager", reason="合成五岗档案交接"
    )
    duties.grant(c.owner, c.book, tax.user_id, role="tax_operator", reason="合成五岗税务经办")
    ref = "T94D-" + uuid4().hex[:10]
    day = ret["confirmed_at"][:10]
    record(
        TaxWorkpaperService(c.db),
        c.reviewer,
        dict(
            book_id=c.book,
            period="2026-10",
            kind="vat",
            status="filed",
            amount_cents=3000,
            external_ref=ref,
            occurred_at=day,
        ),
    )
    receipt = wb.register_receipt(
        tax,
        dict(
            book_id=c.book,
            return_id=ret["id"],
            receipt_type="filing",
            external_ref=ref,
            occurred_at=day,
            amount="30.00",
            confirmed=True,
            note="合成税务回执",
        ),
    )["receipt"]
    rid = receipt["id"]
    reserve = c.person(firm_role="reviewer", book_role="viewer")
    now = datetime.now(timezone.utc)
    delegation = ReviewDelegationService(c.db)
    req = delegation.create(
        c.reviewer,
        c.book,
        ReviewDelegationWrite(
            to_user_id=reserve.user_id,
            starts_at=(now - timedelta(minutes=1)).isoformat(),
            ends_at=(now + timedelta(hours=1)).isoformat(),
            reason="合成独立复核替补",
        ),
    )
    delegation.approve(c.owner, c.book, req["id"])
    assert not _actions(c.db, c.owner, c.book)[rid]["candidates"]
    decision = dict(
        book_id=c.book, receipt_id=rid, decision="verified", confirmed=True, note="独立核验"
    )
    for actor in (reserve, c.reviewer, tax, c.owner):
        with pytest.raises(AccountingError) as denied:
            wb.verify_receipt(actor, decision)
        assert denied.value.status == 403
    other = c.person(firm_role="reviewer", book_role="reviewer")
    eligible = _actions(c.db, c.owner, c.book)[rid]["candidates"]
    assert [u["user_id"] for u in eligible] == [other.user_id]
    assert not _actions(c.db, c.owner, c.book, other.user_id)[rid]["candidates"]
    from app.accounting.service import AccountingService
    from app.business.service import BusinessService
    from test_stage12_workspace import workspace
    from types import SimpleNamespace

    desk = workspace(
        SimpleNamespace(db=c.db, ledger=AccountingService(c.db), service=BusinessService(c.db))
    )

    def pending(actor):
        return [
            r["ref"]
            for r in desk.list(actor, book_id=c.book, perspective="reviewer", q="回执核验")["tasks"]
        ]

    assert pending(c.reviewer) == []
    assert pending(other) == [rid]
    wb.verify_receipt(other, decision)
    assert pending(other) == []
    assert rid not in _actions(c.db, c.owner, c.book)
