"""Pilot release rehearsal. No real Coolify, credentials, sockets or signing."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import deploy_coolify

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
BACK = ("api", "worker", "assistant", "migration", "batch", "scheduler")
LEGACY = "bugglqxqmyoph5rf1bhcqr7y"


@pytest.mark.parametrize("kind", ["web", "backend"])
def test_preflight_precedes_every_remote_write(kind):
    source = (WORKFLOWS / f"deploy-{kind}.yml").read_text(encoding="utf8")
    job = source.split("\n  deploy:\n")[1]
    assert "environment: pilot" in job
    assert LEGACY not in job and "secrets.COOLIFY_TOKEN" not in job
    assert "PILOT_TARGET_SHA256" in job
    assert job.index("scripts.pilot_target check") < job.index("ssh -f")
    assert job.index("scripts.pilot_target inspect") < job.index("scripts/deploy_coolify.py")
    assert "scripts.pilot_target health" in job
    if kind == "web":
        assert job.index("scripts.pilot_target inspect") < job.index("scp ")
        assert "curl -fsSL" not in job
    else:
        for role in BACK:
            assert f"--required-role {role}" in job
            assert f'"{role}=$' in job


def test_legacy_ocr_cannot_skip_the_release_gate():
    content = (WORKFLOWS / "deploy-paddle.yml").read_text(encoding="utf8")
    assert "push:" not in content and "/api/v1/deploy" not in content
    assert "secrets." not in content


def test_scheduler_and_batch_are_packaged():
    text = (ROOT / "Dockerfile").read_text(encoding="utf8")
    for name in ("run_accounting_batch", "run_accounting_scheduler"):
        assert f"nexus_backend/{name}.py" in text


def test_legacy_cli_refused_before_first_patch(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_TARGET_JSON", raising=False)
    fake = Mock(return_value={"git_commit_sha": "a" * 40})
    monkeypatch.setattr(deploy_coolify.CoolifyClient, "request", fake)
    monkeypatch.setenv("COOLIFY_BASE_URL", "http://127.0.0.1:18000")
    monkeypatch.setenv("COOLIFY_TOKEN", "synthetic")
    assert (
        deploy_coolify.main(
            ["--application", LEGACY, "--commit", "a" * 40, "--out", str(tmp_path / "result.json")]
        )
        == 1
    )
    assert not fake.called


def sample():
    s = (ROOT / "deploy/pilot/target.example.json").read_text(encoding="utf8")
    return json.loads(s.replace(".invalid", ".test"))


def bind(t):
    from scripts import pilot_target as p

    raw = json.dumps(t)
    return {"PILOT_TARGET_JSON": raw, "PILOT_TARGET_SHA256": p.digest(t)}


@pytest.mark.parametrize(
    "bad",
    [
        "pilot",
        "project",
        "mixed",
        "legacy",
        "missing",
        "oldsite",
        "old_db",
        "old_auth",
        "duplicate",
        "template",
        "unsafe",
        "unknown",
    ],
)
def test_refuse_wrong_or_incomplete_target(bad):
    from scripts import pilot_target as p

    t = sample()
    e = bind(t)
    assert p.load_target(e) == t
    if bad == "pilot":
        t["environment"] = "demo"
    elif bad == "project":
        t["project_uuid"] = "../bad"
    elif bad == "mixed":
        t["bucket"] = "other"
        e["PILOT_TARGET_JSON"] = json.dumps(t)
    elif bad == "legacy":
        t["apps"]["worker"]["uuid"] = LEGACY
    elif bad == "missing":
        del t["apps"]["scheduler"]
    elif bad == "oldsite":
        t["apps"]["web"]["url"] = "https://kuaiji.flydao.top"
        t["apps"]["api"]["url"] = "https://kuaiji.flydao.top/api"
    elif bad == "old_db":
        t["db_host"] = t["protected"]["db_host"]
    elif bad == "old_auth":
        t["supabase_url"] = t["protected"]["supabase_url"]
    elif bad == "duplicate":
        t["apps"]["migration"]["uuid"] = t["apps"]["assistant"]["uuid"]
    elif bad == "template":
        t = json.loads((ROOT / "deploy/pilot/target.example.json").read_bytes())
    elif bad == "unsafe":
        t["registry"] += "'\nkey"
    elif bad == "unknown":
        t["password"] = "NEVER_PRINT"
    with pytest.raises(p.Blocked) as ex:
        p.load_target(e if bad == "mixed" else bind(t))
    assert "NEVER_PRINT" not in str(ex.value)


def runtime(role, t):
    from scripts import pilot_target as p

    return {
        k: v.replace("REPLACE_SECRET", "syntheticprivatevalue")
        for k, v in p.template(t, role).items()
    }


class Platform:
    def __init__(self, t):
        self.t = t
        self.calls = []
        self.env = {role: runtime(role, t) for role in BACK}
        self.apps = {
            r: dict(
                uuid=x["uuid"],
                environment_id=19,
                fqdn=x["url"],
                settings={"is_auto_deploy_enabled": False},
            )
            for r, x in t["apps"].items()
        }
        self.apps["web"]["docker_registry_image_name"] = t["registry"] + "/kuaiji-web"

    def request(self, method, path):
        self.calls.append((method, path))
        assert method == "GET"
        if path == f"/api/v1/projects/{self.t['project_uuid']}/environments":
            return {"items": [{"id": 19, "name": "pilot"}]}
        role = next(r for r, x in self.t["apps"].items() if path.split("/")[4] == x["uuid"])
        if path.endswith("/envs"):
            return {
                "items": [
                    dict(key=k, value=v, is_preview=False, is_runtime=True, is_buildtime=False)
                    for k, v in self.env.get(role, {}).items()
                ]
            }
        return self.apps[role]


def test_all_targets_are_checked_together():
    from scripts import pilot_target as p
    from scripts.check_demo_deployment import inspect_configuration

    t = sample()
    client = Platform(t)
    p.inspect(t, client)
    for role, x in client.apps.items():
        assert ("GET", f"/api/v1/applications/{x['uuid']}") in client.calls
        if role != "web":
            assert not [
                r.name for r in inspect_configuration(client.env[role], role) if r.state == "error"
            ]


@pytest.mark.parametrize(
    "bad",
    [
        "project",
        "domain",
        "web_image",
        "role",
        "worker_db",
        "admin",
        "tls",
        "override",
        "MFA",
        "login",
        "bucket",
        "storage",
        "token",
        "invitation",
        "notify",
        "model",
        "seed",
        "auth",
        "db",
        "duplicate",
        "hidden",
        "unified",
        "web_env",
    ],
)
def test_mixed_remote_environment_blocks_before_patch(bad):
    from scripts import pilot_target as p

    t = sample()
    c = Platform(t)
    api = c.env["api"]
    if bad == "project":
        c.apps["web"]["environment_id"] = 22
    if bad == "domain":
        c.apps["batch"]["fqdn"] = "https://other.test"
    if bad == "web_image":
        c.apps["web"]["docker_registry_image_name"] = "other/image"
    if bad == "role":
        c.env["migration"]["ACCOUNTING_SERVICE_ROLE"] = "api"
    if bad == "worker_db":
        c.env["worker"]["ACCOUNTING_WORKER_DATABASE_URL"] = c.env["batch"][
            "ACCOUNTING_WORKER_DATABASE_URL"
        ]
    if bad == "admin":
        api["ACCOUNTING_PROJECTION_DATABASE_URL"] = "NEVER_PRINT"
    if bad == "tls":
        api["ACCOUNTING_DATABASE_URL"] += "&sslmode=disable"
    if bad == "override":
        api["ACCOUNTING_DATABASE_URL"] += "&host=legacy.test"
    if bad == "MFA":
        api["ACCOUNTING_MFA_ENFORCE"] = "warn"
    if bad == "login":
        api["ACCOUNTING_AUTH_MODE"] = "local"
    if bad == "bucket":
        c.env["worker"]["ACCOUNTING_STORAGE_BUCKET"] = "demo"
    if bad == "storage":
        api["ACCOUNTING_STORAGE_SUPABASE_URL"] = "https://demo.test"
    if bad == "token":
        api["ACCOUNTING_METRICS_REQUIRE_TOKEN"] = "0"
    if bad == "invitation":
        api["ACCOUNTING_INVITATION_CHANNEL"] = "smtp"
    if bad == "notify":
        c.env["worker"]["DELIVERY_CHANNEL"] = "smtp_tls"
    if bad == "model":
        c.env["assistant"]["ACCOUNTING_AI_CHAT_API_KEY"] = "NEVER_PRINT"
    if bad == "seed":
        api["ACCOUNTING_SEED"] = "1"
    if bad == "auth":
        api["ACCOUNTING_SUPABASE_URL"] = "https://demo.test"
    if bad == "db":
        api["ACCOUNTING_DATABASE_URL"] = "sqlite://NEVER_PRINT"
    if bad == "hidden":
        api["ACCOUNTING_DATABASE_URL"] = "******"
    if bad == "unified":
        c.env["worker"]["ACCOUNTING_UNIFIED_ROLES"] = "batch,assistant"
    if bad == "web_env":
        c.env["web"] = {"ACCOUNTING_STORAGE_SERVER_KEY": "NEVER_PRINT"}
    if bad == "duplicate":
        get = c.request

        def dup(method, path):
            row = get(method, path)
            if path.endswith("/envs") and row["items"]:
                row["items"].append(row["items"][0])
            return row

        c.request = dup
    with pytest.raises(p.Blocked) as ex:
        p.inspect(t, c)
    assert "NEVER_PRINT" not in str(ex.value)
    assert all(method == "GET" for method, _ in c.calls)


def test_health_needs_production_identity_and_build():
    from scripts import pilot_target as p

    t = sample()
    health = {"status": "ok", "storage": "postgres", "auth": "supabase"}
    build = {"role": "api", "commit": "a" * 40, "version": "1.0"}

    def fetch(url):
        return (
            200,
            {"content-type": "application/json"},
            json.dumps(build if url.endswith("/build") else health).encode(),
        )

    p.health(t, "a" * 40, "1.0", fetch)
    for key, val in [("auth", "local"), ("storage", "sqlite")]:
        with pytest.raises(p.Blocked):
            health[key] = val
            p.health(t, "a" * 40, "1.0", fetch)
        health[key] = "supabase" if key == "auth" else "postgres"
    with pytest.raises(p.Blocked):
        p.health(t, "b" * 40, "1.0", fetch)


def test_frozen_candidate_rejects_conflict_and_missing_dependencies():
    from scripts import pilot_candidate as pc

    with pytest.raises(ValueError, match="conflict"):
        pc.overlay({"x": b"before"}, {"x": b"up"}, {"x": b"mine"})
    assert pc.overlay({"x": b"before"}, {"x": b"up"}, {"x": b"up"}) == {"x": b"up"}
    for path in pc.REQUIRED:
        files = {name: b"data" for name in pc.REQUIRED if name != path}
        with pytest.raises(ValueError, match="missing"):
            pc.require_delivery(files)
    assert "nexus_backend/app/workspace/bank_tasks.py" in pc.REQUIRED
    assert "nexus_backend/migrations/postgres/393_case_accounting_collector.sql" in pc.REQUIRED


def test_frozen_candidate_cannot_sign_or_disguise_changed_sql():
    from scripts import pilot_candidate as pc

    review = {
        "schema": "migration-release-review-v1",
        "status": "pending_human_review",
        "reviewed_by": None,
        "reviewed_at": None,
        "candidate_migration_sha256": "c" * 64,
    }
    pc.require_pending(review, "c" * 64)
    for key, val in [
        ("status", "verified"),
        ("reviewed_by", "admin"),
        ("reviewed_at", "today"),
        ("candidate_migration_sha256", "a" * 64),
    ]:
        with pytest.raises(ValueError):
            pc.require_pending(review | {key: val}, "c" * 64)


def test_five_roles_and_393_checked_on_both_servers():
    job = (
        (WORKFLOWS / "accounting.yml")
        .read_text(encoding="utf8")
        .split("  ak05-postgres-gate:\n")[1]
    )
    job = job.split("--junitxml=tmp_test/ak05-ci-reports/desk-comparison.xml")[0].rsplit(
        "python scripts/test_accounting_postgres_isolated.py", 1
    )[1]
    assert "test_t77_handoffs_postgres.py" in job
    assert "test_t90_pilot_roles_postgres.py" in job
    assert "-p scripts.qa_no_skip" in job


def test_no_false_positive_on_overridden_credentials_or_platform_identity():
    from scripts import pilot_target as p

    t = sample()
    urls = {f"RELEASE_{role.upper()}_HEALTH_URL": url for role, url in p.probes(t).items()}
    assert p.workflow_settings(t, urls)["PILOT_APP_WEB"] == t["apps"]["web"]["uuid"]
    for k in urls:
        with pytest.raises(p.Blocked):
            p.workflow_settings(t, urls | {k: "https://other.test/healthz"})
    for key, value in [
        ("ACCOUNTING_STORAGE_SERVER_KEY", "sb_secret_*****************"),
        ("ACCOUNTING_METRICS_TOKEN", "REPLACE_SECRET"),
        ("ACCOUNTING_DB_PATH", "local.db"),
    ]:
        with pytest.raises(p.Blocked):
            p.check_runtime(t, "api", runtime("api", t) | {key: value})
    for role in BACK:
        client = Platform(t)
        client.apps[role]["is_auto_deploy_enabled"] = True
        with pytest.raises(p.Blocked):
            p.inspect(t, client)


def test_no_deployment_on_late_role_mismatch(monkeypatch, tmp_path):
    from scripts import pilot_target as p

    t = sample()
    for k, v in bind(t).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("COOLIFY_TOKEN", "synthetic")
    monkeypatch.setenv("COOLIFY_BASE_URL", p.TUNNEL)
    client = Platform(t)
    client.env["scheduler"]["ACCOUNTING_ADMIN_DATABASE_URL"] = "NEVER_PRINT"
    monkeypatch.setattr(deploy_coolify, "CoolifyClient", lambda *args: client)
    out = tmp_path / "result.json"
    assert (
        deploy_coolify.main(
            [
                "--application",
                t["apps"]["api"]["uuid"],
                "--pilot-role",
                "api",
                "--commit",
                "a" * 40,
                "--out",
                str(out),
            ]
        )
        == 1
    )
    assert [x for x in client.calls if x[0] != "GET"] == []
    assert "NEVER_PRINT" not in out.read_text()


def test_local_planning_docs_and_rendered_profile_are_not_live_credentials():
    from scripts import pilot_target as p

    guide = (ROOT / "docs/ops/PILOT_RUNBOOK_T88_T91.md").read_text(encoding="utf8")
    for key in (
        "T88",
        "T89",
        "T90",
        "T91",
        "T47",
        "T65",
        "PILOT_TARGET_JSON",
        "PILOT_TARGET_SHA256",
        "RPO",
        "RTO",
        "393",
    ):
        assert key in guide
    t = sample()
    for role in BACK:
        with pytest.raises(p.Blocked):
            p.check_runtime(t, role, p.template(t, role))
