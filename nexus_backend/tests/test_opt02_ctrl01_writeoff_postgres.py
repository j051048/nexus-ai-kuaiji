"""OPT02 FIX01 · CTRL-01 双 PostgreSQL 会话并发核销。

两人在两条独立受限 PG 连接上同时对同一笔 100 元应收各核销 80 元：
必须仅一笔成功、另一笔 409、剩余 20 元，不出现超额核销。
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.ledgers.models import EntityCreate, ManagerGrant
from app.ledgers.service import LedgersService
from app.opening.models import (
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate,
)
from app.opening.service import OpeningService
from app.posting.models import ManualLine, ManualVoucher, OpeningBind
from app.posting.service import PostingService
from app.subledger.models import ControlAccountCreate, OpenItemCreate
from app.subledger.service import SubledgerService
from app.writeoff.models import (
    WriteoffConfirm,
    WriteoffOrderCreate,
    WriteoffPartInput,
    WriteoffVersionRequest,
)
from app.writeoff.service import WriteoffService
from review_policy_fixtures import post_reviewed_manual

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要专用 PostgreSQL 管理员及受限运行测试连接",
)

PERIOD = "2026-10"


@pytest.fixture(scope="module")
def pg_migrated():
    from scripts.migrate_accounting import migrate

    migrate(ADMIN_URL)
    return True


def _version(account) -> int:
    data = dict(account)
    return int(data.get("version") or data.get("current_version") or 1)


def _remaining(case, item):
    items = case.subledger.list_items(case.manager, case.book["id"], kind="receivable")
    return next(value["remaining_cents"] for value in items if value["id"] == item["id"])


def _build_pg_case():
    suffix = uuid4().hex[:10]
    db = Database(APP_URL)
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    ledgers = LedgersService(db)
    opening = OpeningService(db)
    posting = PostingService(db)
    subledger = SubledgerService(db)
    writeoff = WriteoffService(db)

    def person(name, firm_role, book_role):
        identity = SimpleNamespace(
            user_id=f"ctrl01-{name}-{suffix}",
            display_name=name,
            email=f"ctrl01-{name}-{suffix}@example.test",
        )
        directory.register_identity(identity)
        directory.grant_firm_member(manager, FirmMemberGrant(email=identity.email, role=firm_role))
        directory.grant_book_member(
            manager, book["id"], identity.user_id, BookMemberGrant(role=book_role)
        )
        return Actor(identity.user_id, firm["id"])

    owner = SimpleNamespace(
        user_id=f"ctrl01-owner-{suffix}",
        display_name="所有者",
        email=f"ctrl01-owner-{suffix}@example.test",
    )
    directory.register_identity(owner)
    firm = directory.create_firm(owner.user_id, FirmCreate(name=f"CTRL01事务所{suffix}"))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name=f"CTRL01企业{suffix}"))
    book = accounting.create_book(
        manager,
        BookCreate(name=f"CTRL01账套{suffix}", period=PERIOD, company_id=company["id"]),
    )
    maker = person("maker", "operator", "editor")
    reviewer = person("reviewer", "reviewer", "reviewer")
    ledgers.grant_manager(
        manager,
        book["id"],
        ManagerGrant(user_id=reviewer.user_id, reason="CTRL-01 PG 期初独立复核"),
    )

    with db.transaction(actor=manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
        ).fetchone()[0]
    policy = opening.create_policy(
        manager,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="small_scale",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="CTRL-01 PG 合成核算政策",
        ),
    )
    opening.approve_policy(reviewer, policy["id"])
    accounts = {
        code: opening.create_account(
            manager,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="CTRL-01 PG 合成核算科目",
            ),
        )
        for code, name, category, normal in (
            ("1002", "银行存款", "asset", "debit"),
            ("1122", "应收账款", "asset", "debit"),
            ("6601", "销售费用", "expense", "debit"),
        )
    }
    package = opening.create_package(
        manager,
        OpeningPackageCreate(ledger_id=ledger_id, target_period=PERIOD, policy_id=policy["id"]),
    )
    version = opening.import_version(
        manager,
        package["package"]["id"],
        OpeningImport(
            idempotency_key=f"ctrl01-opening-{suffix}",
            reason="CTRL-01 PG 零期初",
            lines=[
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=_version(account),
                    year_opening="0.00",
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening="0.00",
                )
                for account in accounts.values()
            ],
        ),
    )
    version_id = version["version"]["id"]
    opening.validate_version(manager, version_id)
    opening.submit_version(
        manager,
        version_id,
        OpeningCommand(expected_version=1, reason="提交 CTRL-01 PG 零余额期初"),
    )
    opening.approve_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="独立确认 CTRL-01 PG 期初"),
    )
    opening.freeze_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="冻结 CTRL-01 PG 期初"),
    )
    posting.bind_opening(
        manager,
        OpeningBind(
            book_id=book["id"], package_version_id=version_id, reason="CTRL-01 PG 绑定期初"
        ),
    )
    entity = ledgers.create_entity(
        manager,
        book["id"],
        EntityCreate(kind="counterparty", code=f"CUST-{suffix}", name=f"合成客户{suffix}"),
    )
    subledger.configure_control_account(
        manager,
        ControlAccountCreate(
            book_id=book["id"],
            kind="receivable",
            control_account_id=accounts["1122"]["id"],
            control_account_version=_version(accounts["1122"]),
            required_aux=[],
            effective_from="2026-01",
            reason="CTRL-01 PG 合成控制科目",
        ),
    )
    return SimpleNamespace(
        db=db,
        posting=posting,
        subledger=subledger,
        writeoff=writeoff,
        manager=manager,
        maker=maker,
        reviewer=reviewer,
        book=book,
        accounts=accounts,
        entity=entity,
    )


def _create_item(case):
    return case.subledger.create_item(
        case.manager,
        OpenItemCreate(
            book_id=case.book["id"],
            kind="receivable",
            counterparty_id=case.entity["id"],
            control_account_id=case.accounts["1122"]["id"],
            control_account_version=_version(case.accounts["1122"]),
            original_date="2026-10-08",
            due_date="2026-10-28",
            amount="100.00",
            reason="CTRL-01 PG 合成未结应收",
        ),
    )


def test_concurrent_confirm_only_one_can_consume_balance(pg_migrated):
    case = _build_pg_case()
    item = _create_item(case)
    orders = []
    for i in (1, 2):
        voucher = post_reviewed_manual(
            case.posting,
            case.reviewer,
            ManualVoucher(
                command_key=f"ctrl01-waiver-voucher-{uuid4().hex[:10]}-{i}",
                book_id=case.book["id"],
                voucher_date="2026-10-20",
                voucher_type="记",
                description=f"PG 并发减免-{i}",
                reason="CTRL-01 PG 虚构减免测试",
                lines=[
                    ManualLine(
                        account_id=case.accounts[code]["id"],
                        account_version=_version(case.accounts[code]),
                        debit=d,
                        credit=c,
                    )
                    for code, d, c in (("6601", "80.00", "0.00"), ("1122", "0.00", "80.00"))
                ],
            ),
        )
        order = case.writeoff.create_order(
            case.maker,
            WriteoffOrderCreate(
                book_id=case.book["id"],
                counterparty_name=case.entity["name"],
                scenario="waiver",
                source_type="manual",
                existing_voucher_id=voucher["voucher"]["id"],
                total="80.00",
                allocations=[WriteoffPartInput(item_id=item["id"], amount="80.00")],
                idempotency_key=f"ctrl01-order-{uuid4().hex[:10]}-{i}",
                reason="CTRL-01 PG 并发核销",
            ),
        )["order"]
        case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
        orders.append(order["id"])

    db_a = Database(APP_URL)
    db_b = Database(APP_URL)
    barrier = Barrier(2)

    def confirm(db, actor, order_id):
        barrier.wait(timeout=15)
        try:
            return WriteoffService(db).confirm(
                actor, order_id, WriteoffConfirm(expected_version=2)
            )["writeoff_status"]
        except AccountingError as error:
            return str(error.status)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(
            pool.map(
                lambda args: confirm(*args),
                [(db_a, case.manager, orders[0]), (db_b, case.reviewer, orders[1])],
            )
        )
    assert sorted(outcomes) == ["409", "confirmed"], outcomes
    assert _remaining(case, item) == 2000
    # 未超扣：仅一条已确认核销分配。
    statuses = sorted(
        WriteoffService(case.db).get_order(case.manager, order_id)["writeoff_status"]
        for order_id in orders
    )
    assert statuses == ["confirmed", "open"]
