from types import SimpleNamespace

from app.accounting.database import Database
from app.business.service import BusinessService
from test_business_postgres import business_case, business_postgres
from test_postgres_integration import pytestmark
from test_queue_worker_postgres import WORKER_URL
from test_stage25_service_plans import ServicePlansService
from test_t69_archive import verify_archive


def test_archive_counts_only_under_material_rls(business_case):
    case = business_case
    archive = case.person(firm_role="reviewer", book_role="viewer")
    c = SimpleNamespace(
        db=case.db,
        owner=case.owner,
        employee=case.employee,
        reviewer=case.reviewer,
        book=case.book,
        plans=ServicePlansService(case.db, case.service, BusinessService(case.db)),
    )
    worker = Database(WORKER_URL)
    try:
        verify_archive(c, worker, archive, case.viewer)
    finally:
        worker.close()
