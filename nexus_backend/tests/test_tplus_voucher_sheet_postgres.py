"""Restricted PG app sessions verify T+ supplement visibility and file identity."""

from uuid import uuid4

import pytest
from app.accounting.domain import AccountingError
from app.accounting.review import ReviewService
from app.business.service import BusinessService
from app.cases.service import CaseService
from app.legacy_migration.service import LegacyMigrationService
from app.legacy_migration.storage import LegacyOriginalStore
from app.workspace.service import WorkspaceService
from test_stage13_migration_postgres import (
    migration_case,
    business_case,
    business_postgres,
    pytestmark,
)  # noqa: F401
from test_tplus_voucher_sheet import rows, sheet


def test_archive_preserves_evidence_and_routes_only_to_scope(migration_case, tmp_path):
    c = migration_case
    legacy = LegacyMigrationService(c.db, LegacyOriginalStore(tmp_path / "objects"))
    business = BusinessService(c.db)
    workspace = WorkspaceService(
        c.db, c.service, business, ReviewService(c.db, c.service), CaseService(c.db, business)
    )

    def inbox(who):
        return workspace.list(
            who, book_id=c.book, kind="migration", perspective="reviewer", bucket="action"
        )["tasks"]

    def upload(blob, prior=None):
        version = legacy.get(c.owner, c.book, c.project)["project"]["version"]
        return legacy.upload(
            c.owner,
            c.book,
            c.project,
            "synthetic.xlsx",
            blob,
            "vouchers",
            {},
            version,
            uuid4().hex,
            prior,
        )

    blob = sheet(rows())
    first = upload(blob)
    fid = first["file"]["id"]
    assert upload(blob)["duplicate"] and first["inspection"]["voucher_check"]["vouchers"] == 2
    assert [(t["batch_id"], t["action_label"]) for t in inbox(c.owner)] == [(fid, "补充凭证资料")]
    assert inbox(c.reviewer) == []
    for actor, book in ((c.owner, c.other_book), (c.reviewer, c.book)):
        with pytest.raises(AccountingError) as denied:
            legacy.inspection(actor, book, c.project, fid)
        assert denied.value.status in (403, 404)
    changed = rows()
    changed[0][5] = "模拟修订"
    new = upload(sheet(changed), fid)
    assert new["file"]["id"] != fid
    assert [t["batch_id"] for t in inbox(c.owner)] == [new["file"]["id"]]
    with c.db.transaction(actor=c.owner) as conn:
        assert (
            conn.execute(
                "select count(*) from migration_jobs where project_id=?", (c.project,)
            ).fetchone()[0]
            == 0
        )
        for table in ("drafts", "vouchers", "exports"):
            assert (
                conn.execute(
                    "select count(*) from " + table + " where book_id=?", (c.book,)
                ).fetchone()[0]
                == 0
            )


def test_preview_does_not_confer_ledger_access(migration_case, tmp_path):
    c = migration_case
    legacy = LegacyMigrationService(c.db, LegacyOriginalStore(tmp_path / "objects"))
    data = rows()
    for row in data[:-1]:
        row[0] = row[0].replace("-09-", "-10-")
    blob = sheet(data)
    result = legacy.preview_tplus_sheet(c.reviewer, c.book, "test.xlsx", blob)
    assert result["check"]["balanced"] == 2 and result["targets"] == []
    for actor, book in ((c.viewer, c.book), (c.reviewer, c.other_book)):
        with pytest.raises(AccountingError):
            legacy.preview_tplus_sheet(actor, book, "test.xlsx", blob)


def test_supplement_replaces_original_and_only_worker_reads_history(
    migration_case, tmp_path, monkeypatch
):
    from app.accounting.database import Database
    from app.legacy_migration.models import VersionCommand
    from app.legacy_migration.worker import MigrationWorker
    from test_stage13_migration_postgres import WORKER_URL
    from test_tplus_voucher_sheet import supplemented, supplement_mapping

    c = migration_case
    store = LegacyOriginalStore(tmp_path / "objects")
    legacy = LegacyMigrationService(c.db, store)

    def upload(data, mapping, previous=None):
        version = legacy.get(c.owner, c.book, c.project)["project"]["version"]
        return legacy.upload(
            c.owner,
            c.book,
            c.project,
            "sample.xlsx",
            data,
            "vouchers",
            mapping,
            version,
            uuid4().hex,
            previous,
        )

    def parse(version):
        legacy.enqueue(
            c.owner,
            c.book,
            c.project,
            "parse",
            VersionCommand(
                expected_version=version, reason="模拟补件核对", idempotency_key=uuid4().hex
            ),
        )

    initial = upload(sheet(rows()), {})
    with pytest.raises(AccountingError, match="列映射"):
        parse(initial["detail"]["project"]["version"])
    headers, data = supplemented()
    updated = upload(sheet(data, headers), supplement_mapping(), initial["file"]["id"])
    # Application and worker clocks can differ. Immediately eligible work must
    # use the same clock as PostgreSQL's dispatch function.
    with monkeypatch.context() as clock:
        clock.setattr("app.legacy_migration.service.now", lambda: "2099-01-01T00:00:00+00:00")
        parse(updated["detail"]["project"]["version"])
    assert WORKER_URL
    worker = MigrationWorker(LegacyMigrationService(Database(WORKER_URL), store))
    job = worker.run_once()
    assert job and job["project_id"] == c.project
    current = legacy.records(c.owner, c.book, c.project)["records"]
    assert len(current) == 1 and current[0]["file_id"] == updated["file"]["id"]
    assert current[0]["payload"]["lines"][0]["auxiliaries"] == {"department": "demo"}
    with c.db.transaction(actor=c.owner) as conn:
        assert (
            conn.execute("SELECT status FROM migration_jobs WHERE id=?", (job["id"],)).fetchone()[0]
            == "succeeded"
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM migration_files WHERE project_id=?", (c.project,)
            ).fetchone()[0]
            == 2
        )
        for table in ("vouchers", "drafts", "exports"):
            assert (
                conn.execute(f"SELECT count(*) FROM {table} WHERE book_id=?", (c.book,)).fetchone()[
                    0
                ]
                == 0
            )
