import pytest
from app.reports.fleet import FleetMetricsService
from app.accounting.domain import AccountingError
from test_h3_fleet import business


def test_vehicle_match_has_evidence_and_no_false_receipt(business):
    from test_h3_fleet import (
        test_fleet_contribution_keeps_unallocated_cost_and_does_not_fake_net_profit as prepare,
    )

    prepare(business)
    c = business
    service = FleetMetricsService(c.db)
    book = c.book["id"]
    result = service.overview(c.manager, book, "2026-10")
    for v in result["vehicles"]:
        assert (
            sum(e["amount_cents"] for e in v["evidence"] if e["kind"] in ("fee", "lease"))
            == v["revenue_cents"]
        )
        assert (
            sum(e["amount_cents"] for e in v["evidence"] if e["kind"] not in ("fee", "lease"))
            == v["assigned_cost_cents"]
        )
    assert {d["external_id"]: d["billed_cents"] for d in result["drivers"]} == {
        "D1": 9000,
        "D2": 13500,
    }
    assert result["contracts"]
    assert result["evidence_offset"] == 0
    page = service.overview(
        c.manager, book, "2026-10", evidence_offset=100, evidence_version=result["evidence_version"]
    )
    assert page["totals"] == result["totals"] and not any(x["evidence"] for x in page["vehicles"])
    with pytest.raises(AccountingError):
        service.overview(c.manager, book, "2026-10", evidence_offset=100, evidence_version="a" * 64)
    from app.accounting.models import BookMemberGrant

    viewer = c.actors["accountant"]
    c.directory.grant_book_member(c.manager, book, viewer.user_id, BookMemberGrant(role="viewer"))
    limited = service.overview(viewer, book, "2026-10")
    assert not limited["can_trace"]
    for v in limited["vehicles"]:
        assert not any(
            v[key]
            for key in (
                "evidence",
                "fee_batch_ids",
                "lease_contract_ids",
                "cost_source_ids",
                "cost_batch_ids",
            )
        )
    with pytest.raises(AccountingError):
        service.overview(
            viewer,
            book,
            "2026-10",
            evidence_offset=100,
            evidence_version=result["evidence_version"],
        )
    for row in result["contracts"]:
        fees = [e for e in row["evidence"] if e["kind"] == "fee"]
        assert sum(e["amount_cents"] for e in fees) == row["fee_cents"]
        assert all(e["source_id"] and e["row_no"] and e["voucher"] is None for e in fees)
        assert all("rows_json" not in e for e in fees)
    with pytest.raises(AccountingError):
        service.overview(c.manager, book, "2026-11")


def test_next_source_page_keeps_total_and_no_duplicates():
    from app.reports.fleet import _source

    group = {}
    for i in range(205):
        _source(group, {"source_id": str(i)}, 200)
    assert group["source_count"] == 205
    assert [e["source_id"] for e in group["evidence"]] == list(map(str, range(200, 205)))
