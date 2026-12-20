"""The administrative view must not grant authority or attest an unrun trial."""

from app.accounting.admin_service import AdminService
from app.accounting.review_policy import ReviewPolicyService
from app.accounting.review_policy_models import ReviewPolicyChange
from test_business import business  # noqa: F401
from test_opt06_review_control import disable
from test_opt15_pilot_dual_period import local_pilot, _prepare_matrix, uuid4  # noqa: F401


def test_firm_ban_invalidates_previous_single_operator_setup(business):
    c = business
    ReviewPolicyService(c.db).configure(
        c.manager,
        c.other_book["id"],
        ReviewPolicyChange(
            expected_version=0, mode="single_operator", reason="内部历史账套办理政策"
        ),
    )
    service = AdminService(c.db)

    def ready():
        result = service.onboarding(c.manager, c.other["id"], "2026-10")
        return next(s for s in result["steps"] if s["id"] == "books")

    assert ready()["complete"]
    disable(c)
    blocked = ready()
    assert blocked["complete"] is False
    assert "禁止单人" in blocked["detail"]
    assert blocked["action_target"]["book_id"] == c.other_book["id"]


def test_staffing_and_external_readiness(local_pilot):
    exercise_staffing(local_pilot)


def exercise_staffing(env):
    matrix = _prepare_matrix(env, uuid4().hex[:8], shared=True)
    case = matrix.companies[0]
    company = case.company["id"]
    selected = case.books[0]
    period = selected["period"]
    owner = env.owner_headers
    client = env.client
    view = f"/api/admin/staffing?period={period}"
    mode = f"/api/admin/companies/{company}/intake-mode"
    status = f"/api/admin/companies/{company}/onboarding?period={period}"
    req = dict(mode="file", expected_version=0, reason="原有系统按月供数")
    assert client.get(view, headers=case.team["B"].headers).status_code == 403
    assert client.put(mode, headers=case.team["B"].headers, json=req).status_code == 403
    assert client.put(mode, headers=owner, json=dict(req, reason=" " * 8)).status_code == 422
    old = env.app.state.admin.onboarding(env.owner_actor, company, period)
    response = client.get(status, headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["intake_mode"] == old["intake_mode"]
    assert old["intake_mode"] == "internal" and old["intake_version"] == 0
    saved = client.put(mode, headers=owner, json=req)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"mode": "file", "version": 1}
    assert client.put(mode, headers=owner, json=req).status_code == 409
    # T43: ordinary review does not allow reviewing a document voucher or reversal.
    book_id = selected["id"]
    roles = f"/api/books/{book_id}/document-voucher-roles"
    review_user = case.team["E"].id

    def check_gap():
        incomplete = client.get(status, headers=owner).json()
        assert not incomplete["can_start"] and not incomplete["ready"]
        step = next(s for s in incomplete["steps"] if s["id"] == "books")
        assert "单据凭证" in step["detail"] and step["action_target"]["book_id"] == book_id
        row = next(
            b for b in client.get(view, headers=owner).json()["rows"] if b["book_id"] == book_id
        )
        assert row["voucher_review_gap"] and not row["independent"]

    check_gap()
    for b in case.books:
        endpoint = f"/api/books/{b['id']}/document-voucher-roles/{review_user}"
        role = dict(role="voucher_reviewer", reason="单据及冲红须有独立凭证复核人")
        assert client.put(endpoint, headers=case.team["B"].headers, json=role).status_code == 403
        granted = client.put(endpoint, headers=owner, json=role)
        assert granted.status_code == 200, granted.text
        if b["id"] == book_id:
            assert client.get(status, headers=owner).json()["can_start"]
            grant_id = granted.json()["id"]
            assert (
                client.post(
                    f"{roles}/{grant_id}/revoke",
                    headers=owner,
                    json={"reason": "撤回专项独立复核资格"},
                ).status_code
                == 200
            )
            check_gap()
            assert client.put(endpoint, headers=owner, json=role).status_code == 200
    current = client.get(status, headers=owner).json()
    assert current["can_start"] and not current["trial_verified"] and not current["ready"], current
    assert {"members", "approval", "policy"}.isdisjoint(s["id"] for s in current["steps"])
    assert (
        client.get(
            status.replace(company, matrix.companies[1].company["id"]), headers=owner
        ).json()["intake_mode"]
        == "internal"
    )
    upcoming = client.get(status.replace(period, "2098-12"), headers=owner).json()
    assert not upcoming["can_start"]
    full = client.get(view, headers=owner)
    assert full.status_code == 200, full.text
    assert "@example" not in full.text and "tax_id" not in full.text
    books = {row["book_id"]: row for row in full.json()["rows"]}
    for c in matrix.companies.values():
        actual = books[c.books[0]["id"]]
        assert not actual["missing"] and actual["independent"]
        assert all(
            [p["user_id"] for p in actual["positions"][letter]] == [person.id]
            for letter, person in c.team.items()
        ), actual
        assert c.books[1]["id"] not in books
    assert client.get(view + "&absent=not-a-member", headers=owner).status_code == 404
    preview = client.get(view + "&absent=" + case.team["E"].id, headers=owner).json()
    impacted = next(row for row in preview["rows"] if row["book_id"] == selected["id"])
    assert impacted["missing"] == ["E"] and not impacted["independent"]
    assert client.get(status, headers=owner).json()["can_start"]
    for i, mode_name in enumerate(["mixed", "interface"], 1):
        assert (
            client.put(
                mode, headers=owner, json=dict(req, mode=mode_name, expected_version=i)
            ).status_code
            == 200
        )
        result = client.get(status, headers=owner).json()
        assert result["can_start"] == (mode_name == "interface")
        assert not result["ready"]
    # Payment approval is its own authority; relieving the reviewer must not confer it.
    secondary = case.books[1]["id"]
    other_status = status.replace(period, case.books[1]["period"])
    assert client.get(other_status, headers=owner).json()["can_start"]
    grant = case.grants[secondary]["funding"]["E"]
    response = client.post(
        f"/api/treasury/funding/authorizations/{grant['id']}/revoke?book_id={secondary}",
        headers=owner,
        json={"reason": "本人休假撤回资金审批授权"},
    )
    assert response.status_code == 200, response.text
    unresolved = client.get(other_status, headers=owner).json()
    assert not unresolved["can_start"]
    assert "付款审批" in next(s for s in unresolved["steps"] if s["id"] == "books")["detail"]
    env.directory.revoke_book_member(env.owner_actor, selected["id"], case.team["A"].id)
    after = client.get(status, headers=owner).json()
    assert not after["can_start"]
    assert "档案" in next(s for s in after["steps"] if s["id"] == "books")["detail"]
    with env.app.state.admin.db.transaction(actor=env.owner_actor) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE object_id=? AND action='admin.intake_mode.update'",
                (company,),
            ).fetchone()[0]
            == 3
        )


def test_finance_without_edit_right_cannot_handoff_even_with_an_accountant(business):
    c = business
    c.directory.revoke_book_member(c.manager, c.book["id"], "finance")
    result = AdminService(c.db).onboarding(c.manager, c.company["id"], "2026-10")
    step = next(s for s in result["steps"] if s["id"] == "approval")
    assert not step["complete"] and "企业财务" in step["detail"] and "移交" in step["detail"]


def test_review_duty_alone_cannot_sign_for_external_export():
    from app.accounting.admin_staffing import _positions

    candidate = {
        "firm_role": "reviewer",
        "book_role": "viewer",
        "capabilities": {
            "read": True,
            "edit": False,
            "review": True,
            "pay": False,
            "export": False,
            "voucher_prepare": False,
        },
        "conflicts": [],
        "duty_roles": [{"role": "independent_reviewer"}],
        "delegated_reviewer": False,
    }
    assert "E" not in list(_positions(candidate))
    candidate["book_role"] = "reviewer"
    assert "E" in list(_positions(candidate))


def test_intake_does_not_echo_current_tax_number_in_audit(business):
    from app.accounting.admin_staffing import IntakeUpdate, set_intake
    from app.accounting.models import CompanyCreate

    c = business
    tax_id = "ABC1239874321"
    cid = c.directory.create_company(c.manager, CompanyCreate(name="资料来源试点", tax_id=tax_id))[
        "id"
    ]
    admin = AdminService(c.db)
    set_intake(
        admin,
        c.manager,
        cid,
        IntakeUpdate(mode="file", expected_version=0, reason="仅文件接入，税号" + tax_id),
    )
    assert tax_id not in str(admin.audit(c.manager, company_id=cid))
