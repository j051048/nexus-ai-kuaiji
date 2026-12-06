"""P0-02A: 管理员 MFA 一致性、生产外发默认阻断、AI 端点目录按事务所隔离。"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.auth import AuthError, AuthSettings, Identity
from app.auth.admin_security import (
    HIGH_RISK_ACTIONS,
    admin_mfa_required,
    requires_admin_mfa,
)
from app.main import create_app
from app.accounting.directory import DirectoryService
from app.accounting.models import CompanyCreate, FirmCreate
from app.intelligence.endpoint_ownership import declare_shared
from app.intelligence.endpoints import (
    AIEndpointPolicyService,
    CapabilityCreate,
    CompanyPolicyUpdate,
    EndpointCreate,
)
from test_business import business
from test_business_api import client
from test_intelligence_workflow import ai_case, create_event, extract, handoff, propose
from test_model_cost_workflow import cost_case
from test_stage15_assistant_meter import chat_case, question


class _FakeIdentityProvider:
    __test__ = False

    def __init__(self, aal: str):
        self.aal = aal

    def authenticate(self, token):
        if token != "synthetic-token":
            raise AuthError("invalid token", 401)
        return Identity("admin-1", "admin@example.test", "管理员", aal=self.aal)



def _capability(model: str, scenario: str = "chat") -> CapabilityCreate:
    return CapabilityCreate(
        scenario=scenario,
        model=model,
        data_location="测试本地机房",
        reason="合成测试端点能力",
    )


@pytest.fixture
def two_firms(business):
    directory: DirectoryService = business.directory
    identity = SimpleNamespace(
        user_id="owner-b", display_name="owner-b", email="owner-b@example.test"
    )
    directory.register_identity(identity)
    firm_b = directory.create_firm(identity.user_id, FirmCreate(name="第二家事务所"))
    manager_b = SimpleNamespace(user_id=identity.user_id, firm_id=firm_b["id"])
    company_b = directory.create_company(manager_b, CompanyCreate(name="B 客户企业"))
    return SimpleNamespace(
        manager_b=manager_b,
        firm_b=firm_b,
        company_b=company_b,
        service=AIEndpointPolicyService(business.db),
    )


@pytest.fixture
def endpoint_a(business):
    service = AIEndpointPolicyService(business.db)
    return service.create_endpoint(
        business.manager,
        EndpointCreate(
            host="ai-a.example.test",
            service_identity="A 事务所私有端点",
            capabilities=[_capability("model-a")],
            reason="A 事务所自建端点",
        ),
    )


def test_auth_config_reports_the_actual_enforcement(client, monkeypatch):
    monkeypatch.setenv("ACCOUNTING_MFA_ENFORCE", "enforce")
    config = client.get("/api/auth/config").json()
    assert config["admin_mfa_enforcement"] == "enforce"
    # 本地演示身份没有第二因子，UI 不能因此宣称“强制二次验证”。
    assert config["admin_requires_mfa"] is False


@pytest.mark.parametrize(
    "mode,enforcement,expected",
    [
        ("supabase", "enforce", True),
        ("supabase", "warn", False),
        ("supabase", "off", False),
        ("local", "enforce", False),
    ],
)
def test_admin_mfa_required_matches_the_server_guard(mode, enforcement, expected):
    assert admin_mfa_required(mode, {"ACCOUNTING_MFA_ENFORCE": enforcement}) is expected


def test_ai_endpoint_writes_need_step_up_but_reads_do_not():
    assert requires_admin_mfa("/api/operations/ai/endpoints", "POST") is True
    assert requires_admin_mfa("/api/operations/ai/endpoints", "GET") is False
    # 新增写入口不应通过扩大 HIGH_RISK_ACTIONS 来实现（文档与既有测试绑定 5 条）。
    assert len(HIGH_RISK_ACTIONS) == 5


def _supabase_app(tmp_path, monkeypatch, aal: str):
    monkeypatch.setattr("app.main.validate_environment", lambda settings, path: False)
    settings = AuthSettings(
        "supabase", "https://project.supabase.co", "sb_publishable_synthetic"
    )
    return create_app(
        tmp_path / "mfa.db",
        seed=True,
        auth_settings=settings,
        authenticator=_FakeIdentityProvider(aal),
        attachment_root=tmp_path / "attachments",
    )


@pytest.mark.parametrize(
    "enforcement,aal,blocks",
    [
        ("enforce", "aal1", True),
        ("enforce", "aal2", False),
        ("warn", "aal1", False),
        ("off", "aal1", False),
    ],
)
def test_admin_gate_enforces_exactly_the_reported_policy(
    tmp_path, monkeypatch, enforcement, aal, blocks
):
    monkeypatch.setenv("ACCOUNTING_MFA_ENFORCE", enforcement)
    app = _supabase_app(tmp_path, monkeypatch, aal)
    headers = {"authorization": "Bearer synthetic-token"}
    with TestClient(app, base_url="http://127.0.0.1") as browser:
        config = browser.get("/api/auth/config").json()
        assert config["admin_mfa_enforcement"] == enforcement
        assert config["admin_requires_mfa"] is (enforcement == "enforce")
        response = browser.post("/api/operations/ai/endpoints", headers=headers, json={})
        if blocks:
            assert response.status_code == 403
            assert response.json()["code"] == "admin_mfa_required"
        else:
            assert not (
                response.status_code == 403
                and response.json().get("code") == "admin_mfa_required"
            )



def test_production_ocr_stops_before_the_provider_is_called(ai_case, monkeypatch):
    monkeypatch.setenv("ACCOUNTING_ENV", "production")
    event = create_event(ai_case)
    with pytest.raises(AccountingError) as denied:
        extract(ai_case, event)
    assert denied.value.status == 403
    assert ai_case.provider.extract_calls == 0


def test_production_journal_suggestion_stops_before_the_provider(ai_case, monkeypatch):
    event = create_event(ai_case)
    extract(ai_case, event)
    receipt = handoff(ai_case, event)
    monkeypatch.setenv("ACCOUNTING_ENV", "production")
    with pytest.raises(AccountingError) as denied:
        propose(ai_case, receipt["draft_id"])
    assert denied.value.status == 403
    assert ai_case.provider.proposal_calls == 0


def test_production_chat_stops_before_the_provider(chat_case, monkeypatch):
    c = chat_case
    actor, conversation, turn = question(c)
    monkeypatch.setenv("ACCOUNTING_ENV", "production")
    c.chat_worker.run_once()
    row = c.chat_service.turn(actor, conversation["id"], turn["id"])["turn"]
    assert c.chat_provider.calls == 0
    assert row["status"] == "failed" and row["error_code"] == "policy_rejected"


def test_a_firm_cannot_read_use_or_list_another_firms_endpoint(
    business, two_firms, endpoint_a
):
    service = two_firms.service
    assert endpoint_a["firm_id"] == business.manager.firm_id

    theirs = service.list_endpoints(two_firms.manager_b)
    assert endpoint_a["id"] not in {item["id"] for item in theirs}

    with pytest.raises(AccountingError) as missing:
        service.get_endpoint(two_firms.manager_b, endpoint_a["id"])
    assert missing.value.status == 404

    with pytest.raises(AccountingError) as rejected:
        service.update_policy(
            two_firms.manager_b,
            two_firms.company_b["id"],
            CompanyPolicyUpdate(
                managed=True,
                allowed_scenarios=["chat"],
                allowed_data_categories=["chat"],
                allowed_endpoint_ids=[endpoint_a["id"]],
                reason="试图引用另一事务所端点",
            ),
        )
    assert rejected.value.status == 409

    own = service.create_endpoint(
        two_firms.manager_b,
        EndpointCreate(
            host="ai-b.example.test",
            service_identity="B 事务所私有端点",
            capabilities=[_capability("model-b")],
            reason="B 事务所自建端点",
        ),
    )
    service.update_policy(
        two_firms.manager_b,
        two_firms.company_b["id"],
        CompanyPolicyUpdate(
            managed=True,
            allowed_scenarios=["chat"],
            allowed_data_categories=["chat"],
            allowed_endpoint_ids=[own["id"]],
            reason="B 事务所授权自有端点",
        ),
    )
    with business.db.transaction() as conn:
        evidence = service.check_send(
            conn,
            two_firms.manager_b,
            two_firms.company_b["id"],
            "chat",
            {"chat"},
            "https://ai-b.example.test/v1",
            "model-b",
            True,
        )
    assert evidence["endpoint_id"] == own["id"]

    # A 也不能反向使用 B 的端点。
    with pytest.raises(AccountingError) as reverse:
        service.update_policy(
            business.manager,
            business.company["id"],
            CompanyPolicyUpdate(
                managed=True,
                allowed_scenarios=["chat"],
                allowed_data_categories=["chat"],
                allowed_endpoint_ids=[own["id"]],
                reason="试图引用 B 事务所端点",
            ),
        )
    assert reverse.value.status == 409


def test_platform_shared_endpoint_is_readable_by_both_firms(business, two_firms):
    service = two_firms.service
    with business.db.transaction(write=True, actor=business.manager) as conn:
        conn.execute(
            "INSERT INTO ai_trusted_endpoints(id,firm_id,protocol,host,port,path_prefix,"
            "service_identity,allow_http,allow_private,active,version,reason,created_by,created_at) "
            "VALUES(?,NULL,'https','shared.example.test',443,'','平台共享端点',0,0,1,1,"
            "'迁移种入的平台共享端点',?,'2026-12-03T00:00:00Z')",
            ("shared-endpoint", business.manager.user_id),
        )
        conn.execute(
            "INSERT INTO ai_endpoint_capabilities(endpoint_id,scenario,model,response_format,"
            "supports_image,context_limit,output_limit,timeout_seconds,auth_mode,pricing_version,"
            "data_location,active,version,reason,created_at) "
            "VALUES(?,'chat','shared-model','json_schema',0,128000,4096,45,'bearer','',"
            "'平台共享机房',1,1,'平台共享端点能力','2026-12-03T00:00:00Z')",
            ("shared-endpoint",),
        )
        # A NULL firm_id is not proof of sharing.  R04 requires an explicit,
        # audited declaration before another firm may see or use the endpoint.
        declare_shared(
            conn,
            protocol="https",
            host="shared.example.test",
            port=443,
            path_prefix="",
            reason="平台管理员确认该端点为所有事务所共享",
            declared_by="platform-operator",
        )

    for manager, company in (
        (business.manager, business.company),
        (two_firms.manager_b, two_firms.company_b),
    ):
        ids = {item["id"] for item in service.list_endpoints(manager)}
        assert "shared-endpoint" in ids
        policy = service.update_policy(
            manager,
            company["id"],
            CompanyPolicyUpdate(
                managed=True,
                allowed_scenarios=["chat"],
                allowed_data_categories=["chat"],
                allowed_endpoint_ids=["shared-endpoint"],
                reason="使用平台共享端点",
            ),
        )
        assert policy["managed"] is True
        with business.db.transaction() as conn:
            evidence = service.check_send(
                conn,
                manager,
                company["id"],
                "chat",
                {"chat"},
                "https://shared.example.test/v1",
                "shared-model",
                True,
            )
        assert evidence["endpoint_id"] == "shared-endpoint"
