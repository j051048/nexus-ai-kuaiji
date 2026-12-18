"""V2-FIX01/R10 PostgreSQL 20/17 真实受限连接与双会话并发验收。

覆盖：
- R10：两 PG 会话同时授出纳与复核（职责岗/账套复核权两种路径），任何次序都不可能两岗皆有效。
- FIX01：R01/R02 来源核准一致性、人工核查不替代审批、批准后变更阻断；
  R03 结算回执幂等、同键不同载荷冲突、不同回执累计、退款幂等、双会话并发重放/并发部分付款、
  unknown 在途阻断与占用。
所有业务写均经受限运行角色（APP_URL），不建立任何 SQL 旁路写入口。
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
from app.accounting.duty_roles import DutyRoleService
from app.treasury.funding import FundingService, apply_ledger_source
from app.treasury.roles import PaymentRoleService
from app.treasury.service import PaymentService

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要专用 PostgreSQL 管理员及受限运行测试连接",
)


@pytest.fixture(scope="module")
def pg_migrated():
    from scripts.migrate_accounting import migrate

    migrate(ADMIN_URL)
    return SimpleNamespace(admin=ADMIN_URL, app=APP_URL)


@pytest.fixture
def pg_case(pg_migrated):
    suffix = uuid4().hex[:10]
    db = Database(APP_URL)
    directory = DirectoryService(db)
    ledger = AccountingService(db)

    def person(name, firm_role, book_role="viewer"):
        identity = SimpleNamespace(
            user_id=f"fix01-{name}-{suffix}",
            display_name=name,
            email=f"fix01-{name}-{suffix}@example.test",
        )
        directory.register_identity(identity)
        directory.grant_firm_member(manager, FirmMemberGrant(email=identity.email, role=firm_role))
        if book_role:
            directory.grant_book_member(
                manager,
                book["id"],
                identity.user_id,
                BookMemberGrant(role=book_role),
            )
        return Actor(identity.user_id, firm["id"])

    owner = SimpleNamespace(
        user_id=f"fix01-owner-{suffix}",
        display_name="所有者",
        email=f"fix01-owner-{suffix}@example.test",
    )
    directory.register_identity(owner)
    firm = directory.create_firm(owner.user_id, FirmCreate(name=f"FIX01事务{suffix}"))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name=f"FIX01企业{suffix}"))
    book = ledger.create_book(
        manager,
        BookCreate(name=f"FIX01账套{suffix}", period="2026-10", company_id=company["id"]),
    )
    cashier = person("cashier", "operator", "viewer")
    PaymentRoleService(db).grant(
        manager,
        book["id"],
        cashier.user_id,
        role="cashier",
        reason="PG 验收夹具：付款制单出纳",
    )
    approver = person("approver", "reviewer", "reviewer")
    case = SimpleNamespace(
        db=db,
        directory=directory,
        manager=manager,
        firm=firm,
        company=company,
        book=book,
        cashier=cashier,
        approver=approver,
        suffix=suffix,
    )
    return case


def _book_ref(case):
    return {
        "id": case.book["id"],
        "firm_id": case.firm["id"],
        "company_id": case.company["id"],
    }


def _source(
    case,
    *,
    key="pg-fix01-src",
    approval_status="approved",
    source_status="payable",
    settlement_status="unpaid",
    approved=30_000,
    paid=0,
    supplier="合成供应商甲",
    payee_account="6222 0000 0000 0009",
    period="2026-10",
):
    with case.db.transaction(actor=case.manager, write=True) as conn:
        return apply_ledger_source(
            conn,
            _book_ref(case),
            case.manager,
            source_key=key,
            source_type="oa_paid_list",
            source_ref=key,
            approval_status=approval_status,
            source_status=source_status,
            settlement_status=settlement_status,
            approved_amount_cents=approved,
            paid_amount_cents=paid,
            supplier_name=supplier,
            payee_account=payee_account,
            period=period,
        )


def _explicit(case):
    funding = FundingService(case.db)
    payments = PaymentService(case.db)
    funding.set_policy(
        case.manager,
        case.book["id"],
        mode="explicit",
        reason="FIX01 PG 验收：启用显式资金授权",
    )
    funding.grant_authorization(
        case.manager,
        case.book["id"],
        case.cashier.user_id,
        auth_role="payment_maker",
        reason="FIX01 PG 验收：授予制单授权",
    )
    funding.grant_authorization(
        case.manager,
        case.book["id"],
        case.approver.user_id,
        auth_role="payment_approver",
        reason="FIX01 PG 验收：授予审批授权",
    )
    return funding, payments


def _order(case, payments, actor, source_id, *, key="pg-order", amount=10_000, **overrides):
    payload = {
        "payee": "合成供应商甲",
        "payee_account": "6222 0000 0000 0009",
        "amount_cents": amount,
        "idempotency_key": key,
        "period": "2026-10",
        "funding_source_id": source_id,
    }
    payload.update(overrides)
    return payments.create(actor, case.book["id"], **payload)


def _settle(payments, maker, order_id, targets=("queued_for_bank", "submitted", "succeeded")):
    for target in targets:
        payments.advance_external(maker, order_id, target)
        if target == "succeeded":
            break


@pytest.mark.parametrize("cold_first", ["cashier", "reviewer"])
@pytest.mark.parametrize("review_kind", ["duty", "book_role"])
def test_pg_two_sessions_cannot_activate_cashier_and_reviewer(pg_case, cold_first, review_kind):
    case = pg_case
    target = SimpleNamespace(user_id="", display_name="", email="")
    target_identity = SimpleNamespace(
        user_id=f"fix01-target-{uuid4().hex[:10]}",
        display_name="冲突目标",
        email=f"fix01-target-{uuid4().hex[:10]}@example.test",
    )
    case.directory.register_identity(target_identity)
    case.directory.grant_firm_member(
        case.manager, FirmMemberGrant(email=target_identity.email, role="reviewer")
    )
    case.directory.grant_book_member(
        case.manager,
        case.book["id"],
        target_identity.user_id,
        BookMemberGrant(role="viewer"),
    )
    target_id = target_identity.user_id
    barrier = threading.Barrier(2)

    def run(label, fn, delay):
        barrier.wait()
        if delay:
            time.sleep(delay)
        try:
            fn()
            return (label, "ok", None)
        except AccountingError as error:
            return (label, "err", error.status)

    def grant_cashier():
        PaymentRoleService(Database(APP_URL)).grant(
            case.manager,
            case.book["id"],
            target_id,
            role="cashier",
            reason="PG 双会话：授出纳",
        )

    def grant_review():
        if review_kind == "duty":
            DutyRoleService(Database(APP_URL)).grant(
                case.manager,
                case.book["id"],
                target_id,
                role="independent_reviewer",
                reason="PG 双会话：授独立复核职责",
            )
        else:
            case.directory.grant_book_member(
                case.manager,
                case.book["id"],
                target_id,
                BookMemberGrant(role="reviewer"),
            )

    # 明确制造两种提交次序：先出纳/先复核，另一线程稍后进入。
    delay = 0.15
    if cold_first == "cashier":
        tasks = [("cashier", grant_cashier, 0.0), ("reviewer", grant_review, delay)]
    else:
        tasks = [("reviewer", grant_review, 0.0), ("cashier", grant_cashier, delay)]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: run(*item), tasks))
    successes = [item for item in results if item[1] == "ok"]
    failures = [item for item in results if item[1] == "err"]
    assert len(successes) == 1, results
    assert len(failures) == 1 and failures[0][2] == 409, results

    with case.db.transaction(actor=case.manager) as conn:
        payment_active = conn.execute(
            "SELECT COUNT(*) AS n FROM book_payment_roles WHERE book_id=? AND user_id=? "
            "AND role='cashier' AND state='active'",
            (case.book["id"], target_id),
        ).fetchone()["n"]
        if review_kind == "duty":
            review_active = conn.execute(
                "SELECT COUNT(*) AS n FROM book_duty_roles WHERE book_id=? AND user_id=? "
                "AND role='independent_reviewer' AND state='active'",
                (case.book["id"], target_id),
            ).fetchone()["n"]
        else:
            review_active = conn.execute(
                "SELECT COUNT(*) AS n FROM book_access WHERE book_id=? AND user_id=? "
                "AND role='reviewer'",
                (case.book["id"], target_id),
            ).fetchone()["n"]
        assert not (payment_active and review_active), (payment_active, review_active)
        book = PaymentService(case.db).access.book(
            conn, Actor(target_id, case.firm["id"]), case.book["id"], "read"
        )
        # 即使历史路径遗留冲突，也必须被披露且敏感能力被阻断。
        if book["effective_conflicts"]:
            assert book["permissions"]["pay"] is False or book["permissions"]["review"] is False

    # 失败方在胜者提交后重试仍必须被拒绝（不会因时序窗口补授成功）。
    with pytest.raises(AccountingError) as retry:
        if failures[0][0] == "cashier":
            grant_cashier()
        else:
            grant_review()
    assert retry.value.status == 409


def test_pg_fix01_approval_consistency_and_post_approval_changes(pg_case):
    case = pg_case
    funding, payments = _explicit(case)
    pending = _source(
        case,
        key="pg-oa:R02-UNAPPROVED",
        approval_status="unapproved",
        source_status="manual_review",
        approved=15_000,
    )
    with pytest.raises(AccountingError) as review_blocked:
        funding.review_source(
            case.manager,
            case.book["id"],
            pending,
            action="payable",
            reason="尝试用人工核查替代原审批",
        )
    assert review_blocked.value.status == 409
    with pytest.raises(AccountingError) as unapproved:
        _order(case, payments, case.cashier, pending, key="pg-unapproved")
    assert unapproved.value.status == 409

    blank = _source(
        case,
        key="pg-oa:R01-BLANK",
        approved=8_000,
        supplier="无账号供应商",
        payee_account="",
    )
    with pytest.raises(AccountingError) as blank_blocked:
        _order(
            case,
            payments,
            case.cashier,
            blank,
            key="pg-blank",
            payee="无账号供应商",
            payee_account="6222 0000 0000 0099",
            amount=8_000,
        )
    assert blank_blocked.value.status == 409

    source = _source(case, key="pg-oa:R01-1", approved=20_000)
    for overrides in (
        {"payee": "另一家虚构供应商"},
        {"payee_account": "6222 0000 0000 0010"},
        {"period": "2026-11"},
    ):
        with pytest.raises(AccountingError) as mismatch:
            _order(case, payments, case.cashier, source, key="pg-bad", **overrides)
        assert mismatch.value.status == 409
    order = _order(case, payments, case.cashier, source, key="pg-good", amount=10_000)
    payments.submit(case.cashier, order["id"])
    approved = payments.approve(case.approver, order["id"])
    assert approved["status"] == "approved"

    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE payment_sources SET source_status='manual_review', review_reason='PG 批准后冻结' "
            "WHERE id=?",
            (source,),
        )
    with pytest.raises(AccountingError) as frozen:
        payments.advance_external(case.cashier, order["id"], "queued_for_bank")
    assert frozen.value.status == 409
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE payment_sources SET source_status='payable', payee_account='6222 0000 0000 0077' "
            "WHERE id=?",
            (source,),
        )
    with pytest.raises(AccountingError) as account_changed:
        payments.advance_external(case.cashier, order["id"], "queued_for_bank")
    assert account_changed.value.status == 409
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE payment_sources SET payee_account='6222 0000 0000 0009', "
            "approval_status='unapproved' WHERE id=?",
            (source,),
        )
    with pytest.raises(AccountingError) as approval_revoked:
        payments.advance_external(case.cashier, order["id"], "queued_for_bank")
    assert approval_revoked.value.status == 409
    # 恢复合法核准状态后，同一已批准指令可正常对外执行（未误伤合法路径）。
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE payment_sources SET approval_status='approved' WHERE id=?",
            (source,),
        )
    queued = payments.advance_external(case.cashier, order["id"], "queued_for_bank")
    assert queued["status"] == "queued_for_bank"


def test_pg_fix01_two_sessions_receipts_refunds_and_concurrent_partial(pg_case):
    case = pg_case
    funding, payments = _explicit(case)
    source = _source(case, key="pg-oa:R03-1", approved=30_000)
    order = _order(case, payments, case.cashier, source, key="pg-r03-1", amount=10_000)
    payments.submit(case.cashier, order["id"])
    payments.approve(case.approver, order["id"])
    _settle(payments, case.cashier, order["id"])
    with case.db.transaction(actor=case.manager) as conn:
        assert (
            conn.execute(
                "SELECT paid_amount_cents FROM payment_sources WHERE id=?", (source,)
            ).fetchone()["paid_amount_cents"]
            == 10_000
        )

    app_a = Database(APP_URL)
    app_b = Database(APP_URL)
    barrier = threading.Barrier(2)

    def settle(db, request_key, receipt_key, amount, note):
        barrier.wait()
        return FundingService(db).record_settlement(
            case.cashier,
            case.book["id"],
            source,
            kind="paid",
            amount_cents=amount,
            note=note,
            request_key=request_key,
            receipt_key=receipt_key,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(
                settle, app_a, "pg-req-001-a", "pg-receipt-001", 5_000, "PG 回单 001 会话A"
            ),
            pool.submit(
                settle, app_b, "pg-req-001-b", "pg-receipt-001", 5_000, "PG 回单 001 会话B"
            ),
        ]
        results = [future.result() for future in futures]
    assert all(item["paid_amount_cents"] == 15_000 for item in results), results
    with case.db.transaction(actor=case.manager) as conn:
        assert (
            conn.execute(
                "SELECT paid_amount_cents FROM payment_sources WHERE id=?", (source,)
            ).fetchone()["paid_amount_cents"]
            == 15_000
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM payment_settlement_receipts WHERE source_id=? "
                "AND receipt_key='pg-receipt-001'",
                (source,),
            ).fetchone()["n"]
            == 1
        )

    with pytest.raises(AccountingError) as same_request:
        funding.record_settlement(
            case.cashier,
            case.book["id"],
            source,
            kind="paid",
            amount_cents=6_000,
            note="同键换金额",
            request_key="pg-req-001-a",
            receipt_key="pg-receipt-001",
        )
    assert same_request.value.status == 409
    with pytest.raises(AccountingError) as same_receipt:
        funding.record_settlement(
            case.cashier,
            case.book["id"],
            source,
            kind="paid",
            amount_cents=6_000,
            note="同回执换金额",
            request_key="pg-req-001-c",
            receipt_key="pg-receipt-001",
        )
    assert same_receipt.value.status == 409

    # 另一会话登记不同有效回执，正常累计。
    second = FundingService(app_b).record_settlement(
        case.cashier,
        case.book["id"],
        source,
        kind="paid",
        amount_cents=5_000,
        note="PG 回单 002",
        request_key="pg-req-002",
        receipt_key="pg-receipt-002",
    )
    assert second["paid_amount_cents"] == 20_000
    # 退款回执幂等：同一回执重投（新请求键）不二次扣减。
    refund = FundingService(app_a).record_settlement(
        case.cashier,
        case.book["id"],
        source,
        kind="refund",
        amount_cents=3_000,
        note="PG 退款 001",
        request_key="pg-refund-req-001",
        receipt_key="pg-refund-001",
    )
    assert refund["paid_amount_cents"] == 17_000
    refund_replay = FundingService(app_b).record_settlement(
        case.cashier,
        case.book["id"],
        source,
        kind="refund",
        amount_cents=3_000,
        note="PG 退款 001 重投",
        request_key="pg-refund-req-002",
        receipt_key="pg-refund-001",
    )
    assert refund_replay["paid_amount_cents"] == 17_000

    # 并发部分付款：核准 10_000 的来源，两受限会话同时各建 8_000 指令，仅一笔成功。
    tight = _source(case, key="pg-oa:R03-CONCURRENT", approved=10_000)
    barrier2 = threading.Barrier(2)

    def create_order(db, key):
        barrier2.wait()
        return PaymentService(db).create(
            case.cashier,
            case.book["id"],
            payee="合成供应商甲",
            payee_account="6222 0000 0000 0009",
            amount_cents=8_000,
            idempotency_key=key,
            period="2026-10",
            funding_source_id=tight,
        )

    def create_result(db, key):
        try:
            return ("ok", create_order(db, key))
        except AccountingError as error:
            return ("err", error.status)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(
            pool.map(
                lambda item: create_result(*item),
                [(app_a, "pg-concurrent-a"), (app_b, "pg-concurrent-b")],
            )
        )
    ok = [item for item in outcomes if item[0] == "ok"]
    blocked = [item for item in outcomes if item[0] == "err"]
    assert len(ok) == 1, outcomes
    assert len(blocked) == 1 and blocked[0][1] == 409, outcomes
    with case.db.transaction(actor=case.manager) as conn:
        view = next(
            item
            for item in funding.list_sources(case.manager, case.book["id"])["items"]
            if item["id"] == tight
        )
        assert view["reserved_cents"] == 8_000
        assert view["available_cents"] == 2_000

    # unknown 保留占用并阻断二次付款。
    unknown_source = _source(case, key="pg-oa:R03-UNKNOWN", approved=6_000)
    unknown_order = _order(
        case, payments, case.cashier, unknown_source, key="pg-unknown-order", amount=6_000
    )
    payments.submit(case.cashier, unknown_order["id"])
    payments.approve(case.approver, unknown_order["id"])
    payments.advance_external(case.cashier, unknown_order["id"], "queued_for_bank")
    payments.advance_external(case.cashier, unknown_order["id"], "submitted")
    payments.advance_external(case.cashier, unknown_order["id"], "bank_unknown")
    with pytest.raises(AccountingError) as unknown_block:
        _order(
            case,
            payments,
            case.cashier,
            unknown_source,
            key="pg-unknown-retry",
            amount=6_000,
        )
    assert unknown_block.value.status == 409
    assert "银行结果未知" in unknown_block.value.detail
    with case.db.transaction(actor=case.manager) as conn:
        assert (
            conn.execute(
                "SELECT paid_amount_cents FROM payment_sources WHERE id=?", (unknown_source,)
            ).fetchone()["paid_amount_cents"]
            == 0
        )
