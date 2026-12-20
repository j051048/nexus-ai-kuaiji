from test_postgres_integration import case, postgres, pytestmark, peer
from test_t59_followups import check_intake, staged_invoice


def test_import_replayed_competing_workers(case, tmp_path):
    check_intake(case.db, case.actor, case.company, case.book, tmp_path)


def test_import_revoked_actor_cannot_run(case, tmp_path):
    from test_postgres_integration import ADMIN_URL
    from app.automation.followups import process_one
    from app.automation.service import AutomationService

    actor = peer(case, firm_role="operator", book_role="editor")
    svc, upload = staged_invoice(case.db, actor, case.company, tmp_path, manager=case.actor)
    svc.create(actor, case.book, upload)
    (job,) = AutomationService(case.db).followups(case.actor, case.book)["items"]
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "DELETE FROM accounting.book_access WHERE book_id=%s AND user_id=%s",
            (case.book, actor.user_id),
        )
    from app.accounting.database import Database
    from test_queue_worker_postgres import WORKER_URL

    worker_db = Database(WORKER_URL)
    try:
        assert process_one(worker_db, job_id=job["id"])
    finally:
        worker_db.close()
    (pending,) = AutomationService(case.db).followups(case.actor, case.book)["items"]
    assert pending["state"] == "attention"
    with case.db.transaction(actor=case.actor) as conn:
        assert not conn.execute(
            "SELECT id FROM automation_runs WHERE book_id=?", (case.book,)
        ).fetchall()
    # Scope tests use RLS-bound sessions, never the database owner.
    with case.db.transaction(actor=peer(case, other_firm=True)) as conn:
        assert not conn.execute(
            "SELECT id FROM automation_followups WHERE book_id=?", (case.book,)
        ).fetchall()
