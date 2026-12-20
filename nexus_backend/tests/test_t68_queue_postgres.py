from test_postgres_integration import case, postgres, pytestmark
from test_queue_worker_postgres import WORKER_URL
from app.accounting.database import Database
from test_t68_queue import check_inbox


def test_pg_desk_and_background(case, tmp_path):
    worker = Database(WORKER_URL)
    try:
        check_inbox(case.db, worker, case.actor, case.company, case.book, tmp_path)
    finally:
        worker.close()


def test_revocation_recovery_entry(case, tmp_path):
    from test_t63_inspections_postgres import test_revocation_before_dispatch_and_cross_firm_denial
    from test_t68_queue import (
        workspace,
        SimpleNamespace,
        AccountingService,
        BusinessService,
        inspections,
    )

    test_revocation_before_dispatch_and_cross_firm_denial(case, tmp_path)
    w = workspace(
        SimpleNamespace(
            db=case.db, ledger=AccountingService(case.db), service=BusinessService(case.db)
        )
    )

    def paused():
        return w.list(case.actor, perspective="accountant", book_id=case.book, q="巡检暂停")[
            "tasks"
        ]

    assert [r["ref"] for r in paused()] == ["watch:" + case.book]
    assert (
        inspections(case.db, case.actor, case.book, refresh=True)["background_state"] == "pending"
    )
    assert not paused()
    assert (
        w.list(case.actor, perspective="tax", book_id=case.book, q="重复发票")["pagination"][
            "total"
        ]
        == 1
    )
