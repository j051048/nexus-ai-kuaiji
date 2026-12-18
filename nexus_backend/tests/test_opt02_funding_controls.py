"""V2-FIX01 R01–R03：来源核准字段一致性、人工核查不替代审批、结算回执幂等。"""

from __future__ import annotations

import pytest

from app.accounting.domain import AccountingError
from app.treasury.funding import FundingService, apply_ledger_source
from app.treasury.service import PaymentService
from review_policy_fixtures import ensure_independent_reviewer
from test_business import business  # noqa: F401


def _services(case):
    return FundingService(case.db), PaymentService(case.db)


def _book_ref(case):
    return {
        "id": case.book["id"],
        "firm_id": case.manager.firm_id,
        "company_id": case.company["id"],
    }


def _source(
    case,
    *,
    key="fix01-src",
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
    funding, payments = _services(case)
    funding.set_policy(
        case.manager,
        case.book["id"],
        mode="explicit",
        reason="FIX01 测试：启用显式资金授权",
    )
    maker = case.actors["cashier"]
    approver = ensure_independent_reviewer(case.db, maker, case.book["id"])
    funding.grant_authorization(
        case.manager,
        case.book["id"],
        maker.user_id,
        auth_role="payment_maker",
        reason="FIX01 测试：授予制单授权",
    )
    funding.grant_authorization(
        case.manager,
        case.book["id"],
        approver.user_id,
        auth_role="payment_approver",
        reason="FIX01 测试：授予审批授权",
    )
    return funding, payments, maker, approver


def _order(
    case,
    payments,
    actor,
    source_id,
    *,
    key="fix01-order",
    amount=10_000,
    payee="合成供应商甲",
    account="6222 0000 0000 0009",
    period="2026-10",
):
    return payments.create(
        actor,
        case.book["id"],
        payee=payee,
        payee_account=account,
        amount_cents=amount,
        idempotency_key=key,
        period=period,
        funding_source_id=source_id,
    )


def test_r01_payee_account_period_and_missing_account_must_match_approval(business):
    case = business
    funding, payments, maker, approver = _explicit(case)
    source = _source(case, key="oa_approval:R01-1", period="2026-10", approved=20_000)
    # 只改收款人 / 只改账号 / 只改期间都必须拒绝。
    for kwargs in (
        {"payee": "另一家虚构供应商"},
        {"account": "6222 0000 0000 0010"},
        {"period": "2026-11"},
    ):
        with pytest.raises(AccountingError) as caught:
            _order(case, payments, maker, source, **kwargs)
        assert caught.value.status == 409
    # 来源未登记账号时，不得在付款指令里补入账号。
    blank = _source(
        case,
        key="oa_approval:R01-BLANK",
        period="2026-10",
        payee_account="",
        supplier="无账号供应商",
        approved=8_000,
    )
    with pytest.raises(AccountingError) as blank_blocked:
        _order(
            case,
            payments,
            maker,
            blank,
            key="fix01-blank",
            payee="无账号供应商",
            account="6222 0000 0000 0099",
            amount=8_000,
        )
    assert blank_blocked.value.status == 409
    # 完全一致才允许建立指令并进入审批。
    good = _order(case, payments, maker, source, key="fix01-good")
    payments.submit(maker, good["id"])
    approved = payments.approve(approver, good["id"])
    assert approved["status"] == "approved"


def test_r02_manual_review_cannot_replace_approval_and_post_approval_change_blocks(business):
    case = business
    funding, payments, maker, approver = _explicit(case)
    pending = _source(
        case,
        key="oa_approval:R02-UNAPPROVED",
        approval_status="unapproved",
        source_status="manual_review",
        approved=15_000,
    )
    # 人工核查开放付款不能替代原审批：未核准来源即使复核 payable 也拒绝。
    with pytest.raises(AccountingError) as review_blocked:
        funding.review_source(
            case.manager,
            case.book["id"],
            pending,
            action="payable",
            reason="尝试用人工核查替代原审批",
        )
    assert review_blocked.value.status == 409
    # 未核准来源不能发起付款指令。
    with pytest.raises(AccountingError) as unapproved:
        _order(case, payments, maker, pending, key="fix01-unapproved")
    assert unapproved.value.status == 409

    source = _source(case, key="oa_approval:R02-1", approved=20_000)
    order = _order(case, payments, maker, source, key="fix01-post-approval", amount=10_000)
    payments.submit(maker, order["id"])
    payments.approve(approver, order["id"])
    # 批准后来源被转人工/核准撤回/改收款账号，对外执行前必须再次拒绝。
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE payment_sources SET source_status='manual_review', review_reason='批准后人工冻结' "
            "WHERE id=?",
            (source,),
        )
    with pytest.raises(AccountingError) as frozen:
        payments.advance_external(maker, order["id"], "queued_for_bank")
    assert frozen.value.status == 409
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE payment_sources SET source_status='payable', payee_account='6222 0000 0000 0077' "
            "WHERE id=?",
            (source,),
        )
    with pytest.raises(AccountingError) as account_changed:
        payments.advance_external(maker, order["id"], "queued_for_bank")
    assert account_changed.value.status == 409
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE payment_sources SET payee_account='6222 0000 0000 0009', "
            "approval_status='unapproved' WHERE id=?",
            (source,),
        )
    with pytest.raises(AccountingError) as approval_revoked:
        payments.advance_external(maker, order["id"], "queued_for_bank")
    assert approval_revoked.value.status == 409


def test_r03_settlement_receipt_replay_is_idempotent_and_distinct_receipts_accumulate(business):
    case = business
    funding, payments, maker, approver = _explicit(case)
    source = _source(case, key="oa_approval:R03-1", approved=30_000)
    order1 = _order(case, payments, maker, source, key="fix01-r03-1", amount=10_000)
    payments.submit(maker, order1["id"])
    payments.approve(approver, order1["id"])
    for target in ("queued_for_bank", "submitted", "succeeded"):
        payments.advance_external(maker, order1["id"], target)
    with case.db.transaction() as conn:
        assert (
            conn.execute(
                "SELECT paid_amount_cents FROM payment_sources WHERE id=?", (source,)
            ).fetchone()[0]
            == 10_000
        )

    # 同一业务回执重投（即使换了请求键）只入账一次。
    first = funding.record_settlement(
        maker,
        case.book["id"],
        source,
        kind="paid",
        amount_cents=5_000,
        note="银行回单 BANK-001",
        request_key="req-bank-001-a",
        receipt_key="bank-receipt-001",
    )
    assert first["paid_amount_cents"] == 15_000
    replay = funding.record_settlement(
        maker,
        case.book["id"],
        source,
        kind="paid",
        amount_cents=5_000,
        note="银行回单 BANK-001 重投",
        request_key="req-bank-001-b",
        receipt_key="bank-receipt-001",
    )
    assert replay["paid_amount_cents"] == 15_000
    # 同一请求键换金额/载荷必须拒绝且不得覆盖原回执。
    with pytest.raises(AccountingError) as conflict:
        funding.record_settlement(
            maker,
            case.book["id"],
            source,
            kind="paid",
            amount_cents=6_000,
            note="同键换金额",
            request_key="req-bank-001-a",
            receipt_key="bank-receipt-001",
        )
    assert conflict.value.status == 409
    # 同一业务回执换金额也必须拒绝。
    with pytest.raises(AccountingError) as same_receipt:
        funding.record_settlement(
            maker,
            case.book["id"],
            source,
            kind="paid",
            amount_cents=6_000,
            note="同回执换金额",
            request_key="req-bank-001-c",
            receipt_key="bank-receipt-001",
        )
    assert same_receipt.value.status == 409
    # 不同有效回执正常累计。
    second = funding.record_settlement(
        maker,
        case.book["id"],
        source,
        kind="paid",
        amount_cents=5_000,
        note="银行回单 BANK-002",
        request_key="req-bank-002",
        receipt_key="bank-receipt-002",
    )
    assert second["paid_amount_cents"] == 20_000
    with case.db.transaction() as conn:
        assert (
            conn.execute(
                "SELECT paid_amount_cents FROM payment_sources WHERE id=?", (source,)
            ).fetchone()[0]
            == 20_000
        )
    # 退款回执同样幂等：同一回执重投不能二次扣减。
    refund = funding.record_settlement(
        maker,
        case.book["id"],
        source,
        kind="refund",
        amount_cents=3_000,
        note="退款回单 REFUND-001",
        request_key="req-refund-001",
        receipt_key="refund-receipt-001",
    )
    assert refund["paid_amount_cents"] == 17_000
    refund_replay = funding.record_settlement(
        maker,
        case.book["id"],
        source,
        kind="refund",
        amount_cents=3_000,
        note="退款回单 REFUND-001 重投",
        request_key="req-refund-002",
        receipt_key="refund-receipt-001",
    )
    assert refund_replay["paid_amount_cents"] == 17_000


def test_fix01_full_legal_chain_by_different_people_then_refund(business):
    """全链一笔合法付款由不同人办理，再登记一笔退款：金额、事件与审计一致。"""
    case = business
    funding, payments, maker, approver = _explicit(case)
    source = _source(case, key="oa_approval:FULL-1", approved=20_000, period="2026-10")
    order = _order(case, payments, maker, source, key="fix01-full-1", amount=6_000)
    assert order["status"] == "draft"
    assert order["maker_user_id"] == maker.user_id
    submitted = payments.submit(maker, order["id"])
    assert submitted["status"] == "pending_approval"
    with pytest.raises(AccountingError) as self_approve:
        payments.approve(maker, order["id"])
    assert self_approve.value.status == 403
    approved = payments.approve(approver, order["id"])
    assert approved["status"] == "approved"
    assert approved["approver_user_id"] == approver.user_id
    assert approved["approver_user_id"] != approved["maker_user_id"]
    for target in ("queued_for_bank", "submitted", "succeeded"):
        moved = payments.advance_external(maker, order["id"], target)
        assert moved["status"] == target
    views = {
        item["id"]: item for item in funding.list_sources(case.manager, case.book["id"])["items"]
    }
    settled = views[source]
    assert settled["paid_amount_cents"] == 6_000
    assert settled["reserved_cents"] == 0
    assert settled["available_cents"] == 14_000
    assert settled["settlement_status"] == "partial"
    with case.db.transaction(actor=case.manager) as conn:
        events = [
            (row["from_status"], row["to_status"], row["actor_user_id"])
            for row in conn.execute(
                "SELECT from_status,to_status,actor_user_id FROM payment_events "
                "WHERE order_id=? ORDER BY created_at, rowid",
                (order["id"],),
            ).fetchall()
        ]
        audit_actions = [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE book_id=? ORDER BY created_at",
                (case.book["id"],),
            ).fetchall()
        ]
        order_count = conn.execute(
            "SELECT COUNT(*) FROM payment_orders WHERE book_id=?", (case.book["id"],)
        ).fetchone()[0]
    assert events == [
        ("", "draft", maker.user_id),
        ("draft", "pending_approval", maker.user_id),
        ("pending_approval", "approved", approver.user_id),
        ("approved", "queued_for_bank", maker.user_id),
        ("queued_for_bank", "submitted", maker.user_id),
        ("submitted", "succeeded", maker.user_id),
    ]
    assert "funding.settlement_written_back" in audit_actions
    assert order_count == 1
    # 退款入账：已付减少、来源转人工核查，重投同回执不二次扣减。
    refunded = funding.record_settlement(
        case.manager,
        case.book["id"],
        source,
        kind="refund",
        amount_cents=2_000,
        note="虚构银行退款回单",
        request_key="fix01-full-refund-1",
        receipt_key="fix01-full-refund-receipt-1",
    )
    assert refunded["paid_amount_cents"] == 4_000
    assert refunded["settlement_status"] == "partial"
    assert refunded["source_status"] == "manual_review"
    assert "退款" in refunded["review_reason"]
    replay = funding.record_settlement(
        case.manager,
        case.book["id"],
        source,
        kind="refund",
        amount_cents=2_000,
        note="虚构银行退款回单 重投",
        request_key="fix01-full-refund-2",
        receipt_key="fix01-full-refund-receipt-1",
    )
    assert replay["paid_amount_cents"] == 4_000
    after = {
        item["id"]: item for item in funding.list_sources(case.manager, case.book["id"])["items"]
    }[source]
    assert after["paid_amount_cents"] == 4_000
    with pytest.raises(AccountingError) as blocked:
        _order(case, payments, maker, source, key="fix01-full-2", amount=1_000)
    assert blocked.value.status == 409


def test_fix01_revoke_approver_before_approve_blocks_and_failed_payment_returns_to_source(business):
    case = business
    funding, payments, maker, approver = _explicit(case)
    source = _source(case, key="oa_approval:REVOKE-1", approved=15_000)
    order = _order(case, payments, maker, source, key="fix01-revoke-1", amount=15_000)
    payments.submit(maker, order["id"])
    grants = funding.list_authorizations(case.manager, case.book["id"])["authorizations"]
    approver_grant = next(
        item
        for item in grants
        if item["user_id"] == approver.user_id and item["auth_role"] == "payment_approver"
    )
    funding.revoke_authorization(
        case.manager,
        case.book["id"],
        approver_grant["id"],
        reason="FIX01 测试：批准前撤权",
    )
    with pytest.raises(AccountingError) as revoked:
        payments.approve(approver, order["id"])
    assert revoked.value.status in (403, 409)
    # 重新授权后可审批；付款失败（failed）释放占用，来源仍可重新发起付款。
    funding.grant_authorization(
        case.manager,
        case.book["id"],
        approver.user_id,
        auth_role="payment_approver",
        reason="FIX01 测试：重新授予审批授权",
    )
    approved = payments.approve(approver, order["id"])
    assert approved["status"] == "approved"
    for target in ("queued_for_bank", "submitted", "failed"):
        moved = payments.advance_external(
            maker, order["id"], target, reason="虚构银行退回" if target == "failed" else ""
        )
    assert moved["status"] == "failed"
    after_fail = {
        item["id"]: item for item in funding.list_sources(case.manager, case.book["id"])["items"]
    }[source]
    assert after_fail["reserved_cents"] == 0
    assert after_fail["paid_amount_cents"] == 0
    assert after_fail["available_cents"] == 15_000
    assert after_fail["source_status"] == "payable"
    retry = _order(case, payments, maker, source, key="fix01-revoke-retry", amount=15_000)
    payments.submit(maker, retry["id"])
    payments.approve(approver, retry["id"])
    for target in ("queued_for_bank", "submitted", "succeeded"):
        payments.advance_external(maker, retry["id"], target)
    final = {
        item["id"]: item for item in funding.list_sources(case.manager, case.book["id"])["items"]
    }[source]
    assert final["paid_amount_cents"] == 15_000
    assert final["settlement_status"] == "paid"
    assert final["source_status"] == "closed"


def test_fix01_http_desk_masks_payee_account_and_exposes_source_reasons(business):
    """真实 HTTP 出纳台：只返回脱敏账号，展示已付/占用/剩余与阻断原因。"""
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    from app.treasury.funding_router import build_funding_router
    from app.treasury.router import build_treasury_router

    case = business
    funding, payments, maker, approver = _explicit(case)
    current = {"actor": maker}
    app = FastAPI()
    app.state.funding = funding
    app.state.payments = payments
    app.include_router(build_funding_router(lambda: current["actor"]))
    app.include_router(build_treasury_router(lambda: current["actor"]))

    @app.exception_handler(AccountingError)
    def _accounting_error(_request, error: AccountingError):
        return JSONResponse(status_code=error.status, content={"detail": error.detail})

    client = TestClient(app)
    book_id = case.book["id"]
    payable = _source(
        case,
        key="oa_approval:DESK-1",
        approved=20_000,
        supplier="脱敏测试供应商",
        payee_account="6222 0000 0000 0099",
    )
    manual = _source(
        case,
        key="oa_approval:DESK-M",
        approved=8_000,
        supplier="人工核查供应商",
        payee_account="6222 0000 0000 0100",
        source_status="manual_review",
        settlement_status="unpaid",
        approval_status="approved",
    )
    with case.db.transaction(actor=case.manager, write=True) as conn:
        conn.execute(
            "UPDATE payment_sources SET review_reason=? WHERE id=?",
            ("银行回单未确认，待人工核查", manual),
        )
    order = _order(
        case,
        payments,
        maker,
        payable,
        key="fix01-desk-1",
        amount=5_000,
        payee="脱敏测试供应商",
        account="6222 0000 0000 0099",
    )
    response = client.get("/api/treasury/payment-desk", params={"book_id": book_id})
    assert response.status_code == 200, response.text
    desk = response.json()
    text = response.text
    assert "6222 0000 0000 0099" not in text
    assert "6222000000000099" not in text
    assert "6222 0000 0000 0100" not in text
    by_id = {item["id"]: item for item in desk["sources"]}
    masked = by_id[payable]
    assert masked["payee_account_masked"] == "6222 **** **** 0099"
    assert masked["approved_amount_cents"] == 20_000
    assert masked["paid_amount_cents"] == 0
    assert masked["reserved_cents"] == 5_000
    assert masked["available_cents"] == 15_000
    assert masked["blocked_reason"] == ""
    blocked = by_id[manual]
    assert blocked["payee_account_masked"] == "6222 **** **** 0100"
    assert "人工核查" in blocked["blocked_reason"]
    assert "银行回单未确认" in blocked["blocked_reason"]
    # 指令返回关联的脱敏来源摘要，前端可直接展示来源与剩余。
    desk_order = next(item for item in desk["orders"] if item["id"] == order["id"])
    assert desk_order["source"]["id"] == payable
    assert desk_order["source"]["payee_account_masked"] == "6222 **** **** 0099"
    assert desk_order["source"]["available_cents"] == 15_000
    # 具有独立复核员时给出名单；移除后给出无合格复核员提示与重新检查依据。
    assert desk["independent_reviewers"]
    assert desk["reviewer_hint"] is None
