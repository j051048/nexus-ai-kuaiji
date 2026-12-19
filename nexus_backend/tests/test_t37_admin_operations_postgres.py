"""Run with the restricted accounting_app fixture and real RLS policies."""

import pytest

from app.accounting.admin_operations import operations
from app.accounting.admin_service import AdminService
from app.accounting.domain import AccountingError
from test_postgres_integration import case, create_draft, peer, postgres  # noqa: F401
from test_opt02_ctrl01_writeoff_postgres import pytestmark  # noqa: F401


def test_t37_manager_and_cross_firm_postgres(case):
    service = AdminService(case.db)
    create_draft(case)
    outside = peer(case, firm_role="owner", other_firm=True)
    local = peer(case, company_role="admin")
    for actor, expected in ((case.reviewer, 403), (outside, 404), (local, 403)):
        with pytest.raises(AccountingError) as denied:
            operations(service, actor, "2026-10", case.company)
        assert denied.value.status == expected
    assert not operations(service, outside, "2026-10")["tasks"]
    assert not operations(service, case.actor, "2026-11")["tasks"]
    view = operations(service, case.actor, "2026-10", case.company)
    rows = [r for r in view["tasks"] if r["kind"] == "voucher"]
    assert len(rows) == 1 and rows[0]["status"] == "draft" and rows[0]["last_at"]
    assert rows[0]["book_id"] == case.book
    assert [r["company_id"] for r in view["usage"]] == [case.company]
    assert "测试供应商" not in str(view)
