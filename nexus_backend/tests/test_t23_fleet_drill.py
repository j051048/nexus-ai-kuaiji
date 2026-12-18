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
    assert result["contracts"]
    for row in result["contracts"]:
        fees = [e for e in row["evidence"] if e["kind"] == "fee"]
        assert sum(e["amount_cents"] for e in fees) == row["fee_cents"]
        assert all(e["source_id"] and e["row_no"] and e["voucher"] is None for e in fees)
        assert all("rows_json" not in e for e in fees)
    with pytest.raises(AccountingError):
        service.overview(c.manager, book, "2026-11")
