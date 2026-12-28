from types import SimpleNamespace
from uuid import uuid4
from app.accounting.domain import Actor
from app.accounting.directory import DirectoryService
from app.accounting.models import BookCreate, CompanyCreate, FirmCreate
from app.accounting.service import AccountingService
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_group_query import exercise, exercise_industry


def test_group_query_postgres(pg, tmp_path):
    db, _ = pg
    directory = DirectoryService(db)
    uid = uuid4().hex
    directory.register_identity(
        SimpleNamespace(user_id=uid, display_name="模拟主管", email=uid + "@example.test")
    )
    owner = Actor(uid, directory.create_firm(uid, FirmCreate(name="合成查数" + uid[:8]))["id"])

    def book(name):
        company = directory.create_company(owner, CompanyCreate(name=name + uid[:8]))
        return AccountingService(db).create_book(
            owner, BookCreate(company_id=company["id"], name=name, period="2026-10")
        )["id"]

    exercise(db, owner, book("一号"), book("二号"), tmp_path)
    exercise_industry(db, owner, book("三号"), tmp_path)
