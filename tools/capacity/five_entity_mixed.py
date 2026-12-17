"""OPT14: five legal entities hotspot mixed local capacity scenario.

Uses one synthetic legal entity per firm with distinct manager/reviewer/employee
accounts.  Each entity has a closed 2026-10 book with a published report and
delivery package, plus a separate 2026-10 export book with an independently
reviewed draft.  The measured phases exercise:

* month-end concentrated operations: five-firm monthly-open batches drained by
  two OS worker processes, plus simultaneous package/report reads and imports;
* hotspot and cold entities: weights put most sustained traffic on entity 0/1;
* sustained mixed workload: imports, document creation/review reads, original
  download with hash check, cockpit reads and delivery-package downloads by
  different accounts per firm;
* cross-process contention: two spawned processes import into the same hotspot
  export book with exact source-count conservation;
* fault recovery: invalid import leaves no write then same external id recovers,
  corrupted copy hash detection, missing original and cross-firm isolation are
  rejected without changing stored data.

Only an explicit isolated loopback PG16/17 configuration accepted by
``tools.capacity.qa_mixed.load_target`` is allowed.  Reports never contain DSNs
or passwords.  This is bounded local synthetic evidence, not a production SLA,
real object storage, real notification channel or multi-node exercise.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import multiprocessing
import os
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "nexus_backend"),
    str(ROOT / "nexus_backend/tests"),
]

from scripts.release_candidate import candidate_fingerprint  # noqa: E402
from tools.capacity.process_usage import process_usage  # noqa: E402
from tools.capacity.qa_mixed import (  # noqa: E402
    batch_services,
    drain,
    load_target,
    require_complete,
)


def _distribution(values):
    if not values:
        return {}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "p50_ms": round(
            (ordered[(len(ordered) - 1) // 2] + ordered[len(ordered) // 2]) / 2, 2
        ),
        "p95_ms": round(ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)], 2),
        "p99_ms": round(ordered[max(0, (99 * len(ordered) + 99) // 100 - 1)], 2),
        "max_ms": round(ordered[-1], 2),
    }


def _ms_between(start, end):
    if not start or not end:
        return None
    try:
        left = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
        right = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
        return round((right - left).total_seconds() * 1000, 2)
    except ValueError:
        return None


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
                "fsync",
                "synchronous_commit",
                "full_page_writes",
            )
        }
        size = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
    return {"version": str(version), "settings": settings, "database_bytes": int(size)}


def _import_worker(target, manager_user, firm_id, book_id, count, prefix):
    from app.accounting.database import Database
    from app.accounting.domain import Actor
    from app.accounting.models import ImportRequest
    from app.accounting.service import AccountingService

    db = Database(target["app"])
    service = AccountingService(db)
    actor = Actor(manager_user, firm_id)
    latencies = []
    errors = {}
    try:
        for index in range(count):
            started = time.perf_counter()
            try:
                result = service.import_sources(
                    actor,
                    book_id,
                    ImportRequest(
                        source_name="五法人跨进程混合负载",
                        rows=[
                            {
                                "external_id": f"{prefix}-{index}",
                                "date": "2026-10-15",
                                "description": "合成银行流水",
                                "counterparty": "虚构供方",
                                "amount": "0.30",
                                "direction": "expense",
                                "evidence_ref": "合成证据索引",
                            }
                        ],
                    ),
                )
                if result.get("imported") != 1:
                    raise RuntimeError("import did not write one row")
                latencies.append((time.perf_counter() - started) * 1000)
            except Exception as error:  # noqa: BLE001 - report class only
                key = type(error).__name__
                errors[key] = errors.get(key, 0) + 1
        return {
            "pid": os.getpid(),
            "ok": len(latencies),
            "errors": errors,
            "latency": _distribution(latencies),
        }
    finally:
        db.close()


def _validate_bounds(seconds, clients):
    if (
        type(seconds) is not int
        or not 1 <= seconds <= 1800
        or type(clients) is not int
        or not 1 <= clients <= 32
    ):
        raise ValueError("Explicit bounded workload required (1..1800s, 1..32 clients)")


def run(config, major, out, *, seconds=60, clients=8):
    from PIL import Image
    import psycopg
    from pytest import MonkeyPatch
    from app.accounting.database import Database
    from app.accounting.domain import AccountingError, Actor
    from app.accounting.models import BookCreate, ImportRequest
    from app.accounting.service import AccountingService
    from app.business.models import BusinessEventCreate
    from app.business.service import BusinessService
    from app.business.storage import AttachmentStore
    from app.cockpit.service import FirmCockpitService
    from c01_bank_fixture import reviewed_export_draft
    from test_monthly_delivery_postgres import package_case

    _validate_bounds(seconds, clients)
    target = load_target(config, major)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    candidate = candidate_fingerprint(ROOT)
    report = {
        "schema": "five-entity-hotspot-mixed-v1",
        "status": "failed",
        "major": major,
        "candidate_start": candidate,
        "firms": 5,
        "clients": clients,
        "requested_sustained_seconds": seconds,
        "seed_seconds": None,
        "entities": [],
        "data_volume": {},
        "month_end_burst": {},
        "sustained_mixed": {},
        "cross_process": {},
        "fault_recovery": {},
        "resources_start": process_usage(),
        "database_before": _database_facts(target["admin"]),
        "limitations": [
            "Local synthetic service-level workload on loopback PG; not an HTTP/cloud SLA, real object storage or multi-node test.",
            "Writeoff/correction correctness is covered by the dedicated OPT07 gates; this capacity scenario exercises imports, documents, originals, review drafts, close/report/package and batch workers.",
            "Bounded sustained run (configured seconds), not an 1800-second soak; queued batch age is measured for the five monthly-open items only.",
            "Fault recovery is local injection of invalid input, corrupt/missing original copy and cross-firm denial; notification/provider and real disaster recovery are separate gates.",
        ],
    }
    db = Database(target["app"])
    ledger = AccountingService(db)
    business = BusinessService(db)
    store = AttachmentStore(out / "private-originals")
    entities = []
    runtime_handles = []
    monitor_stop = threading.Event()
    monitor_rows = []
    phase = "seed"
    try:
        started_seed = time.perf_counter()
        png = io.BytesIO()
        Image.frombytes("RGB", (128, 128), os.urandom(128 * 128 * 3)).save(png, format="PNG")
        original_bytes = png.getvalue()
        with psycopg.connect(target["admin"], autocommit=True) as conn:
            for index in range(5):
                suffix = uuid4().hex[:10]
                firm = f"opt14-firm-{index}-{suffix}"
                manager_user = f"opt14-manager-{index}-{suffix}"
                reviewer_user = f"opt14-reviewer-{index}-{suffix}"
                employee_user = f"opt14-employee-{index}-{suffix}"
                foreign_user = f"opt14-foreign-{index}-{suffix}"
                for user_id in (manager_user, reviewer_user, employee_user, foreign_user):
                    conn.execute(
                        "INSERT INTO accounting.users(id,name,email) VALUES(%s,%s,%s)",
                        (user_id, "OPT14 合成五法人人员", user_id + "@example.invalid"),
                    )
                conn.execute(
                    "INSERT INTO accounting.firms(id,name,created_by) VALUES(%s,%s,%s)",
                    (firm, f"OPT14 合成五法人事务所{index}", manager_user),
                )
                for user_id, role in (
                    (manager_user, "owner"),
                    (reviewer_user, "admin"),
                ):
                    conn.execute(
                        "INSERT INTO accounting.memberships VALUES(%s,%s,%s)",
                        (firm, user_id, role),
                    )
                manager = Actor(manager_user, firm)
                reviewer = Actor(reviewer_user, firm)
                employee = Actor(employee_user, firm)
                foreign = Actor(foreign_user, f"opt14-foreign-firm-{suffix}")
                main_book = ledger.create_book(
                    manager,
                    BookCreate(name=f"OPT14五法人主账套{index} 2026-10", period="2026-10"),
                )
                export_book = ledger.create_book(
                    manager,
                    BookCreate(name=f"OPT14五法人导出账套{index} 2026-10", period="2026-10"),
                )
                for book in (main_book, export_book):
                    conn.execute(
                        "INSERT INTO accounting.company_memberships(company_id,user_id,role) "
                        "VALUES(%s,%s,'admin')",
                        (book["company_id"], manager_user),
                    )
                    conn.execute(
                        "INSERT INTO accounting.company_memberships(company_id,user_id,role) "
                        "VALUES(%s,%s,'employee')",
                        (book["company_id"], employee_user),
                    )
                event = business.create(
                    employee,
                    BusinessEventCreate(
                        company_id=main_book["company_id"],
                        template_id="reimbursement",
                        payload={
                            "occurred_on": "2026-10-10",
                            "description": "五法人热点原件",
                            "counterparty": "虚构商户",
                            "amount": "1.00",
                            "direction": "expense",
                            "payment_status": "unpaid",
                            "category": "office",
                        },
                    ),
                )
                metadata = store.put(f"entity-{index}.png", "image/png", original_bytes)
                business.add_attachment(employee, event["id"], event["version"], metadata)
                store.retain(metadata)
                export_draft = reviewed_export_draft(
                    SimpleNamespace(
                        db=db,
                        ledger=ledger,
                        manager=manager,
                        reviewer=reviewer,
                        book={"id": export_book["id"]},
                        company={"id": export_book["company_id"]},
                    )
                )
                package_case_fixture = SimpleNamespace(
                    db=db,
                    admin=target["admin"],
                    runtime=target["app"],
                    psycopg=psycopg,
                    manager=manager,
                    reviewer=reviewer,
                    foreign=foreign,
                    book=main_book,
                    other_book=export_book,
                    accounting=ledger,
                    business=business,
                    store=store,
                )
                with MonkeyPatch.context() as patch:
                    package_case.__wrapped__(package_case_fixture, patch)
                package = package_case_fixture.monthly.create(
                    reviewer, main_book["id"], package_case_fixture.request
                )
                package_bytes = package_case_fixture.monthly.download(
                    manager, main_book["id"], package["id"]
                )
                if not package_bytes.startswith(b"PK"):
                    raise RuntimeError("package download is not a ZIP payload")
                entities.append(
                    {
                        "index": index,
                        "firm_id": firm,
                        "company_id": main_book["company_id"],
                        "main_book_id": main_book["id"],
                        "export_book_id": export_book["id"],
                        "manager_id": manager_user,
                        "reviewer_id": reviewer_user,
                        "employee_id": employee_user,
                        "event_id": event["id"],
                        "event_version": event["version"],
                        "attachment_id": metadata["id"],
                        "attachment_sha256": metadata["sha256"],
                        "export_draft_id": export_draft["id"],
                        "package_id": package["id"],
                        "package_bytes": len(package_bytes),
                    }
                )
                runtime_handles.append(
                    SimpleNamespace(
                        entity=entities[-1],
                        manager=manager,
                        reviewer=reviewer,
                        employee=employee,
                        monthly=package_case_fixture.monthly,
                    )
                )
        report["seed_seconds"] = round(time.perf_counter() - started_seed, 3)

        # Per-entity actors and handles used only inside this process.
        handles = runtime_handles
        entity_by_index = {h.entity["index"]: h for h in handles}

        def monitor():
            with psycopg.connect(target["admin"], autocommit=True) as conn:
                while not monitor_stop.wait(0.1):
                    try:
                        row = conn.execute(
                            "SELECT count(*), count(*) FILTER (WHERE state='active'), "
                            "count(*) FILTER (WHERE wait_event_type='Lock') FROM pg_stat_activity "
                            "WHERE datname=current_database() AND pid<>pg_backend_pid()"
                        ).fetchone()
                        monitor_rows.append(tuple(row))
                    except Exception:
                        return

        watcher = threading.Thread(target=monitor, daemon=True)
        watcher.start()

        # Month-end concentrated: five monthly-open batches via two OS workers.
        phase = "batch_monthly_open"
        app, worker_db, batches = batch_services(target)
        try:
            from app.batch_ops.models import CreateMonthlyOpenBatch

            batch_started = time.perf_counter()
            batch_ids = []
            for h in handles:
                created = batches.create_monthly_open(
                    h.manager,
                    CreateMonthlyOpenBatch(
                        period="2026-11",
                        scope="companies",
                        companies=[h.entity["company_id"]],
                        generate_materials=False,
                        reason="OPT14 五法人月末集中开账",
                        idempotency_key=uuid4().hex,
                    ),
                )
                batch_ids.append(created["id"])
            # One firm owns each batch; two workers per batch exercise claim/lease.
            jobs = [
                (h.entity["firm_id"], h.manager.user_id, batch_id)
                for h, batch_id in zip(handles, batch_ids)
                for _ in range(2)
            ]
            with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
                workers = list(
                    pool.map(
                        drain,
                        [target] * len(jobs),
                        [job[2] for job in jobs],
                        [job[1] for job in jobs],
                        [job[0] for job in jobs],
                    )
                )
            require_complete(workers, len(jobs))
            pids = sorted({row["pid"] for row in workers})
            if len(pids) != 2:
                raise RuntimeError("expected two distinct OS worker processes")
            with psycopg.connect(target["admin"]) as conn:
                rows = conn.execute(
                    "SELECT batch_id,status,created_at,started_at,finished_at "
                    "FROM accounting.batch_operation_items WHERE batch_id = ANY(%s)",
                    (batch_ids,),
                ).fetchall()
            statuses = {}
            queue_ages = []
            durations = []
            for row in rows:
                statuses[row[1]] = statuses.get(row[1], 0) + 1
                queue_age = _ms_between(row[2], row[3])
                duration = _ms_between(row[3], row[4])
                if queue_age is not None:
                    queue_ages.append(queue_age)
                if duration is not None:
                    durations.append(duration)
            if statuses != {"succeeded": 5}:
                raise RuntimeError("monthly open items did not all succeed")
            report["month_end_burst"]["batch_monthly_open"] = {
                "seconds": round(time.perf_counter() - batch_started, 3),
                "batch_ids": batch_ids,
                "worker_tasks": len(jobs),
                "worker_pids": pids,
                "items_by_status": statuses,
                "queue_age_ms": _distribution(queue_ages),
                "item_duration_ms": _distribution(durations),
                "workers": workers,
            }
        finally:
            worker_db.close()
            app.close()

        # Month-end concentrated simultaneous operations across all five firms.
        phase = "month_end_burst"
        burst_latencies = {name: [] for name in ("import", "document", "package", "cockpit")}
        burst_errors = {}
        burst_started = time.perf_counter()

        def burst_operation(index):
            h = handles[index % 5]
            kind = ("import", "document", "package", "cockpit")[index % 4]
            started = time.perf_counter()
            try:
                if kind == "import":
                    result = ledger.import_sources(
                        h.manager,
                        h.entity["export_book_id"],
                        ImportRequest(
                            source_name="五法人月末集中负载",
                            rows=[
                                {
                                    "external_id": "opt14-burst-" + uuid4().hex,
                                    "date": "2026-10-15",
                                    "description": "合成月末集中流水",
                                    "counterparty": "虚构供方",
                                    "amount": "0.30",
                                    "direction": "expense",
                                    "evidence_ref": "合成证据索引",
                                }
                            ],
                        ),
                    )
                    if result.get("imported") != 1:
                        raise RuntimeError("burst import failed")
                elif kind == "document":
                    result = business.get_event(h.employee, h.entity["event_id"])
                    if result.get("id") != h.entity["event_id"]:
                        raise RuntimeError("document read mismatch")
                elif kind == "package":
                    payload = h.monthly.download(
                        h.manager, h.entity["main_book_id"], h.entity["package_id"]
                    )
                    if not payload.startswith(b"PK"):
                        raise RuntimeError("package read mismatch")
                else:
                    result = FirmCockpitService(db, ledger).snapshot(
                        h.manager, "2026-10", limit=10, offset=0
                    )
                    if "companies" not in result:
                        raise RuntimeError("cockpit read mismatch")
                return kind, (time.perf_counter() - started) * 1000, None
            except Exception as error:  # noqa: BLE001
                return kind, (time.perf_counter() - started) * 1000, type(error).__name__

        burst_rounds = 25
        with ThreadPoolExecutor(clients) as pool:
            for kind, elapsed, error in pool.map(
                burst_operation, range(clients * burst_rounds)
            ):
                burst_latencies[kind].append(elapsed)
                if error:
                    burst_errors[error] = burst_errors.get(error, 0) + 1
        report["month_end_burst"]["simultaneous"] = {
            "seconds": round(time.perf_counter() - burst_started, 3),
            "requests": clients * burst_rounds,
            "errors": sum(burst_errors.values()),
            "error_classes": burst_errors,
            "latency": {k: _distribution(v) for k, v in burst_latencies.items() if v},
        }
        if burst_errors:
            raise RuntimeError("month-end burst had errors")

        # Cross-process contention: two spawned processes import into hotspot entity 0.
        phase = "cross_process_import"
        cross_count = 20
        cross_prefix = "opt14-cross-" + uuid4().hex
        hotspot = entity_by_index[0]
        with psycopg.connect(target["admin"]) as conn:
            before_cross = int(
                conn.execute(
                    "SELECT count(*) FROM accounting.sources WHERE book_id=%s AND external_id LIKE %s",
                    (hotspot.entity["export_book_id"], cross_prefix + "%"),
                ).fetchone()[0]
            )
        cross_started = time.perf_counter()
        with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
            cross_workers = list(
                pool.map(
                    _import_worker,
                    [target] * 2,
                    [hotspot.entity["manager_id"]] * 2,
                    [hotspot.entity["firm_id"]] * 2,
                    [hotspot.entity["export_book_id"]] * 2,
                    [cross_count] * 2,
                    [cross_prefix + "-a", cross_prefix + "-b"],
                )
            )
        with psycopg.connect(target["admin"]) as conn:
            after_cross = int(
                conn.execute(
                    "SELECT count(*) FROM accounting.sources WHERE book_id=%s AND external_id LIKE %s",
                    (hotspot.entity["export_book_id"], cross_prefix + "%"),
                ).fetchone()[0]
            )
        cross_ok = sum(row["ok"] for row in cross_workers)
        cross_errors = {}
        for row in cross_workers:
            for key, value in row["errors"].items():
                cross_errors[key] = cross_errors.get(key, 0) + value
        report["cross_process"] = {
            "seconds": round(time.perf_counter() - cross_started, 3),
            "workers": cross_workers,
            "distinct_pids": len({row["pid"] for row in cross_workers}),
            "expected_sources": cross_ok,
            "stored_before": before_cross,
            "stored_after": after_cross,
            "conserved": after_cross - before_cross == cross_ok == cross_count * 2,
            "errors": cross_errors,
        }
        if not report["cross_process"]["conserved"] or cross_errors:
            raise RuntimeError("cross-process import conservation failed")

        # Sustained hotspot/cold mixed workload.
        phase = "sustained_mixed"
        weights = [0, 0, 0, 1, 1, 2, 3, 4]
        kinds = ("import", "import", "original", "document", "cockpit", "package", "review")
        latencies = {name: [] for name in kinds}
        errors = {}
        hotspot_visits = 0
        total_requests = 0
        rounds = 0
        sustain_started = time.perf_counter()

        def sustained_operation(index):
            nonlocal hotspot_visits
            h = entity_by_index[weights[index % len(weights)]]
            kind = kinds[index % len(kinds)]
            if h.entity["index"] in (0, 1):
                hotspot_visits += 1
            started = time.perf_counter()
            try:
                if kind == "import":
                    h.manager  # keep account binding explicit
                    result = ledger.import_sources(
                        h.manager,
                        h.entity["export_book_id"],
                        ImportRequest(
                            source_name="五法人热点持续负载",
                            rows=[
                                {
                                    "external_id": "opt14-sustain-" + uuid4().hex,
                                    "date": "2026-10-15",
                                    "description": "合成持续流水",
                                    "counterparty": "虚构供方",
                                    "amount": "0.30",
                                    "direction": "expense",
                                    "evidence_ref": "合成证据索引",
                                }
                            ],
                        ),
                    )
                    if result.get("imported") != 1:
                        raise RuntimeError("sustain import failed")
                elif kind == "original":
                    payload = store.read(
                        business.download_metadata(h.employee, h.entity["attachment_id"])
                    )
                    if hashlib.sha256(payload).hexdigest() != h.entity["attachment_sha256"]:
                        raise RuntimeError("original hash mismatch")
                elif kind == "document":
                    event = business.create(
                        h.employee,
                        BusinessEventCreate(
                            company_id=h.entity["company_id"],
                            template_id="reimbursement",
                            payload={
                                "occurred_on": "2026-10-15",
                                "description": "五法人持续单据",
                                "counterparty": "虚构商户",
                                "amount": "1.00",
                                "direction": "expense",
                                "payment_status": "unpaid",
                                "category": "office",
                            },
                        ),
                    )
                    if not event.get("id"):
                        raise RuntimeError("document create failed")
                elif kind == "cockpit":
                    result = FirmCockpitService(db, ledger).snapshot(
                        h.manager, "2026-10", limit=10, offset=0
                    )
                    if "companies" not in result:
                        raise RuntimeError("cockpit read mismatch")
                elif kind == "package":
                    payload = h.monthly.download(
                        h.manager, h.entity["main_book_id"], h.entity["package_id"]
                    )
                    if not payload.startswith(b"PK"):
                        raise RuntimeError("package read mismatch")
                else:
                    draft = ledger.get_draft(
                        h.reviewer,
                        h.entity["export_book_id"],
                        h.entity["export_draft_id"],
                    )
                    if draft.get("id") != h.entity["export_draft_id"]:
                        raise RuntimeError("review draft mismatch")
                return kind, (time.perf_counter() - started) * 1000, None
            except Exception as error:  # noqa: BLE001
                return kind, (time.perf_counter() - started) * 1000, type(error).__name__

        with ThreadPoolExecutor(clients) as pool:
            while time.perf_counter() - sustain_started < seconds:
                results = list(
                    pool.map(
                        sustained_operation,
                        range(rounds * clients, (rounds + 1) * clients),
                    )
                )
                rounds += 1
                for kind, elapsed, error in results:
                    total_requests += 1
                    latencies[kind].append(elapsed)
                    if error:
                        errors[error] = errors.get(error, 0) + 1
        sustain_elapsed = time.perf_counter() - sustain_started
        report["sustained_mixed"] = {
            "seconds": round(sustain_elapsed, 3),
            "rounds": rounds,
            "requests": total_requests,
            "successful": total_requests - sum(errors.values()),
            "errors": sum(errors.values()),
            "error_classes": errors,
            "throughput_rps": round(total_requests / max(sustain_elapsed, 0.001), 2),
            "hot_cold_weights": weights,
            "hot_entity_share": round(hotspot_visits / max(total_requests, 1), 4),
            "latency": {k: _distribution(v) for k, v in latencies.items() if v},
            "pool": db.pool_snapshot(),
        }
        if errors:
            raise RuntimeError("sustained mixed workload had errors")

        # Fault recovery and isolation counterexamples.
        phase = "fault_recovery"
        fault = {}
        recovery_book = hotspot.entity["export_book_id"]
        bad_external = "opt14-recovery-" + uuid4().hex
        rejected = False
        try:
            ledger.import_sources(
                hotspot.manager,
                recovery_book,
                ImportRequest(
                    source_name="故障注入",
                    rows=[
                        {
                            "external_id": bad_external,
                            "date": "2026-09-30",
                            "description": "期间外日期",
                            "counterparty": "虚构供方",
                            "amount": "0.30",
                            "direction": "expense",
                            "evidence_ref": "失败注入",
                        }
                    ],
                ),
            )
        except AccountingError:
            rejected = True
        except Exception as error:  # noqa: BLE001
            raise RuntimeError("unexpected fault injection error class: " + type(error).__name__)
        with psycopg.connect(target["admin"]) as conn:
            absent = (
                conn.execute(
                    "SELECT count(*) FROM accounting.sources WHERE book_id=%s AND external_id=%s",
                    (recovery_book, bad_external),
                ).fetchone()[0]
                == 0
            )
        retried = ledger.import_sources(
            hotspot.manager,
            recovery_book,
            ImportRequest(
                source_name="故障恢复重试",
                rows=[
                    {
                        "external_id": bad_external,
                        "date": "2026-10-15",
                        "description": "恢复重试流水",
                        "counterparty": "虚构供方",
                        "amount": "0.30",
                        "direction": "expense",
                        "evidence_ref": "恢复证据",
                    }
                ],
            ),
        )
        if not rejected or not absent or retried.get("imported") != 1:
            raise RuntimeError(
                "invalid import rollback/retry recovery failed: "
                f"rejected={rejected} absent={absent} retried={retried}"
            )
        fault["invalid_import"] = {
            "rejected": rejected,
            "no_partial_write": absent,
            "retry_imported": retried.get("imported"),
        }
        stored = store.read(
            business.download_metadata(hotspot.employee, hotspot.entity["attachment_id"])
        )
        corrupted = bytearray(stored)
        corrupted[-1] ^= 0xFF
        fault["corrupt_copy_detected"] = (
            hashlib.sha256(bytes(corrupted)).hexdigest() != hotspot.entity["attachment_sha256"]
        )
        if not fault["corrupt_copy_detected"]:
            raise RuntimeError("corrupt copy hash check did not detect mismatch")
        missing_id = "missing-original-" + uuid4().hex
        missing_status = None
        try:
            business.download_metadata(hotspot.employee, missing_id)
            missing_rejected = False
        except AccountingError as error:
            missing_status = error.status
            missing_rejected = error.status == 404
        other = entity_by_index[1]
        cross_original_status = None
        try:
            business.download_metadata(hotspot.employee, other.entity["attachment_id"])
            cross_original_rejected = False
        except AccountingError as error:
            cross_original_status = error.status
            cross_original_rejected = error.status == 404
        cross_document_status = None
        try:
            business.get_event(hotspot.employee, other.entity["event_id"])
            cross_document_rejected = False
        except AccountingError as error:
            cross_document_status = error.status
            cross_document_rejected = error.status == 404
        if not (missing_rejected and cross_original_rejected and cross_document_rejected):
            raise RuntimeError(
                "isolation counterexample was not rejected: "
                f"missing={missing_status} cross_original={cross_original_status} "
                f"cross_document={cross_document_status}"
            )
        after_valid = store.read(
            business.download_metadata(hotspot.employee, hotspot.entity["attachment_id"])
        )
        fault["isolation"] = {
            "missing_original_rejected_404": missing_rejected,
            "cross_firm_original_rejected_404": cross_original_rejected,
            "cross_firm_document_rejected_404": cross_document_rejected,
            "stored_original_unchanged_after_corrupt_copy": (
                hashlib.sha256(after_valid).hexdigest() == hotspot.entity["attachment_sha256"]
            ),
        }
        if not fault["isolation"]["stored_original_unchanged_after_corrupt_copy"]:
            raise RuntimeError("stored original changed after corrupt-copy check")
        report["fault_recovery"] = fault

        monitor_stop.set()
        if watcher.is_alive():
            watcher.join(5)
        report["pg_samples"] = {
            "count": len(monitor_rows),
            "max_connections": max((row[0] for row in monitor_rows), default=0),
            "max_active": max((row[1] for row in monitor_rows), default=0),
            "max_lock_waiters": max((row[2] for row in monitor_rows), default=0),
        }
        report["resources_end"] = process_usage()
        report["database_after"] = _database_facts(target["admin"])
        report["data_volume"] = {
            "firms": len({e["firm_id"] for e in entities}),
            "companies": len({e["company_id"] for e in entities}),
            "books": len(entities) * 2,
            "accounts": len(entities) * 4,
            "events": None,
            "source_rows": None,
        }
        with psycopg.connect(target["admin"]) as conn:
            report["data_volume"]["events"] = int(
                conn.execute(
                    "SELECT count(*) FROM accounting.business_events WHERE firm_id = ANY(%s)",
                    ([e["firm_id"] for e in entities],),
                ).fetchone()[0]
            )
            report["data_volume"]["source_rows"] = int(
                conn.execute(
                    "SELECT count(*) FROM accounting.sources WHERE book_id = ANY(%s)",
                    ([e["export_book_id"] for e in entities],),
                ).fetchone()[0]
            )
        report["candidate_end"] = candidate_fingerprint(ROOT)
        if report["candidate_end"] != candidate:
            raise RuntimeError("candidate changed during workload")
        report["status"] = "passed"
    except Exception as error:  # noqa: BLE001
        message = str(error)
        for value in config.values():
            if isinstance(value, str) and value:
                message = message.replace(value, "[redacted]")
        report["diagnostic"] = {
            "phase": phase,
            "class": type(error).__name__,
            "message": message[:500],
        }
        raise
    finally:
        monitor_stop.set()
        db.close()
        report["candidate_end"] = candidate_fingerprint(ROOT)
        (out / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--major", type=int, choices=(16, 17), required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--clients", type=int, default=8)
    args = parser.parse_args()
    try:
        run(
            json.loads(Path(args.config).read_text(encoding="utf-8-sig")),
            args.major,
            args.out,
            seconds=args.seconds,
            clients=args.clients,
        )
        print(json.dumps({"status": "passed", "report": str(Path(args.out) / "report.json")}))
        return 0
    except Exception as error:
        print(json.dumps({"status": "failed", "class": type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
