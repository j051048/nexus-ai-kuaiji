"""T29 administration must never round-trip a display mask into company data."""

import json
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.accounting.admin_models import AdminCompanyStatus, AdminCompanyUpdate
from app.accounting.admin_router import build_admin_router
from app.accounting.admin_service import AdminService
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import CompanyCreate, FirmCreate
from app.security.redaction import mask_tax_id
from test_admin_workspace import company_admin
from test_directory import case  # noqa: F401


def change(version=1, **kwargs):
    return AdminCompanyUpdate(
        name="变更后的名称", expected_version=version, reason="营业执照核对", **kwargs
    )


def replace(value):
    return dict(tax_id_action="replace", tax_id=value, confirm_tax_id=True)


def new_tax():
    return "9133" + uuid4().hex[:14].upper()


def check_rename(case):
    admin = AdminService(case.db)
    actor = case.actor
    tax = new_tax()
    directory = DirectoryService(case.db)
    cid = directory.create_company(actor, CompanyCreate(name="测试公司", tax_id=tax))["id"]
    result = admin.update_company(actor, cid, change())
    assert result["tax_id"] == mask_tax_id(tax)
    assert admin.reveal_sensitive(actor, cid)["tax_id"] == tax
    assert tax not in json.dumps(directory.list_companies(actor))
    events = admin.audit(actor, company_id=cid, action="security.sensitive.reveal")
    assert events["total"] == 1
    assert events["events"][0]["user_id"] == actor.user_id
    return cid


def test_rename_keeps_tax_and_reveal_trace(case):
    check_rename(case)


@pytest.mark.parametrize("tax", ["", "913300001234567890", "9133**********7890"])
def test_raw_patch_requires_explicit_action_and_confirmation(tax):
    with pytest.raises(ValidationError):
        change(tax_id=tax)


@pytest.mark.parametrize("tax", ["9133**********7890", "****", "9133＊＊＊7890", "91•••890"])
def test_masks_cannot_enter_through_create_or_replace(tax):
    with pytest.raises(ValidationError):
        CompanyCreate(name="掩码", tax_id=tax)
    with pytest.raises(ValidationError):
        change(**replace(tax))


@pytest.mark.parametrize(
    "invalid",
    [
        {"tax_id_action": "replace", "tax_id": "NEW"},
        {"tax_id_action": "replace", "tax_id": "  ", "confirm_tax_id": True},
        {"tax_id_action": "clear"},
        {"tax_id_action": "clear", "tax_id": "NEW", "confirm_tax_id": True},
        {"tax_id_action": "clear", "confirm_tax_id": "true"},
    ],
)
def test_reject_ambiguous_changes(invalid):
    with pytest.raises(ValidationError):
        change(**invalid)


def check_changes(case, cid, restricted):
    admin = AdminService(case.db)
    tax = new_tax()
    command = change(**replace(tax))
    with pytest.raises(AccountingError) as denied:
        admin.update_company(restricted, cid, command)
    assert denied.value.status == 403
    assert admin.update_company(case.actor, cid, command)["tax_id"] == mask_tax_id(tax)
    with pytest.raises(AccountingError) as stale:
        admin.update_company(case.actor, cid, change(tax_id_action="clear", confirm_tax_id=True))
    assert stale.value.status == 409
    assert admin.reveal_sensitive(case.actor, cid)["tax_id"] == tax
    assert admin.audit(restricted, company_id=cid, action="security.sensitive.reveal")["total"] == 0
    assert "tax_id_needs_review" not in admin.get_company(restricted, cid)["company"]
    assert admin.list_companies(restricted, search=tax[3:11])["total"] == 0
    admin.update_company(restricted, cid, change(2))
    assert admin.reveal_sensitive(case.actor, cid)["tax_id"] == tax
    result = admin.update_company(
        case.actor, cid, change(3, tax_id_action="clear", confirm_tax_id=True)
    )
    assert result["tax_id"] == ""
    assert admin.reveal_sensitive(case.actor, cid)["tax_id"] == ""
    changed = admin.audit(case.actor, company_id=cid, action="company.update")
    assert [e["details"]["tax_id_action"] for e in changed["events"]] == [
        "clear",
        "keep",
        "replace",
    ]


def test_replace_clear_rename_recheck_authority_and_version(case):
    check_changes(case, case.company["id"], company_admin(case))


def check_audit(case):
    admin = AdminService(case.db)
    actor = case.actor
    tax = new_tax()
    cid = DirectoryService(case.db).create_company(
        actor, CompanyCreate(name="审计企业", tax_id=tax)
    )["id"]
    admin.update_company(actor, cid, change())
    admin.change_status(
        actor, cid, AdminCompanyStatus(status="suspended", expected_version=2, reason="暂停")
    )
    with case.db.transaction(actor=actor) as conn:
        rows = conn.execute(
            "SELECT action, details FROM audit_events WHERE company_id=? AND action LIKE ?",
            (cid, "company.%"),
        ).fetchall()
        assert len(rows) >= 3
        for row in rows:
            assert tax not in row["details"], row["action"]
            assert '"tax_id"' not in row["details"], row["action"]
    with case.db.transaction(actor=actor, write=True) as conn:
        DirectoryService._audit(
            conn,
            actor,
            "company.update",
            cid,
            {
                "company_id": cid,
                "tax_id": tax,
                "reason": f"修正税号{tax}",
                "before": {"tax_id": tax},
                "nested": [{"tax_id": tax, "bank_account": "6222000011112222"}],
            },
        )
    result = admin.audit(actor, company_id=cid, action="company.update")
    assert tax not in json.dumps(result)
    assert "6222000011112222" not in json.dumps(result)
    assert result["events"][0]["details"]["before"]["tax_id"] == mask_tax_id(tax)
    with case.db.transaction(actor=actor) as conn:
        original = conn.execute(
            "SELECT details FROM audit_events WHERE id=?", (result["events"][0]["id"],)
        ).fetchone()
        assert tax in original["details"]


def test_minimal_new_audit_and_read_time_redaction(case):
    check_audit(case)


def check_legacy(case, cid, restricted, outsider):
    admin = AdminService(case.db)
    masked = mask_tax_id(new_tax())
    with case.db.transaction(actor=case.actor, write=True) as conn:
        conn.execute("UPDATE companies SET tax_id=?,version=version+1 WHERE id=?", (masked, cid))
    for _ in range(2):
        listing = admin.list_companies(case.actor, tax_id_issue=True)
        assert listing["total"] == 1 and listing["companies"][0]["id"] == cid
        assert listing["companies"][0]["tax_id_needs_review"] is True
    assert admin.list_companies(outsider, tax_id_issue=True)["total"] == 0
    with pytest.raises(AccountingError) as denied:
        admin.list_companies(restricted, tax_id_issue=True)
    assert denied.value.status == 403
    with case.db.transaction(actor=case.actor) as conn:
        row = conn.execute("SELECT tax_id,version FROM companies WHERE id=?", (cid,)).fetchone()
        assert row["tax_id"] == masked and row["version"] == 2
    admin.update_company(case.actor, cid, change(2, **replace(new_tax())))
    assert admin.list_companies(case.actor, tax_id_issue=True)["total"] == 0


def test_legacy_mask_screen_is_read_only_and_scoped(case):
    other = case.user("other-owner")
    firm = case.directory.create_firm(other.user_id, FirmCreate(name="其他事务所"))
    check_legacy(case, case.company["id"], company_admin(case), Actor(other.user_id, firm["id"]))


def test_http_tax_visibility_and_audit(case):
    app = FastAPI()
    app.state.admin = AdminService(case.db)
    app.include_router(build_admin_router(lambda: case.actor))

    @app.exception_handler(AccountingError)
    async def error_handler(_request, error):
        return JSONResponse({"detail": error.detail}, status_code=error.status)

    with TestClient(app) as client:
        path = f"/api/admin/companies/{case.company['id']}"
        body = dict(name="服务企业", reason="核对原件", expected_version=1)
        assert client.get("/api/admin/companies?tax_id_issue=true").json()["total"] == 0
        assert client.patch(path, json={**body, "tax_id": "****"}).status_code == 422
        tax = new_tax()
        response = client.patch(path, json={**body, **replace(tax)})
        assert response.status_code == 200 and tax not in response.text
        response = client.get(path + "/sensitive")
        assert response.json()["tax_id"] == tax
        assert "no-store" in response.headers["cache-control"]
        audit = client.get("/api/admin/audit?action=security.sensitive.reveal")
        assert audit.json()["total"] == 1 and tax not in audit.text


def check_trace(case, cid, company_actor, outsider):
    from app.workflow import engine
    from app.workflow.models import DefinitionWrite
    from app.workflow.service import WorkflowService

    admin = AdminService(case.db)
    actor = case.actor
    directory = DirectoryService(case.db)
    other = directory.create_company(actor, CompanyCreate(name="同中心乙公司"))["id"]
    template = engine.builtin_template("expense_reimbursement")
    service = WorkflowService(case.db)

    def publish():
        return service.create_version(
            actor,
            DefinitionWrite(
                company_id=cid,
                process_kind="expense_reimbursement",
                nodes=template["nodes"],
                routing=template["routing"],
                note="",
                publish=True,
            ),
        )

    first = publish()
    publish()
    service.rollback(actor, first["id"])
    with case.db.transaction(actor=actor, write=True) as conn:
        directory._audit(
            conn,
            actor,
            "member.handover",
            "from",
            {
                "to_user_id": "to",
                "reason": "不可展示的工作交接备注",
                "books": [cid, other],
                "plans": [],
                "cases": ["secret-case"],
            },
        )
        directory._audit(
            conn,
            actor,
            "workflow.definition.publish",
            first["id"],
            {"company_id": other, "version": 999},
        )
    for operation, total in (("create", 2), ("publish", 2), ("rollback", 1)):
        action = "workflow.definition." + operation
        rows = admin.audit(actor, company_id=cid, action=action)
        assert rows["total"] == total
        assert all(x["company_id"] == cid and x["details"]["version"] > 0 for x in rows["events"])
        assert "content_fingerprint" not in json.dumps(rows)
        assert admin.audit(actor, company_id=other, action=action)["total"] == 0
        assert admin.audit(outsider, action=action)["total"] == 0
        assert admin.audit(company_actor, company_id=cid, action=action)["total"] == 0
    handoff = admin.audit(actor, action="member.handover")
    assert handoff["total"] == 1
    assert handoff["events"][0]["details"] == {"book_count": 2, "plan_count": 0, "case_count": 1}
    assert admin.audit(actor, action="member.handover", company_id=cid)["total"] == 0
    assert admin.audit(company_actor, action="member.handover")["total"] == 0
    assert admin.audit(outsider, action="member.handover")["total"] == 0


def test_trace_workflow_and_handover(case):
    other = case.user("other-owner")
    firm = case.directory.create_firm(other.user_id, FirmCreate(name="其他事务所"))
    check_trace(case, case.company["id"], company_admin(case), Actor(other.user_id, firm["id"]))
