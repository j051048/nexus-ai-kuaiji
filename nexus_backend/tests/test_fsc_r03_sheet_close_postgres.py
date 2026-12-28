from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import Actor
from app.accounting.models import BookCreate, FirmCreate, FirmMemberGrant
from app.accounting.service import AccountingService
from app.business.storage import AttachmentStore
from app.accounting.domain import AccountingError
from app.fsc.imports import FscImportService
from test_fsc_r03_sheet_close import check_locked, check_orphan, register_reference
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_p0_close_upload_postgres import _lock, _reviewed_close


@pytest.fixture
def p0_case(pg, tmp_path):
    db, _ = pg
    directory = DirectoryService(db)
    manager, reviewer = uuid4().hex, uuid4().hex
    for uid in (manager, reviewer):
        directory.register_identity(
            SimpleNamespace(user_id=uid, display_name="合成月结", email=uid + "@example.test")
        )
    firm = directory.create_firm(manager, FirmCreate(name="月结测试" + manager[:8]))["id"]
    owner = Actor(manager, firm)
    directory.grant_firm_member(
        owner, FirmMemberGrant(email=reviewer + "@example.test", role="admin")
    )
    book = AccountingService(db).create_book(
        owner, BookCreate(name="合成出租车" + manager[:8], period="2026-10")
    )
    return SimpleNamespace(
        db=db,
        manager=owner,
        reviewer=Actor(reviewer, firm),
        book=book,
        store=AttachmentStore(tmp_path / "originals"),
    )


def test_postgresql_late_original_and_new_preflight(p0_case):
    c = p0_case
    svc = FscImportService(c.db, storage=c.store)
    ready = _reviewed_close(c)
    check_orphan(c, ready.close, ready.report_id, svc)
    result = _lock(c, ready)
    assert isinstance(result, AccountingError) and result.status == 409


def test_postgresql_locked_original(p0_case):
    c = p0_case
    svc = FscImportService(c.db, storage=c.store)
    original, preview, args = register_reference(c, svc)
    ready = _reviewed_close(c)
    assert _lock(c, ready)["close"]["status"] == "locked"
    check_locked(c, svc, original, preview, args)
