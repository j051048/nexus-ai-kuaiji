from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from test_opt02_ctrl01_writeoff_postgres import _build_pg_case, pytestmark, pg_migrated
from app.documents.service import DocumentService
from app.documents.payment_ledger import PaymentLedgerService
from app.accounting.domain import AccountingError
from test_month4 import entry, make


def test_payment_concurrent(pg_migrated):
    c = _build_pg_case()
    c.documents = DocumentService(c.db)
    c.creator = c.maker
    c.payment_ledger = PaymentLedgerService(c.db, c.documents, None, None)
    row = entry(c, account_code="1122")
    barrier = Barrier(2)

    def run(i):
        barrier.wait(timeout=10)
        try:
            return make(c, row)["document"]["id"]
        except AccountingError as e:
            assert e.status == 409
            return None

    with ThreadPoolExecutor(2) as workers:
        assert sum(bool(x) for x in workers.map(run, range(2))) == 1
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            len(
                conn.execute(
                    "SELECT id FROM accounting_documents WHERE book_id=?", (c.book["id"],)
                ).fetchall()
            )
            == 1
        )
        assert (
            len(
                conn.execute(
                    "SELECT id FROM ledger_audit_events WHERE entity_id=? AND action='document_created'",
                    (row["id"],),
                ).fetchall()
            )
            == 1
        )


def test_concurrent_sign(pg_migrated):
    from test_month4_files import concurrent_sign

    concurrent_sign(_build_pg_case())
