"""Audit the exact files Git will deliver, independently of local line endings."""

import json
from pathlib import Path

from scripts import release_candidate as rc
from test_release_candidate import git, repository  # noqa: F401


def test_index_exposes_partial_staging_and_untracked(repository):
    root = repository
    path = root / "src/App.tsx"
    path.write_text("staged\n")
    git(root, "add", "src/App.tsx")
    path.write_text("later\n")
    (root / "scripts").mkdir()
    (root / "scripts/test.py").write_text("new\n")
    (root / "package-lock.json").unlink()
    (root / ".prettierignore").write_text("*.py\n")
    before = git(root, "ls-files", "--stage")
    report = rc.index_comparison(root)
    assert report["different"] == [
        ".prettierignore",
        "package-lock.json",
        "scripts/test.py",
        "src/App.tsx",
    ]
    assert not report["exact"]
    assert before == git(root, "ls-files", "--stage")
    git(root, "add", "-A")
    assert not rc.index_comparison(root)["different"]


def test_index_preserves_exact_migration_bytes(repository):
    root = repository
    target = root / "nexus_backend/migrations/postgres/001_fixture.sql"
    (root / ".gitattributes").write_bytes(b"* text=auto eol=lf\n")
    # The shared fixture was originally written using platform-native newlines.
    for name in git(root, "ls-files").splitlines():
        p = root / name
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
    target.write_bytes(b"SELECT 2;\n")
    git(root, "add", ".")
    first = rc.index_comparison(root)
    assert first["exact"] and first["index"] == rc.candidate_fingerprint(root)
    target.write_bytes(b"SELECT 2;\r\n")
    after = rc.index_comparison(root)
    assert after["index"] == first["index"]
    assert after["line_endings"] == ["nexus_backend/migrations/postgres/001_fixture.sql"]
    assert not after["exact"] and not after["different"]
    assert after["index"]["migration_sha256"] != rc.candidate_fingerprint(root)["migration_sha256"]


def test_review_describes_current_git_migrations():
    root = Path(__file__).resolve().parents[2]
    review = json.loads((root / "deploy/release/migration-review.json").read_text(encoding="utf8"))
    assert (
        review["candidate_migration_sha256"]
        == rc.index_comparison(root)["index"]["migration_sha256"]
    )


def test_technical_evidence_does_not_approve_a_release():
    import pytest
    from scripts import release_gate

    root = Path(__file__).resolve().parents[2]
    review = json.loads((root / "deploy/release/migration-review.json").read_text(encoding="utf8"))
    evidence = review["local_verification"]
    assert evidence["migration_sha256"] == review["candidate_migration_sha256"]
    assert evidence["sqlite"]["upload_preserved"]
    for major in ("16", "17"):
        proof = evidence["postgres"][major]
        assert proof["server_version_num"] // 10000 == int(major)
        assert proof["rls_all_enabled_and_forced"] and proof["ledger_checksums_verified"]
        assert proof["restricted_tests"] > 0 and proof["skipped"] == 0
    local = {"migration_sha256": review["candidate_migration_sha256"]}
    if review["status"] != "verified":
        with pytest.raises(release_gate.GateError):
            release_gate.verify_migration(review, local)
    with pytest.raises(release_gate.GateError):
        release_gate.verify_migration(dict(review, status="verified", reviewed_by=""), local)


def test_pg_gate_checks_book_paging():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/accounting.yml").read_text(encoding="utf8")
    step = workflow.split("--junitxml=tmp_test/ak05-ci-reports/desk-comparison.xml")[0].rsplit(
        "python scripts/test_accounting_postgres_isolated.py", 1
    )[1]
    assert "nexus_backend/tests/test_t73_book_postgres.py" in step
