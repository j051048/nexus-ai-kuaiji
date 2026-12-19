from types import SimpleNamespace
from test_fix03_tplus_postgres import business_case, business_postgres, _posted, pytestmark  # noqa: F401
from test_t23_cash_allocation import cash_split


def test_postgres_split_cash(business_case):
    c = business_case
    _posted(c)
    # 与 SQLite close_case 一致，先由正式的出表事务初始化当前准则模板。
    from app.reports.service import ReportService

    ReportService(c.db).create(c.owner, c.book, "2026-10")
    cash_split(
        SimpleNamespace(
            db=c.db, book={"id": c.book}, manager=c.owner, reviewer=c.person(firm_role="admin")
        )
    )


def test_project_ledger_pg(business_case):
    from test_t19_23_workbench import test_aux_choices_only_used_and_scoped
    from app.business.service import BusinessService
    from app.accounting.directory import DirectoryService

    c = business_case
    test_aux_choices_only_used_and_scoped(
        SimpleNamespace(
            db=c.db,
            service=BusinessService(c.db),
            directory=DirectoryService(c.db),
            ledger=c.service,
            manager=c.owner,
            company={"id": c.company},
            book={"id": c.book},
            actors={
                "accountant": c.reviewer,
                "employee": c.employee,
                "approver": c.approver,
                "finance": c.finance,
            },
        )
    )


def test_vehicle_sources_pg(business_case):
    from test_t23_fleet_drill import test_vehicle_match_has_evidence_and_no_false_receipt
    from app.accounting.directory import DirectoryService

    c = business_case
    test_vehicle_match_has_evidence_and_no_false_receipt(
        SimpleNamespace(
            db=c.db,
            directory=DirectoryService(c.db),
            manager=c.owner,
            company={"id": c.company},
            book={"id": c.book},
            actors={"accountant": c.reviewer, "employee": c.employee},
        )
    )
