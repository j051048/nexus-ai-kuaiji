"""G2: real PostgreSQL 16/17 capacity gate for 500 synthetic companies.

The gate measures the same mixed read/import workload and two-process monthly
opening used by ``tools/capacity/qa_mixed.py`` but without that tool's
200-company/50-client local bound.  Every measured business call runs through
restricted application/worker logins created by ``ak05_postgres_gate.py
prepare``.  The database must be a fresh explicit local isolated database.

The production monthly-open contract allows at most 200 companies per batch
(``app.monthly.batch.MAX_COMPANIES``), so a 500-company opening is submitted
as three batches (200/200/100) and drained by two worker processes.

This is a local synthetic service-level measurement, not an HTTP/cloud SLA.
The report records p50/p95/p99 latency, errors, admission rejections, pool
waiting, PostgreSQL activity samples, process resources, database growth,
review/export isolation, two-worker conservation and the unchanged candidate
fingerprint.  It never prints DSNs or passwords.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import platform
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]

sys.path[:0] = [str(ROOT), str(ROOT / "nexus_backend")]

from scripts.release_candidate import candidate_fingerprint  # noqa: E402
from tools.capacity import dcp10_capacity as existing  # noqa: E402
from tools.capacity.process_usage import process_usage  # noqa: E402
from tools.capacity.qa_mixed import (  # noqa: E402
    batch_services,
    distribution,
    drain,
    load_target,
    require_complete,
)


def _database_facts(admin_url):
    import psycopg

    with psycopg.connect(admin_url) as conn:
        version = conn.execute("SELECT version()").fetchone()[0]
        settings = {
            name: conn.execute("SELECT current_setting(%s)", (name,)).fetchone()[0]
            for name in (
                "server_version",
                "max_connections",
                "shared_buffers",
                "work_mem",
                "effective_cache_size",
                "fsync",
                "synchronous_commit",
                "full_page_writes",
            )
        }
        size = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        top = [
            {"relation": row[0], "bytes": int(row[1])}
            for row in conn.execute(
                "SELECT relname,pg_total_relation_size(oid) FROM pg_class "
                "WHERE relnamespace='accounting'::regnamespace AND relkind='r' "
                "ORDER BY pg_total_relation_size(oid) DESC LIMIT 8"
            ).fetchall()
        ]
    return {
        "version": str(version),
        "settings": {key: str(value) for key, value in settings.items()},
        "database_bytes": int(size),
        "largest_relations": top,
    }


def _conservation(db, case, batch_ids):
    with db.transaction(actor=case.manager) as conn:
        marks = ",".join("?" for _ in batch_ids)
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM batch_operation_items "
            f"WHERE batch_id IN ({marks}) GROUP BY status",
            batch_ids,
        ).fetchall()
        new_books = conn.execute(
            "SELECT company_id, COUNT(*) AS n FROM books WHERE firm_id=? AND period='2026-11' "
            "GROUP BY company_id",
            (case.firm,),
        ).fetchall()
        open_periods = conn.execute(
            "SELECT COUNT(*) AS n FROM periods WHERE book_id IN "
            "(SELECT id FROM books WHERE firm_id=? AND period='2026-11') AND status='open'",
            (case.firm,),
        ).fetchone()["n"]
    duplicates = [row for row in new_books if int(row["n"]) > 1]
    by_status = {}
    for row in rows:
        by_status[row["status"]] = by_status.get(row["status"], 0) + int(row["n"])
    return {
        "items_by_status": by_status,
        "new_books": sum(int(row["n"]) for row in new_books),
        "duplicate_books": len(duplicates),
        "open_periods": int(open_periods),
    }


def _fixture(case):
    first = case.companies[0]
    return {
        "firm_id": case.firm,
        "owner_id": case.owner,
        "manager_user_id": getattr(case.manager, "user_id", None),
        "company_count": len(case.companies),
        "first_company_id": first["company_id"],
        "first_book_id": first["book_id"],
    }


def run(
    config,
    major,
    out,
    *,
    companies=500,
    levels=(10, 50),
    rounds=1,
    max_p95_ms=None,
    allow_shed=False,
):
    from app.accounting.database import Database
    from app.accounting.service import AccountingService
    from app.accounting.models import ApprovalRequest, ExportRequest, ImportRequest
    import psycopg

    levels = tuple(levels)
    if not 2 <= companies <= 1000 or not 1 <= rounds <= 5 or any(not 1 <= n <= 50 for n in levels):
        raise ValueError("Bounded local workload required (2..1000 companies, 1..50 clients)")
    if max_p95_ms is not None and not 1 <= max_p95_ms <= 600000:
        raise ValueError("max_p95_ms must be 1..600000 when supplied")
    target = load_target(config, major)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    candidate = candidate_fingerprint(ROOT)
    report = {
        "schema": "g2-capacity-v1",
        "status": "failed",
        "candidate_start": candidate,
        "candidate_end": None,
        "major": major,
        "companies": companies,
        "levels": list(levels),
        "rounds": rounds,
        "workload": {
            "phases": "hotspot False/True x every configured concurrency",
            "requests_per_phase": max(companies, max(levels) * 2) * rounds,
            "kinds": "25% accounting import_sources, 75% AccountingService.get_book",
            "automatic_retry": False,
        },
        "acceptance_mode": "overload_measurement" if allow_shed else "all_requests_completed",
        "gate": {
            "zero_errors": True,
            "zero_admission_rejections": True,
            "conservation": True,
            "candidate_unchanged": True,
            "max_p95_ms": max_p95_ms,
            "note": "Local synthetic completeness gate; p95 is measured, not a production SLA.",
        },
        "host": {
            "os": platform.system(),
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
        },
        "database_before": _database_facts(target["admin"]),
        "phases": [],
        "resources_at_start": process_usage(),
    }
    db, monitor_stop, monitor_rows = Database(target["app"]), threading.Event(), []

    def monitor():
        with psycopg.connect(target["admin"], autocommit=True) as conn:
            while not monitor_stop.wait(0.1):
                row = conn.execute(
                    "SELECT count(*), count(*) FILTER (WHERE state='active'), "
                    "count(*) FILTER (WHERE wait_event_type='Lock') FROM pg_stat_activity "
                    "WHERE datname=current_database() AND pid<>pg_backend_pid()"
                ).fetchone()
                monitor_rows.append(tuple(row))

    watcher = threading.Thread(target=monitor, daemon=True)
    try:
        existing.APP_URL = target["app"]
        seed_started = time.perf_counter()
        case = existing.seed(target["admin"], companies)
        report["seed"] = {
            "seconds": round(time.perf_counter() - seed_started, 3),
            "companies": len(case.companies),
        }
        report["fixture"] = _fixture(case)
        service = AccountingService(db)
        watcher.start()
        for hotspot in (False, True):
            for concurrency in levels:
                count = max(companies, concurrency * 2) * rounds

                def operation(index):
                    book = case.companies[0 if hotspot else index % companies]["book_id"]
                    start = time.perf_counter()
                    kind = "import" if index % 4 == 0 else "read"
                    external_id = uuid4().hex
                    try:
                        if kind == "import":
                            result = service.import_sources(
                                case.manager,
                                book,
                                ImportRequest(
                                    source_name="G2合成负载",
                                    rows=[
                                        {
                                            "external_id": external_id,
                                            "date": "2026-10-01",
                                            "description": "合成办公费",
                                            "counterparty": "虚构供应商",
                                            "amount": "0.30",
                                            "direction": "expense",
                                            "evidence_ref": "合成证据索引",
                                        }
                                    ],
                                ),
                            )
                            assert result["imported"] == 1
                        else:
                            result = service.get_book(case.manager, book)
                            assert result["book"]["id"] == book
                        return {
                            "ok": True,
                            "kind": kind,
                            "ms": (time.perf_counter() - start) * 1000,
                        }
                    except Exception as error:
                        return {
                            "ok": False,
                            "kind": kind,
                            "ms": (time.perf_counter() - start) * 1000,
                            "class": type(error).__name__,
                            "admission_reason": getattr(error, "reason", None),
                            "external_id": external_id,
                            "book": book,
                        }

                started = time.perf_counter()
                pool_before = db._postgres_pool().get_stats()
                with ThreadPoolExecutor(concurrency) as pool:
                    rows = list(pool.map(operation, range(count)))
                for row in rows:
                    if row.get("class") == "DatabaseCapacityError":
                        with db.transaction(actor=case.manager) as conn:
                            assert (
                                conn.execute(
                                    "SELECT count(*) FROM sources WHERE book_id=? AND external_id=?",
                                    (row["book"], row["external_id"]),
                                ).fetchone()[0]
                                == 0
                            )
                        row["no_write"] = True
                phase = {
                    "hotspot": hotspot,
                    "clients": concurrency,
                    "requests": count,
                    "seconds": round(time.perf_counter() - started, 3),
                    "errors": sum(not r["ok"] for r in rows),
                    "admission_rejections": sum(r.get("no_write") is True for r in rows),
                    "slo_all_requests_completed": all(r["ok"] for r in rows),
                    "error_classes": sorted({r["class"] for r in rows if not r["ok"]}),
                    "admission_reasons": sorted(
                        {r["admission_reason"] for r in rows if r.get("admission_reason")}
                    ),
                    "latency": {
                        kind: distribution([r["ms"] for r in rows if r["kind"] == kind and r["ok"]])
                        for kind in ("read", "import")
                        if any(r["kind"] == kind and r["ok"] for r in rows)
                    },
                    "pool": db.pool_snapshot(),
                    "pool_delta": {
                        key: db._postgres_pool().get_stats().get(key, 0) - pool_before.get(key, 0)
                        for key in (
                            "requests_num",
                            "requests_queued",
                            "requests_wait_ms",
                            "requests_errors",
                            "returns_bad",
                            "connections_lost",
                        )
                    },
                    "transactions": db.metrics.snapshot(firm_id=case.firm),
                }
                report["phases"].append(phase)
                require_complete(rows, count, allow_shed=allow_shed)
                if max_p95_ms is not None:
                    for _kind, values in phase["latency"].items():
                        if values["p95_ms"] > max_p95_ms:
                            raise ValueError("p95 latency exceeded the configured local gate")
        # After load, verify review/export invariants on the actual imported data.
        book = case.companies[0]["book_id"]
        service.suggestions(case.manager, book)
        drafts = service.get_book(case.manager, book)["drafts"]
        assert drafts
        from app.accounting.domain import AccountingError, Actor

        command = ExportRequest(draft_ids=[drafts[0]["id"]], idempotency_key=uuid4().hex)
        try:
            service.export(case.manager, book, command)
            raise AssertionError("Unreviewed export allowed")
        except AccountingError as error:
            assert error.status == 409
        reviewer = Actor("g2-review-" + uuid4().hex, case.firm)
        with psycopg.connect(target["admin"]) as conn:
            conn.execute(
                "INSERT INTO accounting.users(id,name) VALUES(%s,'合成独立复核员')",
                (reviewer.user_id,),
            )
            conn.execute(
                "INSERT INTO accounting.memberships VALUES(%s,%s,'reviewer')",
                (case.firm, reviewer.user_id),
            )
            conn.execute(
                "INSERT INTO accounting.book_access(book_id,firm_id,user_id,role) "
                "VALUES(%s,%s,%s,'reviewer')",
                (book, case.firm, reviewer.user_id),
            )
        service.approve(
            reviewer, book, drafts[0]["id"], ApprovalRequest(expected_version=drafts[0]["version"])
        )
        receipt = service.export(case.manager, book, command)
        assert service.export(case.manager, book, command) == receipt
        with db.transaction(actor=Actor("absent-user", "absent-firm")) as conn:
            assert conn.execute("SELECT id FROM books WHERE id=?", (book,)).fetchall() == []
        report["review_export_isolation"] = True
        app, worker_db, batches = batch_services(target)
        try:
            from app.batch_ops.models import CreateMonthlyOpenBatch
            from app.monthly.batch import MAX_COMPANIES

            company_ids = [row["company_id"] for row in case.companies]
            chunks = [
                company_ids[index : index + MAX_COMPANIES]
                for index in range(0, len(company_ids), MAX_COMPANIES)
            ]
            enqueue_started = time.perf_counter()
            created = []
            for chunk in chunks:
                created.append(
                    batches.create_monthly_open(
                        case.manager,
                        CreateMonthlyOpenBatch(
                            period="2026-11",
                            scope="companies",
                            companies=chunk,
                            generate_materials=False,
                            reason="G2 本地容量测试",
                            idempotency_key=uuid4().hex,
                        ),
                    )
                )
            enqueue_seconds = round(time.perf_counter() - enqueue_started, 3)
            batch_ids = [batch["id"] for batch in created]
            started = time.perf_counter()
            jobs = [
                (target, batch_id, case.owner, case.firm)
                for batch_id in batch_ids
                for _ in range(2)
            ]
            with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
                workers = list(
                    pool.map(
                        drain,
                        [job[0] for job in jobs],
                        [job[1] for job in jobs],
                        [job[2] for job in jobs],
                        [job[3] for job in jobs],
                    )
                )
            require_complete(workers, len(jobs))
            assert len({row["pid"] for row in workers}) == 2
            check = _conservation(app, case, batch_ids)
            assert check["items_by_status"] == {"succeeded": companies}, check
            assert check["new_books"] == companies and check["duplicate_books"] == 0
            report["workers"] = {
                "seconds": round(time.perf_counter() - started, 3),
                "enqueue_seconds": enqueue_seconds,
                "max_companies_per_batch": MAX_COMPANIES,
                "batch_sizes": [len(chunk) for chunk in chunks],
                "batch_ids": batch_ids,
                "worker_tasks": len(jobs),
                "processes": workers,
                "conservation": check,
            }
        finally:
            worker_db.close()
            app.close()
        report["database_after"] = _database_facts(target["admin"])
        report["candidate_end"] = candidate_fingerprint(ROOT)
        assert report["candidate_end"] == report["candidate_start"], (
            "Candidate changed during workload"
        )
        report["status"] = "passed"
    except Exception as error:
        report["diagnostic"] = {"class": type(error).__name__}
        raise
    finally:
        monitor_stop.set()
        if watcher.is_alive():
            watcher.join(5)
        db.close()
        report["pg_samples"] = {
            "count": len(monitor_rows),
            "max_connections": max((row[0] for row in monitor_rows), default=0),
            "max_active": max((row[1] for row in monitor_rows), default=0),
            "max_lock_waiters": max((row[2] for row in monitor_rows), default=0),
        }
        report["resources_at_end"] = process_usage()
        report["database_cpu_measured"] = False
        report["limitations"] = [
            "Local synthetic service-level load, not HTTP/cloud SLA or long soak.",
            "Database CPU is not measured; PostgreSQL activity samples are connection/activity counts only.",
            "500-company timed workflow is monthly opening; review/export isolation checked separately.",
            "No real model/notification, no production data or credentials, no commit/push/deploy.",
        ]
        report["candidate_end"] = candidate_fingerprint(ROOT)
        if report["candidate_end"] != report["candidate_start"]:
            report["status"] = "failed"
            report["diagnostic"] = {"class": "CandidateChanged"}
        (out / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--major", type=int, choices=[16, 17], required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--companies", type=int, default=500)
    parser.add_argument("--levels", default="10,50", help="Comma-separated client counts (1..50)")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--max-p95-ms", type=int, default=None)
    parser.add_argument(
        "--allow-shed",
        action="store_true",
        help="Explicit overload study, not successful-request capacity acceptance",
    )
    args = parser.parse_args()
    try:
        config = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
        levels = tuple(int(item) for item in args.levels.split(",") if item.strip())
        if not levels:
            raise ValueError("at least one concurrency level is required")
        run(
            config,
            args.major,
            args.out,
            companies=args.companies,
            levels=levels,
            rounds=args.rounds,
            max_p95_ms=args.max_p95_ms,
            allow_shed=args.allow_shed,
        )
        print(json.dumps({"status": "passed", "report": str(Path(args.out) / "report.json")}))
        return 0
    except Exception as error:
        print(json.dumps({"status": "failed", "class": type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
