"""Runtime release probe: a 200 response is not a deployed build.

Each service must answer a JSON readiness document that names its role, the
immutable commit it was built from and the release version. Any mismatch keeps
the release failed. Redirects are not followed and credentials in URLs are
rejected, so the probe cannot silently switch hosts.
"""

from __future__ import annotations

import argparse
from http.client import HTTPConnection, HTTPSConnection
import json
from pathlib import Path
import re
import sys
import time
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

SCHEMA = "release-runtime-v1"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
MAX_BODY = 64 * 1024
KNOWN_ROLES = {
    "api": "ok",
    "frontend": "ok",
    "worker": "process_running",
    "assistant": "process_running",
    "batch": "process_running",
    "scheduler": "process_running",
    "migration": "process_running",
    "maintenance": "process_running",
}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
Fetch = Callable[[str], "tuple[int, dict[str, str], bytes]"]


class ProbeError(RuntimeError):
    """A release probe input or response is not acceptable."""


def _validate_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ProbeError("service URL is empty")
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise ProbeError("invalid service URL or port") from None
    if port == 0 or parts.netloc.endswith(":"):
        raise ProbeError("invalid service URL port")
    if parts.scheme not in {"http", "https"}:
        raise ProbeError("service URL must use http or https")
    if parts.username is not None or parts.password is not None:
        raise ProbeError("service URL must not embed credentials")
    if not parts.hostname:
        raise ProbeError("service URL has no host")
    if parts.fragment:
        raise ProbeError("service URL must not contain a fragment")
    if parts.scheme == "http" and parts.hostname not in LOOPBACK:
        raise ProbeError("remote plaintext http is not allowed")
    return url.strip()


def _backend_target(role: str, url: str) -> tuple[str, int, str]:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    suffix = "/api/health" if role == "api" else "/healthz"
    if (
        parts.scheme != "https"
        or "?" in url
        or "#" in url
        or any(c.isspace() for c in url)
        or not path.endswith(suffix)
        or any(segment in {".", ".."} for segment in path.split("/"))
    ):
        raise ProbeError(f"{role} requires a clean HTTPS health endpoint ending in {suffix}")
    return (parts.hostname or "").rstrip("."), parts.port or 443, path


def normalize_services(services, *, backend: bool = False) -> list[dict[str, str]]:
    targets: set[tuple[str, int, str]] = set()
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in services:
        if isinstance(item, str):
            role, separator, url = item.partition("=")
            if not separator:
                raise ProbeError("service must be role=url")
        elif isinstance(item, dict):
            role, url = str(item.get("role", "")), str(item.get("url", ""))
        else:
            raise ProbeError("service must be role=url")
        role = role.strip().lower()
        if role not in KNOWN_ROLES:
            raise ProbeError(f"unknown service role: {role or '<empty>'}")
        if role in seen:
            raise ProbeError(f"duplicate service role: {role}")
        seen.add(role)
        url = _validate_url(url)
        if backend:
            target = _backend_target(role, url)
            if target in targets:
                raise ProbeError("Runtime probe URLs must be distinct")
            targets.add(target)
        normalized.append({"role": role, "url": url})
    if not normalized:
        raise ProbeError("at least one service is required")
    return normalized


def fetch_json(url: str, timeout: float = 10.0) -> tuple[int, dict[str, str], bytes]:
    parts = urlsplit(url)
    connection_type = HTTPSConnection if parts.scheme == "https" else HTTPConnection
    connection = connection_type(parts.hostname, parts.port, timeout=timeout)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        body = response.read(MAX_BODY + 1)
        headers = {key.lower(): value for key, value in response.getheaders()}
        return response.status, headers, body
    finally:
        connection.close()


def _build_url(url: str) -> str:
    parts = urlsplit(url)
    path = (parts.path or "/").rstrip("/")
    if not path.endswith("/build"):
        path += "/build"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _identity_fields(payload: dict) -> dict[str, str]:
    return {
        key: payload[key]
        for key in ("role", "commit", "version")
        if isinstance(payload.get(key), str)
    }


def _probe(service: dict[str, str], expected_commit: str, expected_version: str, fetch: Fetch):
    role = service["role"]
    entry = {
        "role": role,
        "reachable": False,
        "status": None,
        "commit": None,
        "version": None,
        "error": None,
    }
    try:
        status, headers, body = fetch(service["url"])
    except Exception:
        entry["error"] = "unreachable"
        return entry
    if status != 200:
        entry["error"] = f"HTTP {status}"
        return entry
    content_type = headers.get("content-type", "")
    if "application/json" not in content_type.lower():
        entry["error"] = "response is not JSON"
        return entry
    if len(body) > MAX_BODY:
        entry["error"] = "response is too large"
        return entry
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        entry["error"] = "response is not valid JSON"
        return entry
    if not isinstance(payload, dict):
        entry["error"] = "response is not a JSON object"
        return entry
    entry["reachable"] = True
    entry["status"] = payload.get("status") if isinstance(payload.get("status"), str) else None
    identity = _identity_fields(payload)
    if any(key in payload for key in ("role", "commit", "version")) and len(identity) != 3:
        entry["error"] = "incomplete build identity"
        return entry
    if not identity:
        # Historical readiness bodies intentionally keep only status/storage/
        # auth.  Build identity lives on the sibling /build endpoint so the old
        # contract is unchanged while a release probe can still reject 200.
        try:
            build_status, build_headers, build_body = fetch(_build_url(service["url"]))
        except Exception:
            entry["error"] = "build identity is unreachable"
            return entry
        if (
            build_status != 200
            or "application/json" not in build_headers.get("content-type", "").lower()
            or len(build_body) > MAX_BODY
        ):
            entry["error"] = "build identity is not readable"
            return entry
        try:
            build_payload = json.loads(build_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            entry["error"] = "build identity is not valid JSON"
            return entry
        if not isinstance(build_payload, dict):
            entry["error"] = "build identity is not a JSON object"
            return entry
        identity = _identity_fields(build_payload)
    entry["commit"] = identity.get("commit")
    entry["version"] = identity.get("version")
    if entry["status"] != KNOWN_ROLES[role]:
        entry["error"] = "unexpected readiness status"
    elif identity.get("role") != role:
        entry["error"] = "reported role does not match the probed role"
    elif entry["commit"] != expected_commit:
        entry["error"] = "commit does not match the gated candidate"
    elif not entry["version"] or entry["version"] != expected_version:
        entry["error"] = "version does not match the release"
    return entry


def verify_services(
    services,
    expected_commit: str,
    expected_version: str,
    *,
    fetch: Fetch = fetch_json,
    attempts: int = 12,
    interval: float = 5.0,
    required_roles: tuple[str, ...] = (),
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    errors: list[str] = []
    result = {
        "schema": SCHEMA,
        "status": "blocked",
        "deployed": False,
        "expected": {"commit": expected_commit, "version": expected_version},
        "services": [],
        "attempts_used": 0,
        "errors": errors,
    }
    try:
        if not COMMIT.fullmatch(str(expected_commit)):
            raise ProbeError("expected commit must be a full lowercase 40-hex SHA")
        if not isinstance(expected_version, str) or not expected_version.strip():
            raise ProbeError("expected version is required")
        if type(attempts) is not int or attempts < 1:
            raise ProbeError("attempts must be a positive integer")
        normalized = normalize_services(services)
        roles = {item["role"] for item in normalized}
        missing = [role for role in required_roles if role not in roles]
        if missing:
            raise ProbeError("required service is missing: " + ", ".join(missing))
    except ProbeError as error:
        errors.append(_safe(error))
        return result

    for attempt in range(1, attempts + 1):
        entries = [
            _probe(service, expected_commit, expected_version, fetch) for service in normalized
        ]
        result["services"] = entries
        result["attempts_used"] = attempt
        failures = [entry for entry in entries if entry["error"]]
        if not failures:
            result["status"] = "passed"
            result["deployed"] = True
            return result
        errors[:] = [f"{entry['role']}: {entry['error']}" for entry in failures]
        if attempt < attempts and interval > 0:
            sleep(interval)
    return result


def _safe(error: Exception) -> str:
    message = str(error).strip()
    if "SECRET" in message or "token" in message.lower():
        return "release probe input was not valid"
    return message or "release probe input was not valid"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the commit each release service runs")
    parser.add_argument("--service", action="append", default=[], help="role=url; repeat")
    parser.add_argument("--required-role", action="append", default=[])
    parser.add_argument("--expected-commit", required=True)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--attempts", type=int, default=12)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    result = verify_services(
        args.service,
        args.expected_commit,
        args.expected_version,
        fetch=lambda url: fetch_json(url, timeout=args.timeout),
        attempts=args.attempts,
        interval=args.interval,
        required_roles=tuple(args.required_role),
    )
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
