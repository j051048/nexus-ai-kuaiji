"""The running process must say which immutable build it is."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "nexus_backend"))

from app import build_identity as identity  # noqa: E402
from app.main import app  # noqa: E402
from test_business_api import client, auth  # noqa: E402,F401
import run_accounting_service as runner  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def test_package_version_has_one_source():
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert identity.APP_VERSION == package["version"]
    assert app.version == package["version"]


def test_default_identity_is_unknown_not_a_fake_version(monkeypatch):
    for name in (
        *identity._COMMIT_SOURCES,
        "ACCOUNTING_BUILD_VERSION",
        "ACCOUNTING_SERVICE_ROLE",
    ):
        monkeypatch.delenv(name, raising=False)
    assert identity.build_identity("api") == {
        "version": identity.APP_VERSION,
        "commit": "unknown",
        "role": "api",
    }


def test_identity_reads_immutable_build_environment(monkeypatch):
    monkeypatch.setenv("ACCOUNTING_BUILD_COMMIT", COMMIT.upper())
    monkeypatch.setenv("ACCOUNTING_BUILD_VERSION", "0.19.0+ci.42")
    monkeypatch.setenv("ACCOUNTING_SERVICE_ROLE", "assistant")
    assert identity.build_identity() == {
        "version": "0.19.0+ci.42",
        "commit": COMMIT,
        "role": "assistant",
    }


@pytest.mark.parametrize(
    "value",
    ["", "deadbeef", "A" * 39, "g" * 40, "0" * 41, None],
)
def test_invalid_commit_is_reported_unknown(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("ACCOUNTING_BUILD_COMMIT", raising=False)
    else:
        monkeypatch.setenv("ACCOUNTING_BUILD_COMMIT", value)
    assert identity.build_identity("worker")["commit"] == "unknown"


def test_platform_commit_variable_is_accepted_when_the_pipeline_does_not_set_one(monkeypatch):
    monkeypatch.delenv("ACCOUNTING_BUILD_COMMIT", raising=False)
    monkeypatch.setenv("SOURCE_COMMIT", COMMIT)
    assert identity.build_identity("api")["commit"] == COMMIT


def test_invalid_platform_commit_is_not_silently_replaced(monkeypatch):
    monkeypatch.delenv("ACCOUNTING_BUILD_COMMIT", raising=False)
    monkeypatch.setenv("SOURCE_COMMIT", "not-a-commit")
    assert identity.build_identity("api")["commit"] == "unknown"


def test_unknown_role_falls_back_to_caller_role(monkeypatch):
    monkeypatch.setenv("ACCOUNTING_SERVICE_ROLE", "root")
    assert identity.build_identity("api")["role"] == "api"


def test_health_endpoint_keeps_its_historical_shape(client, monkeypatch):
    monkeypatch.setenv("ACCOUNTING_BUILD_COMMIT", COMMIT)
    monkeypatch.setenv("ACCOUNTING_BUILD_VERSION", "0.19.0+ci.7")
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "storage": "sqlite", "auth": "local"}
    build = client.get("/api/health/build")
    assert build.status_code == 200
    body = build.json()
    assert body["role"] == "api"
    assert body["commit"] == COMMIT
    assert body["version"] == "0.19.0+ci.7"
    assert "SECRET" not in build.text


def test_worker_probe_reports_its_role_and_commit(monkeypatch):
    monkeypatch.setenv("ACCOUNTING_BUILD_COMMIT", COMMIT)
    monkeypatch.setenv("ACCOUNTING_BUILD_VERSION", "0.19.0+ci.9")
    probe = runner.WorkerHealthProbe(0, "worker")
    probe.start()
    try:
        host, port = probe.address
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", "/healthz")
        response = connection.getresponse()
        assert response.status == 200
        assert json.loads(response.read().decode("utf-8")) == {
            "status": "process_running"
        }
        connection.close()
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", "/healthz/build")
        response = connection.getresponse()
        assert response.status == 200
        assert json.loads(response.read().decode("utf-8")) == {
            "status": "process_running",
            "role": "worker",
            "commit": COMMIT,
            "version": "0.19.0+ci.9",
        }
        connection.close()
    finally:
        probe.stop()


def test_worker_probe_address_before_start_is_an_error():
    probe = runner.WorkerHealthProbe(0, "assistant")
    with pytest.raises(RuntimeError, match="not running"):
        _ = probe.address
