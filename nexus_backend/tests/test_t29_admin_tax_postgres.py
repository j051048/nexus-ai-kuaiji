"""Run T29 with restricted app permissions and PostgreSQL native policies."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.accounting.admin_service import AdminService
from app.accounting.domain import AccountingError

from test_postgres_integration import case, peer, postgres, pytestmark  # noqa: F401
from test_t29_admin_tax import (
    change,
    check_audit,
    check_changes,
    check_legacy,
    check_rename,
    check_trace,
    new_tax,
    replace,
)


def test_pg_rename_and_audit(case):
    check_rename(case)
    check_audit(case)


def test_pg_permissions_and_version(case):
    check_changes(case, case.company, peer(case, company_role="admin"))


def test_pg_mask_screen_scope(case):
    check_legacy(
        case,
        case.company,
        peer(case, company_role="admin"),
        peer(case, firm_role="owner", other_firm=True),
    )


def test_pg_same_version_race_only_one_change_reaches_audit(case):
    gate = Barrier(2)
    admin = AdminService(case.db)

    def update(tax):
        request = change(**replace(tax))
        gate.wait(timeout=10)
        try:
            admin.update_company(case.actor, case.company, request)
        except AccountingError as error:
            assert error.status == 409
            return None
        return tax

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(update, [new_tax(), new_tax()]))
    assert results.count(None) == 1
    assert admin.reveal_sensitive(case.actor, case.company)["tax_id"] in results
    assert admin.audit(case.actor, company_id=case.company, action="company.update")["total"] == 1


def test_trace_workflow_and_handover_pg(case):
    check_trace(
        case,
        case.company,
        peer(case, company_role="admin"),
        peer(case, firm_role="owner", other_firm=True),
    )
