"""The deployment workflows must consume, never bypass, the accepted candidate."""

from pathlib import Path
import re

import pytest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
BACKEND = WORKFLOWS / "deploy-backend.yml"
WEB = WORKFLOWS / "deploy-web.yml"


def text(path):
    return path.read_text(encoding="utf-8")


def trigger_block(content):
    found = re.search(r"^on:\n(.*?)^(?:permissions|concurrency|jobs):", content, re.M | re.S)
    assert found, "Workflow has no trigger block"
    return found.group(1)


def job_block(content, name):
    found = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", content, re.M | re.S)
    assert found, f"Missing job: {name}"
    return found.group(1)


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_deploy_never_runs_directly_on_a_branch_push(path):
    content = text(path)
    triggers = trigger_block(content)
    assert "workflow_dispatch:" in triggers
    # Deployment is an explicit operator action, never a side effect of a
    # push or of the Accounting workflow completing on main.
    assert "workflow_run:" not in triggers
    assert not re.search(r"^\s{2}push:", triggers, re.M)
    # A manual run must name the immutable candidate instead of taking main.
    assert re.search(r"^ {6}candidate:\n(?:.*\n)*? {8}required: true", triggers, re.M)


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_checkout_is_pinned_to_the_event_candidate_not_main(path):
    content = text(path)
    assert "inputs.candidate" in content
    assert "ref: ${{ inputs.candidate }}" in content
    assert (
        "ref: ${{ needs.gate.outputs.commit }}" in content
        or "ref: ${{ steps.resolve.outputs.commit }}" in content
    )


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_gate_rechecks_raw_pg_evidence_for_the_same_commit(path):
    content = text(path)
    gate = job_block(content, "gate")
    assert "scripts/release_gate.py resolve" in gate
    assert "actions/download-artifact@v4" in gate
    assert "run-id:" in gate
    assert "scripts/check_release_candidate.py" in gate
    assert "--mode technical" in gate
    assert "--pg16" in gate and "--pg17" in gate
    assert "scripts/release_gate.py verify" in gate
    assert "actions/upload-artifact@v4" in gate
    assert "release-gate-receipt" in gate
    assert "continue-on-error" not in gate
    assert "|| true" not in gate


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_deploy_job_depends_on_the_gate(path):
    content = text(path)
    deploy = job_block(content, "deploy")
    needs = re.search(r"^    needs:\s*(.+)$", deploy, re.M)
    assert needs, "deploy has no dependency"
    declared = {item.strip().strip("[]") for item in needs.group(1).split(",")}
    # GitHub only exposes outputs of direct dependencies.  Using needs.gate in
    # deploy therefore requires gate to be a direct dependency, not merely the
    # dependency of build.
    assert "gate" in declared, "deploy must depend on gate directly"
    if "build" in declared:
        build = job_block(content, "build")
        assert re.search(r"^    needs:\s*gate", build, re.M)


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_deploy_consumes_the_same_candidate_receipt(path):
    deploy = job_block(text(path), "deploy")
    assert "name: release-gate-receipt" in deploy
    assert "Refuse to deploy without the accepted candidate" in deploy
    assert 'gate["candidate"]["head"]' in deploy
    assert "deploy_allowed" in deploy
    assert "runtime_verification_required" in deploy


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_gate_downloads_p01_recovery_evidence_for_the_same_run(path):
    gate = job_block(text(path), "gate")
    assert "p01-joint-recovery-evidence" in gate
    assert "steps.resolve.outputs.p01_run_id" in gate
    assert "scripts/recovery_evidence.py" in gate
    assert "--recovery tmp_test/release-gate/recovery.json" in gate
    assert "--recovery-reports tmp_test/release-gate/p01" in gate


def test_backend_verifies_api_and_every_required_worker_after_triggering():
    content = text(BACKEND)
    deploy = job_block(content, "deploy")
    # Triggering only queues work; the auditable script pins and waits, so a
    # queued request or a missing deployment id can never be logged as success.
    assert "scripts/deploy_coolify.py" in deploy
    assert '--commit "$COMMIT"' in deploy
    assert "all backend deploys queued" not in deploy
    assert "scripts/verify_release_runtime.py" in deploy
    for role in ("api", "worker", "assistant", "migration"):
        assert f'--service "{role}=${{RELEASE_{role.upper()}_HEALTH_URL}}"' in deploy
        assert f"--required-role {role}" in deploy
        assert f"secrets.RELEASE_{role.upper()}_HEALTH_URL" in deploy.split("scripts/deploy_coolify.py")[0]
    assert deploy.index("normalize_services") < deploy.index("scripts/deploy_coolify.py")
    assert "backend=True" in deploy.split("scripts/deploy_coolify.py")[0]
    assert "--expected-commit" in deploy
    assert "RELEASE_API_HEALTH_URL" in deploy
    assert "RELEASE_WORKER_HEALTH_URL" in deploy
    assert "RELEASE_ASSISTANT_HEALTH_URL" in deploy
    assert "continue-on-error" not in deploy


def test_web_builds_once_from_the_pinned_commit_and_ships_that_artifact():
    content = text(WEB)
    build = job_block(content, "build")
    deploy = job_block(content, "deploy")
    assert "VITE_BUILD_COMMIT: ${{ needs.gate.outputs.commit }}" in build
    assert "actions/upload-artifact@v4" in build
    assert "dist.tar.gz" in build
    assert "needs: [gate, build]" in deploy
    assert "actions/download-artifact@v4" in deploy
    assert "dist.tar.gz" in deploy
    # The image tag must contain the candidate commit, not only a timestamp.
    assert "short_commit" in content
    assert 'TAG="$(date +%Y%m%d-%H%M%S)"' in content
    assert "Verify shipped image tag" in deploy
    assert 'case "$IMG" in *"$TAG"*)' in deploy
    assert "continue-on-error" not in deploy


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_workflow_contract_declares_the_required_permissions(path):
    content = text(path)
    assert "permissions:" in content
    assert re.search(r"^ {2}contents: read$", content, re.M)
    assert re.search(r"^ {2}actions: read$", content, re.M)


def test_migration_review_is_a_reviewable_committed_artifact():
    review = ROOT / "deploy/release/migration-review.json"
    assert review.is_file()
    assert "deploy/release/migration-review.json" in text(BACKEND)
    assert "deploy/release/migration-review.json" in text(WEB)


@pytest.mark.parametrize("path", [BACKEND, WEB])
def test_deploy_requires_an_explicit_operator_confirmation(path):
    content = text(path)
    dispatch = re.search(r"^  workflow_dispatch:\n(.*?)(?=^\S)", content, re.M | re.S)
    assert dispatch, "workflow_dispatch trigger is missing"
    assert "confirm_deploy:" in dispatch.group(1)
    assert re.search(r"confirm_deploy:.*?required: true", dispatch.group(1), re.S)
    deploy = job_block(content, "deploy")
    # Naming a candidate is not enough: the operator must also type DEPLOY.
    assert "if: inputs.confirm_deploy == 'DEPLOY'" in deploy

def test_required_e2e_shard_includes_exact_five_roles_and_ledger_comparison():
    accounting = text(WORKFLOWS / "accounting.yml")
    e2e = job_block(accounting, "e2e")
    assert "shard: [1, 2, 3, 4]" in e2e
    assert "if: matrix.shard == 2\n        run: node scripts/run_e2e.mjs --mode preview --suite desk" in e2e
    assert "test-reports/e2e-desk/*/reports/*.json" in e2e
    assert "continue-on-error" not in e2e
    assert "e2e" in job_block(accounting,"controlled-candidate-check").split("steps:")[0]
    pg = job_block(accounting,"ak05-postgres-gate")
    assert "test_t25_comparison_postgres.py" in pg
    assert "test_five_ops_postgres.py" in pg
    assert "test_fsc_role_desk_postgres.py" in pg


def test_desk_required_gate_includes_admin_and_filing_regressions():
    pg = job_block(text(WORKFLOWS / "accounting.yml"), "ak05-postgres-gate")
    command = pg.split("--junitxml=tmp_test/ak05-ci-reports/desk-comparison.xml")[0].rsplit("python scripts/test_accounting_postgres_isolated.py", 1)[1]
    assert "-p scripts.qa_no_skip" in command
    for target in (
        "t30_admin_readiness_postgres.py",
        "t44_sources_postgres.py",
        "t45_current_work_postgres.py",
        "t58_work_observations_postgres.py",
        "t59_followups_postgres.py",
        "t60_invoice_guard_postgres.py",
        "t60_bank_recheck_postgres.py",
        "t61_source_links_postgres.py",
        "t62_draft_control_postgres.py",
        "t63_inspections_postgres.py",
        "t64_template_reuse_postgres.py",
        "t64_document_lookup_postgres.py",
        "t66_automation_amounts_postgres.py",
        "t67_receivable_posting_postgres.py",
        "t68_queue_postgres.py",
        "t69_archive_postgres.py",
        "t71_tax_actions_postgres.py",
        "next_p0_receipts_postgres.py::test_tax_receipt_upload_has_real_pg_consumed_binding_and_original",
        "dcp_r123_postgres.py::test_restricted_filings_and_handoff_success",
        "dcp_r123_postgres.py::test_native_filing_scope_identity_and_date",
    ):
        assert "nexus_backend/tests/test_" + target in command
