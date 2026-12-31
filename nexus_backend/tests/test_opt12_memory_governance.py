"""OPT12 记忆治理：范围、版本、有效期、审核与撤销，以及回答引用的即时失效。"""

import json
from types import SimpleNamespace

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, BookMemberGrant, CompanyMemberGrant, FirmMemberGrant
from app.assistant import answer_store, memory
from app.assistant.answer_contract import section_text
from app.learning.service import LearningService
from test_business import business  # noqa: F401
from test_stage8_learning import bank_sample

NOW = "2026-10-15T00:00:00+00:00"
LATER = "2026-11-15T00:00:00+00:00"


def _other_user(case, name="other_finance", role="finance", book_role="reviewer"):
    identity = SimpleNamespace(
        user_id=name, display_name=name, email=f"{name}@example.test"
    )
    case.directory.register_identity(identity)
    case.directory.grant_firm_member(
        case.manager, FirmMemberGrant(email=identity.email, role="reviewer")
    )
    case.directory.grant_company_member(
        case.manager,
        case.other["id"],
        CompanyMemberGrant(email=identity.email, role=role),
    )
    case.directory.grant_book_member(
        case.manager,
        case.other_book["id"],
        name,
        BookMemberGrant(role=book_role),
    )
    return Actor(name, case.manager.firm_id)


def _resolve(case, actor, company_id, *, book_id=None, period="2026-10", now=NOW):
    with case.db.transaction(actor=actor) as conn:
        return memory.resolve_rules(
            conn,
            actor,
            company_id,
            book_id=book_id,
            period=period,
            now=now,
        )


def _approved_rule(
    case,
    rule_key="bank_hint",
    *,
    title="到账先核对银行手续费凭据",
    payload=None,
    proposer=None,
    approver=None,
    **kwargs,
):
    proposer = proposer or case.actors["company_admin"]
    approver = approver or case.manager
    created = memory.propose_rule(
        proposer,
        case.company["id"],
        rule_key,
        title,
        payload or {"priority": 20, "note": "先看手续费凭据"},
        db=case.db,
        now=NOW,
        **kwargs,
    )
    memory.approve_rule(approver, created["id"], db=case.db, now=NOW)
    return created


def _audit_actions(case, object_id, action=None):
    with case.db.transaction(actor=case.manager) as conn:
        rows = conn.execute(
            "SELECT action,object_id,details FROM audit_events WHERE object_id=? ORDER BY id",
            (object_id,),
        ).fetchall()
    return [
        dict(row)
        for row in rows
        if action is None or row["action"] == action
    ]


def test_rule_lifecycle_scope_filters_and_audit(business):
    case = business
    second_book = case.ledger.create_book(
        case.manager,
        BookCreate(name="同企业第二账套", period="2026-10", company_id=case.company["id"]),
    )
    created = memory.propose_rule(
        case.actors["company_admin"],
        case.company["id"],
        "bank_hint",
        "到账先核对银行手续费凭据",
        {"priority": 20, "note": "先看手续费凭据"},
        db=case.db,
        book_id=case.book["id"],
        period_from="2026-10",
        period_to="2026-10",
        effective_from="2026-10-01T00:00:00+00:00",
        expires_at="2026-12-31T00:00:00+00:00",
        owner_id=case.actors["accountant"].user_id,
        now=NOW,
    )
    assert created["status"] == "proposed"
    assert created["scope_type"] == "company"
    assert created["book_id"] == case.book["id"]
    assert created["period_from"] == "2026-10" and created["period_to"] == "2026-10"
    assert created["owner_id"] == case.actors["accountant"].user_id
    assert created["source_type"] == "manual"
    assert created["evaluation_state"] == "not_evaluated"

    with pytest.raises(AccountingError) as failure:
        memory.approve_rule(case.actors["company_admin"], created["id"], db=case.db)
    assert failure.value.status == 403
    assert "不能批准自己提议" in failure.value.detail

    approved = memory.approve_rule(case.manager, created["id"], db=case.db, now=NOW)
    assert approved["status"] == "approved" and approved["approved_by"] == "owner"
    assert approved["approved_at"] == NOW

    with pytest.raises(AccountingError) as failure:
        memory.approve_rule(case.manager, created["id"], db=case.db)
    assert failure.value.status == 409
    duplicate = memory.propose_rule(
        case.manager,
        case.company["id"],
        "bank_hint",
        "另一版到账提示",
        {"priority": 30},
        db=case.db,
    )
    with pytest.raises(AccountingError) as failure:
        memory.approve_rule(case.actors["company_admin"], duplicate["id"], db=case.db)
    assert failure.value.status == 409
    assert "已有生效版本" in failure.value.detail

    active = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert [rule["id"] for rule in active["rules"]] == [created["id"]]
    rule = active["rules"][0]
    assert rule["origin"] == "company" and rule["grant"] is None
    assert rule["book_id"] == case.book["id"]
    assert rule["period_from"] == "2026-10" and rule["period_to"] == "2026-10"
    assert rule["owner_id"] == case.actors["accountant"].user_id
    assert rule["approved_by"] == "owner"
    assert rule["version"] == 1
    assert active["conclusion"] == "resolved"

    def _excluded(result, rule_id):
        return next(item for item in result["excluded"] if item["id"] == rule_id)

    wrong_book = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=second_book["id"],
        period="2026-10",
        now=NOW,
    )
    assert wrong_book["rules"] == []
    assert _excluded(wrong_book, created["id"])["reason"] == "book_mismatch"

    wrong_period = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-11",
        now=NOW,
    )
    assert wrong_period["rules"] == []
    assert _excluded(wrong_period, created["id"])["reason"] == "period_mismatch"

    before_effective = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now="2026-09-30T00:00:00+00:00",
    )
    assert before_effective["rules"] == []
    assert _excluded(before_effective, created["id"])["reason"] == "not_effective"

    after_expiry = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now="2027-01-01T00:00:00+00:00",
    )
    assert after_expiry["rules"] == []
    assert _excluded(after_expiry, created["id"])["reason"] == "expired"

    # 未审核版本从未生效，撤销后立即停止命中。
    assert duplicate["status"] == "proposed"
    proposed = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert [item["id"] for item in proposed["excluded"]] == [duplicate["id"]]
    assert proposed["excluded"][0]["reason"] == "rule_not_approved"

    with pytest.raises(AccountingError) as failure:
        memory.retire_rule(case.manager, created["id"], " ", db=case.db)
    assert failure.value.status == 422
    retired = memory.retire_rule(
        case.manager, created["id"], "口径更新，改用新版提示", db=case.db, now=LATER
    )
    assert retired["status"] == "retired"
    assert retired["retired_by"] == "owner"
    assert retired["invalidation_reason"] == "口径更新，改用新版提示"
    with pytest.raises(AccountingError) as failure:
        memory.retire_rule(case.manager, created["id"], "重复撤销", db=case.db)
    assert failure.value.status == 409
    after_retire = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert after_retire["rules"] == []
    assert any(
        item["id"] == created["id"] and item["reason"] == "rule_retired"
        for item in after_retire["excluded"]
    )
    assert any(
        "口径更新" in item["detail"] for item in after_retire["excluded"]
    )

    actions = [row["action"] for row in _audit_actions(case, created["id"])]
    assert "assistant.rule.approve" in actions
    assert "assistant.rule.retire" in actions
    assert "assistant.rule.propose" in actions


def test_rule_validation_rejects_bad_scope_period_owner_and_money(business):
    case = business
    with pytest.raises(AccountingError) as failure:
        memory.propose_rule(
            case.manager,
            case.company["id"],
            "bad_scope",
            "集团政策不能绑定账套",
            {"priority": 5},
            db=case.db,
            scope_type="group",
            book_id=case.book["id"],
        )
    assert failure.value.status == 422
    with pytest.raises(AccountingError) as failure:
        memory.propose_rule(
            case.manager,
            case.company["id"],
            "bad_period",
            "非法期间",
            {"priority": 5},
            db=case.db,
            period_from="2026-13",
        )
    assert failure.value.status == 422
    with pytest.raises(AccountingError) as failure:
        memory.propose_rule(
            case.manager,
            case.company["id"],
            "bad_window",
            "生效晚于过期",
            {"priority": 5},
            db=case.db,
            effective_from="2026-12-01T00:00:00+00:00",
            expires_at="2026-10-01T00:00:00+00:00",
        )
    assert failure.value.status == 422
    with pytest.raises(AccountingError) as failure:
        memory.propose_rule(
            case.manager,
            case.company["id"],
            "bad_owner",
            "责任人不存在",
            {"priority": 5},
            db=case.db,
            owner_id="ghost",
        )
    assert failure.value.status == 422
    with pytest.raises(AccountingError) as failure:
        memory.propose_rule(
            case.manager,
            case.company["id"],
            "bad_book",
            "跨企业账套",
            {"priority": 5},
            db=case.db,
            book_id=case.other_book["id"],
        )
    assert failure.value.status == 422
    with pytest.raises(AccountingError) as failure:
        memory.propose_rule(
            case.manager,
            case.company["id"],
            "bad_money",
            "带金额阈值",
            {"priority": 5, "threshold_cents": 100},
            db=case.db,
        )
    assert failure.value.status == 422
    with pytest.raises(AccountingError) as failure:
        memory.propose_rule(
            case.actors["employee"],
            case.company["id"],
            "staff_rule",
            "普通员工不能立规则",
            {"priority": 5},
            db=case.db,
        )
    assert failure.value.status == 403
    with pytest.raises(AccountingError) as failure:
        memory.retire_rule(case.manager, "missing", "撤销不存在的规则", db=case.db)
    assert failure.value.status == 404


def test_governance_overview_boundaries_personal_preference_and_isolation(business):
    case = business
    memory.set_preference(
        case.manager, case.company["id"], "queue_order", "due_first", db=case.db
    )
    rule = _approved_rule(
        case,
        "close_hint",
        title="结账先核对缺件",
        payload={"priority": 5},
        book_id=case.book["id"],
        period_from="2026-10",
        period_to="2026-10",
    )
    retired = _approved_rule(
        case,
        "old_hint",
        title="已经撤销的提示",
        payload={"priority": 6},
        book_id=case.book["id"],
    )
    memory.retire_rule(case.manager, retired["id"], "撤销测试", db=case.db, now=LATER)

    before_preference = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    memory.set_preference(
        case.manager, case.company["id"], "panel_density", "compact", db=case.db
    )
    after_preference = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert [item["id"] for item in after_preference["rules"]] == [
        item["id"] for item in before_preference["rules"]
    ]
    assert after_preference["rules"][0]["payload"] == before_preference["rules"][0]["payload"]

    overview = memory.governance_overview(
        case.manager,
        case.company["id"],
        db=case.db,
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert overview["schema"] == "opt12-memory-governance-v1"
    assert overview["can_manage"] is True
    assert overview["scope"] if "scope" in overview else overview["resolution"]["scope"]
    assert set(overview["categories"]) == {
        "task_context",
        "personal_preferences",
        "company_rules",
        "group_policies",
        "historical_cases",
    }
    task_context = overview["categories"]["task_context"]
    assert task_context["is_persistent"] is False
    assert task_context["is_fact"] is False
    assert task_context["items"] == []
    assert "不写入长期记忆" in task_context["boundary"]
    pref = overview["categories"]["personal_preferences"]
    assert pref["display_only"] is True
    assert pref["affects_amounts"] is False
    assert pref["affects_permissions"] is False
    assert pref["is_fact"] is False
    assert {item["key"] for item in pref["items"]} == {"queue_order", "panel_density"}
    rules = overview["categories"]["company_rules"]
    by_id = {item["id"]: item for item in rules["items"]}
    assert by_id[rule["id"]]["resolution_state"] == "active"
    assert by_id[rule["id"]]["lifecycle"]["book_id"] == case.book["id"]
    assert by_id[rule["id"]]["lifecycle"]["period_from"] == "2026-10"
    assert by_id[rule["id"]]["lifecycle"]["owner_id"] == case.actors["company_admin"].user_id
    assert by_id[rule["id"]]["lifecycle"]["approved_by"] == "owner"
    assert by_id[retired["id"]]["resolution_state"] == "rule_retired"
    assert by_id[retired["id"]]["lifecycle"]["retired_by"] == "owner"
    assert by_id[retired["id"]]["lifecycle"]["invalidation_reason"] == "撤销测试"
    assert rules["requires_human_review"] is True and rules["is_fact"] is False
    group = overview["categories"]["group_policies"]
    assert group["outbound"] == [] and group["inbound"] == []
    history = overview["categories"]["historical_cases"]
    assert history["advisory_only"] is True
    assert history["is_fact"] is False
    assert history["requires_human_review"] is True
    assert history["total"] == 0
    assert len(overview["boundaries"]) == 3
    assert overview["resolution"]["counts"]["rules"] == 1

    # 其他人看不到管理者的个人偏好；可管理但非管理者视图只读；无企业权限不泄露。
    other_view = memory.governance_overview(
        case.actors["company_admin"],
        case.company["id"],
        db=case.db,
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert other_view["categories"]["personal_preferences"]["items"] == []
    assert other_view["can_manage"] is True
    employee_view = memory.governance_overview(
        case.actors["employee"],
        case.company["id"],
        db=case.db,
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert employee_view["can_manage"] is False
    assert employee_view["categories"]["personal_preferences"]["items"] == []
    outsider_identity = SimpleNamespace(
        user_id="outsider", display_name="outsider", email="outsider@example.test"
    )
    case.directory.register_identity(outsider_identity)
    outsider = Actor("outsider", case.manager.firm_id)
    with pytest.raises(AccountingError) as failure:
        memory.governance_overview(
            outsider,
            case.company["id"],
            db=case.db,
        )
    assert failure.value.status == 404


def test_group_policy_grant_conflict_and_revocation_never_leak(business):
    case = business
    other_actor = _other_user(case)
    policy = memory.propose_rule(
        case.actors["company_admin"],
        case.company["id"],
        "shared_hint",
        "集团统一到账核对口径",
        {"priority": 30, "note": "集团口径"},
        db=case.db,
        scope_type="group",
        now=NOW,
    )
    assert policy["scope_type"] == "group"
    assert policy["source_type"] == "group_policy"
    memory.approve_rule(case.manager, policy["id"], db=case.db, now=NOW)

    # 未授权前，被授权企业看不到集团政策内容。
    before = _resolve(
        case,
        other_actor,
        case.other["id"],
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    assert before["rules"] == [] and before["conflicts"] == []
    other_overview = memory.governance_overview(
        other_actor,
        case.other["id"],
        db=case.db,
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    assert other_overview["categories"]["group_policies"]["inbound"] == []
    assert "集团统一到账核对口径" not in json.dumps(other_overview, ensure_ascii=False)
    assert "shared_hint" not in json.dumps(other_overview, ensure_ascii=False)

    with pytest.raises(AccountingError) as failure:
        memory.grant_group_policy(
            case.manager,
            policy["id"],
            case.company["id"],
            db=case.db,
            now=NOW,
        )
    assert failure.value.status == 422
    grant = memory.grant_group_policy(
        case.manager,
        policy["id"],
        case.other["id"],
        db=case.db,
        expires_at="2026-12-01T00:00:00+00:00",
        now=NOW,
    )
    assert grant["status"] == "active"
    assert grant["grantor_company_id"] == case.company["id"]
    assert grant["grantee_company_id"] == case.other["id"]
    with pytest.raises(AccountingError) as failure:
        memory.grant_group_policy(
            case.manager, policy["id"], case.other["id"], db=case.db, now=NOW
        )
    assert failure.value.status == 409
    with pytest.raises(AccountingError) as failure:
        memory.grant_group_policy(
            case.manager,
            policy["id"],
            case.other["id"],
            db=case.db,
            expires_at="2026-01-01T00:00:00+00:00",
            now=NOW,
        )
    assert failure.value.status == 422

    granted = _resolve(
        case,
        other_actor,
        case.other["id"],
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    assert [rule["id"] for rule in granted["rules"]] == [policy["id"]]
    granted_rule = granted["rules"][0]
    assert granted_rule["origin"] == "group_grant"
    assert granted_rule["grant"]["id"] == grant["id"]
    assert granted_rule["grant"]["grantee_company_id"] == case.other["id"]
    assert granted_rule["payload"] == {"note": "集团口径", "priority": 30}
    inbound_view = memory.governance_overview(
        other_actor,
        case.other["id"],
        db=case.db,
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    inbound = inbound_view["categories"]["group_policies"]["inbound"][0]
    assert inbound["grant_id"] == grant["id"]
    assert inbound["policy"]["rule_key"] == "shared_hint"
    assert inbound["payload"] == {"note": "集团口径", "priority": 30}
    assert inbound["is_active"] is True
    outbound_view = memory.governance_overview(
        case.manager,
        case.company["id"],
        db=case.db,
        now=NOW,
    )
    outbound = outbound_view["categories"]["group_policies"]["outbound"][0]
    assert outbound["grant_id"] == grant["id"]
    assert outbound["resolution_state"] == "active"

    # 被授权企业自己的同名规则与集团政策定义不同 -> 冲突：不投票、不自动择优。
    # 以 B 企业管理员身份提议并批准本企业规则。
    b_admin_identity = SimpleNamespace(
        user_id="b_admin", display_name="b_admin", email="b_admin@example.test"
    )
    case.directory.register_identity(b_admin_identity)
    case.directory.grant_firm_member(
        case.manager,
        FirmMemberGrant(email=b_admin_identity.email, role="reviewer"),
    )
    case.directory.grant_company_member(
        case.manager,
        case.other["id"],
        CompanyMemberGrant(email=b_admin_identity.email, role="admin"),
    )
    b_admin = Actor("b_admin", case.manager.firm_id)
    own_b = memory.propose_rule(
        b_admin,
        case.other["id"],
        "shared_hint",
        "本企业到账口径",
        {"priority": 10, "note": "本企业口径"},
        db=case.db,
        book_id=case.other_book["id"],
        period_from="2026-10",
        period_to="2026-10",
        now=NOW,
    )
    memory.approve_rule(case.manager, own_b["id"], db=case.db, now=NOW)
    conflict = _resolve(
        case,
        other_actor,
        case.other["id"],
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    assert conflict["rules"] == []
    assert conflict["conclusion"] == "conflict"
    assert len(conflict["conflicts"]) == 1
    group_conflict = conflict["conflicts"][0]
    assert group_conflict["rule_key"] == "shared_hint"
    assert {item["id"] for item in group_conflict["candidates"]} == {
        policy["id"],
        own_b["id"],
    }
    assert {
        item["id"]: item["reason"] for item in conflict["excluded"]
    } == {policy["id"]: "conflict", own_b["id"]: "conflict"}

    # 冲突进入调查回答：不采用任何一条并写明未检查/冲突。
    store = answer_store.AnswerStore(case.db)
    payload = {
        "kind": "why_not_delivered",
        "book_id": case.other_book["id"],
        "period": "2026-10",
        "now": NOW,
    }
    answer = store.preview(other_actor, payload)
    assert "规则冲突" in section_text(answer, "conclusion")
    assert "规则冲突未自动采用" in section_text(answer, "conclusion")
    evidence_text = section_text(answer, "evidence")
    assert "企业规则（已批准生效）" not in evidence_text
    assert "集团政策（已授权生效）" not in evidence_text
    assert "规则冲突（shared_hint）" in section_text(answer, "unchecked")
    assert all(item["object_type"] != "rule" for item in answer["dependencies"])

    conflict_view = memory.governance_overview(
        other_actor,
        case.other["id"],
        db=case.db,
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    inbound_conflict = conflict_view["categories"]["group_policies"]["inbound"][0]
    assert inbound_conflict["resolution_state"] == "conflict"
    assert inbound_conflict["payload"] is None
    assert inbound_conflict["is_active"] is False

    # 撤销 B 自身规则后集团政策恢复生效；再撤销集团授权立即停止命中并留痕。
    memory.retire_rule(case.manager, own_b["id"], "B 规则停用", db=case.db, now=LATER)
    restored = _resolve(
        case,
        other_actor,
        case.other["id"],
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    assert [rule["id"] for rule in restored["rules"]] == [policy["id"]]
    assert restored["rules"][0]["origin"] == "group_grant"

    with pytest.raises(AccountingError) as failure:
        memory.revoke_group_policy(case.manager, grant["id"], " ", db=case.db)
    assert failure.value.status == 422
    revoked = memory.revoke_group_policy(
        case.manager, grant["id"], "集团口径调整", db=case.db, now=LATER
    )
    assert revoked["status"] == "revoked"
    assert revoked["revoked_by"] == "owner"
    assert revoked["revocation_reason"] == "集团口径调整"
    with pytest.raises(AccountingError) as failure:
        memory.revoke_group_policy(case.manager, grant["id"], "重复撤销", db=case.db)
    assert failure.value.status == 409
    after_revoke = _resolve(
        case,
        other_actor,
        case.other["id"],
        book_id=case.other_book["id"],
        period="2026-10",
        now=LATER,
    )
    assert after_revoke["rules"] == []
    assert any(
        item["id"] == policy["id"] and item["reason"] == "grant_revoked"
        for item in after_revoke["excluded"]
    )
    revoked_view = memory.governance_overview(
        other_actor,
        case.other["id"],
        db=case.db,
        book_id=case.other_book["id"],
        period="2026-10",
        now=LATER,
    )
    revoked_inbound = revoked_view["categories"]["group_policies"]["inbound"][0]
    assert revoked_inbound["status"] == "revoked"
    assert revoked_inbound["resolution_state"] == "revoked"
    assert revoked_inbound["payload"] is None
    assert revoked_inbound["authorization"]["revocation_reason"] == "集团口径调整"
    outbound_after = memory.governance_overview(
        case.manager,
        case.company["id"],
        db=case.db,
        now=LATER,
    )["categories"]["group_policies"]["outbound"][0]
    assert outbound_after["status"] == "revoked"
    assert outbound_after["revocation_reason"] == "集团口径调整"
    assert outbound_after["resolution_state"] == "revoked"
    assert "集团口径调整" in json.dumps(
        _audit_actions(case, grant["id"]), ensure_ascii=False
    )
    assert "assistant.group_policy.grant" in [
        row["action"] for row in _audit_actions(case, grant["id"])
    ]
    assert "assistant.group_policy.revoke" in [
        row["action"] for row in _audit_actions(case, grant["id"])
    ]

    # 授权记录不可删除、身份字段不可改、撤销后不可改。
    with pytest.raises(Exception) as failure:
        with case.db.transaction(write=True, actor=case.manager) as conn:
            conn.execute(
                "DELETE FROM assistant_group_policy_grants WHERE id=?", (grant["id"],)
            )
    assert "不可删除" in str(failure.value)
    with pytest.raises(Exception) as failure:
        with case.db.transaction(write=True, actor=case.manager) as conn:
            conn.execute(
                "UPDATE assistant_group_policy_grants SET grantee_company_id=? WHERE id=?",
                (case.other["id"], grant["id"]),
            )
    assert "不可修改" in str(failure.value)
    with pytest.raises(Exception) as failure:
        with case.db.transaction(write=True, actor=case.manager) as conn:
            conn.execute(
                "UPDATE assistant_group_policy_grants SET revocation_reason='改写' WHERE id=?",
                (grant["id"],),
            )
    assert "已撤销" in str(failure.value)

    # 授权到期后同样停止命中并保留过期状态。
    expired_grant = memory.grant_group_policy(
        case.manager,
        policy["id"],
        case.other["id"],
        db=case.db,
        expires_at="2026-12-01T00:00:00+00:00",
        now=LATER,
    )
    assert expired_grant["status"] == "active"
    expired = _resolve(
        case,
        other_actor,
        case.other["id"],
        book_id=case.other_book["id"],
        period="2026-10",
        now="2026-12-02T00:00:00+00:00",
    )
    assert expired["rules"] == []
    assert any(
        item["id"] == policy["id"] and item["reason"] == "grant_expired"
        for item in expired["excluded"]
    )
    expired_view = memory.governance_overview(
        other_actor,
        case.other["id"],
        db=case.db,
        book_id=case.other_book["id"],
        period="2026-10",
        now="2026-12-02T00:00:00+00:00",
    )
    statuses = [
        item["status"] for item in expired_view["categories"]["group_policies"]["inbound"]
    ]
    assert "expired" in statuses


def test_answer_cites_rule_then_retires_expires_and_revokes_permission(business):
    case = business
    rule = _approved_rule(
        case,
        "cite_rule",
        title="结账前先核对缺件",
        payload={"priority": 5},
        book_id=case.book["id"],
        period_from="2026-10",
        period_to="2026-10",
        expires_at="2026-12-31T00:00:00+00:00",
    )
    store = answer_store.AnswerStore(case.db)
    payload = {
        "kind": "why_not_delivered",
        "book_id": case.book["id"],
        "period": "2026-10",
        "now": NOW,
    }
    answer = store.preview(case.manager, payload)
    evidence_text = section_text(answer, "evidence")
    assert "企业规则（已批准生效）结账前先核对缺件" in evidence_text
    assert "规则冲突" not in section_text(answer, "unchecked")
    dependencies = [
        item for item in answer["dependencies"] if item["object_type"] == "rule"
    ]
    assert dependencies == [
        {"object_type": "rule", "object_id": rule["id"], "version": "1"}
    ]

    created = store.investigate(case.manager, payload, now=NOW)
    assert created["visible"] is True and created["reused"] is False
    # 生成与回看使用同一业务时点，不能让运行测试当天决定规则是否仍有效。
    fresh = store.read(case.manager, created["answer_id"], now=NOW)
    assert fresh["visible"] is True and fresh["verification"] == "fresh"
    assert fresh["invalid_reason"] == ""
    assert fresh["answer"]["sections"]

    # 规则撤销后，持久化回答立即失效并隐藏旧结论。
    memory.retire_rule(
        case.manager, rule["id"], "月结口径调整", db=case.db, now=LATER
    )
    stale = store.read(case.manager, created["answer_id"], now=LATER)
    assert stale["visible"] is False and stale["verification"] == "stale"
    assert "依据已变化" in stale["invalid_reason"]
    assert "企业规则" in stale["invalid_reason"]
    assert "规则已撤销或失效" in stale["invalid_reason"]
    assert "月结口径调整" in stale["invalid_reason"]
    assert stale["answer"]["withheld"] is True
    assert stale["answer"]["sections"] == []
    assert "隐藏" in stale["answer"]["text"]
    assert stale["reinvestigate"] is True
    with case.db.transaction(actor=case.manager) as conn:
        row = conn.execute(
            "SELECT status,invalid_reason FROM assistant_answers WHERE id=?",
            (created["answer_id"],),
        ).fetchone()
    assert row["status"] == "invalid" and "依据已变化" in row["invalid_reason"]
    second = store.read(case.manager, created["answer_id"], now=LATER)
    assert second["visible"] is False

    # 过期规则同样立即失效（不修改数据库，只改变核验时间）。
    expiring = _approved_rule(
        case,
        "expire_rule",
        title="有效期内提示",
        payload={"priority": 8},
        book_id=case.book["id"],
        expires_at="2026-12-01T00:00:00+00:00",
    )
    created_expiring = store.investigate(case.manager, payload, now=NOW)
    assert created_expiring["visible"] is True
    before = store.read(
        case.manager, created_expiring["answer_id"], now="2026-11-30T23:59:59+00:00"
    )
    assert before["visible"] is True and before["verification"] == "fresh"
    at_expiry = store.read(
        case.manager, created_expiring["answer_id"], now="2026-12-01T00:00:00+00:00"
    )
    assert at_expiry["visible"] is False and at_expiry["verification"] == "stale"
    assert "已过期" in at_expiry["invalid_reason"]
    assert at_expiry["answer"]["sections"] == []
    expired = store.read(
        case.manager,
        created_expiring["answer_id"],
        now="2026-12-02T00:00:00+00:00",
    )
    assert expired["visible"] is False and expired["verification"] == "stale"
    assert "已过期" in expired["invalid_reason"]
    assert expiring["id"] in expired["invalid_reason"]

    # 授权被撤销后，原用户连回答是否存在都不再得知。
    reader_identity = SimpleNamespace(
        user_id="reader", display_name="reader", email="reader@example.test"
    )
    case.directory.register_identity(reader_identity)
    case.directory.grant_company_member(
        case.manager,
        case.company["id"],
        CompanyMemberGrant(email=reader_identity.email, role="finance"),
    )
    case.directory.grant_book_member(
        case.manager,
        case.book["id"],
        "reader",
        BookMemberGrant(role="viewer"),
    )
    reader = Actor("reader", case.manager.firm_id)
    memory.retire_rule(case.manager, expiring["id"], "测试结束", db=case.db, now=LATER)
    live = _approved_rule(
        case,
        "live_rule",
        title="仍然生效的规则",
        payload={"priority": 9},
        book_id=case.book["id"],
    )
    created_by_reader = store.investigate(case.manager, payload, now=NOW)
    assert created_by_reader["visible"] is True
    readable = store.read(reader, created_by_reader["answer_id"], now=LATER)
    assert readable["visible"] is True
    case.directory.revoke_book_member(case.manager, case.book["id"], "reader")
    with pytest.raises(AccountingError) as failure:
        store.read(reader, created_by_reader["answer_id"], now=LATER)
    assert failure.value.status in (403, 404)
    assert "无权" in failure.value.detail
    assert "结论" not in failure.value.detail
    assert live["id"] in [
        item["object_id"]
        for item in created_by_reader["answer"]["dependencies"]
        if item["object_type"] == "rule"
    ]


def test_group_grant_citation_invalidates_answer_after_revoke(business):
    case = business
    other_actor = _other_user(case)
    policy = memory.propose_rule(
        case.actors["company_admin"],
        case.company["id"],
        "group_cite",
        "集团统一核对提示",
        {"priority": 12, "note": "集团统一"},
        db=case.db,
        scope_type="group",
        now=NOW,
    )
    memory.approve_rule(case.manager, policy["id"], db=case.db, now=NOW)
    grant = memory.grant_group_policy(
        case.manager,
        policy["id"],
        case.other["id"],
        db=case.db,
        expires_at="2026-12-31T00:00:00+00:00",
        now=NOW,
    )
    store = answer_store.AnswerStore(case.db)
    payload = {
        "kind": "why_not_delivered",
        "book_id": case.other_book["id"],
        "period": "2026-10",
        "now": NOW,
    }
    preview = store.preview(other_actor, payload)
    assert "集团政策（已授权生效）集团统一核对提示" in section_text(
        preview, "evidence"
    )
    assert [
        item for item in preview["dependencies"] if item["object_type"] == "rule"
    ] == [{"object_type": "rule", "object_id": policy["id"], "version": "1"}]
    created = store.investigate(other_actor, payload, now=NOW)
    assert created["visible"] is True
    assert store.read(other_actor, created["answer_id"], now=NOW)["visible"] is True

    memory.revoke_group_policy(
        case.manager, grant["id"], "授权到期前提前撤回", db=case.db, now=LATER
    )
    stale = store.read(other_actor, created["answer_id"], now=LATER)
    assert stale["visible"] is False and stale["verification"] == "stale"
    assert "集团政策授权已撤销" in stale["invalid_reason"]
    assert "集团统一核对提示" not in json.dumps(
        stale["answer"], ensure_ascii=False
    )


def test_correction_candidate_is_generated_evaluated_and_requires_two_person_approval(business):
    case = business
    learning = LearningService(case.db)
    sample = bank_sample(case.ledger, learning, case.book["id"], case.manager)
    assert sample["reviewed_by"]
    assert sample["company_id"] == case.company["id"]
    result = memory.propose_rule_from_correction(
        case.actors["company_admin"], sample["id"], db=case.db, now=NOW
    )
    assert result["applied"] is False
    assert result["requires_human_approval"] is True
    assert result["sample_id"] == sample["id"]
    proposal = result["proposal"]
    assert proposal["status"] == "proposed"
    assert proposal["scope_type"] == "company"
    assert proposal["source_type"] == "correction"
    assert proposal["source_ref"] == f"learning_sample:{sample['id']}"
    assert proposal["book_id"] == case.book["id"]
    assert proposal["period_from"] == sample["period"]
    assert proposal["period_to"] == sample["period"]
    evaluation = result["evaluation"]
    assert proposal["evaluation_state"] == "passed", evaluation
    assert evaluation["passed"] is True
    assert evaluation["evaluator"] == "offline_deterministic_v1"
    assert "不代表真实模型准确率" in evaluation["disclaimer"]
    assert "不自动批准" in evaluation["disclaimer"]
    assert any(
        check["code"] == "source_verified" and check["status"] == "passed"
        for check in evaluation["checks"]
    )

    # 生成候选与离线评测都不会让规则生效，必须由另一人批准。
    before = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period=sample["period"],
        now=NOW,
    )
    assert all(rule["id"] != proposal["id"] for rule in before["rules"])
    with pytest.raises(AccountingError) as failure:
        memory.approve_rule(case.actors["company_admin"], proposal["id"], db=case.db)
    assert failure.value.status == 403
    approved = memory.approve_rule(case.manager, proposal["id"], db=case.db, now=NOW)
    assert approved["status"] == "approved"
    after = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period=sample["period"],
        now=NOW,
    )
    assert proposal["id"] in [rule["id"] for rule in after["rules"]]
    history = memory.governance_overview(
        case.manager,
        case.company["id"],
        db=case.db,
        book_id=case.book["id"],
        period=sample["period"],
        now=NOW,
    )["categories"]["historical_cases"]
    assert history["total"] >= 1
    assert any(item["id"] == sample["id"] for item in history["items"])
    assert history["items"][0]["advisory_only"] is True
    assert history["items"][0]["is_fact"] is False
    assert history["items"][0]["requires_human_review"] is True

    with pytest.raises(AccountingError) as failure:
        memory.propose_rule_from_correction(
            case.actors["company_admin"], "missing-sample", db=case.db
        )
    assert failure.value.status == 404


def test_failed_offline_evaluation_blocks_approval_and_exposes_no_fake_accuracy(business):
    case = business
    candidate = memory.propose_rule(
        case.actors["company_admin"],
        case.company["id"],
        "corr_bad",
        "没有真实案例依据的修正候选",
        {"priority": 5},
        db=case.db,
        source_type="correction",
        source_ref="learning_sample:missing",
        now=NOW,
    )
    evaluated = memory.evaluate_rule_candidate_offline(
        case.actors["company_admin"], candidate["id"], db=case.db, now=NOW
    )
    assert evaluated["evaluation_state"] == "failed"
    evaluation = evaluated["evaluation"]
    assert evaluation["passed"] is False
    failed = {
        item["code"]
        for item in evaluation["checks"]
        if item["status"] == "failed"
    }
    assert "source_verified" in failed
    assert "metrics" in evaluation
    assert evaluation["evaluator"] == "offline_deterministic_v1"
    assert "不代表真实模型准确率" in evaluation["disclaimer"]
    assert "accuracy" not in evaluation
    with pytest.raises(AccountingError) as failure:
        memory.approve_rule(case.manager, candidate["id"], db=case.db)
    assert failure.value.status == 409
    assert "未通过" in failure.value.detail
    resolved = _resolve(
        case,
        case.manager,
        case.company["id"],
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert resolved["rules"] == []
    assert any(
        item["id"] == candidate["id"] and item["reason"] == "rule_not_approved"
        for item in resolved["excluded"]
    )

    manual = memory.propose_rule(
        case.manager,
        case.company["id"],
        "manual_pending",
        "未评测的人工规则",
        {"priority": 6},
        db=case.db,
        now=NOW,
    )
    approved_manual = memory.approve_rule(
        case.actors["company_admin"], manual["id"], db=case.db, now=NOW
    )
    assert approved_manual["status"] == "approved"


def test_answer_permission_and_cross_company_isolation_for_reads(business):
    case = business
    other_actor = _other_user(case)
    _approved_rule(
        case,
        "local_hint",
        title="本企业提示",
        payload={"priority": 5},
        book_id=case.book["id"],
    )
    store = answer_store.AnswerStore(case.db)
    payload = {
        "kind": "why_not_delivered",
        "book_id": case.book["id"],
        "period": "2026-10",
        "now": NOW,
    }
    created = store.investigate(case.manager, payload)
    assert created["visible"] is True
    with pytest.raises(AccountingError) as failure:
        store.read(other_actor, created["answer_id"])
    assert failure.value.status in (403, 404)
    assert "无权" in failure.value.detail
    with pytest.raises(AccountingError) as failure:
        store.preview(other_actor, payload)
    assert failure.value.status in (403, 404)
    with pytest.raises(AccountingError) as failure:
        _resolve(
            case,
            other_actor,
            case.company["id"],
            book_id=case.book["id"],
        )
    assert failure.value.status == 404
    with pytest.raises(AccountingError) as failure:
        memory.governance_overview(
            other_actor,
            case.company["id"],
            db=case.db,
        )
    assert failure.value.status == 404
    # 另一企业的列表与规则解析不包含本企业规则。
    other_rules = _resolve(
        case,
        other_actor,
        case.other["id"],
        book_id=case.other_book["id"],
        period="2026-10",
        now=NOW,
    )
    assert other_rules["rules"] == []
    assert all(
        item["company_id"] == case.other["id"]
        for item in other_rules["excluded"]
    )
