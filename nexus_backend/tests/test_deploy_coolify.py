"""Coolify must deploy the pin we asked for, not "whatever main is now"."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import deploy_coolify as deploy  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"
APP = "bugglqxqmyoph5rf1bhcqr7y"


class FakeClient:
    def __init__(self, *, pin_echo=None, deploy_payload=None, statuses=None, errors=None):
        self.pin_echo = pin_echo
        self.deploy_payload = deploy_payload
        self.statuses = list(statuses or [])
        self.errors = errors or {}
        self.calls: list[tuple[str, str, dict | None]] = []

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path in self.errors:
            raise deploy.DeployError(self.errors[path])
        if method == "PATCH":
            field, value = next(iter(body.items()))
            if self.pin_echo is not None:
                return self.pin_echo
            return {field: value}
        if method == "POST":
            return self.deploy_payload
        if method == "GET":
            status = self.statuses.pop(0) if self.statuses else "queued"
            return {"status": status}
        raise AssertionError(f"unexpected call {method} {path}")


def pinned_client(**kwargs):
    return FakeClient(
        deploy_payload={"deployments": [{"deployment_uuid": "dep-1", "message": "queued"}]},
        statuses=["in_progress", "finished"],
        **kwargs,
    )


def run(client=None, **overrides):
    options = {
        "token": "SECRET",
        "base_url": "https://coolify.example.test",
        "client": client or pinned_client(),
        "sleep": lambda _seconds: None,
        "wait_seconds": 60,
        "poll_interval": 5,
    }
    options.update(overrides)
    return deploy.deploy_pinned(APP, COMMIT, **options)


def test_pins_that_exact_commit_then_waits_for_a_finished_deployment():
    client = pinned_client()
    result = run(client)
    assert result["status"] == "passed"
    assert result["deployment_uuid"] == "dep-1"
    assert result["deployment_status"] == "finished"
    assert result["runtime_verification_required"] is True
    assert [call[0] for call in client.calls] == ["PATCH", "POST", "GET", "GET"]
    assert client.calls[0][2] == {"git_commit_sha": COMMIT}
    assert client.calls[1][2] == {"uuid": APP}


def test_image_tag_mode_pins_the_image_not_the_branch():
    client = pinned_client()
    result = run(client, image_tag="20261203-120000-0123456789ab")
    assert result["status"] == "passed"
    assert client.calls[0][2] == {"docker_registry_image_tag": "20261203-120000-0123456789ab"}


def test_platform_ignoring_the_pin_blocks_before_any_deploy_request():
    client = FakeClient(pin_echo={"git_commit_sha": "f" * 40})
    with pytest.raises(deploy.DeployError, match="did not accept"):
        run(client)
    assert [call[0] for call in client.calls] == ["PATCH"]


def test_queued_without_a_deployment_id_is_not_success():
    client = FakeClient(deploy_payload={"deployments": [{"message": "Deployment queued."}]})
    with pytest.raises(deploy.DeployError, match="without a deployment id"):
        run(client)
    assert all(call[0] != "GET" for call in client.calls)


def test_queued_forever_times_out_as_blocked():
    class Clock:
        now = 0.0

        def __call__(self):
            self.now += 6
            return self.now

    client = FakeClient(
        deploy_payload={"deployments": [{"deployment_uuid": "dep-2"}]},
        statuses=["queued"] * 50,
    )
    with pytest.raises(deploy.DeployError, match="last status: queued"):
        run(client, wait_seconds=10, clock=Clock())
    assert sum(1 for call in client.calls if call[0] == "GET") >= 1


@pytest.mark.parametrize("status", ["failed", "cancelled", "cancelled-by-user"])
def test_failed_deployments_are_blocked(status):
    client = FakeClient(
        deploy_payload={"deployments": [{"deployment_uuid": "dep-3"}]},
        statuses=[status],
    )
    with pytest.raises(deploy.DeployError, match=status):
        run(client)


def test_platform_error_during_pin_is_blocked():
    client = FakeClient(errors={f"/api/v1/applications/{APP}": "Coolify rejected PATCH with HTTP 403"})
    with pytest.raises(deploy.DeployError, match="HTTP 403"):
        run(client)


def test_invalid_commit_never_reaches_the_platform():
    client = FakeClient()
    with pytest.raises(deploy.DeployError, match="commit"):
        deploy.deploy_pinned(
            APP, COMMIT.upper(), token="SECRET",
            base_url="https://coolify.example.test", client=client,
        )
    assert client.calls == []


def test_invalid_application_uuid_never_reaches_the_platform():
    client = FakeClient()
    with pytest.raises(deploy.DeployError, match="application uuid"):
        deploy.deploy_pinned(
            "../etc", COMMIT, token="SECRET",
            base_url="https://coolify.example.test", client=client,
        )


def test_client_requires_https_and_a_token():
    with pytest.raises(deploy.DeployError, match="https"):
        deploy.CoolifyClient("http://coolify.example.test", "token")
    with pytest.raises(deploy.DeployError, match="token"):
        deploy.CoolifyClient("https://coolify.example.test", "")


def test_error_messages_do_not_echo_the_token():
    assert "SECRET" not in deploy._safe_message(deploy.DeployError("failed for SECRET"))
