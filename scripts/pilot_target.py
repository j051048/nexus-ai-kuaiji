"""Fail-closed pilot inventory. Module commands never deploy or read business data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from scripts.deploy_coolify import CoolifyClient, DeployError
from scripts.run_accounting_service import validate_runtime
from scripts.verify_release_runtime import fetch_json, normalize_services

BACKEND = ("api", "worker", "assistant", "migration", "batch", "scheduler")
ROLES = ("web", *BACKEND)
TUNNEL = "http://127.0.0.1:18000"
# Former deployment destinations are exclusions only; never use as defaults.
RETIRED = {
    "bugglqxqmyoph5rf1bhcqr7y",
    "bqy1rhxtnopwvfntik2aosi3",
    "wif8r9srjkydpouwdi3uigat",
    "d9pthzniwgeajhvlhqg9swyz",
    "w12vryzy0cntjt3fazyivohi",
}


class Blocked(ValueError):
    """Only fixed, non-sensitive diagnostics may cross the CLI boundary."""


def require(ok, reason):
    if not ok:
        raise Blocked(reason)


def digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate target field")
    return dict(pairs)


def hostname(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value)
        and value != "kuaiji.flydao.top"
        and not value.endswith((".invalid", ".localhost")),
        "invalid or protected host",
    )
    return value


def origin(value):
    require(isinstance(value, str) and value.startswith("https://"), "HTTPS origin required")
    return hostname(value[8:])


def load_target(env):
    try:
        t = json.loads(env.get("PILOT_TARGET_JSON", ""), object_pairs_hook=unique)
        require(
            isinstance(t, dict) and digest(t) == env.get("PILOT_TARGET_SHA256"), "unbound target"
        )
        require(
            set(t)
            == {
                "environment",
                "project_uuid",
                "ssh_host",
                "ssh_user",
                "registry",
                "db_host",
                "db_port",
                "database",
                "supabase_url",
                "bucket",
                "apps",
                "protected",
            }
            and t["environment"] == "pilot",
            "pilot inventory required",
        )
        old = t["protected"]
        require(set(old) == {"web_uuid", "db_host", "supabase_url"}, "missing exclusions")
        hostname(t["ssh_host"])
        require(re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", t["ssh_user"]), "invalid SSH user")
        reg = t["registry"]
        hostname(reg.split("/")[0].split(":")[0])
        require(
            re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?(?:/[a-z0-9][a-z0-9_-]*)*", reg),
            "invalid registry",
        )
        require(
            type(t["db_port"]) is int
            and 0 < t["db_port"] < 65536
            and re.fullmatch(r"[a-z][a-z0-9_]{0,62}", t["database"]),
            "invalid database",
        )
        protected = {hostname(old["db_host"]), origin(old["supabase_url"])}
        require(
            hostname(t["db_host"]) not in protected and origin(t["supabase_url"]) not in protected,
            "protected data service",
        )
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,98}", t["bucket"]), "invalid bucket")
        apps = t["apps"]
        require(set(apps) == set(ROLES), "incomplete application set")
        ids = [old["web_uuid"], t["project_uuid"]]
        for role in ROLES:
            x = apps[role]
            require(set(x) == {"uuid", "url"}, "invalid application")
            ids.append(x["uuid"])
            if role == "api":
                require(x["url"] == apps["web"]["url"] + "/api", "same-origin API required")
            else:
                require(origin(x["url"]) not in protected, "protected origin")
        require(
            len(set(ids)) == len(ids)
            and all(re.fullmatch("[a-z0-9]{24}", i) for i in ids)
            and not set(ids[1:]) & RETIRED,
            "duplicate, retired or invalid target",
        )
        normalize_services([f"{role}={url}" for role, url in probes(t).items()], backend=True)
        return t
    except Blocked:
        raise
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        raise Blocked("invalid pilot inventory") from None


def probes(t):
    return {r: t["apps"][r]["url"] + ("/health" if r == "api" else "/healthz") for r in BACKEND}


def workflow_settings(t, env):
    for role, url in probes(t).items():
        require(env.get(f"RELEASE_{role.upper()}_HEALTH_URL") == url, f"{role} probe is not bound")
    return {
        "RELEASE_SSH_HOST": t["ssh_host"],
        "RELEASE_SSH_USER": t["ssh_user"],
        "RELEASE_WEB_BASE_URL": t["apps"]["web"]["url"],
        "RELEASE_WEB_CONTAINER": t["apps"]["web"]["uuid"],
        "REGISTRY": t["registry"],
        **{f"PILOT_APP_{r.upper()}": t["apps"][r]["uuid"] for r in ROLES},
    }


def db_key(role):
    return {"api": "ACCOUNTING_DATABASE_URL", "scheduler": "ACCOUNTING_SCHEDULER_DATABASE_URL"}.get(
        role, "ACCOUNTING_WORKER_DATABASE_URL"
    )


def template(t, role):
    """Generate input placeholders only, never interpolate live credentials."""
    require(role in BACKEND, "unsupported service")
    login = "accounting_" + ("ocr" if role == "worker" else role)
    web = t["apps"]["web"]["url"]
    result = {
        "ACCOUNTING_SERVICE_ROLE": role,
        "ACCOUNTING_ENV": "production",
        "ACCOUNTING_SEED": "0",
        "ACCOUNTING_QUEUE_EMBEDDED_WORKER": "0",
        db_key(
            role
        ): f"postgresql://{login}:REPLACE_SECRET@{t['db_host']}:{t['db_port']}/{t['database']}?sslmode=require",
        "ACCOUNTING_STORAGE_BACKEND": "supabase",
        "ACCOUNTING_STORAGE_BUCKET": t["bucket"],
        "ACCOUNTING_STORAGE_SUPABASE_URL": t["supabase_url"],
        "ACCOUNTING_STORAGE_SERVER_KEY": "sb_secret_REPLACE_SECRET",
    }
    if role == "api":
        result.update(
            ACCOUNTING_PUBLIC_APP_URL=web,
            ACCOUNTING_ALLOWED_HOSTS=origin(web),
            ACCOUNTING_ALLOWED_ORIGINS=web,
            ACCOUNTING_AUTH_MODE="supabase",
            ACCOUNTING_SUPABASE_URL=t["supabase_url"],
            ACCOUNTING_SUPABASE_PUBLISHABLE_KEY="sb_publishable_REPLACE_SECRET",
            ACCOUNTING_SUPABASE_ADMIN_KEY="sb_secret_REPLACE_SECRET",
            ACCOUNTING_ALLOW_FIRM_SIGNUP="0",
            ACCOUNTING_MFA_ENFORCE="enforce",
            ACCOUNTING_METRICS_REQUIRE_TOKEN="1",
            ACCOUNTING_METRICS_TOKEN="REPLACE_SECRET",
        )
    return result


def check_runtime(t, role, values):
    keys = {} if role == "web" else template(t, role)
    reason = f"{role} configuration rejected"
    for k, v in values.items():
        if not v:
            continue
        if k.startswith(
            (
                "ACCOUNTING_",
                "DELIVERY_",
                "OPENAI_",
                "DEEPSEEK_",
                "SMTP_",
                "VITE_",
                "SUPABASE_",
                "PG",
                "PADDLEOCR_",
            )
        ) or k.endswith("DATABASE_URL"):
            require(k in keys, reason)
    if role == "web":
        return
    for k, pattern in keys.items():
        value = values.get(k, "")
        if k == db_key(role):
            # No host/service/options overrides or second sslmode in libpq.
            expect = urlsplit(pattern)
            parsed = urlsplit(value)
            require(
                parsed.scheme == "postgresql"
                and parsed.hostname == expect.hostname
                and parsed.port == expect.port
                and parsed.username == expect.username
                and parsed.path == expect.path
                and not parsed.fragment
                and parsed.query in ("sslmode=require", "sslmode=verify-ca", "sslmode=verify-full")
                and re.fullmatch(r"(?:[A-Za-z0-9._~-]|%[a-fA-F0-9]{2})+", parsed.password or "")
                and "REPLACE" not in value
                and not re.search(r"\s", value),
                reason,
            )
        elif "REPLACE_SECRET" in pattern:
            require(
                "REPLACE" not in value
                and re.fullmatch(
                    re.escape(pattern.split("REPLACE_SECRET")[0]) + r"[A-Za-z0-9_-]{16,}", value
                ),
                reason,
            )
        else:
            require(value == pattern, reason)
    validate_runtime(role, values)


def inspect(t, client):
    """Read the whole set before the first write. Never serialize environment responses."""
    try:
        rows = client.request("GET", f"/api/v1/projects/{t['project_uuid']}/environments")["items"]
        found = [row["id"] for row in rows if row["name"] == t["environment"]]
        require(
            len(found) == 1 and type(found[0]) is int and found[0] > 0,
            "project environment mismatch",
        )
        for role in ROLES:
            x = t["apps"][role]
            path = f"/api/v1/applications/{x['uuid']}"
            live = client.request("GET", path)
            require(
                live["environment_id"] == found[0]
                and live["uuid"] == x["uuid"]
                and live["fqdn"] == x["url"],
                f"{role} target mismatch",
            )
            require(
                live.get("settings", {}).get("is_auto_deploy_enabled") is False
                and live.get("is_auto_deploy_enabled", False) is False,
                "automatic deployment not excluded",
            )
            if role == "web":
                require(
                    live["docker_registry_image_name"] == t["registry"] + "/kuaiji-web",
                    "web image mismatch",
                )
            env = {}
            for row in client.request("GET", path + "/envs")["items"]:
                if row.get("is_preview") is True:
                    continue
                key = row["key"]
                require(
                    isinstance(key, str) and key not in env and row.get("is_preview") is False,
                    "ambiguous environment",
                )
                if key.startswith(("ACCOUNTING_", "DELIVERY_")):
                    require(
                        row.get("is_runtime") is True and row.get("is_buildtime") is False,
                        "runtime-only variables required",
                    )
                value = row.get("real_value")
                if value is None:
                    value = row["value"]
                require(isinstance(value, str), "unreadable environment")
                env[key] = value
            check_runtime(t, role, env)
    except Blocked:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, DeployError, OverflowError):
        raise Blocked("platform inventory could not be verified") from None


def health(t, commit, version, fetch=fetch_json):
    url = probes(t)["api"]
    require(commit and version, "missing build identity")
    for endpoint, expected in [
        (url, {"status": "ok", "storage": "postgres", "auth": "supabase"}),
        (url + "/build", {"role": "api", "commit": commit, "version": version}),
    ]:
        status, headers, body = fetch(endpoint)
        require(
            status == 200 and "application/json" in headers.get("content-type", "").lower(),
            "API health unavailable",
        )
        data = json.loads(body, object_pairs_hook=unique)
        require(all(data.get(k) == v for k, v in expected.items()), "API identity mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "inspect", "health", "template", "digest"])
    parser.add_argument("--role", choices=BACKEND)
    parser.add_argument("--github-env", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "digest":
            print(digest(json.loads(os.environ["PILOT_TARGET_JSON"], object_pairs_hook=unique)))
            return 0
        t = load_target(os.environ)
        if args.action == "template":
            for k, v in template(t, args.role).items():
                print(f"{k}={v}")
            return 0
        if args.action == "check":
            values = workflow_settings(t, os.environ)
            if args.github_env:
                with args.github_env.open("a", encoding="utf8") as out:
                    for key, value in values.items():
                        out.write(f"{key}={value}\n")
        elif args.action == "inspect":
            inspect(t, CoolifyClient(TUNNEL, os.environ["COOLIFY_TOKEN"]))
        else:
            health(t, os.environ["COMMIT"], os.environ["VERSION"])
    except Blocked as exc:
        print("Pilot blocked:", exc)
        return 1
    except Exception:
        print("Pilot blocked. Configuration or response unavailable.")
        return 1
    print("Pilot check passed:", args.action)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
