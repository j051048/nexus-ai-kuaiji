import os
import pytest
from types import SimpleNamespace
from uuid import uuid4

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import Actor
from app.accounting.models import BookCreate, FirmCreate
from app.accounting.service import AccountingService
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_fsc_r06_assignments import example, scoped, source_driven, takeover, revision


@pytest.mark.parametrize("corrected", [False, True])
def test_inspection_permissions_postgres(pg, tmp_path, monkeypatch, corrected):
    db, _ = pg
    directory = DirectoryService(db)
    uid = uuid4().hex
    directory.register_identity(
        SimpleNamespace(user_id=uid, display_name="巡检", email=uid + "@example.test")
    )
    owner = Actor(uid, directory.create_firm(uid, FirmCreate(name="分派验收" + uid[:8]))["id"])
    bid = AccountingService(db).create_book(
        owner, BookCreate(name="合成传媒" + uid[:6], period="2026-10")
    )["id"]
    worker = Database(os.environ["ACCOUNTING_TEST_WORKER_DATABASE_URL"])
    try:
        x = example(db, worker, owner, bid, tmp_path, monkeypatch)
        if corrected:
            revision(x)
            return
        for wrong in (x.employee, x.A, x.C):
            with db.transaction(actor=wrong) as conn:
                assert not conn.execute(
                    "SELECT * FROM accounting.fsc_inspection_handlers(?)", (x.issue,)
                ).fetchall()
        scoped(x)
        takeover(x)
        team_member = x.pool.get(x.E, x.issue)["assignee_id"]
        x.B = Actor(team_member, owner.firm_id)
        source_driven(x)
    finally:
        worker.close()
