"""The P01 recovery evidence is parsed strictly before a release is accepted."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import recovery_evidence as evidence

ROOT = Path(__file__).resolve().parents[2]


def junit(tests=10, failures=0, errors=0, skipped=0):
    return (
        f'<testsuite name="p01" tests="{tests}" failures="{failures}" '
        f'errors="{errors}" skipped="{skipped}"></testsuite>'
    )


FILES = (
    "qa-pg16.xml",
    "qa-pg17.xml",
    "next-receipts-pg16.xml",
    "next-receipts-pg17.xml",
    "ux01-03-pg16.xml",
    "ux01-03-pg17.xml",
)

CANDIDATE = {
    "head": "a" * 40,
    "source_sha256": "b" * 64,
    "migration_sha256": "c" * 64,
}


CHECKS = {
    "database": True,
    "originals": True,
    "identity": True,
    "permissions": True,
    "hold": True,
    "review_export": True,
    "tax_delivery": True,
    "no_replay": True,
    "finance_resume": True,
}


def slot(version):
    return {
        "source_version": version,
        "target_version": version,
        "migrations": 557,
        "originals": 3,
        "source_users": 12,
        "restored_capability_grants": 4,
        "restored_column_grants": 8,
        "p01_checks": dict(CHECKS),
    }


CONFIGURATION = {
    "pg16-recovery_source.json": "d" * 64,
    "pg16-recovery-fresh-target.json": "1" * 64,
    "pg17-recovery_source.json": "2" * 64,
    "pg17-recovery-fresh-target.json": "3" * 64,
    "wsl-bridge-private.json": "4" * 64,
}


def phase(candidate=None, passed=5, configuration=None, **changes):
    value = {
        "passed": passed,
        "skipped": 0,
        "candidate": dict(candidate or CANDIDATE),
        "configuration_sha256": dict(configuration or CONFIGURATION),
    }
    value.update(changes)
    return value


def p01_summary(**changes):
    candidate = dict(changes.pop("candidate", CANDIDATE))
    configuration = changes.pop("configuration_sha256", CONFIGURATION)
    phases = {
        "regression": phase(candidate, passed=40, configuration=configuration),
        "joint": phase(candidate, passed=2, configuration=configuration),
        "identity": phase(candidate, passed=2, configuration=configuration),
    }
    value = {
        "schema": "p01-recovery-v2",
        "status": "passed",
        "scope": "local-only",
        "minimum_migration": 222,
        "candidate": candidate,
        "configuration_sha256": dict(configuration),
        "phases": phases,
        "local_regression": dict(phases["regression"]),
        "databases": {"16": slot("16.9"), "17": slot("17.4")},
    }
    value.update(changes)
    return value


def make_reports(root: Path, *, summary=None, **overrides):
    for name in FILES:
        body = overrides.get(name, junit())
        path = root / "reports" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    if summary is not False:
        path = root / "reports" / "summary.json"
        path.write_text(
            json.dumps(p01_summary() if summary is None else summary, ensure_ascii=False),
            encoding="utf-8",
        )
    return root


RUN = {"id": 7001, "head_sha": "a" * 40, "status": "completed", "conclusion": "success"}


def build(root: Path, **kwargs):
    return evidence.build(root, commit="a" * 40, run=RUN, candidate=CANDIDATE, **kwargs)


def test_complete_pg16_and_pg17_reports_pass(tmp_path):
    result = build(make_reports(tmp_path))
    assert result["status"] == "passed"
    assert result["errors"] == []
    assert result["pg16"]["tests"] == 30
    assert result["pg17"]["tests"] == 30
    assert result["summary"]["sha256"]
    assert result["summary"]["databases"]["16"]["source_version"] == "16.9"


def test_missing_p01_summary_blocks(tmp_path):
    result = build(make_reports(tmp_path, summary=False))
    assert result["status"] == "blocked"
    assert any("summary.json" in item for item in result["errors"])


def test_failed_p01_summary_blocks(tmp_path):
    result = build(make_reports(tmp_path, summary=p01_summary(status="failed")))
    assert result["status"] == "blocked"
    assert any("did not pass" in item for item in result["errors"])


def test_summary_from_another_candidate_blocks(tmp_path):
    other = {**CANDIDATE, "head": "d" * 40}
    result = build(make_reports(tmp_path, summary=p01_summary(candidate=other)))
    assert result["status"] == "blocked"
    assert any("different candidate" in item for item in result["errors"])


def test_missing_database_evidence_blocks(tmp_path):
    value = p01_summary()
    value["databases"].pop("17")
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("PostgreSQL 17" in item for item in result["errors"])


def test_browser_summary_next_to_p01_summary_is_ignored(tmp_path):
    make_reports(tmp_path)
    browser = tmp_path / "p02-ci-browser" / "summary.json"
    browser.parent.mkdir(parents=True)
    browser.write_text(json.dumps({"schema": "browser-report-v1"}), encoding="utf-8")
    assert build(tmp_path)["status"] == "passed"


def test_missing_pg17_report_blocks(tmp_path):
    make_reports(tmp_path)
    (tmp_path / "reports" / "qa-pg17.xml").unlink()
    result = build(tmp_path)
    assert result["status"] == "blocked"
    assert any("qa-pg17.xml" in item for item in result["errors"])


def test_failed_test_blocks(tmp_path):
    make_reports(tmp_path, **{"qa-pg16.xml": junit(failures=1)})
    result = build(tmp_path)
    assert result["status"] == "blocked"
    assert any("PG16" in item for item in result["errors"])


def test_skipped_test_blocks(tmp_path):
    make_reports(tmp_path, **{"ux01-03-pg17.xml": junit(skipped=2)})
    result = build(tmp_path)
    assert result["status"] == "blocked"
    assert any("PG17" in item for item in result["errors"])


def test_unreadable_report_blocks(tmp_path):
    make_reports(tmp_path, **{"qa-pg16.xml": "not xml"})
    result = build(tmp_path)
    assert result["status"] == "blocked"


def test_cli_records_the_commit_and_run(tmp_path):
    from scripts.release_candidate import candidate_fingerprint

    current = candidate_fingerprint()
    make_reports(tmp_path, summary=p01_summary(candidate=current))
    out = tmp_path / "recovery.json"
    code = evidence.main(
        [
            "--directory",
            str(tmp_path),
            "--commit",
            current["head"],
            "--run-id",
            "7001",
            "--run-status",
            "completed",
            "--run-conclusion",
            "success",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["commit"] == current["head"]
    assert saved["run"]["id"] == 7001


def test_wrong_target_version_blocks(tmp_path):
    value = p01_summary()
    value["databases"]["16"]["target_version"] = "14.24"
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("PostgreSQL 16" in item for item in result["errors"])


def test_zero_counts_and_empty_checks_block(tmp_path):
    value = p01_summary()
    value["databases"]["16"]["originals"] = 0
    value["databases"]["17"]["migrations"] = 0
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("empty" in item for item in result["errors"])


def test_incomplete_checklist_blocks(tmp_path):
    value = p01_summary()
    value["databases"]["16"]["p01_checks"].pop("no_replay")
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("checklist is incomplete" in item for item in result["errors"])


def test_old_migration_floor_blocks(tmp_path):
    value = p01_summary(minimum_migration=221)
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("migration floor" in item for item in result["errors"])


def test_run_must_be_completed_and_successful(tmp_path):
    make_reports(tmp_path)
    for run in (
        {"id": 0, "status": "completed", "conclusion": "success"},
        {"id": 7001, "status": "in_progress", "conclusion": ""},
        {"id": 7001, "status": "completed", "conclusion": "failure"},
        {"id": 7001, "head_sha": "d" * 40, "status": "completed", "conclusion": "success"},
    ):
        result = evidence.build(tmp_path, commit="a" * 40, run=run, candidate=CANDIDATE)
        assert result["status"] == "blocked"


def test_direct_script_entry_from_the_workflow_passes_and_rejects(tmp_path):
    from scripts.release_candidate import candidate_fingerprint

    current = candidate_fingerprint()
    make_reports(tmp_path, summary=p01_summary(candidate=current))
    out = tmp_path / "recovery.json"
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    command = [
        sys.executable,
        str(ROOT / "scripts" / "recovery_evidence.py"),
        "--directory",
        str(tmp_path),
        "--commit",
        current["head"],
        "--run-id",
        "7001",
        "--run-status",
        "completed",
        "--run-conclusion",
        "success",
        "--out",
        str(out),
    ]
    valid = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    assert valid.returncode == 0, valid.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "passed"

    value = p01_summary(candidate=current)
    value["databases"]["17"]["target_version"] = "14.24"
    make_reports(tmp_path, summary=value)
    corrupt = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    assert corrupt.returncode == 1, corrupt.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "blocked"


def test_missing_phase_blocks(tmp_path):
    value = p01_summary()
    value["phases"].pop("identity")
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("phases" in item for item in result["errors"])


def test_phase_with_zero_passed_or_other_commit_blocks(tmp_path):
    value = p01_summary()
    value["phases"]["identity"]["passed"] = 0
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("identity has no passed tests" in item for item in result["errors"])

    value = p01_summary()
    value["phases"]["joint"]["candidate"] = {
        "head": "d" * 40,
        "source_sha256": "e" * 64,
        "migration_sha256": "f" * 64,
    }
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("joint belongs to a different candidate" in item for item in result["errors"])


def test_local_regression_must_be_the_same_evidence(tmp_path):
    value = p01_summary()
    value["local_regression"] = dict(value["phases"]["joint"])
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("local regression" in item for item in result["errors"])


def test_real_p01_configuration_table_crosses_into_the_release_gate(tmp_path):
    from scripts import release_gate

    built = build(make_reports(tmp_path))
    assert built["status"] == "passed"
    assert built["summary"]["configuration_sha256"] == dict(sorted(CONFIGURATION.items()))
    verified = release_gate.verify_recovery(built, "a" * 40, candidate=CANDIDATE)
    assert verified["run_id"] == 7001


def test_one_phase_with_another_configuration_table_is_rejected(tmp_path):
    value = p01_summary()
    value["phases"]["joint"]["configuration_sha256"] = {
        **CONFIGURATION,
        "wsl-bridge-private.json": "f" * 64,
    }
    result = build(make_reports(tmp_path, summary=value))
    assert result["status"] == "blocked"
    assert any("different configuration" in item for item in result["errors"])


def test_rehash_rejects_a_summary_digest_that_is_not_from_the_raw_report(tmp_path):
    from scripts import release_gate

    reports = make_reports(tmp_path)
    built = build(reports)
    built["summary"]["sha256"] = "0" * 64
    with pytest.raises(release_gate.GateError):
        release_gate.rehash_recovery(built, reports, commit="a" * 40, candidate=CANDIDATE)


def test_rehash_accepts_the_raw_reports_it_rebuilds(tmp_path):
    from scripts import release_gate

    reports = make_reports(tmp_path)
    built = build(reports)
    rebuilt = release_gate.rehash_recovery(built, reports, commit="a" * 40, candidate=CANDIDATE)
    assert rebuilt["status"] == "passed"
    assert rebuilt["summary"]["sha256"] == built["summary"]["sha256"]


def test_p01_configuration_fingerprint_helper_output_is_accepted(tmp_path):
    from scripts import p01_recovery_gate

    configs = tmp_path / "configs"
    configs.mkdir()
    for name in p01_recovery_gate.configuration_names():
        (configs / name).write_text("synthetic configuration\n", encoding="utf-8")
    binding = p01_recovery_gate.configuration_fingerprint(configs)
    assert set(binding) == set(p01_recovery_gate.configuration_names())
    result = build(make_reports(tmp_path, summary=p01_summary(configuration_sha256=binding)))
    assert result["status"] == "passed"
    assert result["summary"]["configuration_sha256"] == dict(sorted(binding.items()))
