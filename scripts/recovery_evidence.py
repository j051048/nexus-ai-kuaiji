"""Turn the sanitized P01 PostgreSQL 16/17 reports into release evidence.

The deployment gate must not treat a successful Accounting run as proof that the
same candidate can be restored.  P01 publishes JUnit reports plus its own
machine-produced ``reports/summary.json``; this module reads both and fails
closed when either is missing, empty, skipped, failed, errored or belongs to a
different candidate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.p01_evidence_rules import (  # noqa: E402
    MINIMUM_MIGRATION,
    RuleError,
    validate_configuration,
    validate_database_slot,
    validate_phases,
)


SCHEMA = "p01-recovery-evidence-v1"
WORKFLOW = "p01-recovery.yml"
P01_SCHEMA = "p01-recovery-v2"
REQUIRED = (
    "qa-pg16.xml",
    "qa-pg17.xml",
    "next-receipts-pg16.xml",
    "next-receipts-pg17.xml",
    "ux01-03-pg16.xml",
    "ux01-03-pg17.xml",
)
MAX_XML_BYTES = 16 * 1024 * 1024
MAX_SUMMARY_BYTES = 4 * 1024 * 1024


class EvidenceError(ValueError):
    """A recovery report cannot support a deployment."""


def _find(directory: Path, name: str) -> Path:
    matches = sorted(directory.rglob(name))
    if len(matches) != 1:
        raise EvidenceError(f"Expected exactly one {name} in the recovery evidence")
    return matches[0]


def _number(element: ElementTree.Element, attribute: str) -> int:
    raw = element.get(attribute, "0")
    try:
        value = int(raw)
    except ValueError as error:
        raise EvidenceError(f"Recovery report has a non-integer {attribute}") from error
    if value < 0:
        raise EvidenceError(f"Recovery report has a negative {attribute}")
    return value


def summarize(path: Path) -> dict:
    if path.stat().st_size > MAX_XML_BYTES:
        raise EvidenceError(f"Recovery report {path.name} is too large")
    try:
        root = ElementTree.parse(path).getroot()
    except (ElementTree.ParseError, OSError) as error:
        raise EvidenceError(f"Recovery report {path.name} is not readable XML") from error
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        raise EvidenceError(f"Recovery report {path.name} has no test suite")
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for suite in suites:
        for key in totals:
            totals[key] += _number(suite, key)
    if totals["tests"] <= 0:
        raise EvidenceError(f"Recovery report {path.name} ran no tests")
    return {"name": path.name, **totals}


def _p01_summary(directory: Path) -> Path:
    """Locate P01's own summary, ignoring a browser summary in the artifact."""
    candidates = []
    for path in sorted(directory.rglob("summary.json")):
        try:
            if path.stat().st_size > MAX_SUMMARY_BYTES:
                continue
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(value, dict) and value.get("schema") == P01_SCHEMA:
            candidates.append(path)
    if len(candidates) != 1:
        raise EvidenceError(
            "Expected exactly one P01 recovery summary.json in the recovery evidence"
        )
    return candidates[0]


def _run_evidence(run: dict, commit: str) -> dict:
    """Bind the forwarded workflow run to this exact candidate commit.

    The caller already resolved the latest same-commit P01 run, but the release
    evidence records the binding itself so a forged or stale run id cannot be
    paired with another commit's report directory.
    """
    run_id = run.get("id")
    if type(run_id) is not int or run_id <= 0:
        raise EvidenceError("P01 recovery run id is missing or invalid")
    head = run.get("head_sha")
    if head is not None and head != commit:
        raise EvidenceError("P01 recovery run belongs to a different commit")
    if run.get("status") != "completed":
        raise EvidenceError("P01 recovery run is not completed")
    if run.get("conclusion") != "success":
        raise EvidenceError("P01 recovery run did not succeed")
    return {
        "id": run_id,
        "head_sha": commit,
        "status": "completed",
        "conclusion": "success",
    }


def _summary_evidence(path: Path, *, commit: str, candidate: dict) -> dict:
    raw = path.read_bytes()
    if len(raw) > MAX_SUMMARY_BYTES:
        raise EvidenceError("P01 recovery summary is too large")
    try:
        value = json.loads(raw)
    except ValueError as error:
        raise EvidenceError("P01 recovery summary is not valid JSON") from error
    if not isinstance(value, dict) or value.get("schema") != P01_SCHEMA:
        raise EvidenceError("P01 recovery summary has the wrong schema")
    if value.get("status") != "passed":
        raise EvidenceError("P01 recovery summary did not pass")
    if value.get("scope") != "local-only":
        raise EvidenceError("P01 recovery summary has an unexpected scope")
    minimum = value.get("minimum_migration")
    if type(minimum) is not int or minimum < MINIMUM_MIGRATION:
        raise EvidenceError("P01 recovery summary predates the required migration floor")
    recorded = value.get("candidate")
    if not isinstance(recorded, dict):
        raise EvidenceError("P01 recovery summary has no candidate fingerprint")
    if recorded != candidate:
        raise EvidenceError("P01 recovery summary belongs to a different candidate")
    if recorded.get("head") != commit:
        raise EvidenceError("P01 recovery summary belongs to a different commit")
    try:
        phases = validate_phases(value)
    except RuleError as error:
        raise EvidenceError(f"P01 recovery summary phases: {error}") from None
    local_regression = value.get("local_regression")
    if (
        not isinstance(local_regression, dict)
        or local_regression.get("passed") != phases["regression"]["passed"]
        or local_regression.get("candidate") != recorded
    ):
        raise EvidenceError("P01 recovery summary local regression is not the same evidence")
    databases = value.get("databases")
    if not isinstance(databases, dict):
        raise EvidenceError("P01 recovery summary has no database evidence")
    slots = {}
    for major in ("16", "17"):
        raw_slot = databases.get(major)
        try:
            slot = validate_database_slot(raw_slot, int(major))
        except RuleError as error:
            raise EvidenceError(f"P01 recovery summary PostgreSQL {major}: {error}") from None
        slot["p01_checks"] = dict(raw_slot["p01_checks"])
        slots[major] = slot
    return {
        "name": path.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "status": value["status"],
        "candidate": recorded,
        "configuration_sha256": validate_configuration(value["configuration_sha256"]),
        "phases": phases,
        "databases": slots,
    }


def build(directory: Path, *, commit: str, run: dict, candidate: dict | None = None) -> dict:
    errors: list[str] = []
    files: list[dict] = []
    slots: dict[str, dict] = {}
    summary: dict | None = None
    run_evidence: dict | None = None
    if candidate is None:
        from scripts.release_candidate import candidate_fingerprint

        candidate = candidate_fingerprint()
    try:
        run_evidence = _run_evidence(run, commit)
    except EvidenceError as error:
        errors.append(str(error))
    try:
        summary_path = _p01_summary(directory)
        summary = _summary_evidence(summary_path, commit=commit, candidate=candidate)
    except EvidenceError as error:
        errors.append(str(error))
    try:
        for name in REQUIRED:
            files.append(summarize(_find(directory, name)))
    except EvidenceError as error:
        errors.append(str(error))
    for major in ("pg16", "pg17"):
        selected = [item for item in files if item["name"].endswith(f"-{major}.xml")]
        if len(selected) != 3:
            errors.append(f"P01 {major.upper()} evidence must contain exactly three reports")
            continue
        totals = {
            key: sum(item[key] for item in selected)
            for key in ("tests", "failures", "errors", "skipped")
        }
        if any(totals[key] for key in ("failures", "errors", "skipped")):
            errors.append(f"P01 {major.upper()} reports contain failed, errored or skipped tests")
        slots[major] = totals
    evidence = {
        "schema": SCHEMA,
        "workflow": WORKFLOW,
        "commit": commit,
        "run": run_evidence,
        "candidate": candidate,
        "summary": summary,
        "pg16": slots.get("pg16"),
        "pg17": slots.get("pg17"),
        "files": files,
        "errors": errors,
    }
    evidence["status"] = "passed" if not errors else "blocked"
    return evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate P01 PostgreSQL 16/17 evidence")
    parser.add_argument("--directory", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--run-status", default="")
    parser.add_argument("--run-conclusion", default="")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    evidence = build(
        Path(args.directory),
        commit=args.commit,
        run={
            "id": args.run_id,
            "status": args.run_status,
            "conclusion": args.run_conclusion,
        },
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps({"status": evidence["status"], "errors": evidence["errors"]}, ensure_ascii=False)
    )
    return 0 if evidence["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
