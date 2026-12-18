from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, CompanyCreate, FirmCreate
from app.accounting.service import AccountingService
from app.onboarding.setup import accounting_basis
from app.periodic.service import PeriodicService
from test_fsc13_closing_authority import _confirm
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_t02_formal_picker import verify_formal_picker
from test_tax01_pilot import TP_CONFIG


def _case(db):
    key = uuid4().hex
    directory = DirectoryService(db)
    directory.register_identity(
        SimpleNamespace(user_id=key, display_name="核算员", email=key + "@example.test")
    )
    manager = Actor(key, directory.create_firm(key, FirmCreate(name="隔离事务所" + key))["id"])
    company = directory.create_company(manager, CompanyCreate(name="演练企业" + key))
    ledger = AccountingService(db)
    book = ledger.create_book(
        manager, BookCreate(name="演练账套", period="2026-10", company_id=company["id"])
    )
    return SimpleNamespace(
        db=db, directory=directory, manager=manager, company=company, ledger=ledger, book=book
    )


def test_book_workspace_formal_mapping_and_closing_authority(pg_migrated):
    target = urlsplit(APP_URL)
    assert target.hostname in {"localhost", "127.0.0.1", "::1"} and "test" in target.path
    db = Database(APP_URL)
    try:
        case, other = _case(db), _case(db)
        verify_formal_picker(case)
        service = PeriodicService(db)
        _confirm(case, "tplus_voucher", TP_CONFIG)
        assert service.workspace(case.manager, case.book["id"])["closing_mode"] == "tplus_voucher"
        assert service.workspace(other.manager, other.book["id"])["closing_mode"] == "unconfirmed"
        with db.transaction(actor=case.manager) as conn:
            assert (
                accounting_basis(conn, case.manager.firm_id, case.company["id"])["status"]
                == "needs_confirmation"
            )
        with pytest.raises(AccountingError) as denied:
            other.ledger.get_book(other.manager, case.book["id"])
        assert denied.value.status == 404
        with pytest.raises(AccountingError):
            service.workspace(other.manager, case.book["id"])
    finally:
        db.close()
