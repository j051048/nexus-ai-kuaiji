"""Verify app/worker handoff under the local PostgreSQL role split."""

import os
from types import SimpleNamespace
from uuid import uuid4

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import Actor
from app.accounting.models import BookCreate, FirmCreate
from app.accounting.service import AccountingService
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_soe_auto_inspection import exercise, freeze


def test_industry_inspection_postgres(pg, tmp_path, monkeypatch):
    freeze(monkeypatch)
    db, _ = pg
    directory = DirectoryService(db)
    uid = uuid4().hex
    directory.register_identity(
        SimpleNamespace(user_id=uid, display_name="巡检", email=uid + "@example.test")
    )
    actor = Actor(uid, directory.create_firm(uid, FirmCreate(name="原表巡检" + uid[:8]))["id"])
    bid = AccountingService(db).create_book(
        actor, BookCreate(name="合成传媒" + uid[:6], period="2026-10")
    )["id"]
    worker = Database(os.environ["ACCOUNTING_TEST_WORKER_DATABASE_URL"])
    try:
        exercise(db, worker, actor, bid, tmp_path)
    finally:
        worker.close()
