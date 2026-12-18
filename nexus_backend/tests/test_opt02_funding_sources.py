"""OPT02：付款来源、结算状态、在途占用与显式资金授权的反例与全链路测试。

全部使用虚构账套、虚构人员与合成付款数据；不连接真实 OA、银行或支付服务。
"""

from __future__ import annotations

import sqlite3

import pytest

from app.accounting.domain import AccountingError
from app.treasury.funding import (
    FundingService,
    apply_ledger_source,
    require_account,
    reserved_cents,
    stable_source_key,
)
from app.treasury.service import PaymentService
from review_policy_fixtures import ensure_independent_reviewer
from test_business import business  # noqa: F401


def _services(business):
    return FundingService(business.db), PaymentService(business.db)


def _book_ref(business):
    return {
        "id": business.book["id"],
        "firm_id": business.manager.firm_id,
        "company_id": business.company["id"],
    }


def _source(
    business,
    *,
    key="src-1",
    source_type="oa_paid_list",
    approval_status="approved",
    source_status="payable",
    settlement_status="unpaid",
    approved=30_000,
    paid=0,
    supplier="合成供应商甲",
    payee_account="6222 0000 0000 0009",
):
    with business.db.transaction(actor=business.manager, write=True) as conn:
        return apply_ledger_source(
            conn,
            _book_ref(business),
            business.manager,
            source_key=key,
            period=business.book["period"],
            source_type=source_type,
            source_ref=key,
            approval_status=approval_status,
            source_status=source_status,
            settlement_status=settlement_status,
            approved_amount_cents=approved,
            paid_amount_cents=paid,
            supplier_name=supplier,
            payee_account=payee_account,
        )


def _order(
    business,
    payments,
    actor,
    *,
    key="opt02-order-1",
    amount=10_000,
    source_id=None,
    payee="合成供应商甲",
    account="6222 0000 0000 0009",
):
    return payments.create(
        actor,
        business.book["id"],
        payee=payee,
        payee_account=account,
        amount_cents=amount,
        idempotency_key=key,
        period="2026-10",
        funding_source_id=source_id,
    )


def _approve_chain(business, payments, maker, approver, order, target="approved"):
    payments.submit(maker, order["id"])
    if target == "approved":
        return payments.approve(approver, order["id"])
    payments.approve(approver, order["id"])
    return order


def _explicit_book(business):
    funding, payments = _services(business)
    funding.set_policy(
        business.manager,
        business.book["id"],
        mode="explicit",
        reason="OPT02 测试：试点账套启用显式资金授权",
    )
    maker = business.actors["cashier"]
    approver = ensure_independent_reviewer(business.db, maker, business.book["id"])
    funding.grant_authorization(
        business.manager,
        business.book["id"],
        maker.user_id,
        auth_role="payment_maker",
        reason="OPT02 测试：授予付款制单授权",
    )
    funding.grant_authorization(
        business.manager,
        business.book["id"],
        approver.user_id,
        auth_role="payment_approver",
        reason="OPT02 测试：授予付款审批授权",
    )
    return funding, payments, maker, approver


def test_stable_source_key_does_not_use_row_ids():
    approval = stable_source_key(
        "payment_request", approval_no="OA-APPROVAL-8848", supplier_name="甲", amount_cents=100
    )
    assert approval == "oa_approval:OA-APPROVAL-8848"
    # 单次导入行号/手工临时键不得成为稳定来源键。
    first = stable_source_key(
        "payment_request",
        source_ref="payment_request:row-1",
        oa_event_id="EVENT-1",
    )
    second = stable_source_key(
        "payment_request",
        source_ref="payment_request:row-2",
        oa_event_id="EVENT-1",
    )
    assert first == second == "oa_event:EVENT-1"
    assert stable_source_key("oa_paid_list", payment_no="PAY-9") == "oa_payment:PAY-9"
    assert (
        stable_source_key(
            "manual",
            source_ref="manual:123",
            supplier_name="乙",
            amount_cents=88,
            payment_date="2026-10-01",
            invoice_no="INV-1",
        )
        == "manual:2026-10-01:乙:INV-1"
    )
    placeholder = stable_source_key(
        "manual",
        source_ref="manual:456",
        supplier_name="乙",
        amount_cents=88,
        payment_date="2026-10-01",
        invoice_no="INV-1",
    )
    assert placeholder == "manual:2026-10-01:乙:INV-1"


def test_missing_or_placeholder_payee_account_is_rejected(business):
    _, payments = _services(business)
    for account in ("", "   ", "未提供", "未知", "-", "无"):
        with pytest.raises(AccountingError) as caught:
            _order(business, payments, business.actors["cashier"], account=account)
        assert caught.value.status == 422
        with pytest.raises(AccountingError):
            require_account(account)


def test_legacy_already_paid_source_and_duplicate_payee_are_rejected(business):
    funding, payments = _services(business)
    # 模拟既有的 OA 已付维修费 120 元来源。
    paid_source = _source(
        business,
        key="oa_payment:WX-120",
        source_status="already_paid",
        settlement_status="paid",
        approved=12_000,
        paid=12_000,
        supplier="虚构维修商",
        payee_account="6222 0000 0000 0120",
    )
    with pytest.raises(AccountingError) as duplicate:
        _order(
            business,
            payments,
            business.actors["cashier"],
            key="dup-payee",
            amount=12_000,
            payee="虚构维修商",
            account="6222 0000 0000 0120",
        )
    assert duplicate.value.status == 409
    assert "疑似重复付款" in duplicate.value.detail

    with pytest.raises(AccountingError) as same_source:
        _order(
            business,
            payments,
            business.actors["cashier"],
            key="paid-source",
            amount=12_000,
            source_id=paid_source,
        )
    assert same_source.value.status == 409
    assert "已付款" in same_source.value.detail
    # 已付来源不可被重新开放为可付款；数据库触发器同样拒绝。
    with pytest.raises(Exception):
        with business.db.transaction(actor=business.manager, write=True) as conn:
            conn.execute(
                "UPDATE payment_sources SET source_status='payable' WHERE id=?",
                (paid_source,),
            )
    with business.db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM payment_orders").fetchone()["n"] == 0


def test_paid_unpaid_crossing_and_manual_review_conflicts(business):
    funding, payments = _services(business)
    # 同一来源键先登记未付申请，随后到达已付记录：转人工核查且不得付款。
    key = "oa_approval:CROSS-1"
    first = _source(business, key=key, approved=5_000, supplier="交叉供应商")
    second = _source(
        business,
        key=key,
        source_type="oa_paid_list",
        source_status="already_paid",
        settlement_status="paid",
        approved=5_000,
        paid=5_000,
        supplier="交叉供应商",
    )
    assert first == second
    with business.db.transaction() as conn:
        row = conn.execute("SELECT * FROM payment_sources WHERE id=?", (first,)).fetchone()
        assert row["source_status"] == "manual_review"
        assert "交叉" in row["review_reason"]
    with pytest.raises(AccountingError) as blocked:
        _order(
            business,
            payments,
            business.actors["cashier"],
            key="cross-blocked",
            amount=5_000,
            source_id=first,
        )
    assert blocked.value.status == 409

    # 新未付申请与既有已付来源同供应商+同金额：直接转人工，不能付款。
    _source(
        business,
        key="oa_payment:PAID-1",
        source_status="already_paid",
        settlement_status="paid",
        approved=8_000,
        paid=8_000,
        supplier="同额供应商",
    )
    suspected = _source(
        business,
        key="oa_approval:NEW-1",
        approved=8_000,
        supplier="同额供应商",
    )
    with business.db.transaction() as conn:
        row = conn.execute("SELECT * FROM payment_sources WHERE id=?", (suspected,)).fetchone()
        assert row["source_status"] == "manual_review"
        assert "疑似与已付" in row["review_reason"]

    # 人工核查处理需要复核/管理权限与理由，处理后可重新可付或关闭。
    with pytest.raises(AccountingError) as reason_error:
        funding.review_source(
            business.manager, business.book["id"], suspected, action="payable", reason="短"
        )
    assert reason_error.value.status == 422
    with pytest.raises(AccountingError) as role_error:
        funding.review_source(
            business.actors["finance"],
            business.book["id"],
            suspected,
            action="payable",
            reason="仅有台账编辑权无复核权限不得处理",
        )
    assert role_error.value.status == 403
    reviewed = funding.review_source(
        business.actors["accountant"],
        business.book["id"],
        suspected,
        action="payable",
        reason="核对虚构合同与审批单后确认未付",
    )
    assert reviewed["source_status"] == "payable"
    # 另设一条待核查来源，复核后关闭，关闭来源不得付款。
    closed_candidate = _source(
        business,
        key="oa_approval:CLOSE-1",
        approved=8_000,
        supplier="同额供应商",
    )
    with business.db.transaction() as conn:
        assert (
            conn.execute(
                "SELECT source_status FROM payment_sources WHERE id=?", (closed_candidate,)
            ).fetchone()["source_status"]
            == "manual_review"
        )
    closed = funding.review_source(
        business.actors["accountant"],
        business.book["id"],
        closed_candidate,
        action="closed",
        reason="确认该申请已取消，不再付款",
    )
    assert closed["source_status"] == "closed"
    with pytest.raises(AccountingError) as closed_blocked:
        _order(
            business,
            payments,
            business.actors["cashier"],
            key="closed-blocked",
            amount=8_000,
            source_id=closed_candidate,
        )
    assert closed_blocked.value.status == 409


def test_explicit_funding_policy_grants_and_permission_boundaries(business):
    funding, payments = _services(business)
    maker = business.actors["accountant"]
    approver = ensure_independent_reviewer(business.db, maker, business.book["id"])
    # legacy 下不能授予显式资金授权。
    with pytest.raises(AccountingError) as legacy_grant:
        funding.grant_authorization(
            business.manager,
            business.book["id"],
            maker.user_id,
            auth_role="payment_maker",
            reason="legacy 账套不应授予",
        )
    assert legacy_grant.value.status == 409
    with pytest.raises(AccountingError) as invalid_mode:
        funding.set_policy(business.manager, business.book["id"], mode="auto", reason="非法模式")
    assert invalid_mode.value.status == 422
    with pytest.raises(AccountingError) as short_reason:
        funding.set_policy(business.manager, business.book["id"], mode="explicit", reason="短")
    assert short_reason.value.status == 422
    with pytest.raises(AccountingError) as non_manager:
        funding.set_policy(
            maker, business.book["id"], mode="explicit", reason="非管理员不得变更资金策略"
        )
    assert non_manager.value.status in (403, 404)

    policy = funding.set_policy(
        business.manager,
        business.book["id"],
        mode="explicit",
        reason="OPT02 测试：试点账套启用显式资金授权",
    )
    assert policy["mode"] == "explicit" and policy["explicit"] is True
    assert funding.get_policy(maker, business.book["id"])["mode"] == "explicit"
    # 显式账套旧 cashier 资金岗位不再隐含付款；未授权前不能制单。
    source = _source(business, key="oa_approval:EXPLICIT-1", approved=30_000)
    with pytest.raises(AccountingError) as unauthorized:
        _order(business, payments, maker, amount=10_000, source_id=source)
    assert unauthorized.value.status == 403

    # 显式账套必须带来源；缺来源直接拒绝。
    funding.grant_authorization(
        business.manager,
        business.book["id"],
        maker.user_id,
        auth_role="payment_maker",
        reason="OPT02 测试：授予付款制单授权",
    )
    funding.grant_authorization(
        business.manager,
        business.book["id"],
        approver.user_id,
        auth_role="payment_approver",
        reason="OPT02 测试：授予付款审批授权",
    )
    with pytest.raises(AccountingError) as source_required:
        _order(business, payments, maker, key="explicit-no-source", amount=10_000)
    assert source_required.value.status == 409
    assert "必须指定付款来源" in source_required.value.detail

    # 仅有审批授权的人不能制单；仅有制单授权的人不能批准本人或他人的指令。
    with pytest.raises(AccountingError) as approver_cannot_make:
        _order(business, payments, approver, key="approver-make", amount=10_000, source_id=source)
    assert approver_cannot_make.value.status == 403
    order = _order(business, payments, maker, key="explicit-flow", amount=10_000, source_id=source)
    payments.submit(maker, order["id"])
    with pytest.raises(AccountingError) as maker_cannot_approve:
        payments.approve(maker, order["id"])
    assert maker_cannot_approve.value.status == 403
    approved = payments.approve(approver, order["id"])
    assert approved["status"] == "approved"
    assert approved["maker_user_id"] == maker.user_id
    assert approved["approver_user_id"] == approver.user_id != maker.user_id

    # 同一人不能同时拥有制单和审批授权（服务层与数据库约束）。
    with pytest.raises(AccountingError) as self_role_conflict:
        funding.grant_authorization(
            business.manager,
            business.book["id"],
            maker.user_id,
            auth_role="payment_approver",
            reason="同一人不能兼任制单与审批",
        )
    assert self_role_conflict.value.status == 409

    # 撤销授权立即生效：被撤销的审批人不能再批准。
    auth_list = funding.list_authorizations(business.manager, business.book["id"])
    approver_auth = next(
        item
        for item in auth_list["authorizations"]
        if item["user_id"] == approver.user_id and item["state"] == "active"
    )
    revoked = funding.revoke_authorization(
        business.manager,
        business.book["id"],
        approver_auth["id"],
        reason="OPT02 测试：撤销审批授权立即生效",
    )
    assert revoked["state"] == "revoked"
    second = _order(
        business, payments, maker, key="explicit-after-revoke", amount=5_000, source_id=source
    )
    payments.submit(maker, second["id"])
    with pytest.raises(AccountingError) as revoked_approver:
        payments.approve(approver, second["id"])
    assert revoked_approver.value.status == 403

    # 自批：制单人被撤销制单并改授审批后，批准自己制作的既有指令仍被拒。
    maker_auth = next(
        item
        for item in funding.list_authorizations(business.manager, business.book["id"])[
            "authorizations"
        ]
        if item["user_id"] == maker.user_id and item["state"] == "active"
    )
    funding.revoke_authorization(
        business.manager,
        business.book["id"],
        maker_auth["id"],
        reason="OPT02 测试：切换制单人为审批人前先撤权",
    )
    funding.grant_authorization(
        business.manager,
        business.book["id"],
        maker.user_id,
        auth_role="payment_approver",
        reason="OPT02 测试：验证自批仍被独立复核拒绝",
    )
    with pytest.raises(AccountingError) as self_approve:
        payments.approve(maker, second["id"])
    assert self_approve.value.status == 403
    assert "制单" in self_approve.value.detail or "不同" in self_approve.value.detail
    # 清理：撤掉该审批授权，避免后续断言混淆。
    with business.db.transaction() as conn:
        conn.execute(
            "UPDATE book_funding_authorizations SET state='revoked', revoked_by=?, revoked_at=? "
            "WHERE book_id=? AND user_id=? AND auth_role='payment_approver' AND state='active'",
            (
                business.manager.user_id,
                "2026-12-16T00:00:00+00:00",
                business.book["id"],
                maker.user_id,
            ),
        )


def test_partial_payment_reservation_overpay_and_settlement_writeback(business):
    funding, payments, maker, approver = _explicit_book(business)
    source = _source(business, key="oa_approval:PARTIAL-1", approved=30_000)
    first = _order(business, payments, maker, key="partial-1", amount=10_000, source_id=source)
    payments.submit(maker, first["id"])
    payments.approve(approver, first["id"])
    # 第一笔批准后在途占用 10000，尚可付 20000；超额的申请必须拒绝。
    with pytest.raises(AccountingError) as overpay:
        _order(business, payments, maker, key="partial-over", amount=20_001, source_id=source)
    assert overpay.value.status == 409
    assert "尚可付" in overpay.value.detail
    second = _order(business, payments, maker, key="partial-2", amount=20_000, source_id=source)
    payments.submit(maker, second["id"])
    with business.db.transaction() as conn:
        assert reserved_cents(conn, source) == 30_000

    # 推进第一笔到成功：回写已付 10000，来源结算为 partial，第二笔仍有效占用 20000。
    for target in ("queued_for_bank", "submitted", "succeeded"):
        payments.advance_external(maker, first["id"], target)
    with business.db.transaction() as conn:
        row = conn.execute("SELECT * FROM payment_sources WHERE id=?", (source,)).fetchone()
        assert row["paid_amount_cents"] == 10_000
        assert row["settlement_status"] == "partial"
        assert row["source_status"] == "payable"
        events = conn.execute(
            "SELECT action FROM audit_events WHERE object_id=? ORDER BY created_at",
            (source,),
        ).fetchall()
        assert any(event["action"] == "funding.settlement_written_back" for event in events)
    # 第三笔即使只申请 1 分也超过尚可付余额，被拒。
    with pytest.raises(AccountingError):
        _order(business, payments, maker, key="partial-3", amount=1, source_id=source)

    # 第二笔审批后成功：来源已付清并关闭，不得再次付款。
    payments.approve(approver, second["id"])
    for target in ("queued_for_bank", "submitted", "succeeded"):
        payments.advance_external(maker, second["id"], target)
    with business.db.transaction() as conn:
        row = conn.execute("SELECT * FROM payment_sources WHERE id=?", (source,)).fetchone()
        assert row["paid_amount_cents"] == 30_000
        assert row["settlement_status"] == "paid"
        assert row["source_status"] == "closed"
    with pytest.raises(AccountingError) as settled:
        _order(business, payments, maker, key="partial-4", amount=1, source_id=source)
    assert settled.value.status == 409

    # 退款登记：部分退款转人工复核并降低已付金额，不允许直接再次付款。
    refunded = funding.record_settlement(
        maker,
        business.book["id"],
        source,
        kind="refund",
        amount_cents=5_000,
        request_key="refund-1", receipt_key="refund-bank-1",
        note="虚构银行退回部分款项",
    )
    assert refunded["paid_amount_cents"] == 25_000
    assert refunded["settlement_status"] == "partial"
    assert refunded["source_status"] == "manual_review"
    assert "退款" in refunded["review_reason"]
    with pytest.raises(AccountingError) as refund_blocked:
        _order(business, payments, maker, key="partial-5", amount=1_000, source_id=source)
    assert refund_blocked.value.status == 409
    with pytest.raises(AccountingError) as refund_over:
        funding.record_settlement(
            maker, business.book["id"], source, kind="refund", amount_cents=99_999_999, request_key="refund-2", receipt_key="refund-bank-2"
        )
    assert refund_over.value.status == 422


def test_unknown_bank_result_blocks_resend_until_resolved(business):
    funding, payments, maker, approver = _explicit_book(business)
    source = _source(business, key="oa_approval:UNKNOWN-1", approved=30_000)
    order = _order(business, payments, maker, key="unknown-1", amount=10_000, source_id=source)
    _approve_chain(business, payments, maker, approver, order)
    for target in ("queued_for_bank", "submitted", "bank_unknown"):
        payments.advance_external(maker, order["id"], target)
    with pytest.raises(AccountingError) as unknown_blocked:
        _order(business, payments, maker, key="unknown-2", amount=5_000, source_id=source)
    assert unknown_blocked.value.status == 409
    assert "结果未知" in unknown_blocked.value.detail
    # 另一笔在 bank_unknown 之前已创建的待审批指令，审批时也要复查来源并被拒绝。
    # 使用数据库层直接验证显式/来源围栏：向已存在 unknown 的来源插入新指令会被触发器拒绝。
    with pytest.raises(Exception):
        with business.db.transaction(actor=maker, write=True) as conn:
            conn.execute(
                "INSERT INTO payment_orders(id,firm_id,company_id,book_id,period,payee,"
                "payee_account,amount_cents,idempotency_key,status,maker_user_id,escalated,"
                "reason,created_at,updated_at,funding_source_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,'draft',?,0,'','2026-10-01T00:00:00+00:00',"
                "'2026-10-01T00:00:00+00:00',?)",
                (
                    "po-direct-blocked",
                    business.manager.firm_id,
                    business.company["id"],
                    business.book["id"],
                    "2026-10",
                    "合成供应商甲",
                    "6222 0000 0000 0009",
                    1_000,
                    "direct-blocked",
                    maker.user_id,
                    source,
                ),
            )
    # unknown 指令最终失败后可重新发起（需新幂等键）。
    payments.advance_external(maker, order["id"], "failed", reason="虚构银行确认失败")
    retry = _order(business, payments, maker, key="unknown-retry", amount=10_000, source_id=source)
    assert retry["status"] == "draft"


def test_writeback_failure_rolls_back_order_and_can_retry_atomically(business, monkeypatch):
    funding, payments, maker, approver = _explicit_book(business)
    source = _source(business, key="oa_approval:ATOMIC-1", approved=20_000)
    order = _order(business, payments, maker, key="atomic-1", amount=10_000, source_id=source)
    _approve_chain(business, payments, maker, approver, order)
    for target in ("queued_for_bank", "submitted"):
        payments.advance_external(maker, order["id"], target)

    def broken_settle(*_args, **_kwargs):
        raise RuntimeError("模拟回写中断")

    monkeypatch.setattr(PaymentService, "_settle_source", staticmethod(broken_settle))
    with pytest.raises(RuntimeError):
        payments.advance_external(maker, order["id"], "succeeded")
    # 指令状态、事件与来源金额必须整体回滚，不能出现“指令成功但来源未回写”。
    with business.db.transaction() as conn:
        current = conn.execute(
            "SELECT status FROM payment_orders WHERE id=?", (order["id"],)
        ).fetchone()
        assert current["status"] == "submitted"
        row = conn.execute("SELECT * FROM payment_sources WHERE id=?", (source,)).fetchone()
        assert row["paid_amount_cents"] == 0
        assert row["settlement_status"] == "unpaid"
        events = conn.execute(
            "SELECT to_status FROM payment_events WHERE order_id=? AND to_status='succeeded'",
            (order["id"],),
        ).fetchall()
        assert events == []

    # 恢复后按同一指令推进成功：原子回写一次且仅一次。
    monkeypatch.undo()
    succeeded = payments.advance_external(maker, order["id"], "succeeded")
    assert succeeded["status"] == "succeeded"
    with business.db.transaction() as conn:
        row = conn.execute("SELECT * FROM payment_sources WHERE id=?", (source,)).fetchone()
        assert row["paid_amount_cents"] == 10_000
        assert row["settlement_status"] == "partial"


def test_impact_inventory_is_read_only_and_does_not_grant_other_books(business):
    funding, payments, maker, approver = _explicit_book(business)
    before = funding.impact(business.manager)
    assert before["read_only"] is True
    assert before["history_policy"].startswith("历史数据仅盘点列示")
    assert before["counts"]["books_total"] >= 2
    assert any(book["mode"] == "legacy" for book in before["books"])
    # 另一个账套仍保持 legacy，未因试点账套启用显式授权而被批量提权。
    other_policy = funding.get_policy(business.manager, business.other_book["id"])
    assert other_policy["mode"] == "legacy"
    with pytest.raises(AccountingError) as non_manager:
        funding.impact(business.actors["accountant"])
    assert non_manager.value.status == 403
    after = funding.impact(business.manager)
    assert after["counts"]["books_explicit"] == before["counts"]["books_explicit"]
    assert (
        after["counts"]["legacy_payment_roles_active"]
        == before["counts"]["legacy_payment_roles_active"]
    )


def test_database_triggers_block_explicit_maker_approver_and_deletes(business):
    funding, payments, maker, approver = _explicit_book(business)
    source = _source(business, key="oa_approval:TRIGGER-1", approved=10_000)
    # 删除策略/授权被触发器拒绝（历史保留）。
    with pytest.raises(Exception):
        with business.db.transaction(actor=business.manager, write=True) as conn:
            conn.execute(
                "DELETE FROM book_funding_policies WHERE book_id=?", (business.book["id"],)
            )
    with pytest.raises(Exception):
        with business.db.transaction(actor=business.manager, write=True) as conn:
            conn.execute(
                "DELETE FROM book_funding_authorizations WHERE book_id=?",
                (business.book["id"],),
            )
    # 同一用户同时挂两个资金授权被数据库拒绝。
    with pytest.raises(Exception):
        with business.db.transaction(actor=business.manager, write=True) as conn:
            conn.execute(
                "INSERT INTO book_funding_authorizations(id,firm_id,company_id,book_id,user_id,"
                "auth_role,state,reason,granted_by,granted_at,revoked_by,revoked_at) "
                "VALUES(?,?,?,?,?,'payment_approver','active','人工绕过服务直接写入',?,?,NULL,NULL)",
                (
                    "bfa-direct-conflict",
                    business.manager.firm_id,
                    business.company["id"],
                    business.book["id"],
                    maker.user_id,
                    business.manager.user_id,
                    "2026-10-01T00:00:00+00:00",
                ),
            )
    # 显式账套下直接插入无来源付款指令被数据库拒绝。
    with pytest.raises(Exception):
        with business.db.transaction(actor=maker, write=True) as conn:
            conn.execute(
                "INSERT INTO payment_orders(id,firm_id,company_id,book_id,period,payee,"
                "payee_account,amount_cents,idempotency_key,status,maker_user_id,escalated,"
                "reason,created_at,updated_at,funding_source_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,'draft',?,0,'','2026-10-01T00:00:00+00:00',"
                "'2026-10-01T00:00:00+00:00',NULL)",
                (
                    "po-explicit-null",
                    business.manager.firm_id,
                    business.company["id"],
                    business.book["id"],
                    "2026-10",
                    "合成供应商甲",
                    "6222 0000 0000 0009",
                    1_000,
                    "explicit-null",
                    maker.user_id,
                ),
            )
    # 直接插入超过来源余额的指令被数据库拒绝。
    with pytest.raises(Exception):
        with business.db.transaction(actor=maker, write=True) as conn:
            conn.execute(
                "INSERT INTO payment_orders(id,firm_id,company_id,book_id,period,payee,"
                "payee_account,amount_cents,idempotency_key,status,maker_user_id,escalated,"
                "reason,created_at,updated_at,funding_source_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,'draft',?,0,'','2026-10-01T00:00:00+00:00',"
                "'2026-10-01T00:00:00+00:00',?)",
                (
                    "po-explicit-over",
                    business.manager.firm_id,
                    business.company["id"],
                    business.book["id"],
                    "2026-10",
                    "合成供应商甲",
                    "6222 0000 0000 0009",
                    10_001,
                    "explicit-over",
                    maker.user_id,
                    source,
                ),
            )


def test_concurrent_same_source_overdraw_is_serialized(business):
    """同一来源并发制单只能成功一笔，不能两笔同时占用余额后超额。"""
    from concurrent.futures import ThreadPoolExecutor

    funding, payments, maker, approver = _explicit_book(business)
    source = _source(business, key="oa_approval:CONCURRENT-1", approved=10_000)

    def attempt(index: int):
        try:
            return _order(
                business,
                payments,
                maker,
                key=f"concurrent-{index}",
                amount=6_000,
                source_id=source,
            )["id"]
        except Exception as error:  # noqa: BLE001 - 记录并发竞争结果
            return type(error).__name__

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(4)))
    successes = [value for value in results if value.startswith("po-")]
    assert len(successes) == 1
    with business.db.transaction() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(amount_cents),0) AS total FROM payment_orders "
            "WHERE funding_source_id=?",
            (source,),
        ).fetchone()
        assert total["n"] == 1 and total["total"] == 6_000


def test_http_funding_policy_authorization_sources_and_payment_flow(business):
    """经真实 HTTP 路由验证显式资金授权、来源查询、付款与结算回写。"""
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    from app.treasury.funding_router import build_funding_router
    from app.treasury.router import build_treasury_router

    funding, payments = _services(business)
    maker = business.actors["cashier"]
    approver = ensure_independent_reviewer(business.db, maker, business.book["id"])
    current = {"actor": business.manager}

    app = FastAPI()
    app.state.funding = funding
    app.state.payments = payments
    app.include_router(build_funding_router(lambda: current["actor"]))
    app.include_router(build_treasury_router(lambda: current["actor"]))

    @app.exception_handler(AccountingError)
    def _accounting_error(_request, error: AccountingError):
        return JSONResponse(status_code=error.status, content={"detail": error.detail})

    client = TestClient(app)
    book_id = business.book["id"]
    source = _source(
        business,
        key="oa_approval:HTTP-1",
        approved=30_000,
        supplier="HTTP 合成供应商",
        payee_account="6222 0000 0000 0777",
    )
    policy = client.put(
        f"/api/treasury/funding/policy/{book_id}",
        json={"mode": "explicit", "reason": "HTTP 测试：启用显式资金授权"},
    )
    assert policy.status_code == 200, policy.text
    assert policy.json()["mode"] == "explicit"
    assert (
        client.get("/api/treasury/funding/policy", params={"book_id": book_id}).json()["mode"]
        == "explicit"
    )
    for user_id, role in ((maker.user_id, "payment_maker"), (approver.user_id, "payment_approver")):
        granted = client.put(
            f"/api/treasury/funding/authorizations/{user_id}",
            params={"book_id": book_id},
            json={"auth_role": role, "reason": f"HTTP 测试：授予 {role}"},
        )
        assert granted.status_code == 200, granted.text
        assert granted.json()["state"] == "active"
    listed = client.get("/api/treasury/funding/authorizations", params={"book_id": book_id})
    assert listed.status_code == 200
    assert len(listed.json()["authorizations"]) == 2
    sources = client.get("/api/treasury/funding/sources", params={"book_id": book_id})
    assert sources.status_code == 200
    item = next(row for row in sources.json()["items"] if row["id"] == source)
    assert item["payable"] is True and item["available_cents"] == 30_000

    # 制单：缺来源被拒，带来源成功；审批：制单人被拒，第二人成功。
    current["actor"] = maker
    body = {
        "book_id": book_id,
        "period": "2026-10",
        "payee": "HTTP 合成供应商",
        "payee_account": "6222 0000 0000 0777",
        "amount_cents": 10_000,
        "idempotency_key": "http-explicit-order",
    }
    missing = client.post("/api/treasury/payment-orders", json=body)
    assert missing.status_code == 409
    created = client.post(
        "/api/treasury/payment-orders", json={**body, "funding_source_id": source}
    )
    assert created.status_code == 200, created.text
    order = created.json()
    assert order["funding_source_id"] == source
    assert client.post(f"/api/treasury/payment-orders/{order['id']}/submit").status_code == 200
    self_approve = client.post(f"/api/treasury/payment-orders/{order['id']}/approve", json={})
    assert self_approve.status_code == 403
    current["actor"] = approver
    approved = client.post(f"/api/treasury/payment-orders/{order['id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    current["actor"] = maker
    for target in ("queued_for_bank", "submitted", "succeeded"):
        advance = f"/api/treasury/payment-orders/{order['id']}/advance"
        body = {"target": target, "reason": ""}
        if target == "succeeded":
            assert client.post(advance, json=body).status_code == 422
            body["receipt_key"] = "bank-http-1"
        moved = client.post(advance, json=body)
        assert moved.status_code == 200, moved.text
    settled = client.get("/api/treasury/funding/sources", params={"book_id": book_id}).json()
    after = next(row for row in settled["items"] if row["id"] == source)
    assert after["paid_amount_cents"] == 10_000
    assert after["settlement_status"] == "partial"
    assert after["reserved_cents"] == 0
    duplicate = client.post(
        f"/api/treasury/funding/sources/{source}/settlement",
        params={"book_id": book_id},
        json={"kind": "paid", "amount_cents": 10_000, "receipt_key": "bank-http-1", "request_key": "req-bank-duplicate"},
    )
    assert duplicate.status_code == 409
    # 结算登记经 HTTP：已付登记再付 20000 结清来源。
    recorded = client.post(
        f"/api/treasury/funding/sources/{source}/settlement",
        params={"book_id": book_id},
        json={"kind": "paid", "amount_cents": 20_000, "note": "虚构银行回单补齐", "receipt_key": "manual-1", "request_key":"req-1"},
    )
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["settlement_status"] == "paid"
    current["actor"] = business.manager
    impact = client.get("/api/treasury/funding/impact", params={"book_id": book_id})
    assert impact.status_code == 200
    assert impact.json()["read_only"] is True
    assert impact.json()["counts"]["books_explicit"] >= 1
