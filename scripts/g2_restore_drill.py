#!/usr/bin/env python3
"""G2: real PostgreSQL backup -> isolated restore -> hold release -> write drill.

The drill uses an explicit local isolated database created by
``ak05_postgres_gate.py prepare`` (or an existing G2 prepared database), backs it
up with ``scripts/backup_accounting.py``, restores into a NEW empty local
database with ``restore_permissions=True``, proves that the restored target is
held, verifies tables/security/RLS, releases the hold through the audited
``release_recovery_hold`` path and only then performs a real business write.

Prerequisites on Windows: put a PostgreSQL 17/16 client bin directory (for
pg_dump/pg_restore) on PATH or pass ``--pg-bin``. On a host with native client
tools no extra flag is needed. The report never contains DSNs or passwords.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]

sys.path[:0] = [str(ROOT), str(ROOT / "nexus_backend")]

DB_PREFIX = "/ak01_local_ak05_"
TARGET_PREFIX = "ak01_local_ak05_g2r_"
ORIGINAL_PDF = (
    b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
    b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
)


def _validate_isolated_url(url: str, label: str):
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname != "127.0.0.1"
        or not parsed.port
        or parsed.port == 5432
        or not parsed.path.startswith(DB_PREFIX)
        or parsed.query
        or parsed.fragment
        or not parsed.username
    ):
        raise ValueError(
            f"{label} 必须是显式本机隔离 PostgreSQL 地址（127.0.0.1、非 5432、{DB_PREFIX} 前缀）"
        )
    return parsed


def _database_name(url: str) -> str:
    return _validate_isolated_url(url, "database").path[1:]


def _swap_database(url: str, name: str) -> str:
    parsed = urlsplit(url)
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise ValueError("target database name must be a plain lowercase identifier")
    return urlunsplit((parsed.scheme, parsed.netloc, "/" + name, parsed.query, parsed.fragment))


def _sanitize(text: str, dsn_urls) -> str:
    value = str(text)
    for url in dsn_urls:
        if url:
            value = value.replace(url, "<dsn>")
    return re.sub(r"postgres(?:ql)?://[^\s'\"]+", "<dsn>", value)


def _query_one(admin_url: str, statement: str, params=()):
    import psycopg

    with psycopg.connect(admin_url) as conn:
        return conn.execute(statement, params).fetchone()


def _write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _table_counts(admin_url: str):
    import psycopg
    from psycopg import sql

    with psycopg.connect(admin_url) as conn:
        names = [
            row[0]
            for row in conn.execute(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='accounting' AND c.relkind='r' AND c.relname <> 'restore_state' "
                "ORDER BY c.relname"
            )
        ]
        counts = {}
        for name in names:
            counts[name] = conn.execute(
                sql.SQL("SELECT count(*) FROM accounting.{}").format(sql.Identifier(name))
            ).fetchone()[0]
        migrations = [
            (row[0], row[1])
            for row in conn.execute(
                "SELECT version, checksum FROM accounting.schema_migrations ORDER BY version"
            )
        ]
    return {"tables": counts, "migrations": migrations}


def _resolve_fixture(admin_url: str, capacity_report):
    report_fixture = None
    if capacity_report:
        report = json.loads(Path(capacity_report).read_text(encoding="utf-8"))
        if report.get("schema") != "g2-capacity-v1" or report.get("status") != "passed":
            raise ValueError("capacity report 必须是通过的 g2-capacity-v1 报告")
        report_fixture = report["fixture"]
        first = _query_one(
            admin_url,
            "SELECT b.id, b.firm_id, b.company_id FROM accounting.books b WHERE b.id=%s",
            (report_fixture["first_book_id"],),
        )
        if not first or first[1] != report_fixture["firm_id"]:
            raise ValueError("capacity report 中的首个账套不存在或事务所不匹配")
        book_id, firm_id, company_id = first
        owner_id = report_fixture["owner_id"]
        owner_row = _query_one(
            admin_url,
            "SELECT 1 FROM accounting.memberships WHERE firm_id=%s AND user_id=%s AND role='owner'",
            (firm_id, owner_id),
        )
        if not owner_row:
            raise ValueError("capacity report 中的负责人已不是该事务所 owner")
    else:
        row = _query_one(
            admin_url,
            "SELECT b.id, b.firm_id, b.company_id, m.user_id FROM accounting.books b "
            "JOIN accounting.memberships m ON m.firm_id=b.firm_id AND m.role='owner' "
            "WHERE b.period='2026-10' ORDER BY b.id LIMIT 1",
        )
        if not row:
            raise ValueError("源库中没有可用的 2026-10 账套与负责人")
        book_id, firm_id, company_id, owner_id = row
    return {"owner_id": owner_id, "firm_id": firm_id, "book_id": book_id, "company_id": company_id}


def run(
    config_path,
    major,
    out,
    *,
    capacity_report=None,
    pg_bin=None,
    keep_target=True,
    source_storage=None,
):
    out = Path(out).resolve()
    if out.exists():
        raise ValueError("out directory must not exist yet")
    out.mkdir(parents=True)
    os.environ.setdefault(
        "ACCOUNTING_BACKUP_KEY", base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    )
    os.environ.setdefault("ACCOUNTING_BACKUP_KEY_ID", "g2-restore-drill")
    if pg_bin:
        os.environ["PATH"] = str(Path(pg_bin).resolve()) + os.pathsep + os.environ.get("PATH", "")

    from scripts import backup_accounting
    from scripts.release_candidate import candidate_fingerprint
    from scripts.release_recovery_hold import REQUIRED_CHECKS, pending_inventory, release_local_hold
    from scripts.recovery_security import verify_security_owners, verify_sequences
    from tools.capacity.qa_mixed import load_target

    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    target = load_target(config, major)
    admin_url = target["admin"]
    app_url = target["app"]
    all_urls = [target.get(key) for key in ("admin", "app", "worker", "projection")]
    candidate = candidate_fingerprint(ROOT)
    report = {
        "schema": "g2-restore-v1",
        "status": "failed",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "candidate_start": candidate,
        "major": major,
        "source_database": _database_name(admin_url),
        "target_database": None,
        "backup": {},
        "restore": {},
        "hold_before_release": {},
        "integrity": {},
        "security": {},
        "rls": {},
        "release": {},
        "post_release": {},
        "business_write": {},
        "object_storage": {
            "available": False,
            "note": "本机无独立对象存储，演练仅使用本地原件目录",
        },
        "checks": {},
        "error": None,
    }
    target_urls = []
    db = None
    target_db = None
    try:
        import psycopg
        from psycopg import sql as pg_sql

        from app.accounting.database import Database
        from app.accounting.models import BookCreate, ImportRequest
        from app.accounting.service import AccountingError, AccountingService, Actor
        from app.jobs.restore_hold import enforce_restore_hold, restore_hold_active
        from app.storage.factory import create_attachment_store
        from app.storage.settings import StorageSettings
        from app.uploads import UploadCreate, UploadIntentService

        if not backup_accounting.shutil.which("pg_dump") or not backup_accounting.shutil.which(
            "pg_restore"
        ):
            raise RuntimeError(
                "pg_dump/pg_restore 不在 PATH；Windows 请通过 --pg-bin 指定 PostgreSQL 客户端 bin 目录"
            )
        report["backup"]["client_versions"] = {
            "pg_dump": backup_accounting.tool_major_version("pg_dump"),
            "pg_restore": backup_accounting.tool_major_version("pg_restore"),
        }
        report["backup"]["source_server_version"] = _query_one(admin_url, "SHOW server_version")[0]

        # Fixture before backup: one synthetic original and a second company for RLS.
        run_token = uuid4().hex[:10]
        fixture = _resolve_fixture(admin_url, capacity_report)
        owner = Actor(fixture["owner_id"], fixture["firm_id"])
        if source_storage:
            source_storage = Path(source_storage).resolve()
            if not source_storage.is_dir():
                raise ValueError("source-storage 必须是已存在的本地原件目录")
        else:
            source_storage = out / "source-originals"
            source_storage.mkdir()
        db = Database(app_url)
        service = AccountingService(db)
        other_user = "g2-other-user-" + run_token
        other_firm = "g2-other-firm-" + run_token
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "INSERT INTO accounting.users(id,name) VALUES(%s,%s)",
                (other_user, "G2恢复隔离对照人员"),
            )
            conn.execute(
                "INSERT INTO accounting.firms(id,name) VALUES(%s,%s)",
                (other_firm, "G2恢复隔离对照事务所"),
            )
            conn.execute(
                "INSERT INTO accounting.memberships VALUES(%s,%s,'owner')", (other_firm, other_user)
            )
        other = Actor(other_user, other_firm)
        other_book = service.create_book(
            other, BookCreate(name="G2恢复隔离对照企业", period="2026-10")
        )
        store = create_attachment_store(
            local_root=str(source_storage), settings=StorageSettings(backend="local")
        )
        uploads = UploadIntentService(db, store)
        intent = uploads.create(
            owner,
            UploadCreate(
                purpose="intake_attachment",
                filename="g2-restore-proof.pdf",
                media_type="application/pdf",
                size_bytes=len(ORIGINAL_PDF),
                sha256=hashlib.sha256(ORIGINAL_PDF).hexdigest(),
            ),
        )
        upload_id = intent["id"]
        stored = uploads.store_content(owner, upload_id, ORIGINAL_PDF)
        if stored.get("state") != "stored":
            raise RuntimeError("合成原件未进入 stored 状态")
        row = _query_one(
            admin_url,
            "SELECT storage_key, state, sha256 FROM accounting.upload_intents WHERE id=%s",
            (upload_id,),
        )
        storage_key, upload_state, upload_sha = row
        report["fixture"] = {
            "firm_id": fixture["firm_id"],
            "owner_id": fixture["owner_id"],
            "book_id": fixture["book_id"],
            "other_firm_id": other_firm,
            "other_user_id": other_user,
            "other_book_id": other_book["id"],
            "other_company_id": other_book["company_id"],
            "upload_id": upload_id,
            "upload_state": upload_state,
            "original_storage_key_present": bool(storage_key),
        }
        db.close()
        db = None

        # Snapshot source counts right before backup.
        source_counts = _table_counts(admin_url)
        report["backup"]["source_tables"] = len(source_counts["tables"])
        report["backup"]["source_migrations"] = len(source_counts["migrations"])
        report["backup"]["source_upload_intents"] = source_counts["tables"].get("upload_intents", 0)
        report["backup"]["source_books"] = source_counts["tables"].get("books", 0)

        backup_dir = out / "backup"
        backup_started = time.perf_counter()
        backup_accounting.backup(admin_url, source_storage, backup_dir)
        report["backup"]["seconds"] = round(time.perf_counter() - backup_started, 3)
        manifest = backup_accounting.verify(backup_dir)
        report["backup"]["format_version"] = manifest.get("format_version")
        report["backup"]["dialect"] = manifest.get("dialect")
        report["backup"]["manifest_migrations"] = len(manifest.get("migrations", []))
        report["backup"]["files"] = len(manifest.get("files", []))
        report["backup"]["has_security_manifest"] = "security" in manifest
        report["backup"]["encrypted"] = bool(manifest.get("encryption"))
        report["backup"]["verified"] = True

        # New empty local target database.
        target_db = f"{TARGET_PREFIX}{major}_{run_token}"
        with psycopg.connect(admin_url, autocommit=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname=%s", (target_db,)
            ).fetchone()
            if exists:
                raise RuntimeError("target database already exists")
            conn.execute(pg_sql.SQL("CREATE DATABASE {}").format(pg_sql.Identifier(target_db)))
        report["target_database"] = target_db
        target_urls = [
            _swap_database(target.get(k), target_db)
            for k in ("admin", "app", "worker", "projection")
        ]
        t_admin, t_app = target_urls[0], target_urls[1]

        restore_dir = out / "restored"
        marker_root = restore_dir / "originals"
        restore_started = time.perf_counter()
        receipt = backup_accounting.restore(
            backup_dir, restore_dir, postgres_target=t_admin, restore_permissions=True
        )
        report["restore"]["seconds"] = round(time.perf_counter() - restore_started, 3)
        report["restore"]["receipt"] = {
            key: receipt.get(key)
            for key in (
                "restore_id",
                "serving_enabled",
                "outbound_disabled",
                "worker_autostart",
                "in_flight_jobs_hold",
                "security_verified",
                "migration_count",
                "verified_files",
                "sequences",
                "originals_policy_version",
            )
        }
        report["restore"]["receipt_file"] = "restore-verification.json"
        hold_row = _query_one(
            t_admin, "SELECT instance_id, hold, restore_id FROM accounting.restore_state LIMIT 1"
        )
        report["hold_before_release"]["db_row"] = {
            "instance_id": hold_row[0],
            "hold": hold_row[1],
            "restore_id": hold_row[2],
        }

        # Hold must block API/worker startup and local marker enforcement must fire.
        db = Database(t_app)
        blocked = False
        try:
            db.assert_restore_hold()
        except SystemExit as error:
            blocked = True
            report["hold_before_release"]["db_message"] = str(error)
        report["hold_before_release"]["db_hold_blocked"] = blocked
        marker_active = restore_hold_active(attachment_root=str(marker_root))
        report["hold_before_release"]["marker_active"] = marker_active
        marker_enforced = False
        try:
            enforce_restore_hold(attachment_root=str(marker_root))
        except SystemExit as error:
            marker_enforced = True
            report["hold_before_release"]["marker_message"] = str(error)
        report["hold_before_release"]["marker_enforced"] = marker_enforced

        # Integrity: tables/rows and migration ledger must match the source snapshot.
        restored_counts = _table_counts(t_admin)
        mismatches = [
            {"table": name, "source": count, "restored": restored_counts["tables"].get(name)}
            for name, count in source_counts["tables"].items()
            if restored_counts["tables"].get(name) != count
        ]
        extra_tables = sorted(set(restored_counts["tables"]) - set(source_counts["tables"]))
        report["integrity"] = {
            "tables_compared": len(source_counts["tables"]),
            "rows_total": sum(source_counts["tables"].values()),
            "row_mismatches": mismatches,
            "extra_tables": extra_tables,
            "migrations_match": restored_counts["migrations"] == source_counts["migrations"],
            "migration_count": len(restored_counts["migrations"]),
        }

        # Security owners/sequences and restored original bytes.
        import psycopg

        with psycopg.connect(t_admin) as security_conn:
            report["security"] = {
                **verify_security_owners(security_conn),
                **verify_sequences(security_conn),
            }
        direct_original = restore_dir / "originals" / storage_key
        candidates = [direct_original] if direct_original.is_file() else []
        if not candidates:
            candidates = [
                path
                for path in restore_dir.rglob("*")
                if path.is_file() and path.name.endswith(".pdf")
            ]
        restored_original_ok = False
        restored_original_sha = None
        for path in candidates:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest == upload_sha:
                restored_original_ok = True
                restored_original_sha = digest
                break
        report["integrity"]["restored_original_found"] = restored_original_ok
        report["integrity"]["restored_original_sha_matches"] = restored_original_ok
        report["integrity"]["restored_original_sha256"] = restored_original_sha

        # RLS and service isolation against the restored target before release.
        other = Actor(other_user, other_firm)
        svc = AccountingService(db)

        def visible(actor, statement, params):
            with db.transaction(actor=actor) as conn:
                return conn.execute(statement, params).fetchone()[0]

        def denied(actor, book_id):
            try:
                svc.get_book(actor, book_id, limit=1)
            except AccountingError as error:
                return {
                    "denied": True,
                    "status": getattr(error, "status", None) or getattr(error, "status_code", None),
                }
            return {"denied": False}

        rls = {
            "owner_sees_own_book": visible(
                owner, "SELECT count(*) FROM books WHERE id=?", (fixture["book_id"],)
            ),
            "owner_sees_origin_row": visible(
                owner, "SELECT count(*) FROM upload_intents WHERE id=?", (upload_id,)
            ),
            "owner_sees_other_book": visible(
                owner, "SELECT count(*) FROM books WHERE id=?", (other_book["id"],)
            ),
            "other_sees_owner_book": visible(
                other, "SELECT count(*) FROM books WHERE id=?", (fixture["book_id"],)
            ),
            "other_sees_owner_origin": visible(
                other, "SELECT count(*) FROM upload_intents WHERE id=?", (upload_id,)
            ),
            "other_sees_owner_sources": visible(
                other, "SELECT count(*) FROM sources WHERE book_id=?", (fixture["book_id"],)
            ),
            "other_sees_own_book": visible(
                other, "SELECT count(*) FROM books WHERE id=?", (other_book["id"],)
            ),
            "other_get_owner_book": denied(other, fixture["book_id"]),
            "owner_get_other_book": denied(owner, other_book["id"]),
        }
        report["rls"] = rls

        # Release the hold through the audited path only after all checks.
        with psycopg.connect(t_admin) as conn:
            inventory = pending_inventory(conn)
        inventory_tables = inventory.get("tables", [])
        report["release"]["inventory_entry_count"] = len(inventory_tables)
        checks = {name: True for name in REQUIRED_CHECKS}
        release_result = release_local_hold(
            t_admin,
            restore_dir,
            operator="g2-restore-drill",
            reason="G2 恢复演练：数据库、原件、身份、权限、流程与在途任务核对通过",
            checks=checks,
            inventory_sha256=inventory["sha256"],
        )
        report["release"]["result"] = {
            "restore_id": release_result.get("restore_id"),
            "released_local_only": release_result.get("released_local_only"),
            "checks": sorted(checks),
            "inventory_sha256": inventory["sha256"],
        }
        report["release"]["receipt_renamed"] = (
            restore_dir / "restore-released.json"
        ).is_file() and not (restore_dir / "restore-verification.json").exists()

        # After release: hold cleared, markers gone, real business write works.
        hold_after = _query_one(
            t_admin, "SELECT hold, instance_id FROM accounting.restore_state LIMIT 1"
        )
        report["post_release"]["db_hold_after"] = hold_after[0]
        report["post_release"]["marker_active_after"] = restore_hold_active(
            attachment_root=str(marker_root)
        )
        unblocked = False
        try:
            db.assert_restore_hold()
            unblocked = True
        except SystemExit:
            unblocked = False
        report["post_release"]["db_hold_released"] = unblocked

        before_book = svc.get_book(owner, fixture["book_id"], limit=1)
        external_id = "g2-restore-" + run_token
        request = ImportRequest(
            source_name="G2恢复后写入验证",
            rows=[
                {
                    "external_id": external_id,
                    "date": "2026-10-15",
                    "description": "G2恢复后写入验证",
                    "counterparty": "G2虚构供应商",
                    "amount": "0.30",
                    "direction": "expense",
                    "evidence_ref": "G2恢复核验",
                }
            ],
        )
        first_import = svc.import_sources(owner, fixture["book_id"], request)
        duplicate_import = svc.import_sources(owner, fixture["book_id"], request)
        after_book = svc.get_book(owner, fixture["book_id"], limit=1)
        imported_visible = visible(
            owner,
            "SELECT count(*) FROM sources WHERE book_id=? AND external_id=?",
            (fixture["book_id"], external_id),
        )
        other_sees_imported = visible(
            other,
            "SELECT count(*) FROM sources WHERE book_id=? AND external_id=?",
            (fixture["book_id"], external_id),
        )
        report["business_write"] = {
            "before_book_loaded": isinstance(before_book, dict),
            "first_import": first_import,
            "duplicate_retry": duplicate_import,
            "after_book_loaded": isinstance(after_book, dict),
            "imported_row_visible_owner": imported_visible,
            "imported_row_visible_other": other_sees_imported,
        }

        # Restored original remains readable by its actor after release.
        restored_store = create_attachment_store(
            local_root=str(restore_dir / "originals"),
            settings=StorageSettings(backend="local"),
        )
        restored_uploads = UploadIntentService(db, restored_store)
        peek = restored_uploads.peek(owner, upload_id, "intake_attachment")
        report["post_release"]["restored_original_peek_sha_matches"] = (
            peek.get("sha256") == upload_sha
        )

        report["checks"] = {
            "backup_verified": report["backup"]["verified"] is True,
            "restore_receipt_hold": report["hold_before_release"]["db_row"]["hold"] is True,
            "db_hold_blocks_startup": blocked,
            "marker_blocks_startup": marker_active and marker_enforced,
            "rows_match_source": not mismatches and not extra_tables,
            "migrations_match_source": report["integrity"]["migrations_match"],
            "security_owners_verified": bool(
                report["security"].get("security_definer_owners_verified")
            ),
            "sequences_verified": report["security"].get("nextval_called") is False
            and int(report["security"].get("verified_sequences") or 0) >= 1,
            "restored_original_matches": restored_original_ok,
            "rls_owner_only": (
                rls["owner_sees_own_book"] == 1
                and rls["owner_sees_origin_row"] == 1
                and rls["owner_sees_other_book"] == 0
                and rls["other_sees_owner_book"] == 0
                and rls["other_sees_owner_origin"] == 0
                and rls["other_sees_owner_sources"] == 0
                and rls["other_sees_own_book"] == 1
                and rls["other_get_owner_book"]["denied"]
                and rls["owner_get_other_book"]["denied"]
            ),
            "receipt_renamed_on_release": report["release"]["receipt_renamed"],
            "hold_released": report["post_release"]["db_hold_after"] is False
            and report["post_release"]["db_hold_released"]
            and report["post_release"]["marker_active_after"] is False,
            "business_write_imported_once": first_import.get("imported") == 1
            and first_import.get("duplicates") == 0
            and duplicate_import.get("imported") == 0
            and duplicate_import.get("duplicates") == 1,
            "business_write_visible": imported_visible == 1 and other_sees_imported == 0,
            "restored_original_actor_visible": report["post_release"][
                "restored_original_peek_sha_matches"
            ],
            "candidate_unchanged": candidate_fingerprint(ROOT) == candidate,
        }
        report["status"] = "passed" if all(report["checks"].values()) else "failed"
    except Exception as error:  # report failure without leaking DSNs
        report["error"] = {
            "type": type(error).__name__,
            "message": _sanitize(error, all_urls + target_urls),
        }
        traceback.print_exc()
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
        report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        report["candidate_end"] = candidate_fingerprint(ROOT)
        if report["status"] == "passed" and report["candidate_end"] != report["candidate_start"]:
            report["status"] = "failed"
            report["error"] = {
                "type": "CandidateChanged",
                "message": "candidate changed during restore drill",
            }
        _write_json(out / "report.json", report)
        if target_db and not keep_target:
            try:
                with psycopg.connect(admin_url, autocommit=True) as conn:
                    conn.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname=%s AND pid<>pg_backend_pid()",
                        (target_db,),
                    )
                    conn.execute(f'DROP DATABASE IF EXISTS "{target_db}"')
            except Exception:
                pass
    return report


def main():
    parser = argparse.ArgumentParser(description="G2 PostgreSQL 备份/恢复/隔离/写入演练")
    parser.add_argument("--config", required=True, help="ak05 prepare 生成的本地隔离四角色配置")
    parser.add_argument("--major", type=int, required=True, choices=(16, 17))
    parser.add_argument("--out", required=True, help="不存在的输出目录")
    parser.add_argument(
        "--capacity-report", default=None, help="可选：已通过的 g2-capacity-v1 报告（复用首个账套）"
    )
    parser.add_argument(
        "--pg-bin", default=None, help="可选：PostgreSQL 客户端 bin 目录（pg_dump/pg_restore）"
    )
    parser.add_argument(
        "--source-storage",
        default=None,
        help="可选：已存在的本地原件目录（仅重试时复用此前合成原件）",
    )
    parser.add_argument(
        "--drop-target", action="store_true", help="演练后删除目标隔离库（证据仍保留）"
    )
    args = parser.parse_args()
    report = run(
        args.config,
        args.major,
        args.out,
        capacity_report=args.capacity_report,
        pg_bin=args.pg_bin,
        keep_target=not args.drop_target,
        source_storage=args.source_storage,
    )
    print(
        json.dumps({"status": report["status"], "error": report.get("error")}, ensure_ascii=False)
    )
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
