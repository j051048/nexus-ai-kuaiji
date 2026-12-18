from uuid import uuid4

from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_opt16_five_entity_replication import _run_copy_scenario, _run_replication
from test_t10_candidates import Database, exercise


def test_candidate_race(pg_migrated):
    db = Database(APP_URL)
    try:
        exercise(db, race=True)
    finally:
        db.close()


def test_two_period_rollout_and_failure_recovery(pg_migrated, monkeypatch):
    db = Database(APP_URL)
    try:
        result = _run_replication(db, uuid4().hex[:8])
        assert result["new_application_pack_version"] == 2
        _run_copy_scenario(db, uuid4().hex[:8], monkeypatch)
    finally:
        db.close()


def test_close_basis_independent_of_manager_rights(pg_migrated):
    from app.periodic.authority import closing_plan
    from app.accounting.access import AccessControl
    from test_opt07_writeoff import make_book

    db = Database(APP_URL)
    try:
        case = make_book(db)
        b = case.book["id"]

        def basis(who):
            with db.transaction(actor=who) as conn:
                book = AccessControl().book(conn, who, b, "read")
                if who == case.maker:
                    assert not conn.execute(
                        "SELECT 1 FROM accounting_policies WHERE company_id=?",
                        (book["company_id"],),
                    ).fetchone()
                    assert conn.execute(
                        "SELECT 1 FROM accounting.book_active_policy(?)", (b,)
                    ).fetchone()
                return closing_plan(conn, book)["basis"]

        assert basis(case.manager) == basis(case.maker) == basis(case.reviewer)
    finally:
        db.close()


def test_external_id_unique_under_two_company_locks(pg_migrated, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.accounting.database import PostgresConnection
    from app.accounting.domain import AccountingError
    from app.accounting.models import BookCreate, CompanyCreate
    from app.opening.foundation import Foundation
    from app.opening.service import OpeningService
    from test_t01_t08_workspace_postgres import _case
    from test_t123_foundation import options

    db = Database(APP_URL)
    try:
        case = _case(db)
        company = case.directory.create_company(case.manager, CompanyCreate(name="独立法人"))
        second = case.ledger.create_book(
            case.manager, BookCreate(name="另一法人", period="2026-10", company_id=company["id"])
        )
        original = PostgresConnection.execute
        pending, finished = Event(), Event()

        def pause_before_first_insert(self, sql, *a, **kw):
            if "INSERT INTO book_setup_events" in sql and not pending.is_set():
                pending.set()
                finished.wait(2)
            return original(self, sql, *a, **kw)

        monkeypatch.setattr(PostgresConnection, "execute", pause_before_first_insert)

        def save(book, code):
            try:
                return Foundation(OpeningService(db)).save(
                    case.manager, book["id"], options(source="external", external_id=code)
                )["status"]
            except AccountingError as exc:
                assert exc.status == 409 and "外部账套编号" in exc.detail
                return "blocked"
            finally:
                finished.set()

        with ThreadPoolExecutor(2) as pool:
            one = pool.submit(save, case.book, "Tplus-003")
            assert pending.wait(10)
            two = pool.submit(save, second, "tplus-003")
            assert sorted([one.result(), two.result()]) == ["blocked", "pending"]
    finally:
        db.close()
