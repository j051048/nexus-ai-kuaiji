"""Opt-in wave benchmark on a dedicated local AK05 database. No network providers."""

from collections import Counter
import json
import math
import os
import time

import pytest
from app.accounting.models import BookCreate
from app.agent_runtime.store import Runtime, Start, observations
from app.agent_runtime.worker import KernelWorker
from kernel_parallel_trial import TrialWorker
from app.unified_worker import UnifiedWorker
from app.operations.meter import MeterService
from test_intelligence_workflow import invoice_document
from test_ak05_unified_postgres import (
    require_isolated_target,
    business_case,
    business_postgres,
    chat_pg,
    mixed_pg,
    configured_workers,
    processing,
    ADMIN_URL,
    pytestmark as isolated,
)
from test_stage15_mixed_queue_postgres import question
from test_kernel_memory import dual

pytestmark = [
    isolated,
    pytest.mark.skipif(
        os.getenv("ACCOUNTING_KERNEL_CAPACITY") != "1", reason="需独占的四角色本地测试库和容量开关"
    ),
]


def p95(samples):
    return round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1], 2)


def fleet(c):
    books = []
    for n in range(10):
        company = c.companies[n].company if n < 3 else None
        for m in range(5):
            if n < 3 and m == 0:
                b = c.companies[n].book
            else:
                data = c.raw.service.create_book(
                    c.raw.owner,
                    BookCreate(
                        company_id=company,
                        name=f"合成调查 {n + 1} 组 {m + 1}",
                        period=f"2026-{10 - m:02d}",
                    ),
                )
                company, b = data["company_id"], data["id"]
            books.append((company, b, f"2026-{10 - m:02d}"))
    assert len({b for _, b, _ in books}) == 50 and len({x for x, _, _ in books}) == 10
    return books


def legacy(c):
    jobs = {}
    kinds = ("ocr", "proposal", "chat")
    for n in range(50):
        # A chat's immutable scope must not be changed by later draft preparation.
        org = c.companies[n % 3]
        kind = kinds[n % 3]
        job = question(c, org) if kind == "chat" else processing(c, org, kind)
        if kind == "proposal":
            # An image-only fixture needs an explicit, independently recorded review.
            event_id = c.queue.proposals.get(org.finance, job)["event_id"]
            for issue in c.intelligence.reconcile(c.raw.owner, event_id)["findings"]:
                if issue["severity"] == "blocking" and not issue["resolved"]:
                    assert issue["code"] == "document_1_original_unverified"
                    c.intelligence.resolve(
                        c.raw.owner,
                        issue["id"],
                        "合成容量测试，模拟独立核对原件的金额、日期和购销方",
                    )
        assert job not in jobs
        jobs[job] = (kind, org.company)
    return jobs


def wave(c, width, books, mixed):
    actor = c.raw.owner
    enabled = {b for _, b, _ in books}
    rt = Runtime(c.raw.db, enabled=lambda: enabled)
    runtime = Runtime(c.worker_queue.db, enabled=rt.enabled)
    kernel = (
        TrialWorker(runtime, parallelism=lambda: width)
        if width == 2
        else KernelWorker(runtime)
        if width == 1
        else None
    )
    queue, _ = configured_workers(c)
    c.intelligence.meter = MeterService(c.raw.db, pricing=c.worker_queue.intelligence.meter.pricing)

    def invoice(company):
        with c.raw.db.transaction(actor=actor) as conn:
            buyer = conn.execute("SELECT name FROM companies WHERE id=?", (company,)).fetchone()[0]

        def populate():
            c.provider.document = invoice_document(
                invoice_number=f"K7-2026-{c.provider.extract_calls:06d}",
                seller_name="合成供应商",
                buyer_name=buyer,
            )

        return populate

    c.provider.extract_hook = invoice(c.companies[1].company)
    jobs = legacy(c) if mixed else {}
    runs = {}
    if kernel:
        for company, b, period in books:
            row = rt.start(
                actor, Start(book_id=b, period=period, idempotency_key=f"capacity-{mixed}")
            )
            runs[row["id"]] = (company, b, period)
        assert len(runs) == 50

    def delay():
        time.sleep(0.04)

    populate = invoice(c.companies[0].company)

    def ocr():
        delay()
        populate()

    c.provider.extract_hook = ocr
    c.provider.proposal_hook = c.chat.provider.hook = delay
    scheduler = UnifiedWorker(
        kernel_worker=kernel,
        queue_worker=queue if mixed else None,
        assistant_worker=c.chat.worker if mixed else None,
        idle_seconds=0.05,
    )
    finished = {}
    expected = {**runs, **jobs}
    calls = Counter()

    def counter():
        return (c.provider.extract_calls, c.provider.proposal_calls, c.chat.provider.calls)

    before = counter()
    with c.raw.psycopg.connect(ADMIN_URL, autocommit=True) as monitor:

        def outcomes():
            return monitor.execute(
                """
              SELECT id,state,company_id FROM accounting.kernel_runs WHERE firm_id=%s
              UNION ALL SELECT id,status,company_id FROM accounting.ocr_jobs WHERE firm_id=%s
              UNION ALL SELECT id,status,company_id FROM accounting.proposal_jobs WHERE firm_id=%s
              UNION ALL SELECT id,status,company_id FROM accounting.assistant_turns WHERE firm_id=%s
              """,
                (actor.firm_id,) * 4,
            ).fetchall()

        def financial():
            return [
                monitor.execute(
                    "SELECT count(*) FROM accounting." + table + " WHERE book_id=ANY(%s)",
                    (list(enabled),),
                ).fetchone()[0]
                for table in ("drafts", "vouchers", "monthly_delivery_acknowledgements")
            ]

        prior = financial()
        began = time.monotonic()
        scheduler.start()
        try:
            while len(finished) < len(expected):
                for rid, status, company in outcomes():
                    if rid not in expected or rid in finished:
                        continue
                    assert company == (runs[rid][0] if rid in runs else jobs[rid][1])
                    if status in ("queued", "running", "verifying", "retry_wait", "waiting"):
                        continue
                    assert status == ("completed" if rid in runs else "succeeded"), (
                        jobs.get(rid, ("kernel",))[0],
                        status,
                    )
                    finished[rid] = (time.monotonic() - began) * 1000
                assert time.monotonic() - began < 360, Counter(v[1] for v in outcomes())
                time.sleep(0.04)
        finally:
            scheduler.stop()
            assert scheduler.wait_for_idle(15)
        assert set(finished) == set(expected) and prior == financial()
        assert not monitor.execute(
            "SELECT 1 FROM accounting.model_costs WHERE firm_id=%s AND kernel_attempt_id IS NOT NULL",
            (actor.firm_id,),
        ).fetchone()
        for kind, a, b in zip(("ocr", "proposal", "chat"), before, counter(), strict=True):
            calls[kind] = b - a
        assert calls == Counter(k for k, _ in jobs.values()), calls
        if jobs:
            assert monitor.execute(
                "SELECT COUNT(*) FROM accounting.model_costs WHERE firm_id=%s AND state='estimated' AND (chat_turn_id=ANY(%s) OR run_id IN (SELECT current_run_id FROM accounting.ocr_jobs WHERE id=ANY(%s) UNION ALL SELECT current_run_id FROM accounting.proposal_jobs WHERE id=ANY(%s)))",
                (actor.firm_id, *([list(jobs)] * 3)),
            ).fetchone()[0] == len(jobs)
    if runs:
        with rt.db.transaction(actor=actor) as conn:
            for rid, scope in runs.items():
                row = rt.row(conn, actor, rid)
                assert (
                    row["reads"] == 4
                    and row["version"] == 6
                    and row["generation"] == (5 if width == 1 else 4)
                )
                assert json.loads(row["result_json"])["code"] == "pending_review"
                items = observations(conn, rid)
                assert len(items) == 4
                for item in items:
                    (ref,) = item.evidence_refs
                    assert (ref.scope.company_id, ref.scope.book_id, ref.scope.period) == scope
                    assert (
                        ref.scope.actor_id == actor.user_id and ref.scope.firm_id == actor.firm_id
                    )
    return [finished[r] for r in runs], {
        r: [finished[j] for j in jobs if jobs[j][0] == r] for r in calls
    }


@pytest.mark.parametrize("width", [0, 1, 2])
def test_load(mixed_pg, width, monkeypatch, record_testsuite_property):
    dual(monkeypatch)
    c = mixed_pg
    books = fleet(c)
    mixed, old = wave(c, width, books, True)
    quiet = wave(c, width, books, False)[0] if width else []
    samples = mixed + quiet
    previous = sum(old.values(), [])
    result = dict(
        width=width,
        runs=len(samples),
        mixed=len(mixed),
        legacy=len(previous),
        p95_ms=p95(samples) if width else None,
        mixed_ms=p95(mixed) if width else None,
        quiet_ms=p95(quiet) if width else None,
        legacy_ms=p95(previous),
        legacy_by_kind_ms={k: p95(v) for k, v in old.items()},
    )
    record_testsuite_property("capacity-" + str(width), json.dumps(result))
    print(json.dumps(result), flush=True)
