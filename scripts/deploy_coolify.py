"""Deploy exactly one immutable revision to a fixed Coolify application.

A release must never mean "please redeploy whatever is on the branch". This
module first pins the application to the exact git commit (or image tag), reads
the application back to prove the platform accepted the value, then triggers a
deployment and waits for that deployment to finish. A queued request, a missing
deployment id, a failed deployment or a timeout is a failed release, not a
success with a warning.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

SCHEMA = "deploy-coolify-v1"
MAX_BODY = 2 * 1024 * 1024
FINISHED = "finished"
FAILED = {"failed", "cancelled", "cancelled-by-user", "exited"}


class DeployError(RuntimeError):
    """The deployment cannot be recorded as success."""


def _safe_message(error) -> str:
    text = str(error)
    return text.replace("SECRET", "[redacted]")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class CoolifyClient:
    def __init__(self, base_url: str, token: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        parsed = urlsplit(self.base_url)
        loopback = parsed.hostname in {"127.0.0.1", "::1", "localhost"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
            raise DeployError("Coolify base URL must use https")
        if not parsed.hostname:
            raise DeployError("Coolify base URL must include a host")
        if not self.token:
            raise DeployError("Coolify token is required")

    def request(self, method: str, path: str, body: dict | None = None) -> dict:
        data = None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "User-Agent": "nexus-release-gate",
        }
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with build_opener(_NoRedirect()).open(request, timeout=self.timeout) as response:  # noqa: S310 - fixed origin
                raw = response.read(MAX_BODY + 1)
        except HTTPError as error:
            raise DeployError(
                f"Coolify rejected {method} {path.split('?')[0]} with HTTP {error.code}"
            ) from error
        except (URLError, OSError) as error:
            raise DeployError(
                f"Coolify request failed for {method} {path.split('?')[0]}"
            ) from error
        if len(raw) > MAX_BODY:
            raise DeployError("Coolify response is too large")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DeployError("Coolify response is not valid JSON") from error
        if isinstance(payload, list):
            return {"items": payload}
        if not isinstance(payload, dict):
            raise DeployError("Coolify response must be a JSON object")
        return payload


def _pinned_field(commit: str, image_tag: str | None) -> tuple[str, str]:
    if image_tag:
        return "docker_registry_image_tag", image_tag
    if not (
        isinstance(commit, str)
        and len(commit) == 40
        and all(c in "0123456789abcdef" for c in commit)
    ):
        raise DeployError("candidate commit must be a full lowercase 40-hex SHA")
    return "git_commit_sha", commit


def pin_application(client, application_uuid: str, field: str, value: str) -> dict:
    if not application_uuid or "/" in application_uuid:
        raise DeployError("Coolify application uuid is missing or invalid")
    payload = client.request("PATCH", f"/api/v1/applications/{application_uuid}", {field: value})
    accepted = payload.get(field)
    if accepted != value:
        raise DeployError(f"Coolify did not accept the pinned {field}; reopen the release")
    return {"field": field, "value": value}


def start_deployment(client, application_uuid: str) -> str:
    payload = client.request("POST", "/api/v1/deploy", {"uuid": application_uuid})
    deployments = payload.get("deployments")
    if not isinstance(deployments, list) or not deployments:
        raise DeployError("Coolify returned no deployment for the pinned application")
    for entry in deployments:
        if isinstance(entry, dict) and isinstance(entry.get("deployment_uuid"), str):
            deployment_uuid = entry["deployment_uuid"].strip()
            if deployment_uuid:
                return deployment_uuid
    raise DeployError("Coolify queued the request without a deployment id")


def wait_for_deployment(
    client,
    deployment_uuid: str,
    *,
    sleep=time.sleep,
    clock=time.monotonic,
    wait_seconds: float = 900.0,
    poll_interval: float = 5.0,
) -> dict:
    if wait_seconds <= 0:
        raise DeployError("deployment wait window must be positive")
    deadline = clock() + wait_seconds
    last_status = "unknown"
    while True:
        payload = client.request("GET", f"/api/v1/deployments/{deployment_uuid}")
        status = str(payload.get("status") or "").strip().lower()
        if status:
            last_status = status
        if status == FINISHED:
            return {"deployment_uuid": deployment_uuid, "deployment_status": status}
        if status in FAILED:
            raise DeployError(f"Coolify deployment {deployment_uuid} ended as {status}")
        if clock() >= deadline:
            raise DeployError(
                f"Coolify deployment {deployment_uuid} did not finish in time"
                f" (last status: {last_status})"
            )
        sleep(poll_interval)


def deploy_pinned(
    application_uuid: str,
    commit: str,
    *,
    token: str,
    base_url: str,
    image_tag: str | None = None,
    client=None,
    sleep=time.sleep,
    clock=time.monotonic,
    wait_seconds: float = 900.0,
    poll_interval: float = 5.0,
) -> dict:
    """Pin, deploy and confirm one application, or raise DeployError."""
    client = client or CoolifyClient(base_url, token)
    field, value = _pinned_field(commit, image_tag)
    pinned = pin_application(client, application_uuid, field, value)
    deployment_uuid = start_deployment(client, application_uuid)
    finished = wait_for_deployment(
        client,
        deployment_uuid,
        sleep=sleep,
        clock=clock,
        wait_seconds=wait_seconds,
        poll_interval=poll_interval,
    )
    return {
        "schema": SCHEMA,
        "status": "passed",
        "application": application_uuid,
        "pinned": pinned,
        "deployment_uuid": finished["deployment_uuid"],
        "deployment_status": finished["deployment_status"],
        "remote_verified_by_this_process": False,
        "runtime_verification_required": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pin and deploy one Coolify application")
    parser.add_argument("--application", required=True)
    parser.add_argument("--pilot-role")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--image-tag")
    parser.add_argument("--out", required=True)
    parser.add_argument("--wait-seconds", type=float, default=900.0)
    parser.add_argument("--poll-interval", type=float, default=5.0)
    args = parser.parse_args(argv)
    import os

    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import pilot_target as pilot

    try:
        target = pilot.load_target(os.environ)
        role = args.pilot_role
        if (
            role not in pilot.ROLES
            or target["apps"][role]["uuid"] != args.application
            or bool(args.image_tag) != (role == "web")
            or os.getenv("COOLIFY_BASE_URL") != pilot.TUNNEL
        ):
            raise DeployError("Unbound pilot application")
        _pinned_field(args.commit, None)
        if args.image_tag:
            import re

            if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-" + args.commit[:12], args.image_tag):
                raise DeployError("Unbound pilot image")
        client = CoolifyClient(pilot.TUNNEL, os.getenv("COOLIFY_TOKEN", ""))
        pilot.inspect(target, client)
        result = deploy_pinned(
            args.application,
            args.commit.lower(),
            token=os.getenv("COOLIFY_TOKEN", ""),
            base_url=os.getenv("COOLIFY_BASE_URL", ""),
            image_tag=args.image_tag,
            client=client,
            wait_seconds=args.wait_seconds,
            poll_interval=args.poll_interval,
        )
    except (DeployError, pilot.Blocked) as error:
        result = {
            "schema": SCHEMA,
            "status": "blocked",
            "remote_verified_by_this_process": False,
            "runtime_verification_required": True,
            "errors": [_safe_message(error)],
        }
        Path(args.out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(result, ensure_ascii=False))
        return 1
    Path(args.out).write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
