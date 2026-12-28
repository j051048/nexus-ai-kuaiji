"""Read-only comparisons must use exact master IDs and the two authorized sides."""

import pytest

from app.accounting.domain import AccountingError
from app.ledgers.models import EntityCreate
from app.ledgers.service import LedgersService
from app.posting.models import ManualLine, ManualVoucher
from app.reports.consolidation import ConsolidationService, build_worksheet
from review_policy_fixtures import post_reviewed_manual
from test_b04_pilot import setup_b03
from test_business import business  # noqa: F401
from test_consolidation_worksheet import group  # noqa: F401


def test_posted_auxiliary_requires_an_active_exact_mapping_and_both_companies(business):
    case = business
    actor = case.manager
    service = ConsolidationService(case.db)
    first, second = case.company["id"], case.other["id"]
    opening, posting = setup_b03(case)
    party = LedgersService(case.db).create_entity(
        actor,
        case.book["id"],
        EntityCreate(kind="counterparty", code="IC-OTHER", name=case.other["name"]),
    )
    post_reviewed_manual(
        posting,
        actor,
        ManualVoucher(
            command_key="ic-post-001",
            book_id=case.book["id"],
            voucher_date="2026-10-16",
            description="合成集团内部服务费",
            lines=[
                ManualLine(account_id=opening["expense"]["id"], account_version=1, debit="123.45"),
                ManualLine(
                    account_id=opening["payable"]["id"],
                    account_version=1,
                    credit="123.45",
                    auxiliary_values={"counterparty": party["id"]},
                ),
            ],
        ),
    )
    both = [first, second]
    assert not service.worksheet(actor, "2026-10", both)["balances"]
    service.save_party(actor, first, party["id"], "合成往来单位", second)
    sheet = service.worksheet(actor, "2026-10", both)
    assert [r["amount_cents"] for r in sheet["balances"]] == [12345]
    assert sheet["not_merged_pairs"][0]["status"] == "one_sided"
    assert not service.worksheet(actor, "2026-11", both)["balances"]
    narrow = service.worksheet(actor, "2026-10", [first])
    assert not narrow["balances"] and not narrow["pairs"] and not narrow["not_merged_pairs"]
    service.save_party(actor, first, party["id"], "合成往来单位", second, status="inactive")
    assert not service.worksheet(actor, "2026-10", both)["balances"]
    with pytest.raises(AccountingError) as denied:
        service.worksheet(case.actors["accountant"], "2026-10", both)
    assert denied.value.status == 403


def test_unselected_or_denied_counterparty_never_contributes_to_eliminations(group, monkeypatch):
    service, actor, left, right = group.service, group.manager, group.company_a, group.company_b
    entry = service.create_elimination(actor, left, right, "2026-10", "internal_revenue", 54001)
    assert service.worksheet(actor, "2026-10", [left])["pending_eliminations"] == []
    assert service.eliminations(actor, "2026-10", [left])["items"] == []
    assert (
        service.worksheet(actor, "2026-10", [left, right])["pending_eliminations"][0]["id"]
        == entry["id"]
    )
    service.review_elimination(group.reviewer, entry["id"], True)
    company = service.access.company

    def restricted(conn, current, company_id, **kwargs):
        if company_id == right:
            raise AccountingError("已撤权", 403)
        return company(conn, current, company_id, **kwargs)

    monkeypatch.setattr(service.access, "company", restricted)
    sheet = service.worksheet(actor, "2026-10", [left, right])
    assert sheet["denied_companies"] == [right]
    assert sheet["elimination_totals"]["approved_cents"] == 0
    assert service.eliminations(actor, "2026-10", [left, right])["items"] == []


def test_unknown_standards_and_unselected_pairs_cannot_be_counted_as_reconciled():
    pair = {"company_id": "a", "counterparty_company_id": "b", "status": "balanced"}
    sheet = build_worksheet(
        requested=["a", "b"],
        companies=[{"company_id": "a"}, {"company_id": "b"}],
        standards={},
        pairs=[pair, {**pair, "counterparty_company_id": "other"}],
        eliminations=[],
    )
    assert sheet["pairs"] == []
    assert [item["reason"] for item in sheet["not_merged_pairs"]] == ["standard_unknown"]
