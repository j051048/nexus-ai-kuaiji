from types import SimpleNamespace
from uuid import uuid4
from app.accounting.directory import DirectoryService
from app.accounting.domain import Actor
from app.accounting.models import BookCreate, FirmCreate
from app.accounting.service import AccountingService
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_industry_period import exercise_period


def test_period_income_pg(pg, tmp_path):
    db, _ = pg
    directory = DirectoryService(db)
    uid = uuid4().hex
    directory.register_identity(
        SimpleNamespace(user_id=uid, display_name="合成", email=uid + "@example.test")
    )
    owner = Actor(uid, directory.create_firm(uid, FirmCreate(name="本机行业核算" + uid[:8]))["id"])
    bid = AccountingService(db).create_book(
        owner, BookCreate(name="模拟传媒公司" + uid[:6], period="2026-10")
    )["id"]
    exercise_period(db, owner, bid, tmp_path)

    from test_industry_period import exercise_subledger

    extra = AccountingService(db).create_book(
        owner, BookCreate(name="核对台账" + uid[:6], period="2026-10")
    )
    exercise_subledger(db, owner, extra["id"], tmp_path)
