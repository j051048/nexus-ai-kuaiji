"""R04: legacy endpoint ownership must never be guessed into a tenant or shared.

The fixture builds a database at the last pre-ownership migration (238), seeds
legacy rows through the same tables the old application wrote, then opens it
normally so migration 239 classifies them.  Only a single firm-manager
membership for the recorded creator may attach a legacy endpoint to a firm;
an explicit declaration is the only way to make one shared.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.accounting.database as accounting_database
from app.accounting.database import Database
from app.intelligence.endpoint_ownership import (
    PENDING_BLOCK_MESSAGE,
    declare_shared,
    inventory,
)
from app.intelligence.endpoints import (
    AIEndpointPolicyService,
    CapabilityCreate,
    CompanyPolicyUpdate,
    EndpointCreate,
)

A, B = "firm-a", "firm-b"
MGR_A, MGR_B = "user-mgr-a", "user-mgr-b"
DUAL, STRANGER = "user-dual", "user-stranger"


def _migrate_to_238(tmp_path, monkeypatch):
    source = accounting_database.MIGRATIONS / "sqlite"
    target = tmp_path / "migrations" / "sqlite"
    target.mkdir(parents=True)
    for path in sorted(source.glob("[0-9][0-9][0-9]_*.sql")):
        if int(path.name.split("_", 1)[0]) <= 238:
            shutil.copy2(path, target / path.name)
    original = accounting_database.MIGRATIONS
    monkeypatch.setattr(accounting_database, "MIGRATIONS", tmp_path / "migrations")
    # The session template is built once with the production migration path.
    # This test must observe the historical database, so it has to apply the
    # truncated set itself instead of receiving the fully migrated copy.
    monkeypatch.setenv("ACCOUNTING_TEST_SCHEMA_TEMPLATE", "0")
    try:
        db = Database(tmp_path / "r04.db")
        db.close()
    finally:
        monkeypatch.setattr(accounting_database, "MIGRATIONS", original)
    return tmp_path / "r04.db"


def _endpoint(conn, endpoint_id, host, created_by, firm_id=None):
    conn.execute(
        "INSERT INTO ai_trusted_endpoints(id,protocol,host,port,path_prefix,service_identity,"
        "allow_http,allow_private,active,version,reason,created_by,created_at,firm_id) "
        "VALUES(?,?,?,?,?,?,?,?,1,1,?,?,?,?)",
        (
            endpoint_id,
            "https",
            host,
            443,
            "/v1",
            "synthetic-" + endpoint_id,
            0,
            0,
            "R04 合成端点",
            created_by,
            "2026-10-01T00:00:00Z",
            firm_id,
        ),
    )
    conn.execute(
        "INSERT INTO ai_endpoint_capabilities(endpoint_id,scenario,model,response_format,"
        "supports_image,context_limit,output_limit,timeout_seconds,auth_mode,pricing_version,"
        "data_location,active,version,reason,created_at) "
        "VALUES(?,?,?,?,0,128000,4096,45,'none','','local',1,1,?,?)",
        (endpoint_id, "chat", "synthetic-model", "json_schema", "R04 合成能力", "2026-10-01T00:00:00Z"),
    )


def _seed_pre_upgrade(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.executemany(
        "INSERT INTO firms(id,name) VALUES(?,?)",
        [(A, "事务所A"), (B, "事务所B")],
    )
    conn.executemany(
        "INSERT INTO users(id,name,active,email) VALUES(?,?,1,?)",
        [
            (MGR_A, "A管理员", "mgr-a@example.test"),
            (MGR_B, "B管理员", "mgr-b@example.test"),
            (DUAL, "跨所创建人", "dual@example.test"),
            (STRANGER, "普通成员", "stranger@example.test"),
            # Legacy rows keep a NOT NULL created_by; an empty value is how the
            # old writers represented "creator unknown", so keep the FK whole.
            ("", "未知创建人", ""),
        ],
    )
    conn.executemany(
        "INSERT INTO memberships(firm_id,user_id,role) VALUES(?,?,?)",
        [
            (A, MGR_A, "owner"),
            (B, MGR_B, "owner"),
            (A, DUAL, "owner"),
            (B, DUAL, "admin"),
            (A, STRANGER, "operator"),
        ],
    )
    conn.executemany(
        "INSERT INTO companies(id,name,tax_id) VALUES(?,?,'')",
        [("company-a", "客户A"), ("company-b", "客户B")],
    )
    conn.executemany(
        "INSERT INTO firm_clients(firm_id,company_id,status) VALUES(?,?,'active')",
        [(A, "company-a"), (B, "company-b")],
    )
    _endpoint(conn, "ep-a", "a.example.test", MGR_A)
    _endpoint(conn, "ep-b", "b.example.test", MGR_B)
    _endpoint(conn, "ep-dual", "dual.example.test", DUAL)
    _endpoint(conn, "ep-missing", "missing.example.test", "")
    _endpoint(conn, "ep-weak", "weak.example.test", STRANGER)
    _endpoint(conn, "ep-firm", "firm.example.test", STRANGER, firm_id=A)
    conn.commit()
    conn.close()


@pytest.fixture()
def upgraded(tmp_path, monkeypatch):
    path = _migrate_to_238(tmp_path, monkeypatch)
    _seed_pre_upgrade(path)
    db = Database(path)
    service = AIEndpointPolicyService(db)
    yield SimpleNamespace(path=path, db=db, service=service)
    db.close()


def _actor(user_id, firm_id):
    return SimpleNamespace(user_id=user_id, firm_id=firm_id)


def _rows(service, actor):
    return {row["id"]: row for row in service.list_endpoints(actor)}


def test_upgrade_never_guesses_history_from_current_membership(upgraded):
    with upgraded.db.transaction() as conn:
        rows = {
            row["id"]: row
            for row in conn.execute(
                "SELECT id,firm_id,ownership,ownership_reason FROM ai_trusted_endpoints"
            ).fetchall()
        }
    # A single current manager membership is not proof: the creator may have
    # managed another firm when the endpoint was registered, or moved since.
    for endpoint_id in ("ep-a", "ep-b"):
        assert (rows[endpoint_id]["firm_id"], rows[endpoint_id]["ownership"]) == (
            None,
            "pending",
        )
        assert rows[endpoint_id]["ownership_reason"] == "historical_membership_ambiguous"
    assert rows["ep-firm"]["ownership_reason"] == "existing_firm_scope"
    assert (rows["ep-firm"]["firm_id"], rows["ep-firm"]["ownership"]) == (A, "firm")
    for endpoint_id, reason in (
        ("ep-dual", "creator_in_multiple_firms"),
        ("ep-missing", "missing_creator"),
        ("ep-weak", "creator_not_manager"),
    ):
        assert rows[endpoint_id]["ownership"] == "pending"
        assert rows[endpoint_id]["ownership_reason"] == reason
        assert rows[endpoint_id]["firm_id"] is None


def test_pending_endpoints_are_hidden_from_every_firm(upgraded):
    seen_a = _rows(upgraded.service, _actor(MGR_A, A))
    seen_b = _rows(upgraded.service, _actor(MGR_B, B))
    assert set(seen_a) == {"ep-firm"}
    assert seen_b == {}
    for pending in ("ep-a", "ep-b", "ep-dual", "ep-missing", "ep-weak"):
        assert pending not in seen_a
        assert pending not in seen_b
    with pytest.raises(Exception) as error:
        upgraded.service.get_endpoint(_actor(MGR_A, A), "ep-dual")
    assert getattr(error.value, "status_code", 404) == 404
    with pytest.raises(Exception) as error:
        upgraded.service.get_endpoint(_actor(MGR_B, B), "ep-a")
    assert getattr(error.value, "status_code", 404) == 404


def test_policy_cannot_select_a_pending_endpoint(upgraded):
    with pytest.raises(Exception) as error:
        upgraded.service.update_policy(
            _actor(MGR_A, A),
            "company-a",
            CompanyPolicyUpdate(
                allowed_scenarios=["chat"],
                allowed_data_categories=["chat"],
                allowed_endpoint_ids=["ep-dual"],
                reason="R04 选择待确认端点",
            ),
        )
    assert PENDING_BLOCK_MESSAGE in str(error.value)


def test_existing_policy_referencing_pending_blocks_before_egress(upgraded):
    with upgraded.db.transaction(write=True, actor=_actor(MGR_A, A)) as conn:
        conn.execute(
            "INSERT INTO ai_company_policies(firm_id,company_id,version,managed,local_only,"
            "allowed_scenarios_json,allowed_data_categories_json,allowed_endpoint_ids_json,"
            "reason,updated_by,updated_at) VALUES(?,?,1,1,0,?,?,?,?,?,?)",
            (
                A,
                "company-a",
                json.dumps(["chat"]),
                json.dumps(["chat"]),
                json.dumps(["ep-dual"]),
                "R04 旧策略引用待确认端点",
                MGR_A,
                "2026-10-01T00:00:00Z",
            ),
        )
        with pytest.raises(Exception) as error:
            upgraded.service.check_send(
                conn,
                _actor(MGR_A, A),
                "company-a",
                "chat",
                {"chat"},
                "https://dual.example.test/v1",
                "synthetic-model",
                auth_present=False,
            )
    assert PENDING_BLOCK_MESSAGE in str(error.value)


def test_explicit_declaration_is_required_before_sharing(upgraded):
    seen_a = _rows(upgraded.service, _actor(MGR_A, A))
    assert "ep-missing" not in seen_a
    with upgraded.db.transaction(write=True, actor=_actor(MGR_A, A)) as conn:
        result = declare_shared(
            conn,
            protocol="https",
            host="missing.example.test",
            port=443,
            path_prefix="/v1",
            reason="R04 平台级共享端点，已由平台管理员确认",
            declared_by="platform-operator",
        )
    assert result["promoted"] == 1
    seen_a = _rows(upgraded.service, _actor(MGR_A, A))
    seen_b = _rows(upgraded.service, _actor(MGR_B, B))
    assert "ep-missing" in seen_a and "ep-missing" in seen_b
    for actor, firm in ((_actor(MGR_A, A), A), (_actor(MGR_B, B), B)):
        upgraded.service.update_policy(
            actor,
            "company-a" if firm == A else "company-b",
            CompanyPolicyUpdate(
                allowed_scenarios=["chat"],
                allowed_data_categories=["chat"],
                allowed_endpoint_ids=["ep-missing"],
                reason="R04 共享端点授权",
            ),
        )
    with upgraded.db.transaction() as conn:
        evidence = upgraded.service.check_send(
            conn,
            _actor(MGR_B, B),
            "company-b",
            "chat",
            {"chat"},
            "https://missing.example.test/v1",
            "synthetic-model",
            auth_present=False,
        )
    assert evidence["endpoint_id"] == "ep-missing"


def test_declaration_never_moves_a_firm_endpoint_to_shared(upgraded):
    with upgraded.db.transaction(write=True, actor=_actor(MGR_A, A)) as conn:
        result = declare_shared(
            conn,
            protocol="https",
            host="firm.example.test",
            port=443,
            path_prefix="/v1",
            reason="R04 不应把已归属端点改为共享",
            declared_by="platform-operator",
        )
        row = conn.execute(
            "SELECT firm_id,ownership FROM ai_trusted_endpoints WHERE id='ep-firm'"
        ).fetchone()
    assert result["promoted"] == 0
    assert row["firm_id"] == A
    assert row["ownership"] == "firm"


def test_new_endpoint_is_firm_scoped_and_invisible_to_another_firm(upgraded):
    created = upgraded.service.create_endpoint(
        _actor(MGR_A, A),
        EndpointCreate(
            protocol="https",
            host="new.example.test",
            port=443,
            path_prefix="/v1",
            service_identity="synthetic-new",
            capabilities=[
                CapabilityCreate(
                    scenario="chat",
                    model="synthetic-model",
                    data_location="local",
                    auth_mode="none",
                    reason="R04 新建端点",
                )
            ],
            reason="R04 新建端点",
        ),
    )
    assert created["ownership"] == "firm"
    assert created["firm_id"] == A
    assert "new" not in "".join(_rows(upgraded.service, _actor(MGR_B, B)))
    with pytest.raises(Exception):
        upgraded.service.get_endpoint(_actor(MGR_B, B), created["id"])


def test_inventory_reports_counts_and_never_leaks_credentials(upgraded):
    with upgraded.db.transaction() as conn:
        report = inventory(conn)
    assert report["schema"] == "ai-endpoint-ownership-inventory-v1"
    assert report["counts"]["firm"] == 1
    assert report["counts"]["pending"] == 5
    assert report["counts"]["shared"] == 0
    reasons = {row["ownership_reason"] for row in report["pending"]}
    assert reasons == {
        "historical_membership_ambiguous",
        "creator_in_multiple_firms",
        "missing_creator",
        "creator_not_manager",
    }
    rendered = json.dumps(report, ensure_ascii=False)
    assert "secret" not in rendered.lower()
    assert "token" not in rendered.lower()


def _cli_module():
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "scripts" / "ai_endpoint_ownership.py"
    spec = importlib.util.spec_from_file_location("r04_ownership_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_postgres_audit_fails_closed_instead_of_reporting_blocked(monkeypatch):
    cli = _cli_module()

    def unavailable(dsn):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(cli, "inventory_postgres", unavailable)
    assert cli._audit(SimpleNamespace(db="postgresql://role@db.example/accounting")) == 2


def test_postgres_audit_uses_the_read_only_inventory(monkeypatch):
    cli = _cli_module()
    seen = {}

    def available(dsn):
        seen["dsn"] = dsn
        return {
            "schema": "ai-endpoint-ownership-inventory-v1",
            "database": "postgresql",
            "read_only": True,
            "counts": {"firm": 2, "shared": 1, "pending": 3},
        }

    monkeypatch.setattr(cli, "inventory_postgres", available)
    assert cli._audit(SimpleNamespace(db="postgres://role@db.example/accounting")) == 0
    assert seen["dsn"] == "postgres://role@db.example/accounting"


def test_two_firms_may_register_the_same_supplier_url(upgraded):
    def payload(identity):
        return EndpointCreate(
            protocol="https",
            host="shared-supplier.example.test",
            port=443,
            path_prefix="/v1",
            service_identity=identity,
            capabilities=[
                CapabilityCreate(
                    scenario="chat",
                    model="synthetic-model",
                    data_location="local",
                    auth_mode="none",
                    reason="R04 同名供应商 URL",
                )
            ],
            reason="R04 同名供应商 URL",
        )

    a = upgraded.service.create_endpoint(_actor(MGR_A, A), payload("firm-a"))
    b = upgraded.service.create_endpoint(_actor(MGR_B, B), payload("firm-b"))
    # First-come shared registration: B receives an alias to A's row and can
    # read/use it, but the original owner is never rewritten or invented.
    assert a["firm_id"] == A
    assert b["id"] == a["id"] and b["firm_id"] == A
    assert upgraded.service.get_endpoint(_actor(MGR_B, B), a["id"])["id"] == a["id"]
    with pytest.raises(Exception, match="已在可信目录"):
        upgraded.service.create_endpoint(_actor(MGR_A, A), payload("firm-a-again"))
    with pytest.raises(Exception, match="已在可信目录"):
        upgraded.service.create_endpoint(_actor(MGR_B, B), payload("firm-b-again"))
