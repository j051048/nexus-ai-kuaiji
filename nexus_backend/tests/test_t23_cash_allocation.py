import pytest
from app.accounting.domain import AccountingError
from app.reports.service import ReportService
from test_business import business  # noqa: F401
from test_p0_close_dependencies import close_case  # noqa: F401


def cash_split(c):
    from app.reports.cash_allocation import Allocation, CashFlow, Verify

    b = c.book["id"]
    rs = ReportService(c.db)
    a = CashFlow(rs)
    view = a.overview(c.manager, b)
    item = view["rows"][0]
    line = item["lines"][0]
    split = dict(line=line["line"], category="investing", cents=1)
    command = dict(
        voucher_id=item["voucher_id"], expected_revision=0, reason="测试分录的现金流分类"
    )
    with pytest.raises(AccountingError, match="合计"):
        a.save(c.manager, b, Allocation(**command, parts=[split]))
    assert a.overview(c.manager, b)["rows"][0]["revision"] == 0
    remainder = dict(line=line["line"], category="operating", cents=abs(line["amount_cents"]) - 1)
    body = Allocation(**command, parts=[split, remainder])
    pending = a.save(c.manager, b, body)
    assert pending["rows"][0]["stage"] == "pending"
    with pytest.raises(AccountingError):
        a.save(c.manager, b, body)
    with c.db.transaction(actor=c.manager) as conn:
        book = rs.accounting.access.book(conn, c.manager, b)
        cash = rs._build_in_transaction(conn, c.manager, book)[0]["cash_flow"]
        assert cash["unclassified_count"] > 0 and cash["unclassified_absolute_cents"] > 0
    verify = Verify(voucher_id=item["voucher_id"], expected_revision=1, reason="按依据独立复核")
    with pytest.raises(AccountingError, match="本人"):
        a.verify(c.manager, b, verify)
    final = a.verify(c.reviewer, b, verify)
    assert final["rows"][0]["stage"] == "reviewed"
    with pytest.raises(AccountingError):
        a.verify(c.reviewer, b, verify)
    with c.db.transaction(actor=c.reviewer) as conn:
        book = rs.accounting.access.book(conn, c.reviewer, b)
        cash = rs._build_in_transaction(conn, c.reviewer, book)[0]["cash_flow"]
        assert cash["unclassified_count"] == 0
        assert cash["investing_cents"] == (-1 if line["amount_cents"] < 0 else 1)
        assert (
            sum(
                r["amount_cents"]
                for r in cash["allocations"]
                if r["voucher_id"] == item["voucher_id"]
            )
            == line["amount_cents"]
        )


def test_cash_split_line_totals_and_independence(close_case):
    cash_split(close_case)
    with pytest.raises(AccountingError, match="已变化"):
        ReportService(close_case.db)._current(close_case.manager, close_case.report["report"]["id"])
