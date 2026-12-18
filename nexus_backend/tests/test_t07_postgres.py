from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa:F401
from test_opt07_writeoff import make_book
from app.accounting.database import Database
from test_t07_register import register_case
from test_t07_month import workbook_case


def test_card_to_gl(pg_migrated):
    from test_t07_asset_balance import pending_depreciation

    pending_depreciation(Database(APP_URL))


def test_register(pg_migrated):
    register_case(make_book(Database(APP_URL)))


def test_workbook(pg_migrated):
    workbook_case(make_book(Database(APP_URL)))


def test_single_stock_revision_and_tenant_visibility(pg_migrated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import pytest
    from app.periodic.register import Register, StockFile
    from app.periodic.service import PeriodicService
    from app.periodic.parts import HEADER
    from app.accounting.domain import AccountingError

    db = Database(APP_URL)
    try:
        a = make_book(db)
        other = make_book(db)
        b = a.book["id"]
        service = Register(PeriodicService(db))
        company = service.view(a.maker, b)["company"]
        from test_t12_t17_close import account

        file = StockFile(
            account_id=account(a, "1403", "原材料"),
            basis="试点仓库明细01",
            csv=",".join(HEADER) + "\n" + company + ",2026-10-31,1,E1,仓库1,配件,件,结存,0,0.00,,,",
        )
        digest = service.preview(a.maker, b, file)["digest"]
        barrier = Barrier(2)

        def send():
            barrier.wait(timeout=10)
            try:
                return service.submit(a.maker, b, file, digest)["id"]
            except AccountingError as exc:
                assert exc.status == 409
                return None

        with ThreadPoolExecutor(2) as pool:
            done = [x for x in pool.map(lambda _: send(), range(2)) if x]
        assert len(done) == 1
        for user in (a.viewer, other.manager):
            with pytest.raises(AccountingError):
                service.view(user, b)
            with db.transaction(actor=user) as conn:
                assert not conn.execute(
                    "SELECT 1 FROM periodic_evidence WHERE id=?", (done[0],)
                ).fetchone()
        with db.transaction(actor=a.reviewer) as conn:
            assert (
                conn.execute(
                    "SELECT count(*) FROM periodic_evidence WHERE book_id=?", (b,)
                ).fetchone()[0]
                == 1
            )
    finally:
        db.close()
