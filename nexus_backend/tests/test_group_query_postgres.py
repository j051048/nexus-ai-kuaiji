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

    from test_fsc_r31_r32 import ask, payments, practice

    # The first firm already owns two additional 12.01 payments.
    # Check that neither is included in the second firm's unfiltered total.
    owner = Actor(uid, directory.create_firm(uid, FirmCreate(name="问数回归" + uid[:8]))["id"])
    ask(db, owner, book("甲方"), book("乙方"))
    payments(db, owner, book("付款检查"))
    from app.accounting.models import FirmMemberGrant, BookMemberGrant

    history = book("历史经验")
    rid = uuid4().hex
    email = rid + "@example.test"
    directory.register_identity(SimpleNamespace(user_id=rid, display_name="模拟复核", email=email))
    directory.grant_firm_member(owner, FirmMemberGrant(email=email, role="reviewer"))
    directory.grant_book_member(owner, history, rid, BookMemberGrant(role="reviewer"))
    practice(db, owner, history)
