"""The pilot preflight must never extend or sign the old review."""

import json
import pytest

from scripts import pilot_candidate as pc


def test_unsigned_scope_covers_new_files_without_changing_the_review():
    files = {
        "nexus_backend/migrations/postgres/392_example.sql": b"before",
        "nexus_backend/migrations/sqlite/293_example.sql": b"older",
    }
    expected = pc.rc._fingerprint(sorted((k, pc.digest(v)) for k, v in files.items()), "x")
    review = {
        "schema": "migration-release-review-v1",
        "status": "pending_human_review",
        "reviewed_by": None,
        "reviewed_at": None,
        "candidate_migration_sha256": expected["migration_sha256"],
    }
    before = json.dumps(review)
    files.update(
        {
            "nexus_backend/migrations/postgres/393_added.sql": b"new",
            "nexus_backend/migrations/sqlite/294_added.sql": b"newer",
        }
    )
    result = pc.pending_scope(files, review)
    assert not result["deploy_allowed"] and not result["signed"]
    assert result["review_matches"] is False
    assert len(result["new_migrations"]) == 2
    assert json.dumps(review) == before
    files["nexus_backend/migrations/sqlite/293_example.sql"] = b"edited"
    with pytest.raises(ValueError, match="pending review"):
        pc.pending_scope(files, review)


def test_pending_renewal_covers_full_scope_and_preserves_prior_review():
    files = {"nexus_backend/migrations/postgres/392_old.sql": b"old"}
    previous = pc.rc._digest([(p, pc.digest(v)) for p, v in files.items()])
    files["nexus_backend/migrations/postgres/402_new.sql"] = b"new"
    current = pc.rc._digest(sorted((p, pc.digest(v)) for p, v in files.items()))
    review = dict(
        schema="migration-release-review-v1",
        status="pending_human_review",
        candidate_migration_sha256=current,
        reviewed_by=None,
        reviewed_at=None,
        previous_pending_review={"candidate_migration_sha256": previous},
    )
    covered = pc.pending_scope(files, review)
    assert covered["review_matches"] and covered["review_inventory"] == 2
    assert len(covered["new_migrations"]) == 1 and not covered["deploy_allowed"]
    for edited in (
        {"reviewed_by": "self"},
        {"previous_pending_review": {}},
        {"status": "verified"},
        {"reviewed_at": "2026-01-02"},
    ):
        with pytest.raises(ValueError):
            pc.pending_scope(files, review | edited)
    files["nexus_backend/migrations/postgres/392_old.sql"] = b"changed"
    review["candidate_migration_sha256"] = pc.rc._digest(
        sorted((p, pc.digest(v)) for p, v in files.items())
    )
    with pytest.raises(ValueError):
        pc.pending_scope(files, review)


def test_403_keeps_402_inventory_unsigned_and_cannot_hide_a_changed_393():
    files = {
        "nexus_backend/migrations/postgres/393_a.sql": b"keep",
        "nexus_backend/migrations/postgres/402_b.sql": b"keep",
        "nexus_backend/migrations/sqlite/299_c.sql": b"keep",
    }

    def inventory():
        return pc.rc._digest(sorted((p, pc.digest(v)) for p, v in files.items()))

    old = dict(
        schema="migration-release-review-v1",
        status="pending_human_review",
        candidate_migration_sha256=inventory(),
        reviewed_by=None,
        reviewed_at=None,
    )
    new = "nexus_backend/migrations/postgres/403_inspection_tax_handoffs.sql"
    files[new] = b"added"
    delta = pc.pending_scope(files, old)
    assert not delta["review_matches"] and delta["review_inventory"] == 3
    assert [row["path"] for row in delta["new_migrations"]] == [new]
    renewed = dict(old, candidate_migration_sha256=inventory(), previous_pending_review=old)
    covered = pc.pending_scope(files, renewed)
    assert covered["review_inventory"] == 4 and covered["review_matches"]
    assert not covered["signed"] and not covered["deploy_allowed"]
    files["nexus_backend/migrations/postgres/393_a.sql"] = b"tampered"
    with pytest.raises(ValueError):
        pc.pending_scope(files, dict(renewed, candidate_migration_sha256=inventory()))


def test_projected_sources_must_include_route_and_kernel_dependencies():
    for path in (
        "nexus_backend/migrations/postgres/403_inspection_tax_handoffs.sql",
        "nexus_backend/app/assistant/routing.py",
        "nexus_backend/app/assistant/service.py",
        "nexus_backend/tests/test_akr_continuity.py",
    ):
        assert path in pc.REQUIRED


def test_404_requires_guard_and_reconciles_exact_previous_403_inventory():
    resume = "nexus_backend/migrations/postgres/404_resumed_proposal_due.sql"
    for path in (resume, "public/entry-guard.js"):
        with pytest.raises(ValueError, match="missing dependencies"):
            pc.require_delivery(dict.fromkeys(pc.REQUIRED - {path}, b""))

    files = {pc.HANDOFF_MIGRATION: b"history", "nexus_backend/migrations/sqlite/299_x.sql": b"old"}

    def inventory():
        return pc.rc._digest(sorted((p, pc.digest(v)) for p, v in files.items()))

    old = dict(
        schema="migration-release-review-v1",
        status="pending_human_review",
        candidate_migration_sha256=inventory(),
        reviewed_by=None,
        reviewed_at=None,
    )
    files[resume] = b"forward"
    pending = pc.pending_scope(files, old)
    assert not pending["review_matches"] and pending["review_inventory"] == 2
    assert [row["path"] for row in pending["new_migrations"]] == [resume]
    renewed = dict(old, candidate_migration_sha256=inventory(), previous_pending_review=old)
    covered = pc.pending_scope(files, renewed)
    assert covered["review_matches"] and covered["review_inventory"] == 3
    assert not covered["signed"] and not covered["deploy_allowed"]
    files[pc.HANDOFF_MIGRATION] = b"changed"
    with pytest.raises(ValueError, match="prior migration inventory"):
        pc.pending_scope(files, dict(renewed, candidate_migration_sha256=inventory()))
