"""P0-03：出租车公司连续两个账期的本地合成演练（HTTP 契约，不直接改库补状态）。

本文件只做两件事：
1. 用本地签名身份和 SQLite 建一个与生产接口同源的 TestClient 会话；
2. 复用 p02 的 HTTP 业务夹具，跑通“开账→导入→核验→复核→月结→报表→交付→签收”，
   再为同一企业开第二个账期，验证期间、金额和用户都按账套隔离。

所有材料均为虚构；真实客户双轨必须另行取得授权和真实表样。
"""

from __future__ import annotations

import json
import os
from contextlib import ExitStack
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
from test_intelligence_workflow import FakeProvider, invoice_document


def _original_pdf(number: str) -> bytes:
    """与原夹具同构的冻结原件，只换发票号码，供第二个账期使用。"""

    lines = (
        f"invoice_number: {number}",
        "issued_on: 2026-10-08",
        "seller_name: P02 Synthetic Supplier",
        "seller_tax_id: 913101TESTSELLER",
        "buyer_name: P02 Synthetic Buyer",
        "buyer_tax_id: 913101TESTBUYER",
        "gross_amount: 268.10",
        "net_amount: 268.10",
        "tax_amount: 0.00",
        "currency: CNY",
    )
    stream = (
        b"BT /F1 10 Tf 20 460 Td 16 TL\n"
        + b"\n".join(b"(" + line.encode("ascii") + b") Tj T*" for line in lines)
        + b"\nET"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 500] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    result, offsets = bytearray(b"%PDF-1.4\n"), []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(result))
        result.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    startxref = len(result)
    result.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        result.extend(f"{offset:010d} 00000 n \n".encode())
    result.extend(
        b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" + str(startxref).encode() + b"\n%%EOF\n"
    )
    return bytes(result)


def _private(headers: dict[str, str]) -> dict[str, str]:
    class Private(dict):
        def __repr__(self) -> str:  # pragma: no cover - only used on assertion failure
            return "<local signed drill headers>"

    return Private(headers)


def _build(tmp_path: Path):
    """Same services and routes as the application, with signed local identities."""

    stack = ExitStack()
    identity = stack.enter_context(LocalIdentityFixture.create(tmp_path / "identity"))
    users, headers, credentials = {}, {}, {}
    suffix = uuid4().hex[:12]
    for role in ("owner", "accountant", "reviewer", "employee", "department", "finance", "customer", "outsider"):
        email = f"p0-03-{role}-{suffix}@example.test"
        password = "P0-03-local-only-" + uuid4().hex
        user = identity.provision(email, password, totp=role == "owner", name="出租车演练" + role)
        users[role] = user["id"]
        login = identity.login(email, password)
        if role == "owner":
            login = identity.step_up(login["access_token"])
        headers[role] = _private({"Authorization": "Bearer " + login["access_token"]})
        credentials[role] = {"email": email, "password": password, "user_id": user["id"]}

    provider = FakeProvider(
        invoice_document(
            amount="268.10",
            net_amount="268.10",
            issued_on="2026-10-08",
            seller_name="P02 Synthetic Supplier",
            buyer_name="P02 Synthetic Buyer",
        )
    )
    provider.usage = ProviderUsage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
    provider.proposal_mutator = lambda output: output["lines"][1].update(account_code="2202")

    old_env = {
        key: os.environ.get(key)
        for key in ("ACCOUNTING_ENV", "ACCOUNTING_ALLOW_FIRM_SIGNUP", "ACCOUNTING_STORAGE_BACKEND")
    }
    os.environ.update(
        ACCOUNTING_ENV="test",
        ACCOUNTING_ALLOW_FIRM_SIGNUP="1",
        ACCOUNTING_STORAGE_BACKEND="local",
    )

    def restore() -> None:
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    stack.callback(restore)
    app = create_app(
        tmp_path / "drill.db",
        seed=False,
        attachment_root=tmp_path / "originals",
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
    for role in users:
        response = client.get("/api/me", headers=headers[role])
        assert response.status_code == 200, response.text

    directory = app.state.directory
    firm = directory.create_firm(users["owner"], FirmCreate(name="P0-03 合成出租车事务所" + suffix))
    actor = Actor(users["owner"], firm["id"])
    for header in headers.values():
        header["X-Firm-Id"] = firm["id"]
    for role in ("accountant", "reviewer"):
        directory.grant_firm_member(actor, FirmMemberGrant(email=credentials[role]["email"], role="reviewer"))
    company = directory.create_company(actor, CompanyCreate(name="合成出租车有限公司"))
    book = app.state.service.create_book(actor, BookCreate(name="出租车 2026-10", period="2026-10", company_id=company["id"]))
    next_book = app.state.service.create_book(
        actor, BookCreate(name="出租车 2026-11", period="2026-11", company_id=company["id"])
    )
    department = directory.create_department(actor, company["id"], DepartmentCreate(name="运营部"))
    other = directory.create_company(actor, CompanyCreate(name="无关企业（同名材料对照）"))
    other_book = app.state.service.create_book(
        actor, BookCreate(name="无关企业 2026-10", period="2026-10", company_id=other["id"])
    )
    other_department = directory.create_department(actor, other["id"], DepartmentCreate(name="运营部"))
    for role in ("employee", "department", "finance", "customer"):
        directory.grant_company_member(
            actor,
            company["id"],
            CompanyMemberGrant(
                email=credentials[role]["email"],
                role="finance" if role in {"finance", "customer"} else "employee",
                department_id=department["id"] if role in {"employee", "department"} else None,
            ),
        )
    for target in (book, next_book):
        for role, grant in (
            ("accountant", "reviewer"),
            ("reviewer", "reviewer"),
            ("finance", "editor"),
            ("customer", "viewer"),
        ):
            directory.grant_book_member(actor, target["id"], users[role], BookMemberGrant(role=grant))
    app.state.business.grant_department_approver(actor, company["id"], department["id"], users["department"])
    for role in ("outsider", "owner"):
        directory.grant_company_member(
            actor,
            other["id"],
            CompanyMemberGrant(
                email=credentials[role]["email"],
                role="employee",
                department_id=other_department["id"] if role == "owner" else None,
            ),
        )
    directory.grant_company_member(
        actor,
        other["id"],
        CompanyMemberGrant(email=credentials["finance"]["email"], role="finance"),
    )
    app.state.business.grant_department_approver(
        actor, other["id"], other_department["id"], users["outsider"]
    )
    ids = {
        "firm": firm["id"],
        "company": company["id"],
        "book": book["id"],
        "next_book": next_book["id"],
        "department": department["id"],
        "other_company": other["id"],
        "other_book": other_book["id"],
        "other_department": other_department["id"],
        "users": users,
    }
    return SimpleNamespace(
        stack=stack,
        app=app,
        client=client,
        headers=headers,
        credentials=credentials,
        ids=ids,
        provider=provider,
    )


@pytest.fixture
def drill(tmp_path: Path, monkeypatch):
    # 本地签名身份 + SQLite 是演练环境；真实登录模式仍要求 PostgreSQL。
    monkeypatch.setattr("app.main.validate_environment", lambda settings, path: False)
    session = _build(tmp_path)
    try:
        yield session
    finally:
        session.stack.close()


def test_dual_period_taxi_drill_reaches_signed_delivery(drill, monkeypatch):
    state = journey.seed_nonzero_flow(drill.client, drill.headers, drill.ids)
    # 复核页的批量版本读取：一次请求返回所选凭证，且不越出本账套。
    batch = drill.client.get(
        f"/api/books/{state['book_id']}/draft-versions?ids={state['draft_id']}",
        headers=drill.headers["accountant"],
    )
    assert batch.status_code == 200, batch.text
    versions = batch.json()["drafts"]
    assert [row["id"] for row in versions] == [state["draft_id"]]
    assert versions[0]["status"] in {"draft", "approved"}
    assert versions[0]["source_inactive"] is False
    denied = drill.client.get(
        f"/api/books/{state['book_id']}/draft-versions?ids={state['draft_id']}",
        headers=drill.headers["employee"],
    )
    assert denied.status_code in {403, 404}
    journey.complete_close_delivery(drill.client, drill.headers, drill.ids, state)
    assert state["close_status"] == "locked"
    assert state["report_status"] == "published"
    assert state["customer_acknowledged"] is True
    assert state["package_version"] == 1

    # 同一企业连续第二个账期：新账套、同一批岗位，重新走开账到签收。
    monkeypatch.setattr(journey, "PERIOD", "2026-11")
    monkeypatch.setattr(journey, "DAY", "2026-11-08")
    monkeypatch.setattr(journey, "SUFFIX", "-11")
    monkeypatch.setattr(journey, "SKIP_CROSS_PERIOD_NEGATIVES", True)
    monkeypatch.setattr(journey, "original_pdf", lambda: _original_pdf("MVP-2026-011"))
    drill.provider.document = invoice_document(
        invoice_number="MVP-2026-011",
        amount="268.10",
        net_amount="268.10",
        issued_on="2026-10-08",
        seller_name="P02 Synthetic Supplier",
        buyer_name="P02 Synthetic Buyer",
    )
    ids = dict(drill.ids, book=drill.ids["next_book"])
    second = journey.seed_nonzero_flow(drill.client, drill.headers, ids)
    journey.complete_close_delivery(drill.client, drill.headers, ids, second)
    assert second["close_status"] == "locked"
    assert second["report_status"] == "published"
    assert second["customer_acknowledged"] is True
    assert second["book_id"] == drill.ids["next_book"]
    assert second["book_id"] != state["book_id"]


def test_second_company_material_never_crosses_the_book(drill):
    journey.seed_nonzero_flow(drill.client, drill.headers, drill.ids)
    fields = {
        "occurred_on": journey.DAY,
        "description": "P02合成办公耗材",
        "counterparty": "P02 Synthetic Supplier",
        "amount": "268.10",
        "direction": "expense",
        "payment_status": "unpaid",
        "category": "office",
        "purpose": "办公耗材",
    }
    owner = drill.headers["owner"]
    draft = drill.client.post(
        "/api/intake/drafts",
        headers=owner,
        json={
            "company_id": drill.ids["other_company"],
            "department_id": drill.ids["other_department"],
            "template_id": "procurement_expense",
            "fields": fields,
            "idempotency_key": uuid4().hex,
        },
    )
    assert draft.status_code == 201, draft.text
    draft = draft.json()
    attachment = drill.client.post(
        f"/api/intake/drafts/{draft['id']}/attachments?expected_version={draft['version']}",
        headers=owner,
        files={"file": ("same-name-original.pdf", journey.original_pdf(), "application/pdf")},
    )
    assert attachment.status_code == 200, attachment.text
    current = drill.client.get(f"/api/intake/drafts/{draft['id']}", headers=owner)
    assert current.status_code == 200, current.text
    draft = current.json()
    other = drill.client.post(
        f"/api/intake/drafts/{draft['id']}/complete",
        headers=owner,
        json={
            "expected_version": draft["version"],
            "payload": fields,
            "fields_confirmed": True,
            "submit": True,
            "idempotency_key": uuid4().hex,
        },
    )
    assert other.status_code == 200, other.text
    other_event = other.json()["event"]["id"]

    # 第一账套的会计只持有本企业角色，同名同额材料也不能跨企业读取或出现在列表中。
    accountant = drill.headers["accountant"]
    denied = drill.client.get(f"/api/business/events/{other_event}", headers=accountant)
    assert denied.status_code in {403, 404}, denied.text
    listing = drill.client.get(
        "/api/business/events",
        headers=accountant,
        params={"company_id": drill.ids["company"]},
    )
    assert listing.status_code == 200, listing.text
    payload = listing.json()
    rows = payload
    if isinstance(payload, dict):
        rows = next((value for value in payload.values() if isinstance(value, list)), [])
    assert other_event not in {row["id"] for row in rows}

    # 同一事务所的负责人按事务所范围仍可核对两家企业，证明隔离来自企业授权而非名称。
    allowed = drill.client.get(f"/api/business/events/{other_event}", headers=owner)
    assert allowed.status_code == 200, allowed.text


def test_unfinished_bank_reconciliation_is_visible_before_close(drill):
    """演练指定场景：银行对账未完成时，控制台必须显示未通过，而不是允许关账。"""

    state = journey.seed_nonzero_flow(
        drill.client, drill.headers, drill.ids, stop_before_coverage_review=True
    )
    book = state["book_id"]
    coverages = drill.client.get(
        f"/api/subledger/bank-coverages?book_id={book}",
        headers=drill.headers["reviewer"],
    )
    assert coverages.status_code == 200, coverages.text
    payload = coverages.json()
    rows = payload if isinstance(payload, list) else next(
        (value for value in payload.values() if isinstance(value, list)), []
    )
    pending = [row for row in rows if row["id"] == state["coverage_id"]]
    assert pending, coverages.text
    assert pending[0].get("reviewed_at") in (None, ""), coverages.text
    assert pending[0].get("decision") in (None, ""), coverages.text
