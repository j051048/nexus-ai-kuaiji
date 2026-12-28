"""The real five-person supervisor sees only current, explicitly assigned books."""

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate, BookMemberGrant
from app.observability.insights import FirmInsightsService
from app.operations.efficiency import EfficiencyService
from app.reports.service import ReportService
from app.reports.models import ReportCommand
from app.treasury.funding import FundingService
from test_b04_pilot import setup_b03
from test_business import business  # noqa: F401
from test_role_efficiency import _capture, _measure
from test_sheet_voucher_flow import team


def grant(c, supervisor):
    funding = FundingService(c.db)
    bid = c.book["id"]
    funding.set_policy(c.manager, bid, mode="explicit", reason="五岗显式授权")
    return funding.grant_authorization(
        c.manager, bid, supervisor.user_id, auth_role="payment_approver", reason="五岗主管审批"
    )


def assert_supervisor_rechecked(read):
    from app.accounting import supervision

    first = True
    original = supervision.supervised_books

    def revoke_after_first_lookup(*args, **kwargs):
        nonlocal first
        if first:
            first = False
            return original(*args, **kwargs)
        return {}

    with pytest.MonkeyPatch.context() as changed:
        changed.setattr(supervision, "supervised_books", revoke_after_first_lookup)
        with pytest.raises(AccountingError) as denied:
            read()
        assert not first and denied.value.status == 403


def exercise(c, workload):
    bid = c.book["id"]
    people = team(c.db, c.manager, bid)
    who = people["E"]
    service = FirmInsightsService(c.db)
    period = c.book["period"]

    def progress():
        return service.review_progress(who, period)

    assert not progress().get("can_brief")
    with pytest.raises(AccountingError):
        EfficiencyService(c.db).workload(who, period)
    permission = grant(c, who)
    # A reviewer may also have ordinary oversight of another book. This does
    # not permit either its financial figures or the other team's workload.
    other = c.ledger.create_book(c.manager, BookCreate(name="未授权的另一账套", period=period))
    DirectoryService(c.db).grant_book_member(
        c.manager, other["id"], who.user_id, BookMemberGrant(role="reviewer")
    )
    svc, advance = _measure(c.db)
    # Use the same two simulated heartbeat instants in both engines. PG's
    # normal _stamp reads clock_timestamp(), ignoring the SQLite test clock.
    if c.db.is_postgres:
        svc._stamp = lambda _: svc.clock().isoformat()
    _capture(svc, advance, people["D"], bid)
    _capture(svc, advance, who, bid)
    _capture(svc, advance, who, other["id"])
    if workload:
        result = svc.workload(who, period)
        assert [b["book_id"] for item in result["items"] for b in item["books"]] == [bid]
        stats = result["role_measurement"]
        assert stats["supervisor"]["active_ms"] == 18000
        assert stats["cashier"]["active_ms"] == 18000
        assert stats["total"]["operators"] == 2
        assert who.user_id not in str(result) and other["id"] not in str(result)
        with pytest.raises(AccountingError) as opaque:
            svc.workload(who, period, company_id=other["company_id"])
        assert opaque.value.status == 404
        assert_supervisor_rechecked(lambda: svc.workload(who, period))
    else:
        assert progress().get("can_brief") is True
        data = service.review_progress(who, period, briefing=True)
        assert [r["book_id"] for r in data["close_matrix"]] == [bid]
        assert data["close_matrix"][0]["internal_locked"] is False
        assert data["financial"]["known_books"] == 0 and data["financial"]["revenue_cents"] is None
        assert data["kpis"]["books"] == 1 and other["id"] not in str(data)
        with pytest.raises(AccountingError):
            service.overview(who, period)
        with pytest.raises(AccountingError):
            service.review_progress(people["B"], period, briefing=True)
        assert_supervisor_rechecked(lambda: service.review_progress(who, period, briefing=True))
    FundingService(c.db).revoke_authorization(
        c.manager, bid, permission["id"], reason="主管授权撤销"
    )
    assert not progress().get("can_brief")
    for action in (
        lambda: svc.workload(who, period),
        lambda: service.review_progress(who, period, briefing=True),
    ):
        with pytest.raises(AccountingError) as denied:
            action()
        assert denied.value.status == 403


@pytest.mark.parametrize("workload", [True, False])
def test_supervisor_uses_live_book_scope(business, workload):
    exercise(business, workload)


def test_supervisor_trace_only_reviewed_formal_reports(business):
    c = business
    setup_b03(c)
    bid = c.book["id"]
    actor = team(c.db, c.manager, bid)["E"]
    permission = grant(c, actor)
    reports = ReportService(c.db)
    report = reports.create(c.manager, bid, c.book["period"])["report"]
    reports.validate(c.manager, report["id"])
    reports.review(
        actor,
        report["id"],
        ReportCommand(expected_version=report["version"], reason="主管独立核对"),
    )
    q = dict(
        book_id=bid,
        company_id=c.book["company_id"],
        period=c.book["period"],
        report_id=report["id"],
        version=report["version"],
        metric="cash_closing_cents",
    )
    expected = reports.briefing(c.manager, **q)
    assert reports.briefing(actor, **q) == expected
    data = FirmInsightsService(c.db).review_progress(actor, c.book["period"], briefing=True)
    assert data["rows"][0]["report_id"] == report["id"]
    assert data["financial"]["cash_closing_cents"] == expected["total_cents"]
    assert_supervisor_rechecked(lambda: reports.briefing(actor, **q))
    FundingService(c.db).revoke_authorization(
        c.manager, bid, permission["id"], reason="撤销主管权限"
    )
    with pytest.raises(AccountingError) as denied:
        reports.briefing(actor, **q)
    assert denied.value.status == 403
