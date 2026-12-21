from concurrent.futures import ThreadPoolExecutor
import pytest
from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.agent_runtime.store import Runtime, Start, Command
from app.agent_runtime.worker import KernelWorker, LEASE_MS
from app.unified_worker import UnifiedWorker
from test_business import business


def start(c, key="first", book=None):
    return Start(book_id=book or c.book["id"], period="2026-10", idempotency_key=key)


def test_sqlite_old_upgrade_and_repeat(tmp_path, monkeypatch):
    from app.accounting import database

    monkeypatch.setenv("ACCOUNTING_TEST_SCHEMA_TEMPLATE", "0")
    path = tmp_path / "upgrade.db"
    original = database.migration_files
    with monkeypatch.context() as patch:
        patch.setattr(
            database,
            "migration_files",
            lambda db: [p for p in original(db) if int(p.name[:3]) <= 293],
        )
        old = Database(path)
        with old.transaction() as conn:
            assert conn.execute("select max(version) from schema_migrations").fetchone()[0] == 293
        old.close()
    for _ in range(2):
        db = Database(path)
        with db.transaction() as conn:
            assert conn.execute("select count(*) from kernel_runs").fetchone()[0] == 0
            assert conn.execute("pragma foreign_key_check").fetchall() == []
        db.close()


def test_concurrent_start_and_recovery(business):
    c = business
    at = [100000]
    rt = Runtime(c.db, enabled=lambda: {c.book["id"]}, clock=lambda: at[0])
    with ThreadPoolExecutor(20) as pool:
        ids = set(pool.map(lambda _: rt.start(c.manager, start(c))["id"], range(20)))
    assert len(ids) == 1
    rid = ids.pop()
    with pytest.raises(AccountingError) as exc:
        rt.start(c.manager, start(c).model_copy(update={"parent_run_id": rid}))
    assert exc.value.status == 409
    w, w2 = KernelWorker(rt), KernelWorker(rt)
    first = w.claim()
    assert first and not w2.claim()
    at[0] += LEASE_MS + 1
    next_job = w2.claim()
    assert next_job and not w.execute(first) and not w.heartbeat(first)
    assert w2.execute(next_job)
    while w.run_once():
        pass
    detail = rt.get(c.manager, rid)
    assert detail["state"] == "partial" and detail["mode"] == "rules" and detail["reads"] == 2
    events = rt.events(c.manager, rid, 0)
    assert events[2:] == rt.events(c.manager, rid, 2)
    assert [x["seq"] for x in events] == [1, 2, 3, 4]
    assert rt.recent(c.manager)[0]["id"] == rid


def test_abrupt_process_exit_after_committed_claim(business):
    import subprocess
    import sys
    from pathlib import Path

    c = business
    rt = Runtime(c.db, enabled=lambda: {c.book["id"]}, clock=lambda: 10000 + LEASE_MS)
    rid = rt.start(c.manager, start(c))["id"]
    code = """import sys,os
from app.accounting.database import Database
from app.agent_runtime.store import Runtime
from app.agent_runtime.worker import KernelWorker
db=Database(sys.argv[1])
job=KernelWorker(Runtime(db,enabled=lambda:{sys.argv[2]},clock=lambda:10000)).claim()
os._exit(47 if job and job["id"]==sys.argv[3] else 48)
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(c.db.path), c.book["id"], rid],
        cwd=Path(__file__).resolve().parents[1],
        timeout=60,
    )
    assert result.returncode == 47
    w = KernelWorker(rt)
    while w.run_once():
        pass
    assert rt.get(c.manager, rid)["state"] == "partial"
    with c.db.transaction(actor=c.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM kernel_steps").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM model_costs").fetchone()[0] == 0


def test_switch_cancel_takeover_and_revocation(business):
    c = business
    actor = c.actors["accountant"]
    rt = Runtime(c.db, enabled=lambda: {c.book["id"]})
    w = KernelWorker(rt)
    with pytest.raises(AccountingError):
        Runtime(c.db, enabled=set).start(actor, start(c))
    for op in ("cancel", "takeover"):
        run = rt.start(actor, start(c, op))
        claim = w.claim()
        body = Command(expected_version=1, idempotency_key="stop", reason="会计接管")
        result = rt.command(actor, run["id"], op, body)
        assert rt.command(actor, run["id"], op, body) == result
        assert not w.execute(claim)
        assert result["state"] in {"taken_over", "cancelled"}
        with pytest.raises(AccountingError):
            rt.command(actor, run["id"], op, body.model_copy(update={"idempotency_key": "late"}))
    run = rt.start(actor, start(c))
    c.directory.revoke_book_member(c.manager, c.book["id"], actor.user_id)
    w.run_once()
    with pytest.raises(AccountingError):
        rt.get(actor, run["id"])
    with pytest.raises(AccountingError):
        rt.events(actor, run["id"], 0)
    assert rt.recent(actor) == []


def test_worker_rotates_companies_and_does_not_consume_when_disabled(business):
    c = business
    books = {c.book["id"], c.other_book["id"]}
    rt = Runtime(c.db, enabled=lambda: books)
    for i in range(6):
        rt.start(c.manager, start(c, str(i)))
    rt.start(c.manager, start(c, "other", c.other_book["id"]))
    assert not KernelWorker(Runtime(c.db, enabled=set)).run_once()
    w = UnifiedWorker(kernel_worker=KernelWorker(rt))
    w.run_once()
    w.run_once()
    assert len({run["book_id"] for run in rt.recent(c.manager) if run["version"] > 1}) == 2
