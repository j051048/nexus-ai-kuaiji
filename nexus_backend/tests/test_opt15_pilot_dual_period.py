"""OPT15：五法人×五岗位×跨年连续双账期的本地合成试运行。

全部主体、账号、原件和金额均为本机合成数据，不代表真实客户、真实授权或真实试点结论。
业务动作全部通过 HTTP 契约完成；仅组织/成员关系和临时身份由测试夹具准备。
"""

from __future__ import annotations

import json
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import p02_business_fixture as journey
from app.accounting.domain import Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    CompanyMemberGrant,
    DepartmentCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.auth import AuthSettings
from app.intelligence.models import ProviderUsage
from app.main import create_app
from c01_identity_fixture import LocalIdentityFixture
from p02_session_fixture import PrivateHeaders, create_session
from test_intelligence_workflow import FakeProvider, invoice_document

PERIODS = (
    {
        "period": "2026-12",
        "day": "2026-12-08",
        "original_date": "2026-12-08",
        "original_number": "OPT15-2026-12-001",
        "opening_date": "2026-11-30",
        "due_on": "2027-01-10",
        "suffix": "-OPT15-2026-12",
    },
    {
        "period": "2027-01",
        "day": "2027-01-08",
        "original_date": "2027-01-08",
        "original_number": "OPT15-2027-01-001",
        "opening_date": "2026-12-31",
        "due_on": "2027-02-10",
        "suffix": "-OPT15-2027-01",
    },
)

TEAM_ROLES = (
    ("A", "reviewer", "档案管理", "viewer"),
    ("B", "operator", "核算凭证经办", "editor"),
    ("C", "operator", "税务经办", "editor"),
    ("D", "operator", "资金经办出纳", "editor"),
    # 既有职责准入拒绝“已具备编辑权限”的账号再兼任复核职责岗；而限制性 PG
    # 行级策略又要求写能力才能完成草稿复核。为不改产品代码，E 使用现行产品
    # 可用的合格非管理复核员基础角色（reviewer/reviewer），隐含 edit=true 作为
    # 已知残余能力在文档中披露；职责岗与 PG 策略的冲突另行断言为 409。
    ("E", "reviewer", "复核员", "reviewer"),
)

EXPECTED_CAPS = {
    "A": {
        "read": True,
        "edit": False,
        "review": False,
        "export": True,
        "pay": False,
        "approve_payment": False,
        "voucher_prepare": False,
        "voucher_review": False,
    },
    "B": {
        "read": True,
        "edit": True,
        "review": False,
        "export": False,
        "pay": False,
        "approve_payment": False,
        "voucher_prepare": True,
        "voucher_review": False,
    },
    "C": {
        "read": True,
        "edit": True,
        "review": False,
        "export": False,
        "pay": False,
        "approve_payment": False,
        "voucher_prepare": False,
        "voucher_review": False,
    },
    "D": {
        "read": True,
        "edit": True,
        "review": False,
        "export": False,
        "pay": True,
        "approve_payment": False,
        "voucher_prepare": False,
        "voucher_review": False,
    },
    "E": {
        "read": True,
        "edit": True,
        "review": True,
        "export": False,
        "pay": False,
        "approve_payment": True,
        "voucher_prepare": False,
        "voucher_review": False,
    },
}


def _private(headers: dict[str, str]) -> dict[str, str]:
    return PrivateHeaders(headers)


def _provision(env, firm_id: str, email: str, password: str, name: str, firm_role: str | None):
    user = env.identity.provision(email, password, totp=False, name=name)
    login = env.identity.login(email, password)
    auth_only = _private({"Authorization": "Bearer " + login["access_token"]})
    enrolled = env.client.get("/api/me", headers=auth_only)
    assert enrolled.status_code == 200, enrolled.text
    headers = _private({"Authorization": "Bearer " + login["access_token"], "X-Firm-Id": firm_id})
    if firm_role:
        env.directory.grant_firm_member(
            env.owner_actor, FirmMemberGrant(email=email, role=firm_role)
        )
    return SimpleNamespace(
        id=user["id"], email=email, password=password, name=name, headers=headers
    )


def _call(
    env,
    method: str,
    path: str,
    headers: dict[str, str],
    payload=None,
    expected=200,
    **kwargs,
):
    response = env.client.request(method, path, headers=headers, json=payload, **kwargs)
    assert response.status_code == expected, (
        method,
        path,
        response.status_code,
        response.text[:500],
    )
    if not response.content:
        return None
    return response.json()


def _grant_roles(env, book_id: str, team: dict, reason: str):
    """按 HTTP 契约为五个岗位逐人授予职责、付款、凭证与显式资金授权。"""
    owner = env.owner_headers
    granted = {"duty": {}, "payment": {}, "voucher": {}, "funding": {}}
    specs = (
        ("A", "/duty-roles", {"role": "archive_manager"}),
        ("B", "/duty-roles", {"role": "accounting_operator"}),
        ("C", "/duty-roles", {"role": "tax_operator"}),
        ("D", "/duty-roles", {"role": "funds_operator"}),
    )
    for key, suffix, body in specs:
        result = _call(
            env,
            "PUT",
            f"/api/books/{book_id}{suffix}/{team[key].id}",
            owner,
            {**body, "reason": reason},
        )
        granted["duty"][key] = result
    # 记录产品现状：E 的基础复核角色已隐含编辑能力，准入规则拒绝再授予
    # review_supervisor。该冲突不能靠开通管理员、共用账号或放宽 separation 解决。
    _call(
        env,
        "PUT",
        f"/api/books/{book_id}/duty-roles/{team['E'].id}",
        owner,
        {"role": "review_supervisor", "reason": reason},
        expected=409,
    )
    granted["duty_conflict"] = "E基础复核角色隐含edit=true，review_supervisor准入409"
    voucher = _call(
        env,
        "PUT",
        f"/api/books/{book_id}/document-voucher-roles/{team['B'].id}",
        owner,
        {"role": "voucher_maker", "reason": reason},
    )
    granted["voucher"]["B"] = voucher
    cashier = _call(
        env,
        "PUT",
        f"/api/treasury/payment-roles/{team['D'].id}?book_id={book_id}",
        owner,
        {"role": "cashier", "reason": reason},
    )
    granted["payment"]["D"] = cashier
    policy = _call(
        env,
        "PUT",
        f"/api/treasury/funding/policy/{book_id}",
        owner,
        {"mode": "explicit", "reason": reason},
    )
    assert policy["explicit"] is True
    for key, auth_role in (("D", "payment_maker"), ("E", "payment_approver")):
        result = _call(
            env,
            "PUT",
            f"/api/treasury/funding/authorizations/{team[key].id}?book_id={book_id}",
            owner,
            {"auth_role": auth_role, "reason": reason},
        )
        granted["funding"][key] = result
    return granted


@contextmanager
def _local_env(tmp_path: Path, monkeypatch, *, isolated_db=None):
    monkeypatch.setattr("app.main.validate_environment", lambda settings, path: False)
    stack = ExitStack()
    identity = stack.enter_context(LocalIdentityFixture.create(tmp_path / "identity"))
    provider = FakeProvider(
        invoice_document(
            invoice_number="OPT15-2026-12-001",
            amount="268.10",
            net_amount="268.10",
            issued_on="2026-12-08",
            seller_name="P02 Synthetic Supplier",
            buyer_name="P02 Synthetic Buyer",
        )
    )
    provider.usage = ProviderUsage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
    provider.proposal_mutator = lambda output: output["lines"][1].update(account_code="2202")
    old = {
        key: os.environ.get(key)
        for key in ("ACCOUNTING_ENV", "ACCOUNTING_ALLOW_FIRM_SIGNUP", "ACCOUNTING_STORAGE_BACKEND")
    }
    os.environ.update(
        ACCOUNTING_ENV="test",
        ACCOUNTING_ALLOW_FIRM_SIGNUP="1",
        ACCOUNTING_STORAGE_BACKEND="local",
    )

    def restore():
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    stack.callback(restore)
    originals = tmp_path / "originals"
    app = create_app(
        isolated_db or tmp_path / "opt15.db",
        seed=False,
        attachment_root=originals,
        auth_settings=AuthSettings(
            mode="supabase",
            supabase_url=identity.origin,
            publishable_key=identity.publishable_key,
        ),
        authenticator=identity.authenticator(),
        intelligence_provider=provider,
        queue_worker_enabled=False,
    )
    client = stack.enter_context(TestClient(app, base_url="http://127.0.0.1"))
    suffix = uuid4().hex[:10]
    owner_email = f"opt15-owner-{suffix}@example.test"
    owner_password = "OPT15-local-only-" + uuid4().hex
    owner = identity.provision(owner_email, owner_password, totp=True, name="OPT15合成事务所负责人")
    login = identity.step_up(identity.login(owner_email, owner_password)["access_token"])[
        "access_token"
    ]
    enrolled = client.get("/api/me", headers=PrivateHeaders(Authorization="Bearer " + login))
    assert enrolled.status_code == 200, enrolled.text
    directory = app.state.directory
    firm = directory.create_firm(owner["id"], FirmCreate(name=f"OPT15合成事务所-{suffix}"))
    owner_headers = _private({"Authorization": "Bearer " + login, "X-Firm-Id": firm["id"]})
    env = SimpleNamespace(
        stack=stack,
        client=client,
        app=app,
        directory=directory,
        identity=identity,
        provider=provider,
        firm_id=firm["id"],
        owner_id=owner["id"],
        owner_headers=owner_headers,
        owner_actor=Actor(owner["id"], firm["id"]),
        originals=originals,
    )
    try:
        yield env
    finally:
        stack.close()


@contextmanager
def _pg_env(config_path: Path, directory: Path, major: int):
    with create_session(config_path, directory, major=major) as session:
        owner_headers = PrivateHeaders(dict(session.headers["owner"]))
        yield SimpleNamespace(
            client=session.client,
            app=session.app,
            directory=session.app.state.directory,
            identity=session.identity,
            provider=session.provider,
            firm_id=session.ids["firm"],
            owner_id=session.ids["users"]["owner"],
            owner_headers=owner_headers,
            owner_actor=Actor(session.ids["users"]["owner"], session.ids["firm"]),
            originals=directory / "originals",
        )


def _prepare_matrix(env, suffix: str, *, shared=False):
    """五个独立法人，各配五岗位团队、两名法定期间账套和外部签收人。"""
    actor = env.owner_actor
    directory = env.directory
    companies = {}
    for index in range(5):
        label = f"OPT15合成法人{index + 1}-{suffix}"
        company = directory.create_company(actor, CompanyCreate(name=label))
        department = directory.create_department(
            actor, company["id"], DepartmentCreate(name=f"共享财务部{index + 1}")
        )
        books = [
            env.app.state.service.create_book(
                actor,
                BookCreate(
                    name=f"{label} {spec['period']}",
                    period=spec["period"],
                    company_id=company["id"],
                ),
            )
            for spec in PERIODS
        ]
        team = {}
        for key, firm_role, role_name, book_role in TEAM_ROLES:
            person = (
                companies[0].team[key]
                if shared and index
                else _provision(
                    env,
                    env.firm_id,
                    f"opt15-c{index + 1}-{key.lower()}-{suffix}@example.test",
                    "OPT15-local-only-" + uuid4().hex,
                    f"法人{index + 1}-{role_name}-{key}",
                    firm_role,
                )
            )
            team[key] = person
            if key in {"B", "D"}:
                directory.grant_company_member(
                    actor,
                    company["id"],
                    CompanyMemberGrant(
                        email=person.email, role="employee", department_id=department["id"]
                    ),
                )
            elif key == "C":
                directory.grant_company_member(
                    actor, company["id"], CompanyMemberGrant(email=person.email, role="finance")
                )
            for book in books:
                directory.grant_book_member(
                    actor, book["id"], person.id, BookMemberGrant(role=book_role)
                )
        customer = _provision(
            env,
            env.firm_id,
            f"opt15-c{index + 1}-customer-{suffix}@example.test",
            "OPT15-local-only-" + uuid4().hex,
            f"法人{index + 1}-外部签收人",
            None,
        )
        directory.grant_company_member(
            actor, company["id"], CompanyMemberGrant(email=customer.email, role="finance")
        )
        for book in books:
            directory.grant_book_member(
                actor, book["id"], customer.id, BookMemberGrant(role="viewer")
            )
        env.app.state.business.grant_department_approver(
            actor, company["id"], department["id"], team["D"].id
        )
        companies[index] = SimpleNamespace(
            company=company,
            department=department,
            books=books,
            team=team,
            customer=customer,
            grants={},
            states=[],
        )
    other_company = directory.create_company(actor, CompanyCreate(name=f"OPT15无关企业-{suffix}"))
    other_book = env.app.state.service.create_book(
        actor,
        BookCreate(
            name="OPT15无关账套", period=PERIODS[0]["period"], company_id=other_company["id"]
        ),
    )
    outsider = _provision(
        env,
        env.firm_id,
        f"opt15-outsider-{suffix}@example.test",
        "OPT15-local-only-" + uuid4().hex,
        "OPT15无关企业经办",
        "operator",
    )
    directory.grant_company_member(
        actor, other_company["id"], CompanyMemberGrant(email=outsider.email, role="employee")
    )
    # 每个法人的五个岗位与显式资金授权逐账套授予。
    for index, data in companies.items():
        for book in data.books:
            data.grants[book["id"]] = _grant_roles(
                env,
                book["id"],
                data.team,
                f"OPT15法人{index + 1}合成岗位配置-{book['period']}",
            )
    return SimpleNamespace(
        shared=shared,
        companies=companies,
        other_company=other_company,
        other_book=other_book,
        outsider=outsider,
    )


def _run_flows(env, matrix, monkeypatch, *, independent=False):
    provider = env.provider
    for index, data in matrix.companies.items():
        team = data.team
        next_team = matrix.companies[(index + 1) % 5].team
        headers = {
            "owner": env.owner_headers,
            "archivist": team["A"].headers,
            "employee": team["B"].headers,
            "department": team["D"].headers,
            "finance": team["C"].headers,
            "accountant": team["B"].headers,
            "reviewer": team["E"].headers,
            "poster": team["E"].headers,
            "report_preparer": env.owner_headers,
            "preflight": env.owner_headers,
            "exporter": team["A"].headers,
            "export_check": team["E"].headers,
            "freeze_for_archive": True,
            "customer": data.customer.headers,
            "outsider": matrix.outsider.headers if matrix.shared else next_team["B"].headers,
        }
        if independent:
            headers.update(
                independent=True,
                report_preparer=team["B"].headers,
                preflight=team["B"].headers,
                exporter=team["A"].headers,
                export_check=team["E"].headers,
            )
        for spec, book in zip(PERIODS, data.books, strict=True):
            monkeypatch.setattr(journey, "PERIOD", spec["period"])
            monkeypatch.setattr(journey, "DAY", spec["day"])
            monkeypatch.setattr(journey, "OPENING_FROM", "2026-01")
            monkeypatch.setattr(journey, "OPENING_TO", "2027-12")
            monkeypatch.setattr(journey, "OPENING_DATE", spec["opening_date"])
            monkeypatch.setattr(journey, "ORIGINAL_NUMBER", spec["original_number"])
            monkeypatch.setattr(journey, "ORIGINAL_DATE", spec["original_date"])
            monkeypatch.setattr(journey, "SERVICE_DUE_ON", spec["due_on"])
            monkeypatch.setattr(journey, "SUFFIX", spec["suffix"])
            monkeypatch.setattr(journey, "SKIP_CROSS_PERIOD_NEGATIVES", spec is PERIODS[1])
            provider.document = invoice_document(
                invoice_number=spec["original_number"],
                amount="268.10",
                net_amount="268.10",
                issued_on=spec["original_date"],
                seller_name="P02 Synthetic Supplier",
                buyer_name="P02 Synthetic Buyer",
            )
            ids = {
                "book": book["id"],
                "company": data.company["id"],
                "department": data.department["id"],
                "other_book": matrix.other_book["id"],
                "users": {"reviewer": team["E"].id, "customer": data.customer.id},
            }
            if matrix.shared and data.states:
                ids["prior_close"] = data.states[-1]["bank_closing_cents"]
            try:
                state = journey.seed_nonzero_flow(env.client, headers, ids)
            except AssertionError as error:
                raise AssertionError(
                    f"company_index={index} period={spec['period']}: {error}"
                ) from error
            if matrix.shared:
                from shared_month_fixture import prepare_month

                prepare_month(env.client, headers, state)
            journey.complete_close_delivery(env.client, headers, ids, state)
            if matrix.shared:
                from shared_month_fixture import after_delivery

                after_delivery(env.client, headers, state, index)
            state["period"] = spec["period"]
            state["company_index"] = index
            if matrix.shared:
                # Same operator is explicitly granted this entity, never the control entity.
                assert env.client.get(
                    f"/api/books/{matrix.other_book['id']}/trial-balance", headers=team["B"].headers
                ).status_code in (403, 404)
            data.states.append(state)


def _caps_for(env, book_id: str, user_id: str):
    matrix = _call(env, "GET", f"/api/books/{book_id}/permission-matrix", env.owner_headers)
    row = next(row for row in matrix["users"] if row["user_id"] == user_id)
    return matrix, row


def _assert_matrix_and_isolation(env, matrix):
    for index, data in matrix.companies.items():
        assert len(data.states) == 2
        for state, book in zip(data.states, data.books, strict=True):
            assert state["book_id"] == book["id"]
            assert state["close_status"] == "locked"
            assert state["report_status"] == "published"
            assert state["customer_acknowledged"] is True
            assert state["package_version"] == 1
            payload, row = _caps_for(env, book["id"], data.team["A"].id)
            assert payload["archive"]["managed"] is True
            assert payload["funding"]["mode"] == "explicit"
            for key in TEAM_ROLES:
                payload, row = _caps_for(env, book["id"], data.team[key[0]].id)
                caps = row["capabilities"]
                for capability, expected in EXPECTED_CAPS[key[0]].items():
                    assert caps[capability] is expected, (
                        index,
                        book["period"],
                        key[0],
                        capability,
                        caps,
                        row["conflicts"],
                    )
                assert row["conflicts"] == [], (key[0], row["conflicts"])
                if key[0] == "A":
                    assert caps["review"] is False
                    assert caps["edit"] is False
        # 跨法人隔离：另一法人经办不能读取本法人的权限矩阵或发生业务。
        other_company_index = (index + 1) % 5
        intruder = (
            matrix.outsider if matrix.shared else matrix.companies[other_company_index].team["B"]
        )
        denied = env.client.get(
            f"/api/books/{data.books[0]['id']}/permission-matrix",
            headers=intruder.headers,
        )
        assert denied.status_code in {403, 404}, denied.text
        denied_trial = env.client.get(
            f"/api/books/{data.books[1]['id']}/trial-balance", headers=intruder.headers
        )
        assert denied_trial.status_code in {403, 404}, denied_trial.text
        # 外部无关账号不能读取任何已发生事件。
        event_id = data.states[0]["event_id"]
        denied_event = env.client.get(
            f"/api/business/events/{event_id}", headers=matrix.outsider.headers
        )
        assert denied_event.status_code in {403, 404}, denied_event.text
    books = [state["book_id"] for data in matrix.companies.values() for state in data.states]
    assert len(set(books)) == 10
    vouchers = [state["voucher_id"] for data in matrix.companies.values() for state in data.states]
    assert len(set(vouchers)) == 10
    packages = [state["package_id"] for data in matrix.companies.values() for state in data.states]
    assert len(set(packages)) == 10


def _assert_separation_and_leave(env, matrix):
    directory = env.directory
    data = matrix.companies[0]
    book = data.books[0]["id"]
    team = data.team
    owner = env.owner_headers
    reason = "OPT15合成职责分离与缺岗替补验证"
    # 直接写接口必须拒绝破坏分离的兼任组合。
    conflicts = (
        ("B", {"role": "review_supervisor"}, 409),
        ("C", {"role": "review_supervisor"}, 409),
        ("D", {"role": "review_supervisor"}, 409),
        ("E", {"role": "review_supervisor"}, 409),
        ("A", {"role": "accounting_operator"}, 409),
        ("E", {"role": "accounting_operator"}, 409),
        ("D", {"role": "archive_manager"}, 409),
        ("A", {"role": "funds_operator"}, 409),
    )
    for key, body, expected in conflicts:
        _call(
            env,
            "PUT",
            f"/api/books/{book}/duty-roles/{team[key].id}",
            owner,
            {**body, "reason": reason},
            expected=expected,
        )
    # 复核与出纳职责必须分离：基础复核员 E（且持有显式资金审批授权）
    # 被授予出纳岗位时接口以 409 拒绝，且不留下岗位记录或审计残留。
    db = env.app.state.directory.db
    with db.transaction(actor=env.owner_actor) as conn:
        before_roles = conn.execute(
            "SELECT COUNT(*) AS n FROM book_payment_roles "
            "WHERE book_id=? AND user_id=? AND role='cashier'",
            (book, team["E"].id),
        ).fetchone()["n"]
        before_audit = conn.execute(
            "SELECT COUNT(*) AS n FROM audit_events "
            "WHERE book_id=? AND action='payment_role.grant'",
            (book,),
        ).fetchone()["n"]
    _call(
        env,
        "PUT",
        f"/api/treasury/payment-roles/{team['E'].id}?book_id={book}",
        owner,
        {"role": "cashier", "reason": reason},
        expected=409,
    )
    with db.transaction(actor=env.owner_actor) as conn:
        after_roles = conn.execute(
            "SELECT COUNT(*) AS n FROM book_payment_roles "
            "WHERE book_id=? AND user_id=? AND role='cashier'",
            (book, team["E"].id),
        ).fetchone()["n"]
        after_audit = conn.execute(
            "SELECT COUNT(*) AS n FROM audit_events "
            "WHERE book_id=? AND action='payment_role.grant'",
            (book,),
        ).fetchone()["n"]
    assert after_roles == before_roles == 0
    assert after_audit == before_audit
    # E 的显式资金审批授权不受冲突拒绝影响；复核/审批与出纳保持分离。
    payload, row = _caps_for(env, book, team["E"].id)
    assert row["capabilities"]["review"] is True
    assert row["capabilities"]["approve_payment"] is True
    assert row["capabilities"]["pay"] is False
    _call(
        env,
        "PUT",
        f"/api/treasury/payment-roles/{team['D'].id}?book_id={book}",
        owner,
        {"role": "treasury_approver", "reason": reason},
        expected=409,
    )
    # 非管理者不能代替管理者授予岗位。
    _call(
        env,
        "PUT",
        f"/api/books/{book}/duty-roles/{team['A'].id}",
        team["B"].headers,
        {"role": "archive_manager", "reason": reason},
        expected=403,
    )
    # 复核员请假：撤销其账套授权后，下一请求起立即失去 read/review/edit 能力。
    directory.revoke_book_member(env.owner_actor, book, team["E"].id)
    payload, row = _caps_for(env, book, team["E"].id)
    assert row["capabilities"]["read"] is False
    assert row["capabilities"]["edit"] is False
    assert row["capabilities"]["review"] is False
    assert row["capabilities"]["approve_payment"] is False
    denied = env.client.get(f"/api/books/{book}/trial-balance", headers=team["E"].headers)
    assert denied.status_code in {403, 404}, denied.text
    # 既有五人中任一账号都不能合规补位复核岗：只能新增独立复核人或暂停复核。
    for key in ("A", "B", "C", "D"):
        _call(
            env,
            "PUT",
            f"/api/books/{book}/duty-roles/{team[key].id}",
            owner,
            {"role": "review_supervisor", "reason": reason},
            expected=409,
        )
    substitute = _provision(
        env,
        env.firm_id,
        f"opt15-substitute-{uuid4().hex[:8]}@example.test",
        "OPT15-local-only-" + uuid4().hex,
        "OPT15临时独立复核人",
        "reviewer",
    )
    directory.grant_book_member(
        env.owner_actor, book, substitute.id, BookMemberGrant(role="reviewer")
    )
    payload, sub_row = _caps_for(env, book, substitute.id)
    assert sub_row["capabilities"]["review"] is True
    assert sub_row["capabilities"]["pay"] is False
    assert sub_row["capabilities"]["edit"] is True  # 同样披露隐含编辑能力残余
    # 恢复原复核员的账套授权，撤销临时替补。
    directory.grant_book_member(
        env.owner_actor, book, team["E"].id, BookMemberGrant(role="reviewer")
    )
    directory.revoke_book_member(env.owner_actor, book, substitute.id)
    payload, row = _caps_for(env, book, team["E"].id)
    assert row["capabilities"]["review"] is True
    payload = _call(env, "GET", f"/api/books/{book}/permission-matrix", env.owner_headers)
    assert all(row["user_id"] != substitute.id for row in payload["users"])
    # 资金审批人请假：显式资金授权撤销后须由另一独立账号补位，制单人不能自批。
    approval = data.grants[book]["funding"]["E"]
    _call(
        env,
        "POST",
        f"/api/treasury/funding/authorizations/{approval['id']}/revoke?book_id={book}",
        owner,
        {"reason": reason},
    )
    payload, row = _caps_for(env, book, team["E"].id)
    assert row["capabilities"]["approve_payment"] is False
    _call(
        env,
        "PUT",
        f"/api/treasury/funding/authorizations/{team['D'].id}?book_id={book}",
        owner,
        {"auth_role": "payment_approver", "reason": reason},
        expected=409,
    )
    # 制单人请假：撤销其付款制单授权后 pay 立即失效。
    maker = data.grants[book]["funding"]["D"]
    _call(
        env,
        "POST",
        f"/api/treasury/funding/authorizations/{maker['id']}/revoke?book_id={book}",
        owner,
        {"reason": reason},
    )
    payload, row = _caps_for(env, book, team["D"].id)
    assert row["capabilities"]["pay"] is False
    assert row["capabilities"]["edit"] is True
    # 如实记录：缺岗不会自动补齐，举证需有第六名独立人员或暂停该岗位业务。
    assert len(data.team) == 5


@pytest.fixture
def local_pilot(tmp_path: Path, monkeypatch):
    with _local_env(tmp_path, monkeypatch) as env:
        yield env


def test_opt15_five_companies_five_roles_two_periods_local(local_pilot, monkeypatch):
    env = local_pilot
    matrix = _prepare_matrix(env, uuid4().hex[:8])
    _run_flows(env, matrix, monkeypatch)
    _assert_matrix_and_isolation(env, matrix)
    _assert_separation_and_leave(env, matrix)
    # 原件确实落入本地隔离原件存储，而非仅数据库占位。
    stored = [path for path in env.originals.rglob("*") if path.is_file()]
    assert len(stored) >= 20, len(stored)
    assert any(path.suffix.lower() in {".pdf", ".bin", ".dat", ""} for path in stored)


def _pg_config_paths():
    return (
        ("pg16", os.environ.get("OPT15_PG16_CONFIG")),
        ("pg17", os.environ.get("OPT15_PG17_CONFIG")),
    )


@pytest.mark.parametrize("label,config", _pg_config_paths())
def test_opt15_five_companies_five_roles_two_periods_pg(
    label: str, config: str | None, tmp_path: Path, monkeypatch
):
    if not config:
        pytest.skip("OPT15_PG*_CONFIG 未设置")
    major = 17 if label == "pg17" else 16
    with _pg_env(Path(config), tmp_path / label, major) as env:
        matrix = _prepare_matrix(env, uuid4().hex[:8])
        _run_flows(env, matrix, monkeypatch)
        _assert_matrix_and_isolation(env, matrix)
        _assert_separation_and_leave(env, matrix)
        stored = [path for path in env.originals.rglob("*") if path.is_file()]
        assert len(stored) >= 20, len(stored)
