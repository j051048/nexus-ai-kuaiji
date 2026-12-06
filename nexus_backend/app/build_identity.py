"""One build identity for every process that can answer a release probe.

The API and the long-running workers are separate containers. A healthy TCP
port alone says nothing about which commit is running, so each process reports
the immutable build values injected by the release pipeline. Missing or
malformed values are reported as ``unknown`` and the release verifier treats
them as a failed deployment, never as an acceptable default.
"""

from __future__ import annotations

import os
import re

APP_VERSION = "0.19.0"
ROLES = ("api", "worker", "assistant", "batch", "scheduler", "migration", "maintenance")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
# Coolify injects SOURCE_COMMIT for git deployments; an explicit
# ACCOUNTING_BUILD_COMMIT always wins and is what the release pipeline sets.
_COMMIT_SOURCES = ("ACCOUNTING_BUILD_COMMIT", "SOURCE_COMMIT", "COOLIFY_COMMIT")


def build_identity(default_role: str = "api") -> dict[str, str]:
    """Return the version, commit and role this process was built to run."""
    commit = ""
    for name in _COMMIT_SOURCES:
        value = os.environ.get(name, "").strip().lower()
        if value:
            commit = value
            break
    version = os.environ.get("ACCOUNTING_BUILD_VERSION", "").strip() or APP_VERSION
    role = os.environ.get("ACCOUNTING_SERVICE_ROLE", "").strip().lower() or default_role
    if role not in ROLES:
        role = default_role
    return {
        "version": version,
        "commit": commit if _COMMIT.fullmatch(commit) else "unknown",
        "role": role,
    }
