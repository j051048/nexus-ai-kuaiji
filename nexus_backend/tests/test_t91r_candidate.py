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


def test_projected_sources_must_include_route_and_kernel_dependencies():
    for path in (
        "nexus_backend/app/assistant/routing.py",
        "nexus_backend/app/assistant/service.py",
        "nexus_backend/tests/test_akr_continuity.py",
    ):
        assert path in pc.REQUIRED
