"""P0-01: a release may only select the exact commit every gate accepted.

The deployment workflow is configuration; the fail-closed selection logic is
ordinary Python so it can be exercised offline with synthetic evidence. None of
these tests contact GitHub, a registry, a database or a deployed host.
"""

import json

import pytest

from scripts import release_gate as gate


COMMIT_A = "a" * 40
COMMIT_B = "b" * 40
SOURCE = "1" * 64
MIGRATION = "2" * 64
REQUIRED_NAMES = (
    "verify",
    "e2e (1)",
    "e2e (2)",
    "e2e (3)",
    "e2e (4)",
    "security",
    "V07–V10 same-candidate dev and preview gate",
    "AK05 PostgreSQL 16 required gate",
    "AK05 PostgreSQL 17 required gate",
    "N02/N03 PostgreSQL 16 required gate",
    "N02/N03 PostgreSQL 17 required gate",
    "Same-candidate evidence check (no deployment)",
)


def local(commit=COMMIT_A, source=SOURCE, migration=MIGRATION):
    return {"head": commit, "source_sha256": source, "migration_sha256": migration}


def run(commit=COMMIT_A, **changes):
    value = {
        "id": 9001,
        "head_sha": commit,
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "run_attempt": 1,
        "path": ".github/workflows/accounting.yml",
    }
    value.update(changes)
    return value


def job(name, commit=COMMIT_A, **changes):
    value = {
        "name": name,
        "head_sha": commit,
        "status": "completed",
        "conclusion": "success",
    }
    value.update(changes)
    return value


def jobs(commit=COMMIT_A):
    return [job(name, commit) for name in REQUIRED_NAMES]


def technical(commit=COMMIT_A, source=SOURCE, migration=MIGRATION, **changes):
    value = {
        "schema": "controlled-release-check-v1",
        "status": "passed",
        "mode": "technical",
        "scope": "n02_n03_only",
        "readiness": "n02_n03_technical_passed",
        "candidate": local(commit, source, migration),
        "required_cases_sha256": "3" * 64,
        "deployment_authorized": False,
        "remote_state_verified": False,
        "approval_verified": False,
        "evidence_trust": "local_reports_not_signed_attestations",
        "worktree_clean": True,
        "errors": [],
    }
    value.update(changes)
    return value


def migration_review(commit_migration=MIGRATION, **changes):
    value = {
        "schema": "migration-release-review-v1",
        "status": "verified",
        "candidate_migration_sha256": commit_migration,
        "baseline_digest": "4" * 64,
        "baseline_reference": "bb70179c",
        "apply_evidence": "accounting.yml verify applied every migration on fresh PG16",
        "compatibility_review_reference": "P01 joint recovery 16/17 reviewed for this candidate",
        "rollback": "forward_repair",
        "reviewed_by": "release-reviewer",
        "executed_by": "test-operator",
        "approval_reference": "TEST-ONLY-123",
        "reviewed_at": "2026-01-01T00:00:00+08:00",
        "valid_until": "2999-01-01T00:00:00Z",
    }
    value.update(changes)
    return value


@pytest.mark.parametrize(
    "field, value",
    [
        ("executed_by", None),
        ("executed_by", " RELEASE-REVIEWER "),
        ("executed_by", "ｒｅｌｅａｓｅ-reviewer"),
        ("valid_until", None),
        ("valid_until", "2026-01-02T00:00:00Z"),
        ("approval_reference", " "),
        ("reviewed_at", "2026-01-01T00:00:00"),
        ("reviewed_at", "invalid"),
        ("reviewed_at", "2999-01-01T00:00:00Z"),
    ],
)
def test_migration_approval_requires_independent_named_evidence(field, value):
    with pytest.raises(gate.GateError):
        gate.verify_migration(migration_review(**{field: value}), {"migration_sha256": MIGRATION})


def build_receipt(commit=COMMIT_A, source=SOURCE, **changes):
    value = {
        "schema": "release-build-v1",
        "commit": commit,
        "source_sha256": source,
        "migration_sha256": MIGRATION,
        "version": gate._project_version(),
        "artifact_type": "git-commit",
        "artifact_name": "git-commit:" + commit,
        "artifact_sha256": source,
        "built_by": "ci",
    }
    value.update(changes)
    return value


def summary_slot(version):
    return {
        "source_version": version,
        "target_version": version,
        "migrations": 557,
        "originals": 3,
        "source_users": 12,
        "restored_capability_grants": 4,
        "restored_column_grants": 8,
        "p01_checks": {
            key: True
            for key in (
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
        },
    }


def recovery(commit=COMMIT_A, **changes):
    candidate = {
        "head": commit,
        "source_sha256": SOURCE,
        "migration_sha256": MIGRATION,
    }
    phases = {
        "regression": {"passed": 40},
        "joint": {"passed": 2},
        "identity": {"passed": 2},
    }
    value = {
        "schema": "p01-recovery-evidence-v1",
        "workflow": "p01-recovery.yml",
        "commit": commit,
        "status": "passed",
        "errors": [],
        "candidate": dict(candidate),
        "summary": {
            "status": "passed",
            "sha256": "e" * 64,
            "configuration_sha256": {"wsl-bridge-private.json": "f" * 64},
            "candidate": dict(candidate),
            "phases": phases,
            "databases": {
                "16": summary_slot("16.9"),
                "17": summary_slot("17.4"),
            },
        },
        "run": {
            "id": 7001,
            "head_sha": commit,
            "status": "completed",
            "conclusion": "success",
        },
        "pg16": {"tests": 120, "failures": 0, "errors": 0, "skipped": 0},
        "pg17": {"tests": 120, "failures": 0, "errors": 0, "skipped": 0},
        "files": [
            {
                "name": f"{name}-pg{major}.xml",
                "tests": 40,
                "failures": 0,
                "errors": 0,
                "skipped": 0,
            }
            for major in ("16", "17")
            for name in ("qa", "next-receipts", "ux01-03")
        ],
    }
    value.update(changes)
    return value


def evaluate(**overrides):
    options = {
        "event_name": "workflow_run",
        "event": {"workflow_run": run()},
        "manual_commit": None,
        "run": run(),
        "jobs": jobs(),
        "technical": technical(),
        "migration": migration_review(),
        "build": build_receipt(),
        "recovery": recovery(),
        "local": local(),
    }
    options.update(overrides)
    return gate.evaluate_offline(**options)


def assert_blocked(result, fragment=None):
    assert result["status"] == "blocked"
    assert result["deploy_allowed"] is False
    if fragment:
        assert any(fragment.lower() in error.lower() for error in result["errors"])


def test_one_accepted_candidate_allows_the_gate_but_not_a_remote_claim():
    result = evaluate()
    assert result["status"] == "passed"
    assert result["deploy_allowed"] is True
    assert result["remote_state_verified"] is False
    assert result["approval_verified"] is False
    assert result["runtime_verification_required"] is True
    assert result["candidate"]["head"] == COMMIT_A


@pytest.mark.parametrize(
    "conclusion", ["failure", "cancelled", "timed_out", "action_required", None]
)
def test_run_that_did_not_complete_successfully_blocks(conclusion):
    assert_blocked(evaluate(run=run(conclusion=conclusion)))


@pytest.mark.parametrize("status_value", ["queued", "in_progress", "requested", "waiting"])
def test_incomplete_run_blocks(status_value):
    assert_blocked(evaluate(run=run(status=status_value)))


@pytest.mark.parametrize(
    "field,value", [("head_sha", COMMIT_B), ("head_branch", "release"), ("event", "pull_request")]
)
def test_run_must_be_the_same_main_push(field, value):
    assert_blocked(evaluate(run=run(**{field: value})))


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", "neutral", None])
def test_any_non_success_job_blocks(conclusion):
    broken = jobs()
    broken[0]["conclusion"] = conclusion
    assert_blocked(evaluate(jobs=broken))


def test_job_must_belong_to_the_same_commit():
    broken = jobs()
    broken[3]["head_sha"] = COMMIT_B
    assert_blocked(evaluate(jobs=broken))


@pytest.mark.parametrize(
    "missing",
    ["e2e (4)", "N02/N03 PostgreSQL 16 required gate", "N02/N03 PostgreSQL 17 required gate"],
)
def test_missing_required_job_blocks(missing):
    assert_blocked(evaluate(jobs=[item for item in jobs() if item["name"] != missing]))


def test_missing_same_candidate_check_blocks():
    assert_blocked(
        evaluate(
            jobs=[
                item
                for item in jobs()
                if item["name"] != "Same-candidate evidence check (no deployment)"
            ]
        )
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.update(status="blocked"),
        lambda value: value.update(mode="release"),
        lambda value: value.update(scope="full"),
        lambda value: value.update(errors=["private detail"]),
        lambda value: value["candidate"].update(head=COMMIT_B),
        lambda value: value["candidate"].update(source_sha256="0" * 64),
        lambda value: value["candidate"].update(migration_sha256="0" * 64),
        lambda value: value.update(deployment_authorized=True),
        lambda value: value.update(required_cases_sha256="not-a-digest"),
    ],
)
def test_technical_evidence_must_bind_this_exact_candidate(mutate):
    evidence = technical()
    mutate(evidence)
    assert_blocked(evaluate(technical=evidence))


def test_manual_dispatch_requires_an_explicit_commit():
    assert_blocked(
        evaluate(event_name="workflow_dispatch", event={}, manual_commit=None, run=None, jobs=[])
    )


def test_manual_dispatch_cannot_select_a_commit_without_its_own_run():
    assert_blocked(
        evaluate(
            event_name="workflow_dispatch",
            event={},
            manual_commit=COMMIT_B,
            run=run(COMMIT_A),
            jobs=jobs(COMMIT_A),
            local=local(COMMIT_B),
            technical=technical(COMMIT_B),
        )
    )


def test_manual_dispatch_selects_the_named_commit_while_main_has_moved_on():
    result = evaluate(event_name="workflow_dispatch", event={}, manual_commit=COMMIT_A)
    assert result["status"] == "passed"
    assert result["candidate"]["head"] == COMMIT_A


def test_workflow_run_uses_the_event_head_not_the_default_branch_tip():
    event = {"workflow_run": run(COMMIT_A), "repository": {"default_branch": "main"}}
    result = evaluate(event=event, run=run(COMMIT_A))
    assert result["status"] == "passed"
    assert result["candidate"]["head"] == COMMIT_A


def test_unknown_event_name_blocks():
    assert_blocked(evaluate(event_name="push", event={}, run=None, jobs=[]))


def test_resolve_manual_run_refuses_a_latest_failed_run_even_if_an_older_one_passed():
    runs = {
        "workflow_runs": [
            {"id": 12, "head_sha": COMMIT_A, "status": "completed", "conclusion": "failure"},
            {"id": 11, "head_sha": COMMIT_A, "status": "completed", "conclusion": "success"},
        ]
    }
    with pytest.raises(gate.GateError, match="latest"):
        gate.select_manual_run(runs, COMMIT_A)


def test_resolve_manual_run_requires_an_exact_sha_match():
    runs = {"workflow_runs": []}
    with pytest.raises(gate.GateError):
        gate.select_manual_run(runs, COMMIT_A)
    runs["workflow_runs"] = [
        {"id": 12, "head_sha": COMMIT_B, "status": "completed", "conclusion": "success"}
    ]
    with pytest.raises(gate.GateError):
        gate.select_manual_run(runs, COMMIT_A)


def test_migration_review_is_required_and_bound_to_the_candidate():
    assert_blocked(evaluate(migration=None), "migration")
    for mutate in (
        lambda value: value.update(status="pending"),
        lambda value: value.update(candidate_migration_sha256="0" * 64),
        lambda value: value.update(baseline_digest="not-a-digest"),
        lambda value: value.update(apply_evidence=""),
        lambda value: value.update(compatibility_review_reference=""),
        lambda value: value.update(rollback="automatic"),
        lambda value: value.update(reviewed_by=""),
    ):
        evidence = migration_review()
        mutate(evidence)
        assert_blocked(evaluate(migration=evidence), "migration")


class FakeGitHub:
    def __init__(self, p01_runs):
        self.p01_runs = p01_runs

    def get(self, path):
        if "/jobs" in path:
            return {"jobs": jobs(), "total_count": len(jobs())}
        if "p01-recovery.yml/runs" in path:
            return {"workflow_runs": self.p01_runs}
        raise AssertionError(path)


def test_resolve_requires_a_p01_recovery_run_for_the_same_commit():
    with pytest.raises(gate.GateError, match="P01 joint recovery run"):
        gate.resolve_live(
            event_name="workflow_run",
            event={"workflow_run": run()},
            manual_commit=None,
            repo="owner/repo",
            token="token",
            api=FakeGitHub([]),
        )


def test_resolve_records_the_p01_run_and_accepts_a_later_success():
    recovered = {
        "id": 7001,
        "head_sha": COMMIT_A,
        "status": "in_progress",
        "conclusion": None,
    }
    resolved = gate.resolve_live(
        event_name="workflow_run",
        event={"workflow_run": run()},
        manual_commit=None,
        repo="owner/repo",
        token="token",
        api=FakeGitHub([recovered]),
    )
    assert resolved["p01_run"]["id"] == 7001
    assert resolved["p01_run"]["status"] == "in_progress"


def test_another_candidates_build_or_recovery_never_authorizes_this_one():
    assert_blocked(evaluate(build=build_receipt(COMMIT_B)), "another commit")
    broken = recovery()
    broken["commit"] = COMMIT_B
    assert_blocked(evaluate(recovery=broken), "another commit")
    broken = recovery()
    broken["run"]["head_sha"] = COMMIT_B
    assert_blocked(evaluate(recovery=broken), "another commit")


def test_p01_recovery_is_part_of_the_same_candidate():
    assert_blocked(evaluate(recovery=None), "P01 recovery evidence is required")
    assert_blocked(evaluate(recovery=recovery(COMMIT_B)), "another commit")
    failed = recovery()
    failed["run"]["conclusion"] = "failure"
    assert_blocked(evaluate(recovery=failed), "did not succeed")
    missing_pg17 = recovery()
    missing_pg17["pg17"] = None
    assert_blocked(evaluate(recovery=missing_pg17), "PG17 evidence is missing")
    skipped = recovery()
    skipped["pg16"]["skipped"] = 1
    assert_blocked(evaluate(recovery=skipped), "skipped tests")


def test_build_receipt_is_required_and_immutable():
    assert_blocked(evaluate(build=None), "build")
    for mutate in (
        lambda value: value.update(commit=COMMIT_B),
        lambda value: value.update(source_sha256="0" * 64),
        lambda value: value.update(artifact_sha256="not-a-digest"),
        lambda value: value.update(artifact_name=""),
        lambda value: value.update(artifact_type="rebuilt-on-host"),
    ):
        receipt = build_receipt()
        mutate(receipt)
        assert_blocked(evaluate(build=receipt), "build")


def test_build_receipt_binds_version_migrations_and_source_artifact():
    receipt = gate.derive_build(local())
    for extra in ({"version": "0.0.0-wrong"}, {"migration_sha256": "f" * 64},
                  {"artifact_sha256": "a" * 64}, {"artifact_name": "git-commit:" + COMMIT_B}):
        assert_blocked(evaluate(build={**receipt, **extra}), "build")
    assert receipt["migration_sha256"] == MIGRATION
    assert receipt["version"] == gate._project_version()


def test_shipped_web_archive_must_contain_the_same_identity(tmp_path):
    import hashlib
    import io
    import tarfile

    archive = tmp_path / "dist.tar.gz"
    version = gate._project_version()
    expected = dict(schema="web-build-identity-v1", commit=COMMIT_A, version=version,
                    source_sha256=SOURCE, migration_sha256=MIGRATION)
    for change in ({}, {"commit": COMMIT_B}, {"migration_sha256": "3" * 64},
                   {"source_sha256": "4" * 64}, {"version": "1.2.3-wrong"}):
        content = json.dumps({**expected, **change}).encode()
        with tarfile.open(archive, "w:gz") as tar:
            entry = tarfile.TarInfo("./build.json")
            entry.size = len(content)
            tar.addfile(entry, io.BytesIO(content))
        receipt = build_receipt(artifact_type="web-dist", artifact_name=archive.name,
                                artifact_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
                                migration_sha256=MIGRATION, version=version)
        if not change:
            gate.verify_web_archive(archive, receipt, local(), version)
            with pytest.raises(gate.GateError):
                gate.verify_web_archive(archive, {**receipt, "artifact_sha256": SOURCE}, local(), version)
        else:
            with pytest.raises(gate.GateError):
                gate.verify_web_archive(archive, receipt, local(), version)


def test_duplicate_json_keys_are_rejected(tmp_path):
    path = tmp_path / "technical.json"
    path.write_text('{"schema":"x","schema":"y"}', encoding="utf-8")
    with pytest.raises(gate.GateError):
        gate.read_json(path)


def test_cli_never_prints_a_url_or_token_on_failure(tmp_path):
    # The error surface stays stable even when an artifact is missing.
    result = evaluate(technical=None)
    assert result["status"] == "blocked"
    assert all("SECRET" not in error for error in result["errors"])
    assert (
        gate._safe_error("https://user:SECRET@example.test")
        == "Local release gate input was not valid"
    )


def runtime_payload(role, commit=COMMIT_A, version="0.19.0", status=None):
    if status is None:
        status = "ok" if role in {"api", "frontend"} else "process_running"
    return json.dumps(
        {"status": status, "role": role, "commit": commit, "version": version}
    ).encode()


def services():
    return [
        {"role": "api", "url": "https://api.example.test/api/health"},
        {"role": "worker", "url": "https://worker.example.test/healthz"},
        {"role": "assistant", "url": "https://assistant.example.test/healthz"},
        {"role": "migration", "url": "https://migration.example.test/healthz"},
    ]


def fetcher(payloads, status=200, content_type="application/json"):
    return lambda url: (status, {"content-type": content_type}, payloads[url])


def good_payloads():
    return {service["url"]: runtime_payload(service["role"]) for service in services()}


def runtime_verify(**overrides):
    from scripts import verify_release_runtime as runtime

    options = {
        "services": services(),
        "expected_commit": COMMIT_A,
        "expected_version": "0.19.0",
        "fetch": fetcher(good_payloads()),
        "attempts": 1,
        "interval": 0,
    }
    options.update(overrides)
    return runtime.verify_services(**options)


def test_runtime_verification_requires_every_role_to_report_the_built_commit():
    result = runtime_verify()
    assert result["status"] == "passed"
    assert result["deployed"] is True
    assert result["attempts_used"] == 1


def test_historical_readiness_bodies_get_identity_from_the_split_build_endpoint():
    readiness = {
        "https://api.example.test/api/health": json.dumps(
            {"status": "ok", "storage": "postgres", "auth": "supabase"}
        ).encode(),
        "https://worker.example.test/healthz": json.dumps({"status": "process_running"}).encode(),
        "https://assistant.example.test/healthz": json.dumps(
            {"status": "process_running"}
        ).encode(),
        "https://api.example.test/api/health/build": runtime_payload("api"),
        "https://worker.example.test/healthz/build": runtime_payload("worker"),
        "https://assistant.example.test/healthz/build": runtime_payload("assistant"),
        "https://migration.example.test/healthz": json.dumps(
            {"status": "process_running"}
        ).encode(),
        "https://migration.example.test/healthz/build": runtime_payload("migration"),
    }
    result = runtime_verify(fetch=fetcher(readiness))
    assert result["status"] == "passed", result["errors"]
    assert result["deployed"] is True


def test_health_200_with_api_still_on_an_old_commit_fails():
    payloads = good_payloads()
    payloads["https://api.example.test/api/health"] = runtime_payload("api", COMMIT_B)
    result = runtime_verify(fetch=fetcher(payloads))
    assert result["status"] == "blocked"
    assert result["deployed"] is False
    assert any("api" in error for error in result["errors"])


def test_health_200_with_one_stale_required_worker_fails():
    payloads = good_payloads()
    payloads["https://worker.example.test/healthz"] = runtime_payload("worker", COMMIT_B)
    result = runtime_verify(fetch=fetcher(payloads))
    assert result["status"] == "blocked"
    assert any("worker" in error for error in result["errors"])


@pytest.mark.parametrize(
    "bad_payload",
    [
        b"{}",
        json.dumps({"status": "ok", "role": "api", "version": "0.19.0"}).encode(),
        runtime_payload("api", version=""),
        runtime_payload("worker"),
        json.dumps({"role": "api", "commit": COMMIT_A, "version": "0.19.0"}).encode(),
    ],
)
def test_incomplete_or_wrong_role_health_payloads_fail(bad_payload):
    payloads = good_payloads()
    payloads["https://api.example.test/api/health"] = bad_payload
    result = runtime_verify(fetch=fetcher(payloads))
    assert result["status"] == "blocked"


@pytest.mark.parametrize("status", [201, 204, 302, 404, 500])
def test_non_200_health_response_fails(status):
    result = runtime_verify(fetch=fetcher(good_payloads(), status=status))
    assert result["status"] == "blocked"


def test_non_json_health_response_fails():
    result = runtime_verify(fetch=fetcher(good_payloads(), content_type="text/html"))
    assert result["status"] == "blocked"


def test_duplicate_or_unknown_roles_fail_closed():
    duplicate = services() + [{"role": "api", "url": "https://other.example.test/api/health"}]
    assert runtime_verify(services=duplicate)["status"] == "blocked"
    unknown = services() + [{"role": "intern", "url": "https://intern.example.test/healthz"}]
    assert runtime_verify(services=unknown)["status"] == "blocked"


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.test/api/health",
        "https://user:SECRET@api.example.test/api/health",
        "ftp://api.example.test/health",
        "",
    ],
)
def test_remote_plain_http_embedded_credentials_and_non_http_fail(url):
    bad = [{"role": "api", "url": url}] + services()[1:]
    result = runtime_verify(services=bad)
    assert result["status"] == "blocked"
    assert all("SECRET" not in error for error in result["errors"])


def test_loopback_http_is_allowed_for_private_worker_tunnels():
    local_services = [
        {"role": "api", "url": "http://127.0.0.1:18080/api/health"},
        {"role": "worker", "url": "http://127.0.0.1:18081/healthz"},
        {"role": "assistant", "url": "http://127.0.0.1:18082/healthz"},
    ]
    payloads = {service["url"]: runtime_payload(service["role"]) for service in local_services}
    result = runtime_verify(services=local_services, fetch=fetcher(payloads))
    assert result["status"] == "passed"


def test_expected_commit_must_be_a_full_lowercase_sha():
    assert runtime_verify(expected_commit="A" * 40)["status"] == "blocked"
    assert runtime_verify(expected_commit="a" * 12)["status"] == "blocked"


def test_retries_until_every_service_is_fresh():
    calls = {"count": 0}
    stale = {service["url"]: runtime_payload(service["role"], COMMIT_B) for service in services()}
    fresh = good_payloads()

    def fetch(url):
        calls["count"] += 1
        payload = stale[url] if calls["count"] <= 3 else fresh[url]
        return 200, {"content-type": "application/json"}, payload

    result = runtime_verify(fetch=fetch, attempts=2)
    assert result["status"] == "passed"
    assert result["attempts_used"] == 2


def test_missing_service_url_blocks_instead_of_treating_health_as_optional():
    bad = [{"role": "api", "url": ""}] + services()[1:]
    assert runtime_verify(services=bad)["status"] == "blocked"


def test_recovery_evidence_must_bind_the_resolved_p01_run():
    gate.verify_recovery(recovery(), COMMIT_A, expected_run_id=7001)
    with pytest.raises(gate.GateError, match="run id"):
        gate.verify_recovery(recovery(), COMMIT_A, expected_run_id=7002)


def test_recovery_summary_must_be_reverified_by_the_release_gate():
    assert evaluate()["deploy_allowed"] is True

    missing = recovery()
    missing.pop("summary")
    assert_blocked(evaluate(recovery=missing), "summary is missing")

    failed = recovery()
    failed["summary"]["status"] = "failed"
    assert_blocked(evaluate(recovery=failed), "summary did not pass")

    other_source = recovery()
    other_source["summary"]["candidate"] = {
        "head": COMMIT_A,
        "source_sha256": "9" * 64,
        "migration_sha256": MIGRATION,
    }
    assert_blocked(evaluate(recovery=other_source), "different source")

    other_evidence = recovery()
    other_evidence["candidate"] = {
        "head": COMMIT_A,
        "source_sha256": SOURCE,
        "migration_sha256": "9" * 64,
    }
    assert_blocked(evaluate(recovery=other_evidence), "different source")


def test_recovery_summary_must_include_all_three_phases():
    missing = recovery()
    missing["summary"]["phases"].pop("identity")
    assert_blocked(evaluate(recovery=missing), "regression, joint or identity")


def test_recovery_summary_database_slots_are_revalidated():
    wrong = recovery()
    wrong["summary"]["databases"]["16"]["target_version"] = "14.24"
    assert_blocked(evaluate(recovery=wrong), "PostgreSQL 16")

    zero = recovery()
    zero["summary"]["databases"]["17"]["originals"] = 0
    assert_blocked(evaluate(recovery=zero), "PostgreSQL 17")


def test_recovery_raw_reports_must_match_the_slot_counts():
    tampered = recovery()
    tampered["files"][0]["tests"] = 39
    assert_blocked(evaluate(recovery=tampered), "totals disagree")

    missing = recovery()
    missing["files"] = missing["files"][:3]
    assert_blocked(evaluate(recovery=missing), "three reports per PostgreSQL version")


def test_verify_cli_imports_the_raw_report_rehash_without_the_repo_on_sys_path(tmp_path):
    # Regression: the deployment workflow runs `python scripts/release_gate.py`,
    # so sys.path[0] is scripts/ and the repository root is not importable.
    # `rehash_recovery` must add the root before importing scripts.recovery_evidence.
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    head = gate._local_fingerprint(str(root))["head"]
    resolved = tmp_path / "resolve.json"
    resolved.write_text(
        json.dumps(
            {
                "candidate": {"head": head},
                "version": gate._project_version(),
                "run": {"id": 1},
                "jobs": [],
                "p01_run": {
                    "id": 7,
                    "head_sha": head,
                    "status": "completed",
                    "conclusion": "success",
                },
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "technical.json").write_text("{}", encoding="utf-8")
    (tmp_path / "migration.json").write_text("{}", encoding="utf-8")
    (tmp_path / "recovery.json").write_text(
        json.dumps(
            {
                "run": {
                    "id": 7,
                    "head_sha": head,
                    "status": "completed",
                    "conclusion": "success",
                }
            }
        ),
        encoding="utf-8",
    )
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    completed = subprocess.run(
        [
            sys.executable,
            "scripts/release_gate.py",
            "verify",
            "--resolve",
            str(resolved),
            "--technical",
            str(tmp_path / "technical.json"),
            "--migration",
            str(tmp_path / "migration.json"),
            "--recovery",
            str(tmp_path / "recovery.json"),
            "--recovery-reports",
            str(tmp_path / "missing-reports"),
            "--root",
            str(root),
            "--out",
            str(tmp_path / "gate.json"),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )
    assert completed.returncode == 1, completed.stderr
    assert "blocked" in completed.stdout
    assert "ModuleNotFoundError" not in completed.stderr
    assert "Traceback" not in completed.stderr


def test_migration_probe_must_match_before_and_after_split_health():
    url = services()[-1]["url"]
    for wrong in ({"role": "worker"}, {"commit": COMMIT_B}, {"version": "0.1.0"}, {"status": "ok"}):
        payloads = good_payloads()
        payloads[url] = json.dumps({"status": "process_running", **wrong}).encode()
        payloads[url + "/build"] = runtime_payload("migration")
        assert runtime_verify(fetch=fetcher(payloads))["status"] == "blocked"
        payloads[url] = json.dumps({**json.loads(runtime_payload("migration")), **wrong}).encode()
        assert runtime_verify(fetch=fetcher(payloads))["status"] == "blocked"
    assert (
        runtime_verify(services=services()[:-1], required_roles=("migration",))["status"]
        == "blocked"
    )


@pytest.mark.parametrize(
    "target",
    [
        "https://example.invalid:bad/healthz",
        "https://example.invalid:0/healthz",
        "https://example.invalid:99999/healthz",
        "https://example.invalid/healthz/build",
        "https://example.invalid/healthz?key=private",
        "https://WORKER.example.invalid:443/healthz/",
        "https://example.invalid/api/health",
        "http://127.0.0.1/healthz",
    ],
)
def test_backend_runtime_target_must_fail_before_deploy(target):
    from scripts import verify_release_runtime as runtime

    with pytest.raises(runtime.ProbeError):
        runtime.normalize_services(
            ["worker=https://worker.example.invalid/healthz", "migration=" + target],
            backend=True,
        )


def test_backend_runtime_target_allows_separate_proxy_paths():
    from scripts import verify_release_runtime as runtime

    targets = ["api=https://demo.invalid/api/health"] + [
        f"{role}=https://demo.invalid/{role}/healthz"
        for role in ("worker", "assistant", "migration")
    ]
    assert len(runtime.normalize_services(targets, backend=True)) == 4
