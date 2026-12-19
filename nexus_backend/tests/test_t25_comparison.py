"""T24 isolation check for period comparisons. Synthetic reports only."""

import json
import uuid
from test_business import business  # noqa: F401
from test_plt02_report_modes import _prepared
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from test_directory import case  # noqa: F401
import pytest
from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate
from app.ledgers.models import PeriodCreate
from app.observability.insights_extra import FirmInsightsExtraService


def check_ledgers(case, company, prev, month):
    pairs = []
    expected = {}
    for i in [1, 2]:
        prior = case.service.create_book(
            case.actor, BookCreate(company_id=company, name=f"同一单位第{i}套", period=prev)
        )["id"]
        current = case.service.ledgers.create_period(
            case.actor,
            prior,
            PeriodCreate(
                name=f"同一单位第{i}套-12",
                source_book_id=prior,
                period=month,
                idempotency_key=f"t24-ledger-{i}",
            ),
        )
        with case.db.transaction(write=True, actor=case.actor) as conn:
            for period, book, amount in [
                (prev, prior, 10000 * i),
                (month, current["book_id"], 10000 * i + 800),
            ]:
                row = conn.execute(
                    "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book,)
                ).fetchone()
                assert row["ledger_id"] == current["ledger_id"]
                doc = {
                    "balance_sheet": {
                        "assets": amount,
                        "liabilities": 0,
                        "equity": amount,
                        "items": [],
                    },
                    "profit_statement": {
                        "revenue_cents": amount,
                        "expense_cents": 0,
                        "profit_cents": amount,
                        "items": [],
                    },
                    "cash_flow": {"closing_cash_cents": amount},
                    "checks": {},
                }
                conn.execute(
                    "INSERT INTO report_runs(id,book_id,period,template_id,template_version,status,version,inputs_fingerprint,content_json,content_hash,created_by,created_at,mode,standard_kind,policy_version,policy_approver) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'formal','small_enterprise',1,?)",
                    (
                        f"t24-test-{i}-{period}",
                        book,
                        period,
                        "synthetic",
                        1,
                        "reviewed",
                        i if period == prev else 3 - i,
                        "synthetic",
                        json.dumps(doc),
                        "synthetic",
                        case.actor.user_id,
                        f"{period}-28T0{i}:00:00+00:00",
                        case.actor.user_id,
                    ),
                )
        pairs.append((prior, current["book_id"]))
        expected[current["book_id"]] = (10000 * i, 800)
    result = FirmInsightsExtraService(case.db).comparison(case.actor, month)["rows"]
    assert len(result) == 2
    actual = {r["book_id"]: (r["previous_revenue_cents"], r["revenue_delta_cents"]) for r in result}
    assert actual == expected
    svc = FirmInsightsExtraService(case.db)
    for i, (first, second) in enumerate(pairs, 1):
        assert [
            (x["period"], x["revenue_cents"]) for x in svc.company(case.actor, second)["history"]
        ] == [(prev, 10000 * i), (month, 10000 * i + 800)]
        assert [x["period"] for x in svc.company(case.actor, first)["history"]] == [prev]
    for row in svc.comparison(case.actor, prev)["rows"]:
        assert row["comparison_reason"] and row["previous_known"] is False
        assert row["profit_delta_cents"] is None
    snapshot = svc.comparison(case.actor, month, company_id=company)
    assert snapshot["rows"] == result
    # The ledger selection fixture deliberately has no real report template.
    # Only a report built from live inputs is eligible for download (tested below).
    with pytest.raises(AccountingError, match="模板"):
        svc.comparison(case.actor, month, company_id=company, export=True)
    assert sorted((x["report_version"], x["previous_version"]) for x in result) == [(1, 2), (2, 1)]
    assert all(x["missing_fields"] == [] for x in result)
    with pytest.raises(AccountingError):
        svc.comparison(case.actor, month, company_id="other-company", export=True)

    class Revoked(type(svc.access)):
        def book(self, conn, actor, book_id, capability="read"):
            if capability == "export":
                raise AccountingError("无导出权", 403)
            return super().book(conn, actor, book_id, capability)

    with pytest.raises(AccountingError, match="无导出权"):
        FirmInsightsExtraService(case.db, Revoked()).comparison(case.actor, month, export=True)


@pytest.mark.parametrize("prev,month", [("2026-11", "2026-12"), ("2026-12", "2027-01")])
def test_same_company_different_ledgers(case, prev, month):
    check_ledgers(case, case.company["id"], prev, month)


def test_export_must_still_match_report_mapping(business):
    case = business
    _prepared(case)
    reports = ReportService(case.db)
    actor = case.manager
    report = reports.create(actor, case.book["id"], "2026-10")["report"]
    reports.validate(actor, report["id"])
    reports.review(
        case.actors["accountant"],
        report["id"],
        ReportCommand(expected_version=report["version"], reason="核对单位报表"),
    )
    svc = FirmInsightsExtraService(case.db)

    def download():
        return svc.comparison(actor, "2026-10", company_id=case.company["id"], export=True)["rows"]

    rows = download()
    assert len(rows) == 1 and rows[0]["known"]
    with case.db.transaction(write=True) as conn:
        conn.execute(
            "INSERT INTO report_line_mappings(id,firm_id,template_id,template_version,version,"
            "line_code,line_name,line_kind,account_prefix,sign,active,created_by,created_at) "
            "VALUES(?,?,?,?,1,'revenue','营业收入','revenue','6001',1,TRUE,?,?)",
            (
                uuid.uuid4().hex,
                case.manager.firm_id,
                "small_enterprise_basic",
                1,
                case.manager.user_id,
                "2026-11-30T00:00:00+00:00",
            ),
        )
    with pytest.raises(AccountingError, match="映射") as err:
        download()
    assert err.value.status == 409
