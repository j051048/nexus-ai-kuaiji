"""V2-FIX01/R10：职责冲突双向防护、历史冲突阻断与脱敏披露。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError, Actor
from app.accounting.duty_roles import DutyRoleService
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.accounting.review_delegations import ReviewDelegationService, ReviewDelegationWrite
from app.treasury.roles import PaymentRoleService
from app.treasury.service import PaymentService
from test_business import business  # noqa: F401


def _user(case, *, firm_role="operator", book_role="viewer", name="冲突测试人"):
    identity = SimpleNamespace(
        user_id=f"conflict-{uuid4().hex[:10]}",
        display_name=name,
        email=f"conflict-{uuid4().hex[:10]}@example.test",
    )
    case.directory.register_identity(identity)
    case.directory.grant_firm_member(
        case.manager, FirmMemberGrant(email=identity.email, role=firm_role)
    )
    if book_role:
        case.directory.grant_book_member(
            case.manager, case.book["id"], identity.user_id, BookMemberGrant(role=book_role)
        )
    return Actor(identity.user_id, case.manager.firm_id)


def _audit_count(case, action):
    with case.db.transaction() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM audit_events WHERE action=?", (action,)
        ).fetchone()["n"]


def test_r10_cashier_then_book_reviewer_upgrade_is_rejected(business):
    case = business
    target = _user(case, firm_role="reviewer", book_role="viewer")
    roles = PaymentRoleService(case.db)
    granted = roles.grant(
        case.manager,
        case.book["id"],
        target.user_id,
        role="cashier",
        reason="R10 先授出纳岗位",
    )
    assert granted["state"] == "active"
    before = _audit_count(case, "book.member.grant")
    with pytest.raises(AccountingError) as caught:
        case.directory.grant_book_member(
            case.manager,
            case.book["id"],
            target.user_id,
            BookMemberGrant(role="reviewer"),
        )
    assert caught.value.status == 409
    assert "职责冲突" in caught.value.detail
    assert _audit_count(case, "book.member.grant") == before
    with case.db.transaction() as conn:
        current = conn.execute(
            "SELECT role FROM book_access WHERE book_id=? AND user_id=?",
            (case.book["id"], target.user_id),
        ).fetchone()
        assert current["role"] == "viewer"
        book = PaymentService(case.db).access.book(conn, target, case.book["id"])
        assert book["permissions"]["pay"] is True
        assert book["permissions"]["review"] is False
        assert book["effective_conflicts"] == []


def test_r10_reviewer_then_cashier_and_duty_grant_are_rejected(business):
    case = business
    reviewer = _user(case, firm_role="reviewer", book_role="viewer")
    duties = DutyRoleService(case.db)
    duties.grant(
        case.manager,
        case.book["id"],
        reviewer.user_id,
        role="independent_reviewer",
        reason="R10 先授独立复核职责",
    )
    before_pay = _audit_count(case, "payment_role.grant")
    with pytest.raises(AccountingError) as caught:
        PaymentRoleService(case.db).grant(
            case.manager,
            case.book["id"],
            reviewer.user_id,
            role="cashier",
            reason="R10 反向再授出纳岗位",
        )
    assert caught.value.status == 409
    assert "出纳" in caught.value.detail
    assert _audit_count(case, "payment_role.grant") == before_pay
    with case.db.transaction() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM book_payment_roles WHERE book_id=? AND user_id=?",
                (case.book["id"], reviewer.user_id),
            ).fetchone()["n"]
            == 0
        )
        book = PaymentService(case.db).access.book(conn, reviewer, case.book["id"])
        assert book["permissions"]["review"] is True
        assert book["permissions"]["pay"] is False

    cashier = _user(case, firm_role="reviewer", book_role="viewer")
    PaymentRoleService(case.db).grant(
        case.manager,
        case.book["id"],
        cashier.user_id,
        role="cashier",
        reason="R10 先授出纳",
    )
    with pytest.raises(AccountingError) as reverse:
        duties.grant(
            case.manager,
            case.book["id"],
            cashier.user_id,
            role="independent_reviewer",
            reason="R10 反向授予复核职责",
        )
    assert reverse.value.status == 409


def test_r10_delegation_approval_cannot_activate_review_over_cashier(business):
    case = business
    target = _user(case, firm_role="operator", book_role="viewer")
    PaymentRoleService(case.db).grant(
        case.manager,
        case.book["id"],
        target.user_id,
        role="cashier",
        reason="R10 出纳在岗时禁止激活复核替补",
    )
    admin = _user(case, firm_role="admin", book_role="viewer", name="第二管理员")
    delegations = ReviewDelegationService(case.db)
    now = datetime.now(timezone.utc)
    request = ReviewDelegationWrite(
        to_user_id=target.user_id,
        starts_at=(now - timedelta(minutes=5)).isoformat(),
        ends_at=(now + timedelta(hours=2)).isoformat(),
        reason="R10 替补激活时必须复核有效能力冲突",
    )
    created = delegations.create(case.manager, case.book["id"], request)
    before = _audit_count(case, "review.delegation.approve")
    with pytest.raises(AccountingError) as caught:
        delegations.approve(admin, case.book["id"], created["id"])
    assert caught.value.status == 409
    assert "职责冲突" in caught.value.detail
    assert _audit_count(case, "review.delegation.approve") == before
    with case.db.transaction() as conn:
        row = conn.execute(
            "SELECT status FROM book_review_delegations WHERE id=?", (created["id"],)
        ).fetchone()
        assert row["status"] == "pending"


def test_r10_legacy_conflict_is_disclosed_read_only_and_sensitive_actions_blocked(business):
    case = business
    target = _user(case, firm_role="reviewer", book_role="viewer")
    roles = PaymentRoleService(case.db)
    granted = roles.grant(
        case.manager,
        case.book["id"],
        target.user_id,
        role="cashier",
        reason="R10 用于构造历史遗留冲突",
    )
    # 模拟历史遗留数据：绕过服务层直接写入冲突组合（升级为复核角色）。
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE book_access SET role='reviewer' WHERE book_id=? AND user_id=?",
            (case.book["id"], target.user_id),
        )
    with case.db.transaction() as conn:
        book = PaymentService(case.db).access.book(conn, target, case.book["id"], "read")
        assert any("复核与出纳职责必须分离" in item for item in book["effective_conflicts"])
        for capability in ("pay", "review", "edit", "approve_payment"):
            with pytest.raises(AccountingError) as blocked:
                PaymentService(case.db).access.book(conn, target, case.book["id"], capability)
            assert blocked.value.status == 409
            assert "职责冲突" in blocked.value.detail
        orders = PaymentService(case.db).list_orders(target, case.book["id"])
        assert isinstance(orders, list)
    matrix = DutyRoleService(case.db).permission_matrix(case.manager, case.book["id"])
    row = next(item for item in matrix["users"] if item["user_id"] == target.user_id)
    assert any("复核与出纳职责必须分离" in item for item in row["conflicts"])
    # 纠错撤权后读/复核能力恢复正常（不再冲突）。
    roles.revoke(case.manager, case.book["id"], granted["id"], reason="R10 纠错撤销冲突出纳岗")
    with case.db.transaction() as conn:
        book = PaymentService(case.db).access.book(conn, target, case.book["id"], "review")
        assert book["effective_conflicts"] == []
        assert book["permissions"]["review"] is True
        assert book["permissions"]["pay"] is False


def test_r10_template_assignment_cannot_add_review_over_cashier(business):
    from app.accounting.access_policy import AccessPolicyService, StaffAssignment

    case = business
    target = _user(case, firm_role="reviewer", book_role="viewer")
    PaymentRoleService(case.db).grant(
        case.manager, case.book["id"], target.user_id, role="cashier", reason="出纳在岗"
    )
    before = _audit_count(case, "access.assignment.create")
    with pytest.raises(AccountingError) as caught:
        AccessPolicyService(case.db).assign(
            case.manager,
            StaffAssignment(
                user_id=target.user_id,
                template="reviewer",
                scope="company",
                company_id=case.book["company_id"],
                reason="模板方式授予复核应与出纳互斥",
            ),
        )
    assert caught.value.status == 409
    assert "职责冲突" in caught.value.detail
    assert _audit_count(case, "access.assignment.create") == before
    with case.db.transaction() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM staff_access_assignments WHERE user_id=?",
                (target.user_id,),
            ).fetchone()["n"]
            == 0
        )


def test_r10_pure_independent_reviewer_does_not_imply_edit():
    from app.accounting.access import AccessControl

    permissions = AccessControl.permissions(
        "reviewer",
        "viewer",
        None,
        duty_roles=("independent_reviewer",),
        funding_mode="explicit",
        funding_roles=(),
    )
    assert permissions["review"] is True
    assert permissions["edit"] is False
    assert permissions["pay"] is False
    assert permissions["approve_payment"] is False


def test_r10_desk_reports_no_qualified_reviewer_hint(business):
    from app.accounting.directory import DirectoryService
    from app.accounting.models import BookMemberGrant
    from app.accounting.review_policy import FirmReviewControlService
    from app.accounting.review_policy_models import FirmReviewControlWrite

    case = business
    directory: DirectoryService = case.directory
    directory.grant_book_member(
        case.manager,
        case.other_book["id"],
        case.actors["accountant"].user_id,
        BookMemberGrant(role="reviewer"),
    )
    FirmReviewControlService(case.db).configure(
        case.manager,
        FirmReviewControlWrite(
            expected_version=0,
            single_operator_disabled=False,
            management_review_separation=True,
            reason="R10 分离管理层后检查无合格复核员提示",
        ),
        mfa_verified=True,
    )
    directory.revoke_book_member(case.manager, case.book["id"], case.actors["accountant"].user_id)
    desk = PaymentService(case.db).desk(case.manager, case.book["id"])
    assert desk["independent_reviewers"] == []
    assert desk["reviewer_hint"] and "没有合格复核员" in desk["reviewer_hint"]
    # 授权复核员后提示消失
    directory.grant_book_member(
        case.manager,
        case.book["id"],
        case.actors["accountant"].user_id,
        BookMemberGrant(role="reviewer"),
    )
    desk = PaymentService(case.db).desk(case.manager, case.book["id"])
    assert any(
        item["user_id"] == case.actors["accountant"].user_id
        for item in desk["independent_reviewers"]
    )
    assert desk["reviewer_hint"] is None


def test_r10_revoke_cashier_then_grant_reviewer_is_allowed(business):
    case = business
    target = _user(case, firm_role="reviewer", book_role="viewer")
    roles = PaymentRoleService(case.db)
    granted = roles.grant(
        case.manager,
        case.book["id"],
        target.user_id,
        role="cashier",
        reason="R10 先授出纳再纠错撤销",
    )
    roles.revoke(case.manager, case.book["id"], granted["id"], reason="R10 撤销出纳后升权")
    case.directory.grant_book_member(
        case.manager,
        case.book["id"],
        target.user_id,
        BookMemberGrant(role="reviewer"),
    )
    with case.db.transaction() as conn:
        book = PaymentService(case.db).access.book(conn, target, case.book["id"], "review")
        assert book["effective_conflicts"] == []
        assert book["permissions"]["review"] is True
        assert book["permissions"]["pay"] is False


def test_r10_admin_implicit_permissions_block_cashier_grant(business):
    case = business
    admin = _user(case, firm_role="admin", book_role=None, name="R10 管理员")
    before = _audit_count(case, "payment_role.grant")
    with pytest.raises(AccountingError) as caught:
        PaymentRoleService(case.db).grant(
            case.manager,
            case.book["id"],
            admin.user_id,
            role="cashier",
            reason="R10 管理员隐含复核权不得兼任出纳",
        )
    assert caught.value.status == 409
    assert "复核与出纳职责必须分离" in caught.value.detail
    assert _audit_count(case, "payment_role.grant") == before


def test_r10_scheduled_delegation_blocks_cashier_then_revoke_or_expiry_restores(business):
    case = business
    target = _user(case, firm_role="operator", book_role="viewer", name="R10 定时替补")
    admin = _user(case, firm_role="admin", book_role="viewer", name="R10 第二管理员")
    delegations = ReviewDelegationService(case.db)
    roles = PaymentRoleService(case.db)
    now = datetime.now(timezone.utc)
    request = ReviewDelegationWrite(
        to_user_id=target.user_id,
        starts_at=(now + timedelta(hours=1)).isoformat(),
        ends_at=(now + timedelta(hours=3)).isoformat(),
        reason="R10 未来生效的复核替补",
    )
    created = delegations.create(case.manager, case.book["id"], request)
    delegations.approve(admin, case.book["id"], created["id"])
    with case.db.transaction() as conn:
        book = PaymentService(case.db).access.book(conn, target, case.book["id"])
        # 尚未到生效时间：当前没有复核权，也不应显示当前冲突。
        assert book["permissions"]["review"] is False
        assert book["effective_conflicts"] == []
    with pytest.raises(AccountingError) as caught:
        roles.grant(
            case.manager,
            case.book["id"],
            target.user_id,
            role="cashier",
            reason="R10 已有待生效复核替补时不得授出纳",
        )
    assert caught.value.status == 409
    assert "职责冲突" in caught.value.detail
    from app.accounting.review_delegations import ReviewDelegationRevoke

    delegations.revoke(
        admin, case.book["id"], created["id"], ReviewDelegationRevoke(reason="R10 撤销未来替补")
    )
    granted = roles.grant(
        case.manager,
        case.book["id"],
        target.user_id,
        role="cashier",
        reason="R10 撤销未来替补后可授出纳",
    )
    assert granted["state"] == "active"
    roles.revoke(case.manager, case.book["id"], granted["id"], reason="R10 清理出纳")
    second = delegations.create(
        case.manager,
        case.book["id"],
        ReviewDelegationWrite(
            to_user_id=target.user_id,
            starts_at=(now + timedelta(hours=2)).isoformat(),
            ends_at=(now + timedelta(hours=4)).isoformat(),
            reason="R10 到期后不再限制出纳",
        ),
    )
    delegations.approve(admin, case.book["id"], second["id"])
    expired = delegations.expire_due(admin, at=(now + timedelta(hours=4, minutes=1)).isoformat())
    assert expired["expired"] >= 1
    with case.db.transaction() as conn:
        row = conn.execute(
            "SELECT status FROM book_review_delegations WHERE id=?", (second["id"],)
        ).fetchone()
        assert row["status"] == "expired"
    granted_again = roles.grant(
        case.manager,
        case.book["id"],
        target.user_id,
        role="cashier",
        reason="R10 替补到期后可授出纳",
    )
    assert granted_again["state"] == "active"


def test_r10_scheduled_template_assignment_is_blocked_when_it_becomes_effective(business):
    from app.accounting.access_policy import AccessPolicyService, StaffAssignment

    case = business
    target = _user(case, firm_role="reviewer", book_role="viewer", name="R10 定时模板")
    PaymentRoleService(case.db).grant(
        case.manager, case.book["id"], target.user_id, role="cashier", reason="R10 在岗出纳"
    )
    import time

    now = datetime.now(timezone.utc)
    assigned = AccessPolicyService(case.db).assign(
        case.manager,
        StaffAssignment(
            user_id=target.user_id,
            template="reviewer",
            scope="company",
            company_id=case.book["company_id"],
            valid_from=(now + timedelta(seconds=2)).isoformat(),
            valid_to=(now + timedelta(hours=1)).isoformat(),
            reason="R10 稍后生效的模板复核授权",
        ),
    )
    with case.db.transaction() as conn:
        book = PaymentService(case.db).access.book(conn, target, case.book["id"])
        assert book["permissions"]["review"] is False
        assert book["permissions"]["pay"] is True
        assert book["effective_conflicts"] == []
    # 到点生效后，下一次敏感动作重新计算有效权限并阻断。
    time.sleep(2.4)
    with case.db.transaction() as conn:
        access = PaymentService(case.db).access
        book = access.book(conn, target, case.book["id"], "read")
        assert any("复核与出纳职责必须分离" in item for item in book["effective_conflicts"])
        assert book["permissions"]["pay"] is False
        assert book["permissions"]["review"] is False
        with pytest.raises(AccountingError) as blocked:
            access.book(conn, target, case.book["id"], "review")
        assert blocked.value.status == 409
        with pytest.raises(AccountingError) as blocked_pay:
            access.book(conn, target, case.book["id"], "pay")
        assert blocked_pay.value.status == 409


def test_r10_conflict_in_one_book_does_not_block_unrelated_book_or_readonly(business):
    case = business
    target = _user(case, firm_role="reviewer", book_role="viewer", name="R10 跨账套")
    PaymentRoleService(case.db).grant(
        case.manager, case.book["id"], target.user_id, role="cashier", reason="R10 账套 A 出纳"
    )
    # 无关账套 B：可以继续被授予复核角色，不受账套 A 的出纳岗影响。
    case.directory.grant_book_member(
        case.manager,
        case.other_book["id"],
        target.user_id,
        BookMemberGrant(role="reviewer"),
    )
    with case.db.transaction() as conn:
        access = PaymentService(case.db).access
        book_a = access.book(conn, target, case.book["id"], "read")
        assert book_a["effective_conflicts"] == []
        assert book_a["permissions"]["pay"] is True
        # 账套 B 的复核访问正常，不被账套 A 的出纳岗连坐。
        book_b = access.book(conn, target, case.other_book["id"], "review")
        assert book_b["effective_conflicts"] == []
        assert book_b["permissions"]["review"] is True
        assert book_b["permissions"]["pay"] is False
    readonly = _user(case, firm_role="operator", book_role="viewer", name="R10 纯只读")
    with case.db.transaction() as conn:
        book = PaymentService(case.db).access.book(conn, readonly, case.book["id"], "read")
        assert book["effective_conflicts"] == []
        assert book["permissions"]["edit"] is False
        assert book["permissions"]["review"] is False
        assert book["permissions"]["pay"] is False
