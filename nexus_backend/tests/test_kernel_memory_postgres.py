import os
import pytest
from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.agent_runtime import memory
from test_kernel_memory import exercise
from test_postgres_integration import case, postgres, peer, pytestmark


def test_review_and_scope_pg(case, monkeypatch):
    worker_db = Database(os.environ["ACCOUNTING_TEST_WORKER_DATABASE_URL"])
    rt = exercise(case.db, case.book, case.reviewer, case.actor, monkeypatch, worker_db)
    other = peer(case, other_firm=True)
    with pytest.raises(AccountingError):
        memory.catalog(rt, other, case.book)
    with case.db.transaction(actor=other) as conn:
        for table in ("kernel_templates", "kernel_template_events"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
