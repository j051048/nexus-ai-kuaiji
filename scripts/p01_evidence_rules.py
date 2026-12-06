"""Shared rules for P01 PostgreSQL 16/17 recovery evidence.

Both the local P01 gate and the release gate read database slots produced by the
same joint recovery run.  Keeping the version, non-empty and checklist rules in
one place prevents the release gate from accepting a slot that the P01 gate
itself would reject.
"""

from __future__ import annotations

import re

REQUIRED_CHECKS = (
    "database",
    "originals",
    "identity",
    "permissions",
    "hold",
    "review_export",
    "tax_delivery",
    "no_replay",
    "finance_resume",
)
MINIMUM_MIGRATION = 222  # Includes immutable asset reconciliation source for resume proof.
REQUIRED_PHASES = ("regression", "joint", "identity")
CONFIGURATION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
COUNT_KEYS = (
    "migrations",
    "originals",
    "source_users",
    "restored_capability_grants",
    "restored_column_grants",
)


class RuleError(ValueError):
    """A recovery database slot is not acceptable for a release."""


def validate_configuration(value) -> dict:
    """Validate the P01 configuration hash table and return a canonical copy.

    P01 freezes several configuration files per run, so the binding is a table
    of file name to SHA-256 digest.  Comparing only a string here was how a real
    P01 report could be rejected by the converter while a synthetic string
    fixture passed.
    """
    if not isinstance(value, dict) or not value:
        raise RuleError("P01 recovery summary has no frozen configuration")
    normalized = {}
    for name, digest in value.items():
        if (
            not isinstance(name, str)
            or name in {".", ".."}
            or not CONFIGURATION_NAME.fullmatch(name)
        ):
            raise RuleError("P01 recovery configuration file name is invalid")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise RuleError("P01 recovery configuration digest is invalid")
        normalized[name] = digest
    return dict(sorted(normalized.items()))


def validate_phases(summary: dict) -> dict:
    """Require every P01 phase on the same candidate and frozen configuration.

    The P01 gate refuses a report unless regression, joint recovery and identity
    all passed on one candidate.  The release gate reads the sanitized summary,
    so it must enforce the same rule instead of trusting the outer ``passed``.
    """
    phases = summary.get("phases")
    if not isinstance(phases, dict) or set(phases) != set(REQUIRED_PHASES):
        raise RuleError("Regression, joint recovery and identity phases are all required")
    candidate = summary.get("candidate")
    if not isinstance(candidate, dict):
        raise RuleError("P01 recovery summary has no candidate fingerprint")
    binding = validate_configuration(summary.get("configuration_sha256"))
    normalized = {}
    for name in REQUIRED_PHASES:
        phase = phases.get(name)
        if not isinstance(phase, dict):
            raise RuleError(f"P01 recovery phase {name} is missing")
        passed = phase.get("passed")
        skipped = phase.get("skipped", 0)
        if type(passed) is not int or passed <= 0:
            raise RuleError(f"P01 recovery phase {name} has no passed tests")
        if type(skipped) is not int or skipped != 0:
            raise RuleError(f"P01 recovery phase {name} has skipped tests")
        if phase.get("candidate") != candidate:
            raise RuleError(f"P01 recovery phase {name} belongs to a different candidate")
        try:
            phase_binding = validate_configuration(phase.get("configuration_sha256"))
        except RuleError:
            raise RuleError(f"P01 recovery phase {name} used a different configuration") from None
        if phase_binding != binding:
            raise RuleError(f"P01 recovery phase {name} used a different configuration")
        normalized[name] = {"passed": passed}
    return normalized


def _version(value, major: int, key: str) -> str:
    if not isinstance(value, str) or not re.match(rf"^{major}\.\d+(?:\s|$)", value):
        raise RuleError("Recovery source and target must match the required PostgreSQL version")
    return value


def validate_database_slot(slot, major: int) -> dict:
    """Validate one ``databases[major]`` slot from a P01 summary.

    Mirrors ``p01_recovery_gate.validate_evidence`` for the fields the summary
    publishes: both versions belong to the required major, every recovery count
    is a positive integer, and every required joint check is recorded as true.
    """
    if not isinstance(slot, dict):
        raise RuleError(f"PostgreSQL {major} recovery evidence is missing")
    missing = [
        key
        for key in ("source_version", "target_version", *COUNT_KEYS, "p01_checks")
        if key not in slot
    ]
    if missing:
        raise RuleError(f"PostgreSQL {major} recovery evidence is missing {', '.join(missing)}")
    source = _version(slot["source_version"], major, "source_version")
    target = _version(slot["target_version"], major, "target_version")
    counts = {}
    for key in COUNT_KEYS:
        value = slot[key]
        if type(value) is not int or value <= 0:
            raise RuleError(f"PostgreSQL {major} recovery evidence has an empty {key}")
        counts[key] = value
    checks = slot["p01_checks"]
    if not isinstance(checks, dict) or set(checks) != set(REQUIRED_CHECKS):
        raise RuleError(f"PostgreSQL {major} recovery checklist is incomplete")
    if any(value is not True for value in checks.values()):
        raise RuleError(f"PostgreSQL {major} recovery checklist is incomplete")
    return {"source_version": source, "target_version": target, **counts}
