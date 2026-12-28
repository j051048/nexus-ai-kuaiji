"""Five-role measurements under the restricted PostgreSQL runtime role."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError
from app.accounting.duty_roles import DutyRoleService
from app.operations.efficiency import EfficiencyService
from test_postgres_integration import case, peer, postgres, pytestmark  # noqa: F401
from test_t58_work_observations import pulse


def test_pg_supervisor_time_is_private_and_role_bound(case):
    service = EfficiencyService(case.db)
    reviewer = peer(case, firm_role="reviewer", book_role="viewer")
    DutyRoleService(case.db).grant(
        case.actor, case.book, reviewer.user_id, role="review_supervisor", reason="正式授权验证"
    )
    stamp = datetime.now(timezone.utc) + timedelta(seconds=10)
    stream = uuid4().hex
    service._stamp = lambda _: stamp.isoformat()
    service.observe(reviewer, pulse(case.book, stream))
    stamp += timedelta(seconds=20)
    service.observe(reviewer, pulse(case.book, stream, 1, active_ms=16000, wait_ms=4000))
    result = service.workload(case.actor, "2026-10", company_id=case.company)
    summary = result["role_measurement"]
    assert (
        summary["supervisor"] == summary["total"] == result["items"][0]["role_measurement"]["total"]
    )
    assert summary["supervisor"]["operators"] == 1
    assert summary["supervisor"]["active_ms"] == 16000 and summary["supervisor"]["wait_ms"] == 4000
    assert reviewer.user_id not in str(result)
    with pytest.raises(AccountingError) as denied:
        service.workload(reviewer, "2026-10")
    assert denied.value.status == 403
