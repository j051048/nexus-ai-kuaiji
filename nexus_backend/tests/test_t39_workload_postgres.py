"""Exercise workload through the dedicated restricted PostgreSQL role."""

import pytest

from app.accounting.domain import AccountingError
from app.operations.efficiency import EfficiencyService
from test_postgres_integration import case, create_draft, postgres, pytestmark


def test_pg_manager_scope_and_pending_drafts(case):
    create_draft(case)
    service = EfficiencyService(case.db)
    data = service.workload(case.actor, "2026-10", company_id=case.company)
    (item,) = data["items"]
    assert item["company_id"] == case.company
    assert item["roles"]["accounting"] == {"volume": 1, "pending": 1}
    assert item["credited_seconds"] is None
    assert item["automation"]["first_pass_rate"] is None
    with pytest.raises(AccountingError) as denied:
        service.workload(case.reviewer, "2026-10", company_id=case.company)
    assert denied.value.status == 403

    summary = service.workload_summary(case.actor, "2026-10")
    assert case.company in {r["company_id"] for r in summary["items"]}
    with pytest.raises(AccountingError) as denied_summary:
        service.workload_summary(case.reviewer, "2026-10")
    assert denied_summary.value.status == 403
