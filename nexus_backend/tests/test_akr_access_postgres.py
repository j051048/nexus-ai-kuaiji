"""AKR01/02 with restricted API and dispatcher logins on an isolated test cluster."""

import os
import pytest
from app.accounting.database import Database
from app.accounting.duty_roles import DutyRoleService
from app.accounting.domain import AccountingError
from app.agent_runtime.store import Runtime, Start
from app.agent_runtime.worker import KernelWorker
from test_postgres_integration import case, postgres, peer, pytestmark


def pair(c):
    enabled = lambda: {c.book}
    goals = lambda: {"delivery_blocker", "settlement", "tplus_receipt", "tplus_report"}
    workerdb = Database(os.environ["ACCOUNTING_TEST_WORKER_DATABASE_URL"])
    return Runtime(c.db, enabled=enabled, goals=goals), KernelWorker(
        Runtime(workerdb, enabled=enabled, goals=goals)
    )


def test_duty_reviewer_can_start_then_loses_access(case):
    c = case
    rt, w = pair(c)
    delegate = peer(c, firm_role="reviewer", book_role="viewer")
    duties = DutyRoleService(c.db)
    assignment = duties.grant(
        c.actor, c.book, delegate.user_id, role="review_supervisor", reason="复核岗调查授权"
    )
    assert rt.capabilities(delegate, c.company, c.book)
    r = rt.start(delegate, Start(book_id=c.book, period="2026-10", idempotency_key="supervisor"))
    assert r["state"] == "queued"
    assert w.run_once() == r["id"]
    assert rt.get(delegate, r["id"])["reads"] == 1
    duties.revoke(c.actor, c.book, assignment["id"], reason="测试即时撤回职责")
    with c.db.transaction(actor=delegate) as conn:
        for name in ["kernel_runs", "kernel_events", "kernel_steps", "kernel_evidence_refs"]:
            assert (
                conn.execute(
                    f"SELECT count(*) FROM {name} WHERE "
                    + ("id" if name == "kernel_runs" else "run_id")
                    + "=?",
                    (r["id"],),
                ).fetchone()[0]
                == 0
            )
    assert w.run_once() == r["id"]
    with pytest.raises(AccountingError):
        rt.get(delegate, r["id"])


def test_export_loss_hides_existing_receipt_detail_runs_even_at_rls(case):
    c = case
    rt, worker = pair(c)

    def receipt(key):
        return rt.start(
            c.reviewer,
            Start(book_id=c.book, period="2026-10", goal="tplus_receipt", idempotency_key=key),
        )["id"]

    before = receipt("before-archive")
    while worker.run_once():
        pass
    assert rt.get(c.reviewer, before)["state"] == "partial"
    archive = peer(c, firm_role="reviewer", book_role="viewer")
    grant = DutyRoleService(c.db).grant(
        c.actor, c.book, archive.user_id, role="archive_manager", reason="改由专职档案岗授权出档"
    )
    with pytest.raises(AccountingError):
        rt.get(c.reviewer, before)
    after = receipt("after-archive")
    while worker.run_once():
        pass
    assert rt.get(c.reviewer, after)["state"] == "partial"
    with c.db.transaction(actor=c.reviewer) as conn:
        for table in ("kernel_runs", "kernel_steps", "kernel_events", "kernel_evidence_refs"):
            key = "id" if table == "kernel_runs" else "run_id"
            visible = conn.execute(
                f"SELECT DISTINCT {key} FROM {table} WHERE {key} IN (?,?)", (before, after)
            ).fetchall()
            assert {row[0] for row in visible} == {after}
    with pytest.raises(AccountingError) as exc:
        receipt("before-archive")
    assert exc.value.status == 409
    DutyRoleService(c.db).revoke(c.actor, c.book, grant["id"], reason="撤销最后一名档案员")
    with c.db.transaction(actor=c.reviewer) as conn:
        assert not conn.execute(
            "SELECT accounting.kernel_receipt_content_allowed(?)", (c.book,)
        ).fetchone()[0]
        for table in ("kernel_runs", "kernel_steps", "kernel_events", "kernel_evidence_refs"):
            key = "id" if table == "kernel_runs" else "run_id"
            visible = conn.execute(
                f"SELECT DISTINCT {key} FROM {table} WHERE {key} IN (?,?)", (before, after)
            ).fetchall()
            assert {row[0] for row in visible} == {after}
    with pytest.raises(AccountingError):
        rt.get(c.reviewer, before)
    assert rt.get(c.reviewer, after)["state"] == "partial"


def test_split_receipt_access_and_company_write_guard(case):
    c = case
    rt, w = pair(c)
    a = peer(c, firm_role="reviewer", book_role="viewer")
    duties = DutyRoleService(c.db)
    duties.grant(c.actor, c.book, a.user_id, role="archive_manager", reason="档案岗位只读调查")
    assert rt.capabilities(a, c.company)[0]["goals"] == ["tplus_receipt"]
    for actor in [a, c.reviewer]:
        r = rt.start(
            actor,
            Start(book_id=c.book, period="2026-10", goal="tplus_receipt", idempotency_key="split"),
        )
        while w.run_once():
            pass
        assert rt.get(actor, r["id"])["state"] == "partial"
    with pytest.raises(AccountingError):
        rt.start(a, Start(book_id=c.book, period="2026-10", idempotency_key="no-review"))
    with c.db.transaction(actor=c.actor) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM pg_trigger WHERE tgrelid='accounting.kernel_runs'::regclass AND tgname='batch2_company_write_gate' AND tgenabled='O'"
            ).fetchone()[0]
            == 1
        )
    with pytest.raises(c.psycopg.errors.InsufficientPrivilege):
        with c.db.transaction(write=True, actor=c.reviewer) as conn:
            conn.execute("SELECT set_config('app.write_scope_company',?,true)", ("other-company",))
            conn.execute("UPDATE kernel_runs SET updated_ms=updated_ms WHERE id=?", (r["id"],))


def test_operational_duties_cannot_read_other_goals_or_other_peoples_runs(case):
    c = case
    rt, w = pair(c)
    users = []
    for role in ("accounting_operator", "funds_operator", "tax_operator"):
        current = peer(c, firm_role="operator", book_role="editor")
        DutyRoleService(c.db).grant(
            c.actor, c.book, current.user_id, role=role, reason="核查经办人员最小授权"
        )
        users.append(current)
    for actor in users[:2]:
        assert rt.capabilities(actor, c.company)[0]["goals"] == ["settlement"]
        with c.db.transaction(actor=actor) as conn:
            assert conn.execute(
                "SELECT accounting.kernel_goal_allowed(?,?)", (c.book, "settlement")
            ).fetchone()[0]
            assert not conn.execute(
                "SELECT accounting.kernel_goal_allowed(?,?)", (c.book, "tplus_receipt")
            ).fetchone()[0]
            assert not conn.execute(
                "SELECT accounting.kernel_goal_allowed(?,?)", (c.book, "delivery_blocker")
            ).fetchone()[0]
    assert not rt.capabilities(users[2], c.company)
    with c.db.transaction(actor=users[2]) as conn:
        assert not conn.execute(
            "SELECT accounting.kernel_goal_allowed(?,?)", (c.book, "settlement")
        ).fetchone()[0]
