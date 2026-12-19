"""A single, company-scoped read model for existing immutable histories."""

import json

import pytest

from app.accounting.admin_models import AdminCompanyUpdate
from app.accounting.admin_service import AdminService
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.duty_roles import DutyRoleService
from app.accounting.models import CompanyCreate, FirmCreate, CompanyMemberGrant, DepartmentCreate
from app.fsc.caliber import CaliberRuleWrite, FscCaliberService
from test_admin_workspace import company_admin
from test_directory import case, grant  # noqa: F401


def verify_scope(case, cid, company_actor, outsider):
    admin = AdminService(case.db)
    actor = case.actor
    other = DirectoryService(case.db).create_company(actor, CompanyCreate(name="另一客户"))["id"]
    admin.update_company(
        actor, cid, AdminCompanyUpdate(name="核对后名称", expected_version=1, reason="执照更名")
    )
    with case.db.transaction(actor=actor, write=True) as conn:
        for company in (cid, other):
            DirectoryService._audit(
                conn,
                actor,
                "admin.source.update",
                company,
                {
                    "company_id": company,
                    "source": "bank",
                    "reason": "调整获取方式",
                    "before": {"mode": "file", "version": 1},
                    "after": {"mode": "interface", "version": 2, "template_version": 5},
                },
            )
        DirectoryService._audit(
            conn,
            actor,
            "admin.ai.policy",
            cid,
            {
                "company_id": cid,
                "reason": "核对月度上限",
                "monthly_limit": "817.50",
                "quota_enabled": True,
            },
        )
    row = admin.audit(company_actor, action="company.update")["events"][0]
    assert row["company_name"] == "核对后名称"
    assert row["details"]["after"]["name"] == "核对后名称"
    assert row["firm_id"] == actor.firm_id and row["user_id"] == actor.user_id
    assert "817.50" not in str(admin.audit(company_actor, action="category.ai"))
    assert "817.50" in str(admin.audit(actor, action="category.ai"))
    assert admin.audit(actor, action="category.source")["total"] == 2
    assert admin.audit(actor, company_id=other, action="category.source")["total"] == 1
    subset = admin.audit(company_actor, action="category.source")
    assert subset["total"] == 1 and subset["events"][0]["company_id"] == cid
    assert subset["events"][0]["details"]["after"]["mode"] == "interface"
    assert subset["events"][0]["details"]["after"]["template_version"] == 5
    assert admin.audit(outsider, action="category.source")["total"] == 0
    for who, target in ((outsider, cid), (company_actor, other)):
        with pytest.raises(AccountingError) as denied:
            admin.audit(who, company_id=target, action="category.source")
        assert denied.value.status in (403, 404)


def test_category_counts_and_cross_firm_denials(case):
    owner = case.user("other-owner")
    other = case.directory.create_firm(owner.user_id, FirmCreate(name="其他中心"))
    verify_scope(case, case.company["id"], company_admin(case), Actor(owner.user_id, other["id"]))


def verify_redaction(case, cid):
    actor, service = case.actor, AdminService(case.db)
    data = {
        "company_id": cid,
        "reason": "核对 13812345678 与 913300001234567890，test@example.test 税号 ABC33",
        "before": {
            "name": "原名称",
            "tax_id": "ABC33",
            "email": "private@example.test",
            "mobile": "13812345678",
        },
        "after": {"name": "新名称", "nested": {"access_token": "secret-value"}},
        "activation_digest": "digest-value",
        "unexpected": ["opaque-string"],
    }
    with case.db.transaction(actor=actor, write=True) as conn:
        DirectoryService._audit(conn, actor, "company.update", cid, data)
    result = service.audit(actor, action="company.update", company_id=cid)
    row = result["events"][0]
    assert row["details"]["before"]["name"] == "原名称"
    assert row["details"]["after"]["name"] == "新名称"
    assert "核对" in row["details"]["reason"]
    for sensitive in (
        "@example.test",
        "digest-value",
        "secret-value",
        "opaque-string",
        "ABC33",
        "13812345678",
        "913300001234567890",
    ):
        assert sensitive not in str(result)
    with case.db.transaction(actor=actor) as conn:
        raw = conn.execute("SELECT details FROM audit_events WHERE id=?", (row["id"],)).fetchone()[
            0
        ]
        assert json.loads(raw) == data


def test_historical_details_are_filtered_without_updates(case):
    verify_redaction(case, case.company["id"])


def verify_rules(case, cid):
    service = FscCaliberService(case.db)
    for i in range(2):
        service.create_draft(
            case.actor,
            cid,
            CaliberRuleWrite(
                subject="费用报销",
                period_from="2026-01",
                period_to="2026-12",
                authority_source="费用制度",
                authority_ref="禁止回显的资料" + str(i),
                unique_business_key=["单号"],
                preparer_role="经办",
                reviewer_role="复核",
                approval_boundary="主管确认",
            ),
        )
    admin = AdminService(case.db)
    pages = [
        admin.audit(case.actor, company_id=cid, action="category.rules", offset=i, limit=1)
        for i in range(2)
    ]
    assert all(page["total"] == 2 for page in pages)
    events = [page["events"][0] for page in pages]
    assert {row["details"]["version"] for row in events} == {1, 2}
    assert all(
        row["action"] == "fsc.caliber.created" and row["company_id"] == cid for row in events
    )
    assert "禁止回显" not in str(events) and "fingerprint" not in str(events)
    assert admin.audit(case.actor, action="fsc.caliber.created")["total"] == 2
    other = DirectoryService(case.db).create_company(case.actor, CompanyCreate(name="不同客户"))[
        "id"
    ]
    assert admin.audit(case.actor, company_id=other, action="category.rules")["total"] == 0


def test_rule_history_has_separate_stable_pages(case):
    verify_rules(case, case.company["id"])


def verify_duty(case, cid, book, member, company_actor):
    service = DutyRoleService(case.db)
    service.grant(
        case.actor, book, member.user_id, role="accounting_operator", reason="安排本期核算经办人员"
    )
    admin = AdminService(case.db)
    events = admin.audit(case.actor, company_id=cid, action="category.roles")["events"]
    duty = next(event for event in events if event["action"] == "duty_role.grant")
    assert duty["company_id"] == cid and duty["book_name"] and duty["target_name"]
    assert duty["details"]["role"] == "accounting_operator"
    assert admin.audit(company_actor, action="duty_role.grant")["total"] == 0


def test_duties_are_attributed_by_book_and_visible_only_to_centre(case):
    operator = grant(case, case.user("operator"))
    verify_duty(case, case.company["id"], case.book["id"], operator, company_admin(case))


def test_department_changes_resolve_names_only_under_event_company(case):
    cid = case.company["id"]
    dept = case.directory.create_department(case.actor, cid, DepartmentCreate(name="财务一部"))
    member = case.user("staff")
    case.directory.grant_company_member(
        case.actor,
        cid,
        CompanyMemberGrant(email=member.email, role="employee", department_id=dept["id"]),
    )
    history = AdminService(case.db).audit(case.actor, action="company.member.grant")
    after = history["events"][0]["details"]["after"]
    assert after["department_name"] == "财务一部"
    assert "department_id" not in after


def verify_approver(case, cid, member, restricted):
    from app.business.service import BusinessService

    directory = DirectoryService(case.db)
    department = directory.create_department(case.actor, cid, DepartmentCreate(name="核查审批部"))
    other = directory.create_company(case.actor, CompanyCreate(name="另一个单位"))["id"]
    service = BusinessService(case.db)
    audit = AdminService(case.db)
    params = (case.actor, cid, department["id"], member.user_id)
    with pytest.raises(AccountingError):
        service.grant_department_approver(case.actor, other, department["id"], member.user_id)
    for operation in (service.grant_department_approver, service.revoke_department_approver):
        operation(*params)
        operation(*params)
    with case.db.transaction(actor=case.actor) as conn:
        events = conn.execute(
            "SELECT company_id FROM audit_events WHERE firm_id=? AND object_id=? AND action IN ('company.department.approver.grant','company.department.approver.revoke','business.approver.grant','business.approver.revoke')",
            (case.actor.firm_id, member.user_id),
        ).fetchall()
        assert [event["company_id"] for event in events] == [cid, cid]
    for op, key in (("grant", "after"), ("revoke", "before")):
        action = "company.department.approver." + op
        rows = audit.audit(restricted, company_id=cid, action=action)
        assert rows["total"] == 1
        assert rows["events"][0]["details"][key]["department_name"] == "核查审批部"
        assert audit.audit(case.actor, company_id=other, action=action)["total"] == 0


def test_approver_writes_once_and_keeps_company_scope(case):
    staff = case.user("staff")
    cid = case.company["id"]
    case.directory.grant_company_member(
        case.actor, cid, CompanyMemberGrant(email=staff.email, role="employee")
    )
    verify_approver(case, cid, staff, company_admin(case))
