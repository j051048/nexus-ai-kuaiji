"""A1 real PostgreSQL empty-apply and baseline-upgrade verification.

Usage:
    python scripts/a1_postgres_upgrade_check.py --admin-config <local.json> \
        --major 16 --out <new-evidence.json>

The admin config is a disposable local AK05 JSON file with an ``admin`` DSN.
Two throwaway databases are created on that explicit loopback cluster, checked
with the production migrator, and dropped again. No migration file is edited
and no password or DSN is written to the result.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "nexus_backend")]
import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

import scripts.migrate_accounting as migrator  # noqa: E402
from app.accounting.database import (  # noqa: E402
    migration_compatibility,
    migration_digest,
    migration_files,
)
from scripts.release_candidate import CandidateError, candidate_fingerprint  # noqa: E402

BASELINE_MAX_VERSION = 335
P1_TABLES = (
    "accounting_documents",
    "accounting_document_lines",
    "accounting_document_events",
    "accounting_document_vouchers",
    "book_document_voucher_roles",
    "accounting_document_attachments",
)
GUARDED_TABLES = (
    "accounting_document_vouchers",
    "book_document_voucher_roles",
    "accounting_document_attachments",
)
RUNTIME_ROLES = (
    "accounting_app",
    "accounting_worker",
    "accounting_system",
    "accounting_projection",
)


class VerificationError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise VerificationError(message)


def _database_url(admin_url: str, name: str) -> str:
    parts = urlsplit(admin_url)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))


def _validate_admin(admin_url: str) -> None:
    parts = urlsplit(admin_url)
    _require(parts.scheme in {"postgres", "postgresql"}, "admin DSN must be PostgreSQL")
    _require(parts.hostname in {"127.0.0.1", "::1", "localhost"}, "admin DSN must be loopback")
    _require(parts.port is not None and parts.port != 5432, "admin DSN must use an isolated port")
    _require(
        parts.path.startswith("/ak01_local_ak05_"), "admin DSN must target a local AK05 database"
    )
    _require(not parts.query and not parts.fragment, "admin DSN must not carry query/fragment")
    _require(parts.username, "admin DSN must carry an explicit user")


def _expected_files():
    result = []
    for path in migration_files("postgres"):
        result.append(
            (
                int(path.name.split("_", 1)[0]),
                path.name,
                migration_digest(path),
                migration_compatibility(path),
            )
        )
    return result


def _create_database(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE \"{name}\" TEMPLATE template0 ENCODING 'UTF8'")


def _drop_database(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _ledger_and_objects(url: str, expected) -> dict:
    expected_by_version = {item[0]: item for item in expected}
    with psycopg.connect(url, row_factory=dict_row) as conn:
        rows = conn.execute(
            "SELECT version, checksum, compatibility FROM accounting.schema_migrations "
            "ORDER BY version"
        ).fetchall()
        versions = [row["version"] for row in rows]
        for row in rows:
            item = expected_by_version.get(row["version"])
            _require(item is not None, f"unknown applied migration {row['version']}")
            _require(row["checksum"] == item[2], f"checksum mismatch for {row['version']}")
            _require(
                row["compatibility"] == item[3],
                f"compatibility label mismatch for {row['version']}",
            )
        _require(
            versions == sorted(expected_by_version), "applied versions do not match current files"
        )

        rls_rows = conn.execute(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'accounting' AND c.relkind IN ('r', 'p') ORDER BY 1"
        ).fetchall()
        _require(rls_rows, "accounting schema has no tables")
        rls_missing = [
            row["relname"]
            for row in rls_rows
            if not (row["relrowsecurity"] and row["relforcerowsecurity"])
        ]
        _require(not rls_missing, f"RLS is not enabled and forced on: {rls_missing}")

        policy_rows = conn.execute(
            "SELECT tablename, count(*) AS policies FROM pg_policies "
            "WHERE schemaname = 'accounting' GROUP BY tablename"
        ).fetchall()
        policies = {row["tablename"]: int(row["policies"]) for row in policy_rows}
        missing_policies = [name for name in P1_TABLES if policies.get(name, 0) < 1]
        _require(not missing_policies, f"P1 tables without RLS policy: {missing_policies}")

        trigger_rows = conn.execute(
            "SELECT c.relname AS table_name, t.tgname AS trigger_name "
            "FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'accounting' AND NOT t.tgisinternal "
            "AND c.relname = ANY(%s) ORDER BY 1, 2",
            (list(P1_TABLES),),
        ).fetchall()
        triggers: dict[str, list[str]] = {}
        for row in trigger_rows:
            triggers.setdefault(row["table_name"], []).append(row["trigger_name"])
        missing_triggers = [name for name in GUARDED_TABLES if not triggers.get(name)]
        _require(not missing_triggers, f"guarded tables without triggers: {missing_triggers}")

        role_rows = conn.execute(
            "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb "
            "FROM pg_roles WHERE rolname = ANY(%s) ORDER BY 1",
            (list(RUNTIME_ROLES),),
        ).fetchall()
        roles = {}
        for row in role_rows:
            dangerous = (
                row["rolsuper"] or row["rolbypassrls"] or row["rolcreaterole"] or row["rolcreatedb"]
            )
            _require(not dangerous, f"runtime role has elevated attributes: {row['rolname']}")
            roles[row["rolname"]] = {
                "superuser": row["rolsuper"],
                "bypassrls": row["rolbypassrls"],
                "createrole": row["rolcreaterole"],
                "createdb": row["rolcreatedb"],
            }
        _require(set(roles) == set(RUNTIME_ROLES), "runtime roles are incomplete")

        server_version_num = int(
            conn.execute("SELECT current_setting('server_version_num')").fetchone()[
                "current_setting"
            ]
        )
        server_version = conn.execute("SELECT current_setting('server_version')").fetchone()[
            "current_setting"
        ]

    return {
        "applied_versions": versions,
        "ledger_versions": len(versions),
        "ledger_checksums_verified": True,
        "rls_tables": len(rls_rows),
        "rls_all_enabled_and_forced": True,
        "p1_policies": {name: policies.get(name, 0) for name in P1_TABLES},
        "triggers": triggers,
        "runtime_roles": roles,
        "server_version_num": server_version_num,
        "server_version": server_version,
    }


def _table_presence(url: str) -> dict:
    with psycopg.connect(url, row_factory=dict_row) as conn:
        return {
            name: conn.execute(
                "SELECT to_regclass(%s) AS name", (f"accounting.{name}",)
            ).fetchone()["name"]
            for name in P1_TABLES
        }


def run_check(admin_url: str, major: int, baseline_max: int) -> dict:
    _validate_admin(admin_url)
    expected = _expected_files()
    _require(
        [item[0] for item in expected] == sorted({item[0] for item in expected}),
        "duplicate migration versions",
    )
    baseline_versions = [item[0] for item in expected if item[0] <= baseline_max]
    upgrade_versions = [item[0] for item in expected if item[0] > baseline_max]
    _require(baseline_versions and upgrade_versions, "baseline split must have both sides")
    _require(
        all(item[1].startswith(f"{item[0]:03d}_") for item in expected), "unexpected migration name"
    )

    suffix = uuid4().hex[:12]
    empty_name = f"ak01_local_ak05_a1verify_pg{major}_{suffix}_empty"
    upgrade_name = f"ak01_local_ak05_a1verify_pg{major}_{suffix}_upgrade"
    empty_url = _database_url(admin_url, empty_name)
    upgrade_url = _database_url(admin_url, upgrade_name)
    created = []
    report: dict = {
        "schema": "a1-postgres-migration-check-v1",
        "status": "failed",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "major_requested": major,
        "baseline_max_version": baseline_max,
        "expected_versions": len(expected),
        "empty": {"database": empty_name},
        "upgrade": {"database": upgrade_name},
        "errors": [],
    }
    try:
        with psycopg.connect(admin_url, row_factory=dict_row) as conn:
            report["server_version_num"] = int(
                conn.execute("SELECT current_setting('server_version_num')").fetchone()[
                    "current_setting"
                ]
            )
            report["server_version"] = conn.execute(
                "SELECT current_setting('server_version')"
            ).fetchone()["current_setting"]
        _require(
            report["server_version_num"] // 10000 == major,
            f"server major {report['server_version_num'] // 10000} != requested {major}",
        )

        # 1) Empty database -> complete current migration set, then idempotent rerun.
        _create_database(admin_url, empty_name)
        created.append(empty_name)
        applied_empty = migrator.migrate(empty_url)
        _require(applied_empty == [item[0] for item in expected], "empty apply version mismatch")
        rerun_empty = migrator.migrate(empty_url)
        _require(rerun_empty == [], "empty database rerun was not idempotent")
        empty_objects = _ledger_and_objects(empty_url, expected)
        report["empty"].update(
            {
                "applied_versions": applied_empty,
                "idempotent_rerun_versions": rerun_empty,
                **empty_objects,
            }
        )

        # 2) Existing database at the pre-P1 baseline -> forward upgrade to current.
        _create_database(admin_url, upgrade_name)
        created.append(upgrade_name)
        real_files = migrator.migration_files
        baseline_expected = [item for item in expected if item[0] <= baseline_max]

        def baseline_files(dialect):
            _require(dialect == "postgres", "baseline simulation only supports postgres")
            return [
                path
                for path in real_files(dialect)
                if int(path.name.split("_", 1)[0]) <= baseline_max
            ]

        migrator.migration_files = baseline_files
        try:
            applied_baseline = migrator.migrate(upgrade_url)
        finally:
            migrator.migration_files = real_files
        _require(applied_baseline == baseline_versions, "baseline apply version mismatch")
        baseline_presence = _table_presence(upgrade_url)
        _require(
            all(value is None for value in baseline_presence.values()),
            "P1 tables unexpectedly exist before upgrade",
        )
        with psycopg.connect(upgrade_url, row_factory=dict_row) as conn:
            baseline_count = int(
                conn.execute(
                    "SELECT count(*) AS count FROM accounting.schema_migrations"
                ).fetchone()["count"]
            )
        _require(baseline_count == len(baseline_expected), "baseline ledger count mismatch")

        applied_upgrade = migrator.migrate(upgrade_url)
        _require(applied_upgrade == upgrade_versions, "upgrade applied versions mismatch")
        rerun_upgrade = migrator.migrate(upgrade_url)
        _require(rerun_upgrade == [], "upgraded database rerun was not idempotent")
        upgraded_objects = _ledger_and_objects(upgrade_url, expected)
        report["upgrade"].update(
            {
                "baseline_applied_versions": applied_baseline,
                "baseline_ledger_versions": baseline_count,
                "p1_tables_absent_at_baseline": sorted(baseline_presence),
                "upgrade_applied_versions": applied_upgrade,
                "idempotent_rerun_versions": rerun_upgrade,
                **upgraded_objects,
            }
        )
        report["status"] = "passed"
    except Exception as error:  # keep output JSON even when a check fails
        message = type(error).__name__
        if isinstance(error, (VerificationError, CandidateError, ValueError)):
            message = f"{message}: {error}"
        report["errors"].append(message)
    finally:
        for name in created:
            try:
                _drop_database(admin_url, name)
                report.setdefault("dropped_databases", []).append(name)
            except Exception as error:
                report["errors"].append(f"cleanup failed for {name}: {type(error).__name__}")
                report["status"] = "failed"

    try:
        report["candidate"] = candidate_fingerprint()
    except Exception as error:
        report["candidate_error"] = type(error).__name__
        report["errors"].append("candidate fingerprint unavailable")
        report["status"] = "failed"
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A1 PostgreSQL empty-apply and upgrade check")
    parser.add_argument("--admin-config", required=True)
    parser.add_argument("--major", type=int, choices=(16, 17), required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--baseline-max", type=int, default=BASELINE_MAX_VERSION)
    args = parser.parse_args(argv)
    config = json.loads(Path(args.admin_config).read_text(encoding="utf-8"))
    admin_url = config.get("admin") if isinstance(config, dict) else None
    if not isinstance(admin_url, str) or not admin_url:
        parser.error("admin config must contain an admin DSN")
    report = run_check(admin_url, args.major, args.baseline_max)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": report["status"],
                "major": report.get("server_version_num"),
                "server_version": report.get("server_version"),
                "empty_applied": len(report["empty"].get("applied_versions", [])),
                "upgrade_applied": report["upgrade"].get("upgrade_applied_versions"),
                "candidate": report.get("candidate"),
                "errors": report["errors"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
