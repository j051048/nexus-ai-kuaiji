"""Restricted PG role repeat of the five-duty original sheet regressions."""

from types import SimpleNamespace
from uuid import uuid4

from app.accounting.domain import Actor
from app.accounting.directory import DirectoryService
from app.accounting.models import BookCreate, FirmCreate
from app.accounting.service import AccountingService
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_fsc_r01_r02 import exercise_roles, exercise_accounts, exercise_damaged, fixture


def pg_case(pg):
    db, _ = pg
    directory = DirectoryService(db)
    uid = uuid4().hex
    directory.register_identity(
        SimpleNamespace(user_id=uid, display_name="五岗测试", email=uid + "@example.test")
    )
    firm = directory.create_firm(uid, FirmCreate(name="原表职责测试" + uid[:8]))
    manager = Actor(uid, firm["id"])
    ledger = AccountingService(db)
    book = ledger.create_book(manager, BookCreate(name="模拟当月原表" + uid[:8], period="2026-10"))
    return SimpleNamespace(db=db, book=book, manager=manager, ledger=ledger)


def prepare(pg, tmp_path, recipe="taxi"):
    return fixture(pg_case(pg), tmp_path, recipe)


def test_pg_maker_duty_and_version(pg, tmp_path):
    exercise_roles(prepare(pg, tmp_path))


def test_pg_media_account_constraint_survives_edit(pg, tmp_path):
    exercise_accounts(prepare(pg, tmp_path, "media_schedule"), "1002", "6001", "33.34")


def test_pg_frozen_file_verification(pg, tmp_path):
    exercise_damaged(prepare(pg, tmp_path))


def test_pg_same_business_revision_retains_basis(pg, tmp_path):
    from test_fsc_r01_r02 import issue, update
    f = prepare(pg, tmp_path)
    draft = issue(f)
    basis = f.flow.evidence(f.E, f.bid, draft)["basis"]
    version = update(f, f.B, draft, credit="6001")["version"]
    result = f.ledger.decision_history(f.E, f.bid, draft, version)
    assert result["basis"] == basis and basis["scope"] == f.bid
    assert [r["channel"] for r in result["revisions"]] == ["sheet", "manual"]
    assert result["revisions"][0]["difference"] == ["科目"]
