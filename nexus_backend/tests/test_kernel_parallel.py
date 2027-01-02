from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
import time
import pytest
from pydantic import ValidationError
from app.accounting.domain import AccountingError
from app.agent_runtime import readers
import kernel_parallel_trial as parallel
from app.agent_runtime.store import Runtime, Start, Command, observations, scope_of
from app.agent_runtime.worker import KernelWorker, LEASE_MS
from test_business import business
from test_kernel_memory import dual


def compare(db, actor, book, worker_db, monkeypatch):
    dual(monkeypatch)
    rt = Runtime(db, enabled=lambda: {book})

    def run(key, width):
        rt_worker = Runtime(worker_db, enabled=rt.enabled)
        w = (
            KernelWorker(rt_worker)
            if width == 1
            else parallel.TrialWorker(rt_worker, parallelism=lambda: width)
        )
        if width == 2:
            # Exercise the dispatch query as accounting_worker even on an empty queue.
            assert w.spare_reader().claim() is None
        body = Start(book_id=book, period="2026-10", idempotency_key=key)
        rid = rt.start(actor, body)["id"]
        count = 0
        while w.run_once():
            count += 1
            assert count <= 5
        assert count == (4 if width == 2 else 5)
        view = rt.start(actor, body)
        assert view["id"] == rid and view["state"] == "completed" and view["reads"] == 4
        replay = rt.replay(actor, rid)
        assert not replay["attempts"] and replay["version"] == 6
        assert [e["seq"] for e in replay["events"]] == list(range(1, 7))
        with db.transaction(actor=actor) as conn:
            items = observations(conn, rid)
            assert len(items) == 4 and all(i.evidence_refs[0].scope.book_id == book for i in items)
        return (
            view["finding"],
            replay["references"],
            items,
            [(e["state"], e["code"]) for e in replay["events"]],
        )

    serial = run("one", 1)
    assert serial == run("two", 2)
    assert serial[0]["code"] == "pending_review"


def test_equal_parallel_and_serial(business, monkeypatch):
    c = business
    compare(c.db, c.manager, c.book["id"], c.db, monkeypatch)


def test_first_rule_read_shares_one_authorized_snapshot(business, monkeypatch):
    from unittest.mock import patch

    c = business
    rt = Runtime(c.db, enabled=lambda: {c.book["id"]})
    rid = rt.start(c.manager, Start(book_id=c.book["id"], period="2026-10", idempotency_key="read-once"))["id"]
    worker = parallel.TrialWorker(rt, parallelism=lambda: 2)
    with patch.object(c.db, "transaction", wraps=c.db.transaction) as tx:
        assert worker.run_once() == rid
    assert [call.kwargs.get("write", False) for call in tx.call_args_list] == [False, True]
    assert rt.get(c.manager, rid)["reads"] == 1


def test_busy_pair_uses_one_serial_step(business, monkeypatch):
    actor, rid, w, _ = setup(business, monkeypatch)
    pool = parallel._POOL
    assert pool.slots.acquire(blocking=False)
    try:
        assert w.run_once() == rid
        assert w.rt.get(actor, rid)["reads"] == 3
    finally:
        pool.slots.release()
    assert w.run_once() == rid and w.run_once() == rid
    assert w.rt.get(actor, rid)["state"] == "completed"


def test_failed_second_insert_rolls_back_both(business, monkeypatch):
    import sqlite3

    actor, rid, w, _ = setup(business, monkeypatch)
    with business.db.transaction(write=True) as conn:
        conn.execute(
            "CREATE TRIGGER fail_second BEFORE INSERT ON kernel_steps WHEN NEW.seq=4 BEGIN SELECT RAISE(ABORT,'injected'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        w.run_once()
    data = w.rt.replay(actor, rid)
    assert data["state"] == "failed" and len(data["steps"]) == len(data["references"]) == 2
    assert len(data["events"]) == 4
    assert data["events"][-1]["state"] == "failed"
    assert data["events"][-1]["seq"] == data["version"]


def setup(c, monkeypatch):
    dual(monkeypatch)
    actor = c.actors["accountant"]
    b = c.book["id"]
    at = [100000]
    rt = Runtime(c.db, enabled=lambda: {b}, clock=lambda: at[0])
    w = parallel.TrialWorker(rt, parallelism=lambda: 2)
    rid = rt.start(actor, Start(book_id=b, period="2026-10", idempotency_key="pair"))["id"]
    assert w.run_once() == rid and w.run_once() == rid
    return actor, rid, w, at


@pytest.mark.parametrize("action", ["cancel", "revoke", "disable", "lease", "power"])
def test_late_results_cannot_publish(business, monkeypatch, action):
    c = business
    actor, rid, w, at = setup(c, monkeypatch)
    rt = w.rt
    entered, release = Event(), Event()
    original = readers.read

    def gated(*args, **kwargs):
        item = original(*args, **kwargs)
        if item.tool == "voucher.status" and not release.is_set():
            entered.set()
            assert release.wait(8)
        return item

    monkeypatch.setattr(readers, "read", gated)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(w.run_once)
        try:
            assert entered.wait(5)
            began = time.monotonic()
            if action == "cancel":
                rt.command(
                    actor, rid, "cancel", Command(expected_version=3, idempotency_key="stop")
                )
            elif action == "revoke":
                c.directory.revoke_book_member(c.manager, c.book["id"], actor.user_id)
            elif action == "disable":
                w.parallelism = lambda: 1
            elif action == "lease":
                at[0] += LEASE_MS + 1
            else:
                rt.enabled = set
                assert not w.claim()
                with pytest.raises(AccountingError):
                    rt.start(
                        actor, Start(book_id=c.book["id"], period="2026-10", idempotency_key="new")
                    )
        finally:
            release.set()
        assert future.result(timeout=10) == rid
    with c.db.transaction() as conn:
        row = conn.execute("SELECT * FROM kernel_runs WHERE id=?", (rid,)).fetchone()
        assert row["reads"] == 2 and row["result_json"] is None
        assert len(observations(conn, rid)) == 2
    if action in {"lease", "disable"}:
        serial = KernelWorker(rt)
        assert serial.run_once() == rid and rt.get(actor, rid)["reads"] == 3
        assert serial.run_once() == rid and serial.run_once() == rid
        assert rt.get(actor, rid)["state"] == "completed"
    else:
        assert row["state"] == ("cancelled" if action == "cancel" else "revoked")
    assert time.monotonic() - began < 600


def test_child_contract_and_conflicting_evidence(business, monkeypatch):
    c = business
    actor, rid, w, _ = setup(c, monkeypatch)
    with c.db.transaction(actor=actor) as conn:
        row = w.rt.row(conn, actor, rid)
        items = observations(conn, rid)
        scope = scope_of(row)
        for change in (
            dict(depth=2),
            dict(reads=2),
            dict(tool="post"),
            dict(company_id="B"),
            dict(approve=True),
        ):
            with pytest.raises(ValidationError):
                parallel.Branch(**{"scope": scope, "tool": "voucher.status", **change})
        for change in (dict(mode="planner"), dict(reads=5), dict(goal="tplus_receipt")):
            assert not parallel.plan({**dict(row), **change}, items, "review.pending")
    name = "review.pending"
    monkeypatch.setitem(
        readers.TOOLS,
        name,
        replace(
            readers.TOOLS[name],
            handler=lambda *a: ("ok", dict(pending=0, posting_backlog=2), [], [], []),
        ),
    )
    assert w.run_once() == rid and w.run_once() == rid
    assert w.rt.get(actor, rid)["state"] == "needs_review"


def test_timeout_discards_both(business, monkeypatch):
    c = business
    actor, rid, w, _ = setup(c, monkeypatch)
    with c.db.transaction(write=True) as conn:
        conn.execute("UPDATE kernel_runs SET active_ms=44930 WHERE id=?", (rid,))
    release = Event()
    original = readers.read

    def slow(*args, **kwargs):
        if args[4] == "voucher.status":
            release.wait(0.25)
        return original(*args, **kwargs)

    monkeypatch.setattr(readers, "read", slow)
    try:
        assert w.run_once() == rid
    finally:
        release.set()
    with c.db.transaction() as conn:
        row = conn.execute("SELECT * FROM kernel_runs WHERE id=?", (rid,)).fetchone()
        assert row["state"] in {"failed", "partial"} and row["reads"] == 2
        assert len(observations(conn, rid)) == 2


def test_helper_never_claims_the_pending_pair_or_a_disabled_trial(business,monkeypatch):
    actor,rid,w,_=setup(business,monkeypatch)
    assert w.spare_reader().run_once() is None
    assert w.run_once()==rid
    assert w.spare_reader().run_once()==rid
    assert w.rt.get(actor,rid)["state"]=="completed"
    w.parallelism=lambda:1
    assert w.spare_reader() is None
