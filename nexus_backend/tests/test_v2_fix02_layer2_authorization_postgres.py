"""V2-FIX02 真实 PostgreSQL 受限运行角色复验（PG16 / PG17）。

仅在显式配置 `ACCOUNTING_TEST_POSTGRES_URL`（管理员，仅用于迁移）与
`ACCOUNTING_TEST_DATABASE_URL`（ak05_runtime 非超级用户运行角色）时运行。
复用 SQLite 红绿回归的同一断言体，验证 R04 集团底稿逐对象裁剪与 R05
账套级记忆范围在真实 RLS/受限角色下不泄露无权企业信息。
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    CompanyMemberGrant,
    DepartmentCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.group_consolidation.service import GroupConsolidationService
from test_h4_group_consolidation import _make_company
from test_v2_fix02_layer2_authorization import _assert_r04, _assert_r05

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要独立测试 PostgreSQL 的管理员及受限运行 DSN",
)


def _migrate():
    from scripts.migrate_accounting import migrate

    migrate(ADMIN_URL)


def _pg_h4(db, suffix):
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    service = GroupConsolidationService(db)

    def identity(name):
        user_id = f"pgfix02-{suffix}-{name}"
        person = SimpleNamespace(
            user_id=user_id,
            display_name=name,
            email=f"{user_id}@example.test",
        )
        directory.register_identity(person)
        return person

    owner = identity("owner")
    firm = directory.create_firm(owner.user_id, FirmCreate(name=f"FIX02 PG合成集团事务所-{suffix}"))
    manager = Actor(owner.user_id, firm["id"])

    def firm_member(name, role):
        person = identity(name)
        directory.grant_firm_member(manager, FirmMemberGrant(email=person.email, role=role))
        return Actor(person.user_id, firm["id"])

    preparer = firm_member("preparer", "operator")
    reviewer = firm_member("reviewer", "reviewer")
    viewer = firm_member("viewer", "viewer")
    parent = _make_company(
        db,
        directory,
        accounting,
        manager,
        slug=f"p-{suffix}",
        company_name="H4 合成母公司",
        standard="small_enterprise",
        revenue="100.00",
        tax="13.00",
        expense="20.00",
    )
    sub_a = _make_company(
        db,
        directory,
        accounting,
        manager,
        slug=f"a-{suffix}",
        company_name="H4 合成子公司A",
        standard="small_enterprise",
        revenue="200.00",
        tax="26.00",
        expense="50.00",
    )
    sub_b = _make_company(
        db,
        directory,
        accounting,
        manager,
        slug=f"b-{suffix}",
        company_name="H4 合成子公司B",
        standard="small_enterprise",
        revenue="300.00",
        tax="39.00",
        expense="70.00",
    )
    creator_identity = identity("creator")
    directory.grant_firm_member(
        manager, FirmMemberGrant(email=creator_identity.email, role="operator")
    )
    for company in (parent, sub_a, sub_b):
        directory.grant_book_member(
            manager,
            company.book["id"],
            creator_identity.user_id,
            BookMemberGrant(role="viewer"),
        )
    return SimpleNamespace(
        db=db,
        directory=directory,
        accounting=accounting,
        service=service,
        manager=manager,
        preparer=preparer,
        reviewer=reviewer,
        viewer=viewer,
        creator=Actor(creator_identity.user_id, manager.firm_id),
        parent=parent,
        sub_a=sub_a,
        sub_b=sub_b,
    )


def _pg_business(db, suffix):
    directory = DirectoryService(db)
    ledger = AccountingService(db)

    def user(name):
        user_id = f"pgfix02-{suffix}-{name}"
        person = SimpleNamespace(
            user_id=user_id,
            display_name=name,
            email=f"{user_id}@example.test",
        )
        directory.register_identity(person)
        return person

    owner = user("owner")
    firm = directory.create_firm(owner.user_id, FirmCreate(name=f"FIX02 PG合成业务事务所-{suffix}"))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name=f"第一客户企业-{suffix}"))
    other = directory.create_company(manager, CompanyCreate(name=f"第二客户企业-{suffix}"))
    department = directory.create_department(
        manager, company["id"], DepartmentCreate(name="业务部")
    )
    other_department = directory.create_department(
        manager, company["id"], DepartmentCreate(name="运营部")
    )
    book = ledger.create_book(
        manager,
        BookCreate(
            name=f"第一客户账套-{suffix}",
            period="2026-10",
            company_id=company["id"],
        ),
    )
    other_book = ledger.create_book(
        manager,
        BookCreate(
            name=f"第二客户账套-{suffix}",
            period="2026-10",
            company_id=other["id"],
        ),
    )
    actors = {}
    for name, role, dept in (
        ("employee", "employee", department["id"]),
        ("company_admin", "admin", department["id"]),
    ):
        person = user(name)
        directory.grant_company_member(
            manager,
            company["id"],
            CompanyMemberGrant(email=person.email, role=role, department_id=dept),
        )
        actors[name] = Actor(person.user_id, firm["id"])
    accountant = user("accountant")
    directory.grant_firm_member(manager, FirmMemberGrant(email=accountant.email, role="reviewer"))
    directory.grant_book_member(
        manager, book["id"], accountant.user_id, BookMemberGrant(role="reviewer")
    )
    actors["accountant"] = Actor(accountant.user_id, firm["id"])
    return SimpleNamespace(
        db=db,
        directory=directory,
        ledger=ledger,
        manager=manager,
        company=company,
        other=other,
        department=department,
        other_department=other_department,
        book=book,
        other_book=other_book,
        actors=actors,
    )


def test_fix02_r04_postgres_restricted_runtime_role():
    _migrate()
    db = Database(APP_URL)
    _assert_r04(_pg_h4(db, uuid4().hex[:10]), rls_strict=True)


def test_fix02_r05_postgres_restricted_runtime_role():
    _migrate()
    db = Database(APP_URL)
    _assert_r05(_pg_business(db, uuid4().hex[:10]))
