"""Fail-closed release gate consumed by the deployment workflows.

The deployment entry point never runs on a branch push. It is triggered by the
completion of the accounting gate for a specific commit, or by an operator who
names the exact 40-hex commit. This module resolves that commit, requires the
completed gate run and every required job to belong to it, then re-verifies the
already-produced PostgreSQL evidence, the migration review and the artifact
binding. Only then does it emit ``deploy_allowed``. It never claims that a host
is running the candidate: that requires the separate runtime probe.
"""

from __future__ import annotations

import argparse
import hashlib
import tarfile
from datetime import datetime, timezone
import unicodedata
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

SCHEMA = "release-gate-v1"
RECOVERY_SCHEMA = "p01-recovery-evidence-v1"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
MAX_JSON = 2 * 1024 * 1024
ACCOUNTING_WORKFLOW = ".github/workflows/accounting.yml"
REQUIRED_JOB_PATTERNS = (
    ("verify", re.compile(r"^verify$"), 1),
    ("e2e", re.compile(r"^e2e \(\d+\)$"), 4),
    ("security", re.compile(r"^security$"), 1),
    ("core-regression-gate", re.compile(r"^V07–V10 same-candidate dev and preview gate$"), 1),
    ("ak05-pg16", re.compile(r"^AK05 PostgreSQL 16 required gate$"), 1),
    ("ak05-pg17", re.compile(r"^AK05 PostgreSQL 17 required gate$"), 1),
    ("n02-n03-pg16", re.compile(r"^N02/N03 PostgreSQL 16 required gate$"), 1),
    ("n02-n03-pg17", re.compile(r"^N02/N03 PostgreSQL 17 required gate$"), 1),
    ("same-candidate-check", re.compile(r"^Same-candidate evidence check \(no deployment\)$"), 1),
)


class GateError(ValueError):
    """The candidate is not allowed to reach a deployment."""


def _no_duplicates(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise GateError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def read_json(path) -> dict:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise GateError(f"cannot read {path.name}") from error
    if len(raw) > MAX_JSON:
        raise GateError(f"{path.name} is too large")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GateError(f"{path.name} is not valid JSON") from error
    if not isinstance(value, dict):
        raise GateError(f"{path.name} must be a JSON object")
    return value


def _write_json(path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _require(condition, message: str) -> None:
    if not condition:
        raise GateError(message)


def _safe_error(_value) -> str:
    """Never echo a URL, token or artifact body into a release error."""
    return "Local release gate input was not valid"


def _digest(value) -> bool:
    return isinstance(value, str) and bool(DIGEST.fullmatch(value))


def resolve_candidate(event_name: str, event: dict, manual_commit: str | None) -> str:
    """Resolve the immutable candidate; never fall back to the default branch."""
    if event_name == "workflow_dispatch":
        commit = (manual_commit or "").strip().lower()
        _require(commit, "Manual deployment requires an explicit candidate commit")
    elif event_name == "workflow_run":
        run = event.get("workflow_run")
        _require(isinstance(run, dict), "Deployment event has no workflow run")
        _require(run.get("event") == "push", "Deployment only follows a main push gate")
        _require(run.get("head_branch") == "main", "Deployment only follows a main gate")
        _require(run.get("status") == "completed", "Deployment gate run is not complete")
        _require(run.get("conclusion") == "success", "Deployment gate run did not succeed")
        commit = run.get("head_sha")
    else:
        raise GateError("Unsupported deployment trigger")
    _require(
        isinstance(commit, str) and bool(COMMIT.fullmatch(commit)),
        "Candidate commit must be a full lowercase 40-hex SHA",
    )
    return commit


def verify_run(run: dict, jobs: list, commit: str) -> dict:
    """All required jobs must be completed successfully on exactly this commit."""
    _require(isinstance(run, dict), "Gate run is missing")
    _require(run.get("head_sha") == commit, "Gate run belongs to another commit")
    _require(run.get("head_branch") == "main", "Gate run is not on main")
    _require(run.get("event") == "push", "Gate run is not a main push")
    _require(run.get("status") == "completed", "Gate run is not complete")
    _require(run.get("conclusion") == "success", "Gate run did not succeed")
    _require(isinstance(jobs, list) and jobs, "Gate run has no jobs")
    matched: dict[str, int] = {name: 0 for name, _, _ in REQUIRED_JOB_PATTERNS}
    for job in jobs:
        _require(isinstance(job, dict), "Gate job entry is invalid")
        name = job.get("name")
        _require(isinstance(name, str) and name, "Gate job has no name")
        _require(job.get("head_sha") == commit, f"Job {name} belongs to another commit")
        _require(job.get("status") == "completed", f"Job {name} is not complete")
        _require(job.get("conclusion") == "success", f"Job {name} did not succeed")
        for key, pattern, _count in REQUIRED_JOB_PATTERNS:
            if pattern.match(name):
                matched[key] += 1
    for key, pattern, count in REQUIRED_JOB_PATTERNS:
        _require(
            matched[key] >= count,
            f"Required gate job is missing or incomplete: {key} ({pattern.pattern})",
        )
    return {
        "id": run.get("id"),
        "run_attempt": run.get("run_attempt"),
        "job_count": len(jobs),
        "required_jobs": matched,
    }


def select_manual_run(runs: dict, commit: str) -> dict:
    """Select the latest gate run for the named commit; a failed rerun wins."""
    entries = runs.get("workflow_runs")
    _require(isinstance(entries, list), "Manual deployment lookup returned no run list")
    candidates = [
        item for item in entries if isinstance(item, dict) and item.get("head_sha") == commit
    ]
    _require(candidates, "No Accounting foundation run exists for the named commit")
    candidates.sort(key=lambda item: int(item.get("id") or 0), reverse=True)
    latest = candidates[0]
    _require(
        latest.get("status") == "completed" and latest.get("conclusion") == "success",
        "The latest Accounting foundation run for the named commit did not succeed",
    )
    path = latest.get("path")
    if path:
        _require(
            str(path).endswith(ACCOUNTING_WORKFLOW), "The gate run is not the accounting workflow"
        )
    return latest


def verify_technical(summary: dict | None, commit: str, local: dict) -> dict:
    _require(isinstance(summary, dict), "technical evidence is required")
    _require(summary.get("schema") == "controlled-release-check-v1", "technical evidence schema")
    _require(summary.get("status") == "passed", "technical evidence has not passed")
    _require(summary.get("mode") == "technical", "technical evidence mode")
    _require(summary.get("scope") == "n02_n03_only", "technical evidence scope")
    _require(summary.get("readiness") == "n02_n03_technical_passed", "technical readiness")
    candidate = summary.get("candidate")
    _require(isinstance(candidate, dict), "technical evidence has no candidate")
    _require(candidate.get("head") == commit, "technical evidence belongs to another commit")
    _require(
        candidate.get("source_sha256") == local.get("source_sha256"),
        "technical evidence source changed",
    )
    _require(
        candidate.get("migration_sha256") == local.get("migration_sha256"),
        "technical evidence migration changed",
    )
    _require(_digest(summary.get("required_cases_sha256")), "technical exact-case digest")
    _require(summary.get("deployment_authorized") is False, "technical evidence cannot authorize")
    _require(
        summary.get("remote_state_verified") is False, "technical evidence cannot verify remote"
    )
    _require(summary.get("approval_verified") is False, "technical evidence cannot approve")
    _require(summary.get("errors") == [], "technical evidence reported errors")
    return {"required_cases_sha256": summary["required_cases_sha256"]}


def _approval_time(receipt, field):
    value = receipt.get(field)
    _require(isinstance(value, str), "missing migration " + field)
    try:
        instant = datetime.fromisoformat(value)
    except ValueError as exc:
        raise GateError("invalid migration " + field) from exc
    _require(instant.tzinfo is not None, "migration " + field + " requires timezone")
    return instant


def _approval_id(receipt, field):
    raw = receipt.get(field)
    _require(isinstance(raw, str), "missing migration " + field)
    value = unicodedata.normalize("NFKC", raw).strip().casefold()
    _require(
        value
        and all(not c.isspace() and not unicodedata.category(c).startswith("C") for c in value),
        "invalid migration " + field,
    )
    return value


def verify_migration(receipt: dict | None, local: dict) -> dict:
    _require(isinstance(receipt, dict), "migration review is required")
    _require(receipt.get("schema") == "migration-release-review-v1", "migration review schema")
    _require(receipt.get("status") == "verified", "migration review has not passed")
    _require(
        _digest(local.get("migration_sha256"))
        and receipt.get("candidate_migration_sha256") == local.get("migration_sha256"),
        "migration review belongs to a different candidate",
    )
    _require(_digest(receipt.get("baseline_digest")), "migration baseline digest")
    _require(
        isinstance(receipt.get("baseline_reference"), str)
        and receipt["baseline_reference"].strip(),
        "migration baseline reference",
    )
    _require(
        isinstance(receipt.get("apply_evidence"), str) and receipt["apply_evidence"].strip(),
        "migration apply evidence",
    )
    _require(
        isinstance(receipt.get("compatibility_review_reference"), str)
        and receipt["compatibility_review_reference"].strip(),
        "migration compatibility review reference",
    )
    _require(
        receipt.get("rollback") in {"forward_repair", "restore_backup"}, "migration rollback plan"
    )
    _require(
        _approval_id(receipt, "reviewed_by") != _approval_id(receipt, "executed_by"),
        "migration reviewer must be independent of executor",
    )
    _require(
        isinstance(receipt.get("approval_reference"), str)
        and receipt["approval_reference"].strip(),
        "migration approval reference",
    )
    _require(
        _approval_time(receipt, "reviewed_at")
        <= datetime.now(timezone.utc)
        < _approval_time(receipt, "valid_until"),
        "migration approval outside validity window",
    )
    return {"baseline_digest": receipt["baseline_digest"], "rollback": receipt["rollback"]}


def verify_build(receipt: dict | None, commit: str, local: dict) -> dict:
    _require(isinstance(receipt, dict), "build receipt is required")
    _require(receipt.get("schema") == "release-build-v1", "build receipt schema")
    _require(receipt.get("commit") == commit, "build receipt belongs to another commit")
    for field in ("source_sha256", "migration_sha256"):
        _require(
            _digest(receipt.get(field)) and receipt[field] == local.get(field),
            f"build receipt {field} changed",
        )
    _require(receipt.get("version") == _project_version(), "build receipt version changed")
    if receipt.get("artifact_type") == "git-commit":
        _require(
            receipt.get("artifact_sha256") == local["source_sha256"]
            and receipt.get("artifact_name") == "git-commit:" + commit,
            "build source artifact mismatch",
        )
    _require(_digest(receipt.get("artifact_sha256")), "build artifact digest")
    _require(
        isinstance(receipt.get("artifact_name"), str) and receipt["artifact_name"].strip(),
        "build artifact name",
    )
    _require(
        receipt.get("artifact_type") in {"git-commit", "web-dist", "container-image"},
        "build artifact type",
    )
    return {
        "artifact_type": receipt["artifact_type"],
        "artifact_name": receipt["artifact_name"],
        "artifact_sha256": receipt["artifact_sha256"],
    }


def web_identity(candidate: dict, version: str) -> dict:
    _require(version == _project_version(), "web build version changed")
    _require(bool(COMMIT.fullmatch(candidate.get("head") or "")), "web build commit")
    _require(
        _digest(candidate.get("source_sha256")) and _digest(candidate.get("migration_sha256")),
        "web build fingerprints",
    )
    return {
        "schema": "web-build-identity-v1",
        "version": version,
        "commit": candidate["head"],
        "source_sha256": candidate["source_sha256"],
        "migration_sha256": candidate["migration_sha256"],
    }


def verify_web_archive(path: Path, receipt: dict, candidate: dict, version: str) -> None:
    expected = web_identity(candidate, version)
    verify_build(receipt, expected["commit"], candidate)
    _require(
        receipt["artifact_type"] == "web-dist" and receipt["artifact_name"] == path.name,
        "web build artifact name or type mismatch",
    )
    try:
        with path.open("rb") as raw:
            _require(
                hashlib.file_digest(raw, "sha256").hexdigest() == receipt["artifact_sha256"],
                "web build artifact digest changed",
            )
            raw.seek(0)
            with tarfile.open(fileobj=raw, mode="r:gz") as bundle:
                found = False
                for member in bundle:
                    parts = Path(member.name)
                    _require(
                        not parts.is_absolute()
                        and ".." not in parts.parts
                        and (member.isfile() or member.isdir()),
                        "unexpected web build entry",
                    )
                    if parts != Path("build.json"):
                        continue
                    _require(
                        not found and member.isfile() and 0 < member.size <= MAX_JSON,
                        "duplicate or invalid web build identity",
                    )
                    with bundle.extractfile(member) as identity:
                        value = json.loads(identity.read(), object_pairs_hook=_no_duplicates)
                    _require(value == expected, "web build identity mismatch")
                    found = True
                _require(found, "missing web build identity")
    except (OSError, EOFError, tarfile.TarError, json.JSONDecodeError, UnicodeError) as error:
        raise GateError("unreadable web build artifact") from error


def verify_recovery(
    evidence: dict | None,
    commit: str,
    expected_run_id: int | None = None,
    candidate: dict | None = None,
) -> dict:
    _require(isinstance(evidence, dict), "P01 recovery evidence is required")
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from scripts.p01_evidence_rules import (
        RuleError,
        validate_configuration,
        validate_database_slot,
    )

    _require(evidence.get("schema") == RECOVERY_SCHEMA, "P01 recovery evidence schema")
    _require(evidence.get("workflow") == "p01-recovery.yml", "P01 recovery workflow")
    _require(evidence.get("commit") == commit, "P01 recovery evidence belongs to another commit")
    summary = evidence.get("summary")
    _require(isinstance(summary, dict), "P01 recovery summary is missing")
    _require(summary.get("status") == "passed", "P01 recovery summary did not pass")
    _require(_digest(summary.get("sha256")), "P01 recovery summary digest")
    try:
        validate_configuration(summary.get("configuration_sha256"))
    except RuleError as error:
        _require(False, f"P01 recovery configuration: {error}")
    summary_candidate = summary.get("candidate")
    _require(isinstance(summary_candidate, dict), "P01 recovery summary candidate is missing")
    _require(
        summary_candidate.get("head") == commit,
        "P01 recovery summary belongs to another commit",
    )
    if candidate is not None:
        _require(
            summary_candidate == candidate,
            "P01 recovery summary was produced for a different source or migration fingerprint",
        )
        _require(
            evidence.get("candidate") == candidate,
            "P01 recovery evidence was produced for a different source or migration fingerprint",
        )
    phases = summary.get("phases")
    _require(
        isinstance(phases, dict) and set(phases) == {"regression", "joint", "identity"},
        "P01 recovery summary is missing regression, joint or identity evidence",
    )
    for name in ("regression", "joint", "identity"):
        passed = phases[name].get("passed") if isinstance(phases[name], dict) else None
        _require(
            type(passed) is int and passed > 0,
            f"P01 recovery summary {name} phase has no passed tests",
        )
    summary_databases = summary.get("databases")
    _require(isinstance(summary_databases, dict), "P01 recovery summary has no database evidence")
    for major in ("16", "17"):
        try:
            validate_database_slot(summary_databases.get(major), int(major))
        except RuleError as error:
            _require(False, f"P01 recovery summary PostgreSQL {major}: {error}")
    files = evidence.get("files")
    _require(
        isinstance(files, list) and len(files) == 6,
        "P01 recovery evidence must contain three reports per PostgreSQL version",
    )
    by_major = {
        major: [item for item in files if item.get("name", "").endswith(f"-pg{major}.xml")]
        for major in ("16", "17")
    }
    for major, selected in by_major.items():
        _require(
            isinstance(evidence.get(f"pg{major}"), dict),
            f"P01 PG{major.upper()} evidence is missing",
        )
        _require(
            len(selected) == 3,
            f"P01 PostgreSQL {major} evidence must contain exactly three reports",
        )
        _require(
            all(
                isinstance(item.get("tests"), int)
                and item["tests"] > 0
                and item.get("failures") == item.get("errors") == item.get("skipped") == 0
                for item in selected
            ),
            f"P01 PostgreSQL {major} reports contain failed, errored or skipped tests",
        )
        _require(
            sum(item["tests"] for item in selected)
            == (evidence.get(f"pg{major}") or {}).get("tests"),
            f"P01 PostgreSQL {major} report totals disagree with the slot counts",
        )
    run = evidence.get("run")
    _require(isinstance(run, dict), "P01 recovery run is missing")
    _require(run.get("head_sha") == commit, "P01 recovery run belongs to another commit")
    _require(run.get("status") == "completed", "P01 recovery run is not complete")
    _require(run.get("conclusion") == "success", "P01 recovery did not succeed")
    if expected_run_id is not None:
        _require(
            run.get("id") == expected_run_id,
            "P01 recovery evidence run id does not match the resolved run",
        )
    _require(evidence.get("status") == "passed", "P01 recovery evidence has not passed")
    _require(evidence.get("errors") == [], "P01 recovery evidence reported errors")
    summary = {}
    for major in ("pg16", "pg17"):
        slot = evidence.get(major)
        _require(isinstance(slot, dict), f"P01 {major.upper()} evidence is missing")
        counts = {}
        for key in ("tests", "failures", "errors", "skipped"):
            value = slot.get(key)
            _require(
                isinstance(value, int) and not isinstance(value, bool) and value >= 0,
                f"P01 {major.upper()} {key} is invalid",
            )
            counts[key] = value
        _require(counts["tests"] > 0, f"P01 {major.upper()} ran no tests")
        _require(
            counts["failures"] == 0 and counts["errors"] == 0 and counts["skipped"] == 0,
            f"P01 {major.upper()} has failed, errored or skipped tests",
        )
        summary[major] = counts
    summary["run_id"] = run.get("id")
    return summary


def derive_build(local: dict, kind: str = "git-commit") -> dict:
    _require(kind == "git-commit", "a web build needs the actual archive")
    name = f"{kind}:{local['head']}"
    return {
        "schema": "release-build-v1",
        "commit": local["head"],
        "source_sha256": local["source_sha256"],
        "migration_sha256": local["migration_sha256"],
        "version": _project_version(),
        "artifact_type": kind,
        "artifact_name": name,
        "artifact_sha256": local["source_sha256"],
        "built_by": "ci",
    }


def rehash_recovery(evidence: dict, directory, *, commit: str, candidate: dict) -> dict:
    """Recompute the P01 summary digest from the raw reports.

    The inner verifier can only validate the shape of ``summary.sha256``.  The
    deployment CLI additionally receives the downloaded artifact directory and
    rebuilds the evidence, so a forged or stale digest cannot pass the real
    deployment path.
    """
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from scripts.recovery_evidence import EvidenceError
    from scripts.recovery_evidence import build as build_recovery

    try:
        rebuilt = build_recovery(
            Path(directory), commit=commit, run=evidence.get("run"), candidate=candidate
        )
    except EvidenceError as error:
        raise GateError(f"P01 raw reports could not be rehashed: {error}") from None
    if rebuilt.get("status") != "passed":
        errors = rebuilt.get("errors") or ["unknown error"]
        raise GateError("P01 raw reports do not pass: " + "; ".join(str(item) for item in errors))
    recorded = evidence.get("summary")
    current = rebuilt.get("summary")
    _require(isinstance(recorded, dict), "P01 recovery summary is missing")
    _require(isinstance(current, dict), "P01 raw reports have no summary")
    for key in ("name", "sha256", "configuration_sha256"):
        _require(
            recorded.get(key) == current.get(key),
            f"P01 recovery summary {key} does not match the raw reports",
        )
    return rebuilt


def evaluate_offline(
    *,
    event_name: str,
    event: dict,
    manual_commit: str | None,
    run: dict | None,
    jobs: list | None,
    technical: dict | None,
    migration: dict | None,
    build: dict | None,
    recovery: dict | None = None,
    local: dict | None = None,
) -> dict:
    errors: list[str] = []
    candidate = None
    run_summary = None
    recovery_summary = None
    checks = {
        "run": "blocked",
        "technical": "blocked",
        "migration": "blocked",
        "build": "blocked",
        "recovery": "blocked",
    }

    try:
        commit = resolve_candidate(event_name, event, manual_commit)
        candidate = {
            "head": commit,
            "source_sha256": (local or {}).get("source_sha256"),
            "migration_sha256": (local or {}).get("migration_sha256"),
        }
        _require(local is not None, "candidate fingerprint is required")
        _require(local.get("head") == commit, "candidate fingerprint belongs to another commit")
    except GateError as error:
        errors.append(str(error))
        return _result(candidate, run_summary, recovery_summary, checks, errors)

    for name, function in (
        ("run", lambda: verify_run(run, jobs or [], commit)),
        ("technical", lambda: verify_technical(technical, commit, local)),
        ("migration", lambda: verify_migration(migration, local)),
        ("build", lambda: verify_build(build, commit, local)),
        ("recovery", lambda: verify_recovery(recovery, commit, candidate=local)),
    ):
        try:
            value = function()
            checks[name] = "passed"
            if name == "run":
                run_summary = value
            elif name == "recovery":
                recovery_summary = value
        except GateError as error:
            errors.append(str(error))
        except Exception:
            errors.append(_safe_error(None))
    return _result(candidate, run_summary, recovery_summary, checks, errors)


def _result(candidate, run_summary, recovery_summary, checks, errors) -> dict:
    status = "blocked" if errors else "passed"
    return {
        "schema": SCHEMA,
        "status": status,
        "deploy_allowed": status == "passed",
        "remote_state_verified": False,
        "approval_verified": False,
        "runtime_verification_required": True,
        "candidate": candidate,
        "run": run_summary,
        "recovery": recovery_summary,
        "checks": checks,
        "errors": errors,
    }


class GitHubAPI:
    def __init__(self, token: str, base: str = "https://api.github.com"):
        self.token = token
        self.base = base.rstrip("/")

    def get(self, path: str) -> dict:
        request = Request(
            self.base + path,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "User-Agent": "nexus-release-gate",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urlopen(request, timeout=30) as response:  # noqa: S310 - fixed GitHub origin
                body = response.read(MAX_JSON + 1)
        except (HTTPError, URLError, OSError) as error:
            raise GateError("GitHub API request failed") from error
        if len(body) > MAX_JSON:
            raise GateError("GitHub API response is too large")
        try:
            return json.loads(body.decode("utf-8"), object_pairs_hook=_no_duplicates)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise GateError("GitHub API response is not valid JSON") from error


def list_jobs(api: GitHubAPI, repo: str, run_id: int) -> list:
    jobs: list = []
    page = 1
    while True:
        payload = api.get(
            f"/repos/{quote(repo)}/actions/runs/{run_id}/jobs?per_page=100&page={page}"
        )
        entries = payload.get("jobs")
        if not isinstance(entries, list):
            raise GateError("GitHub jobs response is invalid")
        jobs.extend(entries)
        total = payload.get("total_count")
        if not isinstance(total, int) or len(jobs) >= total or not entries:
            break
        page += 1
    return jobs


def resolve_live(
    *,
    event_name: str,
    event: dict,
    manual_commit: str | None,
    repo: str,
    token: str,
    api: GitHubAPI | None = None,
) -> dict:
    commit = resolve_candidate(event_name, event, manual_commit)
    _require(repo and token, "GitHub repository and token are required")
    client = api or GitHubAPI(token)
    if event_name == "workflow_run":
        run = event.get("workflow_run")
    else:
        runs = client.get(
            f"/repos/{quote(repo)}/actions/workflows/accounting.yml/runs"
            f"?head_sha={commit}&branch=main&event=push&per_page=100"
        )
        run = select_manual_run(runs, commit)
    jobs = list_jobs(client, repo, int(run["id"]))
    summary = verify_run(run, jobs, commit)
    p01 = client.get(
        f"/repos/{quote(repo)}/actions/workflows/p01-recovery.yml/runs"
        f"?head_sha={commit}&per_page=50"
    )
    p01_runs = p01.get("workflow_runs")
    _require(isinstance(p01_runs, list), "P01 recovery runs response is invalid")
    p01_candidates = [
        item
        for item in p01_runs
        if isinstance(item, dict) and item.get("head_sha") == commit and item.get("id")
    ]
    _require(p01_candidates, "No P01 joint recovery run exists for the candidate")
    p01_run = max(p01_candidates, key=lambda item: int(item["id"]))
    return {
        "schema": "release-gate-resolve-v1",
        "candidate": {"head": commit},
        "version": _project_version(),
        "run": run,
        "jobs": jobs,
        "job_summary": summary,
        "p01_run": {
            "id": p01_run.get("id"),
            "head_sha": p01_run.get("head_sha"),
            "status": p01_run.get("status"),
            "conclusion": p01_run.get("conclusion"),
            "html_url": p01_run.get("html_url"),
        },
    }


def _project_version() -> str:
    root = Path(__file__).resolve().parents[1]
    version = read_json(root / "package.json").get("version")
    _require(
        isinstance(version, str)
        and bool(re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?", version)),
        "invalid project version",
    )
    lock = read_json(root / "package-lock.json")
    _require(
        version == lock.get("version") == lock.get("packages", {}).get("", {}).get("version"),
        "build version differs from package lock",
    )
    return version


def _append_github_output(path: str, values: dict) -> None:
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def _cmd_resolve(args) -> int:
    event = read_json(args.event)
    resolved = resolve_live(
        event_name=args.event_name,
        event=event,
        manual_commit=args.manual_commit,
        repo=args.repo,
        token=args.token,
    )
    _write_json(args.out, resolved)
    _append_github_output(
        args.github_output,
        {
            "commit": resolved["candidate"]["head"],
            "run_id": resolved["run"]["id"],
            "version": resolved["version"],
            "p01_run_id": (resolved.get("p01_run") or {}).get("id"),
            "p01_status": (resolved.get("p01_run") or {}).get("status"),
            "p01_conclusion": (resolved.get("p01_run") or {}).get("conclusion"),
        },
    )
    print(
        json.dumps(
            {"status": "resolved", "commit": resolved["candidate"]["head"]}, ensure_ascii=False
        )
    )
    return 0


def _cmd_verify(args) -> int:
    resolved = read_json(args.resolve)
    commit = resolved.get("candidate", {}).get("head")
    p01_run = resolved.get("p01_run") or {}
    _require(p01_run.get("head_sha") == commit, "Resolved P01 run belongs to another commit")
    _require(p01_run.get("status") == "completed", "Resolved P01 run is not complete")
    _require(p01_run.get("conclusion") == "success", "Resolved P01 run did not succeed")
    local = _local_fingerprint(args.root)
    _require(local["head"] == commit, "Checked-out commit is not the resolved candidate")
    _require(resolved.get("version") == _project_version(), "Resolved build version changed")
    build = read_json(args.build) if args.build else derive_build(local, args.derive_build)
    if build.get("artifact_type") == "web-dist":
        verify_web_archive(
            Path(args.build).with_name("dist.tar.gz"), build, local, resolved["version"]
        )
    recovery = read_json(args.recovery)
    rehash_recovery(recovery, args.recovery_reports, commit=commit, candidate=local)
    verify_recovery(recovery, commit, expected_run_id=p01_run.get("id"), candidate=local)
    result = evaluate_offline(
        event_name="workflow_run",
        event={"workflow_run": resolved.get("run") or {}},
        manual_commit=None,
        run=resolved.get("run"),
        jobs=resolved.get("jobs"),
        technical=read_json(args.technical),
        migration=read_json(args.migration),
        build=build,
        recovery=recovery,
        local=local,
    )
    _write_json(args.out, result)
    print(json.dumps({"status": result["status"], "errors": result["errors"]}, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 1


def _local_fingerprint(root: str) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from release_candidate import candidate_fingerprint

    return candidate_fingerprint(root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail-closed release gate")
    subparsers = parser.add_subparsers(dest="command", required=True)
    resolve = subparsers.add_parser("resolve")
    resolve.add_argument("--event-name", required=True)
    resolve.add_argument("--event", required=True)
    resolve.add_argument("--manual-commit")
    resolve.add_argument("--repo", required=True)
    resolve.add_argument("--token", default="")
    resolve.add_argument("--out", required=True)
    resolve.add_argument("--github-output", default="")
    resolve.set_defaults(handler=_cmd_resolve)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--resolve", required=True)
    verify.add_argument("--technical", required=True)
    verify.add_argument("--migration", required=True)
    verify.add_argument("--build")
    verify.add_argument("--recovery", required=True)
    verify.add_argument("--recovery-reports", required=True)
    verify.add_argument("--derive-build", choices=("git-commit",), default="git-commit")
    verify.add_argument("--root", default=".")
    verify.add_argument("--out", required=True)
    verify.set_defaults(handler=_cmd_verify)
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except GateError as error:
        print(json.dumps({"status": "blocked", "errors": [str(error)]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
