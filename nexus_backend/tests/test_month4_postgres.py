from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from test_opt02_ctrl01_writeoff_postgres import _build_pg_case, pytestmark, pg_migrated
from app.documents.service import DocumentService
from app.documents.payment_ledger import PaymentLedgerService
from app.accounting.domain import AccountingError
from test_month4 import entry, make


def test_month_obligation_postgres(pg_migrated):
    from test_phase47 import test_required_month

    test_required_month(_build_pg_case())


def test_reopen_paid(pg_migrated):
    from test_opt07_writeoff import BankAccountCreate, _version
    from test_month4_files import reconcile_split

    c = _build_pg_case()
    acc = c.accounts["1002"]
    c.bank_account = c.subledger.create_bank_account(
        c.manager,
        BankAccountCreate(
            book_id=c.book["id"],
            name="合成基本户",
            ledger_account_id=acc["id"],
            ledger_account_version=_version(acc),
            reason="验证签认失效",
        ),
    )
    reconcile_split(c)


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
