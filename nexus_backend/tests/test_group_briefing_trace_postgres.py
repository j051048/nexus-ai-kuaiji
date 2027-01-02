"""Nonzero opening and fresh role checks in the isolated PostgreSQL runner."""

import pytest

from app.accounting.domain import AccountingError
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from test_n03_notification_postgres import p0_case, p0_pg  # noqa: F401
from test_p02_formal_read_postgres import formal_case, pytestmark  # noqa: F401


def test_read_reviewed_cash_without_inventing_current_vouchers(formal_case):
    c = formal_case
    service = ReportService(c.db)
    report = service.create(c.manager, c.book["id"], "2026-10")["report"]
    inputs = dict(
        company_id=c.book["company_id"],
        book_id=c.book["id"],
        report_id=report["id"],
        version=report["version"],
        period="2026-10",
        metric="cash_closing_cents",
    )
    with pytest.raises(AccountingError) as err:
        service.briefing(c.manager, **inputs)
    assert err.value.status == 409
    service.validate(c.manager, report["id"])
    service.review(
        c.reviewer,
        report["id"],
        ReportCommand(expected_version=report["version"], reason="独立复核"),
    )
    result = service.briefing(c.manager, **inputs)
    assert result["opening_cents"] == result["total_cents"] == 10000
    from app.observability.group_snapshot import GroupSnapshot

    board = GroupSnapshot(c.db)
    view = board.read(c.manager, "2026-10", detail=True)
    unit = next(r for r in view["units"] if r["company_id"] == c.book["company_id"])
    assert unit["posted"]["cash_cents"] == 10000 and not unit["official"]
    assert "units" not in board.read(c.manager, "2026-10")
    analysis = board.read(c.manager, "2026-10", detail=True, analysis=True)["analysis"]
    assert analysis["weekly"]["start"].isoformat() == "2026-10-25"
    line = next(row for row in analysis["ledgers"] if row["book_id"] == c.book["id"])
    assert len(line["cash_plan"]["weeks"]) == 13
    assert line["budget"]["limit_cents"] is None
    assert analysis["year"] is None
    with pytest.raises(AccountingError):
        board.read(c.reader, "2026-10", detail=True, analysis=True)
    with pytest.raises(AccountingError) as denied:
        board.read(c.reader, "2026-10", detail=True)
    assert denied.value.status == 403
    assert result["lines"] == []
    assert result["groups"] == []
    with pytest.raises(AccountingError) as stale:
        service.briefing(c.manager, **inputs, group_by="project", group_key="none")
    assert stale.value.status == 409
    with pytest.raises(AccountingError) as err:
        service.briefing(c.reader, **inputs)
    assert err.value.status == 403
    with pytest.raises(AccountingError):
        service.briefing(c.foreign, **inputs)
