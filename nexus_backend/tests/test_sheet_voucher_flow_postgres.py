from uuid import uuid4

from app.accounting.domain import Actor
from app.accounting.models import BookCreate, FirmCreate
from app.accounting.directory import DirectoryService
from app.accounting.service import AccountingService
from types import SimpleNamespace
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_sheet_voucher_flow import exercise


def test_five_distinct_roles_pg(pg, tmp_path):
    db, _ = pg
    directory = DirectoryService(db)
    uid = uuid4().hex
    directory.register_identity(
        SimpleNamespace(user_id=uid, display_name="模拟", email=uid + "@example.test")
    )
    firm = directory.create_firm(uid, FirmCreate(name="合成原表验收" + uid[:8]))
    owner = Actor(uid, firm["id"])
    bid = AccountingService(db).create_book(
        owner, BookCreate(name="合成出租车" + uid[:6], period="2026-10")
    )["id"]
    exercise(db, owner, bid, tmp_path)
