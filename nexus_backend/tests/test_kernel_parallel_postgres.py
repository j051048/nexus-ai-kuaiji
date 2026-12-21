import os
from app.accounting.database import Database
from test_kernel_parallel import compare
from test_postgres_integration import case, postgres, pytestmark


def test_pair_on_separate_connections(case, monkeypatch):
    db = Database(os.environ["ACCOUNTING_TEST_WORKER_DATABASE_URL"])
    try:
        compare(case.db, case.reviewer, case.book, db, monkeypatch)
    finally:
        db.close()
