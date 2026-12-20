"""RLS, worker dispatch and actor revocation on both PostgreSQL majors."""

import pytest

from app.accounting.database import Database
from app.accounting.domain import AccountingError
from test_postgres_integration import case, postgres, pytestmark, peer, ADMIN_URL  # noqa: F401
from test_queue_worker_postgres import WORKER_URL
from test_business_postgres import business_case, business_postgres  # noqa: F401
from test_t63_inspections import duplicate_batch, check_duplicate


def test_material_generation_and_acceptance_reschedule_without_manual_sync(business_case):
    from types import SimpleNamespace

    from app.business.service import BusinessService
    from app.exception_pool.inspections import inspections, inspect_one
    from test_stage25_service_plans import generated, no_activity, review, ServicePlansService

    case = business_case
    plans = ServicePlansService(case.db, case.service, BusinessService(case.db))
    _, item = generated(
        SimpleNamespace(plans=plans, owner=case.owner, book=case.book, employee=case.employee)
    )
    worker = Database(WORKER_URL)

    def run():
        assert inspect_one(worker, book_id=case.book)
        report = inspections(case.db, case.owner, case.book)
        assert report["background_state"] == "scheduled"
        return next(check for check in report["checks"] if check["code"] == "materials")

    try:
        (item_id,) = run()["pool_ids"]
        plans.submit(case.employee, item["id"], no_activity())
        plans.review(case.reviewer, item["id"], review())
        result = run()
        assert result["count"] == 0
        from app.exception_pool.service import ExceptionPoolService

        notice = ExceptionPoolService(case.db).get(case.owner, item_id)
        assert notice["status"] == "resolved" and "自动复查" in notice["resolution_note"]
    finally:
        worker.close()


def test_scoped_inspection_with_two_workers(case, tmp_path):
    worker = Database(WORKER_URL)
    try:
        check_duplicate(case.db, worker, case.actor, case.company, case.book, tmp_path)
    finally:
        worker.close()


def test_revocation_before_dispatch_and_cross_firm_denial(case, tmp_path):
    from app.exception_pool.inspections import inspect_one, inspections

    actor = peer(case, firm_role="operator", book_role="editor")
    duplicate_batch(case.db, actor, case.company, case.book, tmp_path, manager=case.actor)
    other = peer(case, other_firm=True)
    with case.db.transaction(actor=other) as conn:
        assert not conn.execute(
            "SELECT book_id FROM inspection_watches WHERE book_id=?", (case.book,)
        ).fetchall()
    for refresh in (True, False):
        with pytest.raises(AccountingError):
            inspections(case.db, other, case.book, refresh=refresh)
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "DELETE FROM accounting.book_access WHERE book_id=%s AND user_id=%s",
            (case.book, actor.user_id),
        )
    worker = Database(WORKER_URL)
    try:
        assert inspect_one(worker, book_id=case.book)
    finally:
        worker.close()
    with case.db.transaction(actor=case.actor) as conn:
        assert not conn.execute(
            "SELECT id FROM exception_pool_items WHERE book_id=?", (case.book,)
        ).fetchall()
    assert inspections(case.db, case.actor, case.book)["background_state"] == "attention"
    with pytest.raises(AccountingError):
        inspections(case.db, actor, case.book)
