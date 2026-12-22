"""B7 岗位职责分离与权限矩阵。

覆盖：
1. 职责岗位（核算/资金/税务经办、复核主管、独立复核人、档案管理）授予、撤销与即时生效；
2. 经办与复核分离、经办与资金审批人分离、出纳与复核/档案分离；
3. 档案管理岗启用后导出/出档与复核分离；
4. 权限矩阵展示角色、有效能力与冲突；
5. HTTP 路由与权限拒绝。
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.access import AccessControl
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.accounting.review_delegations import ReviewDelegationService, ReviewDelegationWrite
from app.accounting.review_policy import FirmReviewControlService
from app.accounting.review_policy_models import FirmReviewControlWrite
from app.documents.roles import DocumentVoucherRoleService
from app.treasury.roles import PaymentRoleService
from app.treasury.service import PaymentService
from test_business import business  # noqa: F401  (pytest fixture)


def _user(case, *, firm_role="operator", book_role="viewer", name="职责测试人"):
    identity = SimpleNamespace(
        user_id=f"duty-role-{uuid4().hex[:10]}",
        display_name=name,
        email=f"duty-role-{uuid4().hex[:10]}@example.test",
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


def _duties(case):
    from app.accounting.duty_roles import DutyRoleService

    return DutyRoleService(case.db)


def _access(case, actor, capability="read"):
    with case.db.transaction(actor=case.manager) as conn:
        return AccessControl().book(conn, actor, case.book["id"], capability)


def test_maker_and_reviewer_duties_are_granted_revoked_and_effective_immediately(business):
    case = business
    maker = _user(case, firm_role="operator", book_role="viewer", name="核算经办甲")
    reviewer = _user(case, firm_role="reviewer", book_role="viewer", name="复核主管乙")

    granted = _duties(case).grant(
        case.manager,
        case.book["id"],
        maker.user_id,
        role="accounting_operator",
        reason="安排核算经办岗位",
    )
    assert granted["role"] == "accounting_operator"
    assert granted["state"] == "active"
    assert granted["role_label"] == "核算经办"

    # 经办岗获得编辑能力，但不获得复核、导出或付款能力。
    maker_book = _access(case, maker, "edit")
    assert maker_book["permissions"]["edit"] is True
    assert maker_book["permissions"]["review"] is False
    assert maker_book["permissions"]["export"] is False
    assert maker_book["permissions"]["pay"] is False
    with pytest.raises(AccountingError) as refused:
        _access(case, maker, "review")
    assert refused.value.status == 403

    reviewed = _duties(case).grant(
        case.manager,
        case.book["id"],
        reviewer.user_id,
        role="review_supervisor",
        reason="安排复核主管岗位",
    )
    assert reviewed["role"] == "review_supervisor"
    reviewer_book = _access(case, reviewer, "review")
    assert reviewer_book["permissions"]["review"] is True
    assert reviewer_book["permissions"]["edit"] is False
    # OPT02：复核职责不隐含付款审批，须显式授予资金岗位或资金授权。
    assert reviewer_book["permissions"]["approve_payment"] is False
    with pytest.raises(AccountingError):
        _access(case, reviewer, "edit")

    # 授权留痕审计事件。
    with case.db.transaction(actor=case.manager) as conn:
        actions = [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE action LIKE 'duty_role.%' ORDER BY rowid"
            ).fetchall()
        ]
    assert actions == ["duty_role.grant", "duty_role.grant"]

    # 撤销后下一次请求立即失效，记录保留并显示撤销人。
    revoked = _duties(case).revoke(
        case.manager, case.book["id"], granted["id"], reason="岗位轮换，收回经办权限"
    )
    assert revoked["state"] == "revoked"
    assert revoked["revoked_by"] == case.manager.user_id
    with pytest.raises(AccountingError):
        _access(case, maker, "edit")
    after = _access(case, maker)
    assert after["permissions"]["edit"] is False
    listed = _duties(case).list(case.manager, case.book["id"])
    states = {(row["role"], row["state"]) for row in listed["roles"]}
    assert ("accounting_operator", "revoked") in states
    assert ("review_supervisor", "active") in states
    # 撤销不删记录。
    with case.db.transaction(actor=case.manager) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM book_duty_roles WHERE user_id=?", (maker.user_id,)
        ).fetchone()[0]
    assert count == 1

    # 再次授权恢复同一条记录。
    again = _duties(case).grant(
        case.manager,
        case.book["id"],
        maker.user_id,
        role="accounting_operator",
        reason="恢复核算经办岗位",
    )
    assert again["id"] == granted["id"]
    assert again["state"] == "active"
    assert again["replayed"] is False
    replay = _duties(case).grant(
        case.manager,
        case.book["id"],
        maker.user_id,
        role="accounting_operator",
        reason="重复授权应幂等",
    )
    assert replay["replayed"] is True
    assert (
        _duties(case).revoke(
            case.manager, case.book["id"], launched := again["id"], reason="重复撤销应幂等"
        )["replayed"]
        is False
    )
    assert (
        _duties(case).revoke(case.manager, case.book["id"], launched, reason="重复撤销应幂等")[
            "replayed"
        ]
        is True
    )


def test_duty_eligibility_and_conflicts_are_enforced(business):
    case = business
    operator = _user(case, firm_role="operator", book_role="viewer", name="经办候选")
    reviewer = _user(case, firm_role="reviewer", book_role="viewer", name="复核候选")
    accountant = case.actors["accountant"]  # 事务所复核人 + 账套 reviewer（基础复核权）
    editor = _user(case, firm_role="operator", book_role="editor", name="编辑候选")

    # 已具备基础复核权限的账号不能授予经办岗。
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            accountant.user_id,
            role="accounting_operator",
            reason="让复核人兼任经办",
        )
    assert refused.value.status == 409

    # 具备编辑权限的账号不能授予复核岗。
    _duties(case).grant(
        case.manager,
        case.book["id"],
        editor.user_id,
        role="tax_operator",
        reason="安排税务经办",
    )
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            editor.user_id,
            role="review_supervisor",
            reason="让经办兼任复核",
        )
    assert refused.value.status == 409

    # 同一账号不能同时持有经办岗与复核岗。
    _duties(case).grant(
        case.manager,
        case.book["id"],
        operator.user_id,
        role="funds_operator",
        reason="安排资金经办",
    )
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            operator.user_id,
            role="independent_reviewer",
            reason="让资金经办兼任独立复核",
        )
    assert refused.value.status == 409

    # 复核岗授予后，经办岗反向授予也被拒绝。
    _duties(case).grant(
        case.manager,
        case.book["id"],
        reviewer.user_id,
        role="review_supervisor",
        reason="安排复核主管",
    )
    with pytest.raises(AccountingError):
        _duties(case).grant(
            case.manager,
            case.book["id"],
            reviewer.user_id,
            role="accounting_operator",
            reason="让复核主管兼任经办",
        )

    # 非管理者不能授予职责岗位。
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            operator,
            case.book["id"],
            operator.user_id,
            role="tax_operator",
            reason="经办给自己加岗位",
        )
    assert refused.value.status == 403

    # 没有账套访问权的账号不能获得职责岗位。
    orphan = _user(case, firm_role="operator", book_role=None, name="无账套账号")
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            orphan.user_id,
            role="accounting_operator",
            reason="无账套访问者",
        )
    assert refused.value.status == 409


def test_payment_and_voucher_roles_conflict_with_duties(business):
    case = business
    cashier = _user(case, firm_role="operator", book_role="viewer", name="出纳甲")
    approver = _user(case, firm_role="reviewer", book_role="viewer", name="资金审批乙")
    maker = _user(case, firm_role="operator", book_role="viewer", name="资金经办丙")
    voucher_maker = _user(case, firm_role="operator", book_role="editor", name="凭证制单丁")

    PaymentRoleService(case.db).grant(
        case.manager, case.book["id"], cashier.user_id, role="cashier", reason="出纳岗位"
    )
    # 出纳不能兼任复核岗或档案岗，也不能同时是资金审批人。
    for role in ("review_supervisor", "independent_reviewer", "archive_manager"):
        with pytest.raises(AccountingError) as refused:
            _duties(case).grant(
                case.manager,
                case.book["id"],
                cashier.user_id,
                role=role,
                reason="出纳兼任",
            )
        assert refused.value.status == 409
    with pytest.raises(AccountingError) as refused:
        PaymentRoleService(case.db).grant(
            case.manager,
            case.book["id"],
            cashier.user_id,
            role="treasury_approver",
            reason="出纳兼任审批人",
        )
    assert refused.value.status == 409

    PaymentRoleService(case.db).grant(
        case.manager, case.book["id"], approver.user_id, role="treasury_approver", reason="资金审批"
    )
    # 资金审批人不能兼任经办岗，但可兼任复核主管（审批本就要独立于经办）。
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            approver.user_id,
            role="funds_operator",
            reason="审批人兼任经办",
        )
    assert refused.value.status == 409
    review_duty = _duties(case).grant(
        case.manager,
        case.book["id"],
        approver.user_id,
        role="review_supervisor",
        reason="资金审批人兼复核主管",
    )
    assert review_duty["state"] == "active"

    # 经办岗持有者不能被授予资金审批人。
    _duties(case).grant(
        case.manager,
        case.book["id"],
        maker.user_id,
        role="funds_operator",
        reason="资金经办",
    )
    with pytest.raises(AccountingError) as refused:
        PaymentRoleService(case.db).grant(
            case.manager,
            case.book["id"],
            maker.user_id,
            role="treasury_approver",
            reason="经办兼任审批人",
        )
    assert refused.value.status == 409

    # 凭证制单岗持有者不能授予复核职责岗位。
    DocumentVoucherRoleService(case.db).grant(
        case.manager,
        case.book["id"],
        voucher_maker.user_id,
        role="voucher_maker",
        reason="凭证制单",
    )
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            voucher_maker.user_id,
            role="independent_reviewer",
            reason="制单人兼任复核",
        )
    assert refused.value.status == 409

    # 复核岗持有者不能授予凭证制单岗。
    with pytest.raises(AccountingError) as refused:
        DocumentVoucherRoleService(case.db).grant(
            case.manager,
            case.book["id"],
            approver.user_id,
            role="voucher_maker",
            reason="复核人兼任凭证制单",
        )
    assert refused.value.status == 409


def test_archive_manager_duty_gates_export_and_stays_separate(business):
    case = business
    archive = _user(case, firm_role="reviewer", book_role="viewer", name="档案管理甲")
    maker = _user(case, firm_role="operator", book_role="viewer", name="核算经办乙")

    # 未设置档案管理岗时，账套复核人沿用既有导出规则。
    before = _access(case, case.actors["accountant"], "export")
    assert before["permissions"]["export"] is True

    granted = _duties(case).grant(
        case.manager,
        case.book["id"],
        archive.user_id,
        role="archive_manager",
        reason="安排档案出档岗位",
    )
    assert granted["state"] == "active"
    archive_book = _access(case, archive, "export")
    assert archive_book["permissions"]["export"] is True
    assert archive_book["permissions"]["edit"] is False
    assert archive_book["permissions"]["review"] is False

    # 设置档案管理岗后，复核人不再隐含出档能力，管理者保持管理能力。
    reviewer_book = _access(case, case.actors["accountant"])
    assert reviewer_book["permissions"]["export"] is False
    with pytest.raises(AccountingError) as refused:
        _access(case, case.actors["accountant"], "export")
    assert refused.value.status == 403
    manager_book = _access(case, case.manager, "export")
    assert manager_book["permissions"]["export"] is True

    # 档案管理岗不能由经办、复核或凭证岗位兼任。
    _duties(case).grant(
        case.manager, case.book["id"], maker.user_id, role="accounting_operator", reason="核算经办"
    )
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            maker.user_id,
            role="archive_manager",
            reason="经办兼档案",
        )
    assert refused.value.status == 409
    accountant = case.actors["accountant"]
    with pytest.raises(AccountingError) as refused:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            accountant.user_id,
            role="archive_manager",
            reason="复核兼档案",
        )
    assert refused.value.status == 409

    # 缺岗不等于从未分岗，撤回最后一名档案员后仍须交由新档案员导出。
    _duties(case).revoke(case.manager, case.book["id"], granted["id"], reason="取消档案岗位")
    reviewer = case.actors["accountant"]
    assert _access(case, reviewer, "review")["permissions"]["export"] is False
    assert _access(case, archive)["permissions"]["export"] is False
    assert _duties(case).permission_matrix(case.manager, case.book["id"])["archive"]["managed"]
    replacement = _user(case, firm_role="reviewer", book_role="viewer", name="替补档案员")
    _duties(case).grant(
        case.manager,
        case.book["id"],
        replacement.user_id,
        role="archive_manager",
        reason="独立授权档案替补",
    )
    assert _access(case, replacement, "export")["permissions"]["review"] is False
    assert not _access(case, reviewer)["permissions"]["export"]


def test_suspended_archive_is_vacant_and_does_not_give_export_to_reviewer(business):
    case = business
    bid = case.book["id"]
    archive = _user(case, firm_role="reviewer", book_role="viewer")
    _duties(case).grant(
        case.manager, bid, archive.user_id, role="archive_manager", reason="独立档案员"
    )
    with case.db.transaction(actor=case.manager, write=True) as conn:
        conn.execute("UPDATE users SET active=0 WHERE id=?", (archive.user_id,))
    matrix = _duties(case).permission_matrix(case.manager, bid)
    assert "待安排档案员" in matrix["archive"]["note"]
    assert not _access(case, case.actors["accountant"], "review")["permissions"]["export"]


def test_archive_permissions_in_list_choices_and_detail_agree(business):
    case = business
    archive = _user(case, firm_role="reviewer", book_role="viewer")
    bid = case.book["id"]
    duty = _duties(case).grant(
        case.manager, bid, archive.user_id, role="archive_manager", reason="岗位一致性验证"
    )
    for vacant in (False, True):
        if vacant:
            _duties(case).revoke(case.manager, bid, duty["id"], reason="暂时无人接任")
        for actor, expected in ((case.actors["accountant"], False), (archive, not vacant)):
            assert _access(case, actor)["permissions"]["export"] is expected
            for page in (
                case.ledger.workbench(actor),
                case.ledger.book_choices(actor, case.book["company_id"]),
            ):
                item = next(x for x in page["books"] if x["id"] == bid)
                assert item["permissions"]["export"] is expected


def test_permission_matrix_reports_roles_capabilities_and_conflicts(business):
    case = business
    maker = _user(case, firm_role="operator", book_role="viewer", name="核算经办甲")
    reviewer = _user(case, firm_role="reviewer", book_role="viewer", name="复核主管乙")
    cashier = _user(case, firm_role="operator", book_role="viewer", name="出纳丙")
    archive = _user(case, firm_role="reviewer", book_role="viewer", name="档案丁")

    _duties(case).grant(
        case.manager, case.book["id"], maker.user_id, role="accounting_operator", reason="核算经办"
    )
    _duties(case).grant(
        case.manager, case.book["id"], reviewer.user_id, role="review_supervisor", reason="复核主管"
    )
    PaymentRoleService(case.db).grant(
        case.manager, case.book["id"], cashier.user_id, role="cashier", reason="出纳岗位"
    )
    _duties(case).grant(
        case.manager, case.book["id"], archive.user_id, role="archive_manager", reason="档案管理"
    )

    matrix = _duties(case).permission_matrix(case.manager, case.book["id"])
    assert matrix["book_id"] == case.book["id"]
    assert matrix["company"]["name"] == "第一客户企业"
    assert matrix["archive"]["managed"] is True
    assert matrix["can_grant"] is True
    role_values = {item["value"] for item in matrix["duty_roles"]}
    assert role_values == {
        "accounting_operator",
        "funds_operator",
        "tax_operator",
        "review_supervisor",
        "independent_reviewer",
        "archive_manager",
    }
    doc_keys = [item["key"] for item in matrix["document_types"]]
    assert "document_chain" in doc_keys
    assert "payment_orders" in doc_keys
    assert "archive_export" in doc_keys
    assert matrix["separation_rules"]
    users = {row["user_id"]: row for row in matrix["users"]}

    maker_row = users[maker.user_id]
    assert maker_row["capabilities"]["edit"] is True
    assert maker_row["capabilities"]["review"] is False
    assert [item["role"] for item in maker_row["duty_roles"]] == ["accounting_operator"]
    assert maker_row["conflicts"] == []

    reviewer_row = users[reviewer.user_id]
    assert reviewer_row["capabilities"]["review"] is True
    assert reviewer_row["capabilities"]["approve_payment"] is False
    assert reviewer_row["capabilities"]["edit"] is False
    assert reviewer_row["conflicts"] == []

    cashier_row = users[cashier.user_id]
    assert cashier_row["capabilities"]["pay"] is True
    assert cashier_row["capabilities"]["edit"] is False
    assert cashier_row["payment_roles"] == [{"role": "cashier", "label": "出纳"}]

    archive_row = users[archive.user_id]
    assert archive_row["capabilities"]["export"] is True
    assert archive_row["capabilities"]["review"] is False
    assert archive_row["conflicts"] == []

    # 复核人不再隐含导出能力（档案管理岗已设置）。
    accountant_row = users[case.actors["accountant"].user_id]
    assert accountant_row["capabilities"]["export"] is False

    # 历史遗留的冲突角色组合会在矩阵中标出，而不是被静默忽略。
    with case.db.transaction(actor=case.manager) as conn:
        conn.execute(
            "INSERT INTO book_duty_roles(id,firm_id,company_id,book_id,user_id,role,state,"
            "reason,granted_by,granted_at) VALUES(?,?,?,?,?,'review_supervisor','active',"
            "'历史遗留冲突',?,'2026-10-01T00:00:00+00:00')",
            (
                uuid4().hex,
                case.manager.firm_id,
                case.book["company_id"],
                case.book["id"],
                cashier.user_id,
                case.manager.user_id,
            ),
        )
    conflicted = _duties(case).permission_matrix(case.manager, case.book["id"])
    cashier_conflicts = {row["user_id"]: row for row in conflicted["users"]}[cashier.user_id][
        "conflicts"
    ]
    assert any("出纳不得兼任复核岗" in message for message in cashier_conflicts)

    # 非管理者可以查看矩阵（只读），但不能再授权。
    viewer_matrix = _duties(case).permission_matrix(maker, case.book["id"])
    assert viewer_matrix["can_grant"] is False


def _client(case, actor):
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    from app.accounting.duty_roles_router import build_duty_roles_router

    app = FastAPI()
    app.state.service = SimpleNamespace(db=case.db)
    app.include_router(build_duty_roles_router(lambda: actor))

    @app.exception_handler(AccountingError)
    def _accounting_error(_request, error: AccountingError):
        return JSONResponse(status_code=error.status, content={"detail": error.detail})

    return TestClient(app)


def test_http_duty_roles_and_permission_matrix_roundtrip(business):
    case = business
    maker = _user(case, firm_role="operator", book_role="viewer", name="经办甲")
    manager_client = _client(case, case.manager)

    listed = manager_client.get(f"/api/books/{case.book['id']}/duty-roles")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["can_grant"] is True
    assert len(body["roles_supported"]) == 6
    assert body["roles"] == []

    granted = manager_client.put(
        f"/api/books/{case.book['id']}/duty-roles/{maker.user_id}",
        json={"role": "accounting_operator", "reason": "本地虚构场景授权经办"},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["role"] == "accounting_operator"
    assert granted.json()["state"] == "active"
    role_id = granted.json()["id"]

    matrix = manager_client.get(f"/api/books/{case.book['id']}/permission-matrix")
    assert matrix.status_code == 200, matrix.text
    matrix_users = {row["user_id"]: row for row in matrix.json()["users"]}
    assert matrix_users[maker.user_id]["capabilities"]["edit"] is True
    assert matrix_users[maker.user_id]["capabilities"]["review"] is False

    # 非管理者可以读取，但授权/撤销返回 403。
    maker_client = _client(case, maker)
    assert maker_client.get(f"/api/books/{case.book['id']}/duty-roles").status_code == 200
    assert (
        maker_client.put(
            f"/api/books/{case.book['id']}/duty-roles/{maker.user_id}",
            json={"role": "review_supervisor", "reason": "自己给自己复核"},
        ).status_code
        == 403
    )
    assert (
        maker_client.post(
            f"/api/books/{case.book['id']}/duty-roles/{role_id}/revoke",
            json={"reason": "自己撤销自己"},
        ).status_code
        == 403
    )

    # 非法角色与过短理由在 HTTP 边界被 422 拒绝。
    assert (
        manager_client.put(
            f"/api/books/{case.book['id']}/duty-roles/{maker.user_id}",
            json={"role": "root", "reason": "非法角色尝试"},
        ).status_code
        == 422
    )
    assert (
        manager_client.put(
            f"/api/books/{case.book['id']}/duty-roles/{maker.user_id}",
            json={"role": "tax_operator", "reason": "短"},
        ).status_code
        == 422
    )

    revoked = manager_client.post(
        f"/api/books/{case.book['id']}/duty-roles/{role_id}/revoke",
        json={"reason": "岗位轮换收回"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["state"] == "revoked"
    after = maker_client.get(f"/api/books/{case.book['id']}/permission-matrix").json()
    maker_after = {row["user_id"]: row for row in after["users"]}[maker.user_id]
    assert maker_after["capabilities"]["edit"] is False


def _stamp(delta_days):
    return (datetime.now(timezone.utc) + timedelta(days=delta_days)).isoformat()


def _enable_separation(case):
    case.directory.grant_book_member(
        case.manager,
        case.other_book["id"],
        case.actors["accountant"].user_id,
        BookMemberGrant(role="reviewer"),
    )
    return FirmReviewControlService(case.db).configure(
        case.manager,
        FirmReviewControlWrite(
            expected_version=0,
            single_operator_disabled=False,
            management_review_separation=True,
            reason="集团要求管理岗位不得成为账务复核人",
        ),
        mfa_verified=True,
    )


def _assert_matrix_matches_access(case, row, actor):
    with case.db.transaction(actor=case.manager) as conn:
        actual = AccessControl().book(conn, actor, case.book["id"], "read")
    expected = dict(actual["permissions"])
    expected["read"] = True
    assert row["capabilities"] == expected


def test_t107_separated_manager_cannot_select_review_book(business):
    from app.accounting.review import ReviewService

    c = business
    _enable_separation(c)
    with c.db.transaction(actor=c.manager) as conn:
        with pytest.raises(AccountingError):
            ReviewService(c.db)._authorized_books(conn, c.manager, [{"book_id": c.book["id"]}])


def test_permission_matrix_matches_access_control_under_management_separation(business):
    """管理复核分离与复核替补都直接影响有效权限，矩阵必须与访问控制逐项一致。"""
    case = business
    delegate = _user(case, firm_role="operator", book_role="viewer", name="受控替补")

    delegations = ReviewDelegationService(case.db)
    created = delegations.create(
        case.actors["accountant"],
        case.book["id"],
        ReviewDelegationWrite(
            to_user_id=delegate.user_id,
            starts_at=_stamp(-1),
            ends_at=_stamp(2),
            reason="复核人休假期间的受控替补安排",
        ),
    )
    delegations.approve(case.manager, case.book["id"], created["id"])

    _enable_separation(case)

    matrix = _duties(case).permission_matrix(case.manager, case.book["id"])
    users = {row["user_id"]: row for row in matrix["users"]}

    # 事务所管理者即便没有被显式写入 book_access，也必须出现在矩阵中。
    manager_row = users[case.manager.user_id]
    assert manager_row["firm_role"] == "owner"
    assert manager_row["capabilities"]["read"] is True
    assert manager_row["capabilities"]["manage"] is True
    assert manager_row["capabilities"]["review"] is False
    assert manager_row["capabilities"]["export"] is False
    _assert_matrix_matches_access(case, manager_row, case.manager)

    # 管理复核分离启用时，已批准的复核替补不生效，矩阵与访问控制一致。
    delegate_row = users[delegate.user_id]
    assert delegate_row["delegated_reviewer"] is False
    assert delegate_row["capabilities"]["review"] is False
    assert delegate_row["capabilities"]["read"] is True
    _assert_matrix_matches_access(case, delegate_row, delegate)

    accountant_row = users[case.actors["accountant"].user_id]
    assert accountant_row["capabilities"]["review"] is True
    _assert_matrix_matches_access(case, accountant_row, case.actors["accountant"])

    # 管理复核分离启用后，事务所管理者不能再被授予复核职责岗位。
    with pytest.raises(AccountingError, match="管理复核分离") as error:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            case.manager.user_id,
            role="review_supervisor",
            reason="管理者尝试担任复核岗位",
        )
    assert error.value.status == 409

    # 关闭管理复核分离后，已批准的复核替补立即生效并重新出现在有效权限中。
    FirmReviewControlService(case.db).configure(
        case.manager,
        FirmReviewControlWrite(
            expected_version=1,
            single_operator_disabled=False,
            management_review_separation=False,
            reason="恢复原先的复核控制安排",
        ),
        mfa_verified=True,
    )
    reopened = _duties(case).permission_matrix(case.manager, case.book["id"])
    reopened_users = {row["user_id"]: row for row in reopened["users"]}
    delegate_after = reopened_users[delegate.user_id]
    assert delegate_after["delegated_reviewer"] is True
    assert delegate_after["capabilities"]["review"] is True
    _assert_matrix_matches_access(case, delegate_after, delegate)
    manager_after = reopened_users[case.manager.user_id]
    assert manager_after["capabilities"]["review"] is True
    _assert_matrix_matches_access(case, manager_after, case.manager)


def test_archive_manager_grant_requires_export_qualification(business):
    """档案管理岗只授予具备出档资格的事务所复核员或企业财务岗。"""
    case = business
    operator = _user(case, firm_role="operator", book_role="viewer", name="档案申请丙")
    with pytest.raises(AccountingError, match="出档资格") as error:
        _duties(case).grant(
            case.manager,
            case.book["id"],
            operator.user_id,
            role="archive_manager",
            reason="尝试档案管理岗位",
        )
    assert error.value.status == 409
    matrix = _duties(case).permission_matrix(case.manager, case.book["id"])
    row = {item["user_id"]: item for item in matrix["users"]}[operator.user_id]
    assert row["duty_roles"] == []
    assert row["capabilities"]["export"] is False
