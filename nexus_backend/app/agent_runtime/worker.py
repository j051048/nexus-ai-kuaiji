"""One atomic batch per lease. Dispatcher credentials cannot read business results."""

from contextlib import ExitStack, contextmanager
import json
import time
from ..accounting.domain import Actor, AccountingError
from ..jobs.restore_hold import permitted_epoch
from .readers import read
from .planner import choices
from .attempts import usage
from . import cases, memory, notices, availability
from .store import Runtime, event, observations, scope_of, EXPIRE_MS, policy, evaluate, recheck

LEASE_MS = 15000


@contextmanager
def dispatch(db):
    conn = db.connect()
    try:
        if db.is_postgres:
            conn.begin(write=True, role="accounting_worker")
        else:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def choose(items, selection):
    if not items:
        return "delivery.status"
    last = items[-1]
    if "delivery_batch" in last.missing:
        return "delivery.status" if selection else None
    seen = {i.tool for i in items}
    return next((n for item in items for n in item.next_candidates if n not in seen), None)


class KernelWorker:
    def __init__(self, runtime: Runtime):
        self.rt = runtime
        self.db = runtime.db
        self.clock = runtime.clock
        self.last_company = ""
        self._admission = None
        self.current = None
        self._signal = None
        self._next_signal = 0

    def pulse(self, conn, books, goals, at):
        signature = (tuple(books), tuple(goals))
        if self._signal == signature and at < self._next_signal:
            return
        keys = (availability.scope_key(book, goal) for book in books for goal in goals)
        availability.publish(conn, keys, at)
        self._signal = signature
        self._next_signal = at + availability.PULSE_MS

    def pair_enabled(self):
        # The service entry point remains serial. Only the isolated experiment
        # supplies a bounded pair reader.
        return False

    def spare_reader(self):
        if not self.pair_enabled() or self.rt.planner is not None:
            return None
        reader = KernelWorker(self.rt)
        reader._admission = self.pair_enabled
        return reader

    def _needs_branches(self, row, items, tool):
        return False

    def _read_batch(self, actor, job, row, items, tool, start):
        """Production executes one authorized read per claim."""
        with self.db.transaction(actor=actor) as conn:
            fresh = self.rt.row(conn, actor, job["id"])
            return self._read_authorized(conn, actor, job, fresh, tool)

    def _read_authorized(self, conn, actor, job, row, tool):
        if not self._live(row, job):
            return None
        scope, selection = scope_of(row), row["input_id"]
        args = {"package_id": selection} if tool == "delivery.status" else {}
        item = (
            cases.observe(self.db, conn, actor, scope, row, selection)
            if row["goal"] != cases.DELIVERY
            else read(self.db, conn, actor, scope, tool, args)
        )
        return [item], [], None

    def _lock_run(self, conn, run_id):
        if self.db.is_postgres:
            conn.execute("SELECT accounting.kernel_lock_run(?)", (run_id,))

    def claim(self):
        if self._admission and (not self._admission() or self.rt.planner is not None):
            return None
        books = sorted(self.rt.enabled())
        goals = sorted(self.rt.goals())
        if not books or not goals:
            return None
        at = self.clock()
        with ExitStack() as claim:
            conn = claim.enter_context(dispatch(self.db))
            epoch = permitted_epoch(self.db, conn)
            if epoch is None:
                return None
            # The spare slot never claims a paired read, recovery or planner
            # step. Its independent lease still goes through the ordinary CAS.
            restriction = ""
            if self._admission:
                restriction = " AND (state='verifying' OR (state='queued' AND version<=2)) "
                if not self.db.is_postgres:
                    restriction += " AND mode='rules' AND (state='verifying' OR reads<2) "
            else:
                self.pulse(conn, books, goals, at)
            row = conn.execute(
                "SELECT id,actor_id,firm_id,company_id,book_id,generation,version,state,updated_ms,heartbeat,lease_until "
                "FROM kernel_runs WHERE book_id IN (" + ",".join("?" for _ in books) + ") "
                "AND goal IN ("
                + ",".join("?" for _ in goals)
                + ") AND ((state IN ('queued','running','verifying') AND lease_until<=?) "
                "OR (state='waiting_input' AND updated_ms<=?)) "
                + restriction
                + (
                    "ORDER BY CASE WHEN company_id<? THEN 0 ELSE 1 END,company_id DESC,updated_ms,id DESC LIMIT 1"
                    if self._admission
                    else "ORDER BY CASE WHEN company_id>? THEN 0 ELSE 1 END,company_id,updated_ms,id LIMIT 1"
                ),
                (*books, *goals, at, at - EXPIRE_MS, self.last_company),
            ).fetchone()
            if not row:
                return None
            self.last_company = row["company_id"]
            if self._admission and self.db.is_postgres:
                # Dispatch can see lease metadata only. Check the private mode
                # in the actor's transaction, releasing each connection first.
                claim.close()
                actor = Actor(row["actor_id"], row["firm_id"])
                with self.db.transaction(actor=actor) as source:
                    eligible = source.execute(
                        "SELECT 1 FROM kernel_runs WHERE id=? AND actor_id=? AND firm_id=? "
                        "AND version=? AND mode='rules' AND (state='verifying' OR reads<2)",
                        (row["id"], actor.user_id, actor.firm_id, row["version"]),
                    ).fetchone()
                if not eligible or not self._admission() or self.rt.planner is not None:
                    return None
                conn = claim.enter_context(dispatch(self.db))
                if permitted_epoch(self.db, conn) != epoch:
                    return None
            # Take the company lock before the row lock, just like API writes.
            # A competing claim or heartbeat must not be overwritten after waiting.
            self._lock_run(conn, row["id"])
            at = self.clock()
            cur = conn.execute(
                "UPDATE kernel_runs SET state='running',generation=generation+1,heartbeat=?,lease_until=? "
                "WHERE id=? AND generation=? AND version=? AND state=? AND lease_until=?",
                (
                    at,
                    at + LEASE_MS,
                    row["id"],
                    row["generation"],
                    row["version"],
                    row["state"],
                    row["lease_until"],
                ),
            )
            if cur.rowcount != 1:
                return None
            return {**dict(row), "generation": row["generation"] + 1, "restore_epoch": epoch}

    def heartbeat(self, job):
        with dispatch(self.db) as conn:
            if permitted_epoch(self.db, conn) != job["restore_epoch"]:
                return False
            self._lock_run(conn, job["id"])
            at = self.clock()
            return (
                conn.execute(
                    "UPDATE kernel_runs SET heartbeat=?,lease_until=? WHERE id=? "
                    "AND generation=? AND version=? AND lease_until>? AND state='running'",
                    (at, at + LEASE_MS, job["id"], job["generation"], job["version"], at),
                ).rowcount
                == 1
            )

    def _stop(self, job, state, code=None):
        with dispatch(self.db) as conn:
            if permitted_epoch(self.db, conn) != job["restore_epoch"]:
                return
            self._lock_run(conn, job["id"])
            at = self.clock()
            changed = conn.execute(
                "UPDATE kernel_runs SET state=?,version=version+1,lease_until=0,updated_ms=? "
                "WHERE id=? AND version=? AND generation=? AND state='running' AND lease_until>?",
                (state, at, job["id"], job["version"], job["generation"], at),
            )
            if changed.rowcount == 1:
                conn.execute(
                    "INSERT INTO kernel_events(run_id,seq,state,code,at_ms) VALUES(?,?,?,?,?)",
                    (job["id"], job["version"] + 1, state, code or state, at),
                )

    def _live(self, row, job):
        return (
            row["state"] == "running"
            and row["version"] == job["version"]
            and row["generation"] == job["generation"]
            and row["lease_until"] > self.clock()
        )

    def execute(self, job):
        actor = Actor(job["actor_id"], job["firm_id"])
        start = time.monotonic()
        try:
            with ExitStack() as snapshot:
                conn = snapshot.enter_context(self.db.transaction(actor=actor))
                if permitted_epoch(self.db, conn) != job["restore_epoch"]:
                    return False
                row = self.rt.row(conn, actor, job["id"])
                if not self._live(row, job):
                    return False
                items = observations(conn, row["id"])
                scope = scope_of(row)
                selection = row["input_id"]
                tool = memory.preferred(row, items, self.clock()) or choose(items, selection)
                current_notice = notices.current(conn, actor, row)
                additional = row["goal"] != cases.DELIVERY
                if additional:
                    tool = (
                        cases.NAMES[row["goal"]]
                        if not items or ("source_choice" in items[-1].missing and selection)
                        else None
                    )
                batch, durations, guard = [], [], None
                mode = row["mode"] == "planner"
                prior = usage(self.db, conn, job["id"]) if mode else []
                options = choices(items) if mode and not selection else []
                # Local deterministic reads can share the authorized snapshot. Release
                # before a planner, concurrent readers, dispatch or any write.
                local = not mode and not self._needs_branches(row, items, tool)
                if not local:
                    snapshot.close()
                if any(c["state"] in {"reserved", "sent", "uncertain"} for c in prior):
                    state = "needs_reconciliation"
                elif availability.queue_expired(job, self.clock()):
                    snapshot.close()
                    self._stop(job, "failed", "queue_timeout")
                    return False
                elif (
                    not current_notice
                    or job["state"] == "waiting_input"
                    or row["policy_version"] != policy(row["goal"])
                ):
                    state = "stale"
                elif row["active_ms"] >= 45000 or (tool and row["reads"] >= 6):
                    state = "partial"
                else:
                    decision = "rules"
                    if options and self.rt.planner:
                        decision = self.rt.planner.select(
                            self.rt,
                            job,
                            actor,
                            row,
                            items,
                            options,
                            start + min(10, (45000 - row["active_ms"]) / 1000),
                        )
                    if decision == "unknown":
                        state = "needs_reconciliation"
                    elif decision == "handoff":
                        state = "needs_review"
                    elif decision == "ask" or (
                        not selection and items and "delivery_batch" in items[-1].missing
                    ):
                        state = "waiting_input"
                    elif not tool:
                        state = "completed"  # provisional until deterministic verification below
                    else:
                        # A premature finish can never skip an outstanding read.
                        if decision not in {"rules", "finish"}:
                            if decision not in {c[1] for c in options if c[0] == "read"}:
                                raise AccountingError("非法候选", 409)
                            tool = decision
                        result = (
                            self._read_authorized(conn, actor, job, row, tool)
                            if local
                            else self._read_batch(actor, job, row, items, tool, start)
                        )
                        if result is None:
                            return False
                        batch, durations, guard = result
                        if any(
                            "delivery_batch" in item.missing or "source_choice" in item.missing
                            for item in batch
                        ):
                            state = "queued" if mode else "waiting_input"
                        else:
                            state = "queued" if choose(items + batch, selection) else "verifying"
            if mode and self.rt.planner:
                self.rt.planner.checkpoint("publishing")
            if not self.heartbeat(job):
                return False
            with self.db.transaction(
                write=True, actor=actor, company_id=scope.company_id, write_scope="company"
            ) as conn:
                if permitted_epoch(self.db, conn) != job["restore_epoch"]:
                    return False
                row = self.rt.row(conn, actor, job["id"])
                if not self._live(row, job):
                    return False
                if not notices.current(conn, actor, row):
                    state, batch = "stale", []
                if state != "stale":
                    try:
                        for previous in items + batch:
                            recheck(self.db, conn, actor, row, previous)
                    except AccountingError as exc:
                        if exc.status not in {404, 409}:
                            raise
                        state, batch = "stale", []
                elapsed = max(1, int((time.monotonic() - start) * 1000))
                if row["active_ms"] + elapsed > 45000 and state not in {
                    "stale",
                    "needs_reconciliation",
                }:
                    state, batch = "partial", []
                if guard is not None and batch:
                    stop = guard()
                    if stop:
                        state, batch = stop, []
                return self._commit(conn, row, batch, state, elapsed, durations)
        except AccountingError as e:
            self._stop(job, "revoked" if e.status in {403, 404} else "stale")
        except TimeoutError:
            self._stop(job, "failed", "timeout")
        except Exception:
            self._stop(job, "failed")
            raise
        return False

    def _commit(self, conn, row, batch, state, elapsed, durations):
        at = self.clock()
        rid = row["id"]
        version = row["version"] + max(1, len(batch))
        finding = None
        if state in {"completed", "partial", "needs_review", "waiting_input"}:
            chain = observations(conn, rid) + batch
            state, finding = evaluate(row, chain, state)
        ok = conn.execute(
            "UPDATE kernel_runs SET state=?,version=?,updated_ms=?,active_ms=active_ms+?,"
            "lease_until=0,reads=reads+?,result_json=? WHERE id=? AND state='running' AND version=? AND generation=? AND lease_until>?",
            (
                state,
                version,
                at,
                elapsed,
                len(batch),
                json.dumps(finding, ensure_ascii=False) if finding else None,
                rid,
                row["version"],
                row["generation"],
                at,
            ),
        )
        if ok.rowcount != 1:
            return False
        for index, item in enumerate(batch, 1):
            seq = row["reads"] + index
            conn.execute(
                "INSERT INTO kernel_steps(run_id,seq,generation,tool,version,duration_ms,observation)"
                " VALUES(?,?,?,?,?,?,?)",
                (
                    rid,
                    seq,
                    row["generation"],
                    item.tool,
                    item.version,
                    durations[index - 1] if durations else elapsed,
                    item.model_dump_json(),
                ),
            )
            for ref in item.evidence_refs:
                conn.execute(
                    "INSERT INTO kernel_evidence_refs(run_id,seq,object_type,object_id,version,fields_json)"
                    " VALUES(?,?,?,?,?,?)",
                    (rid, seq, ref.object_type, ref.object_id, ref.version, json.dumps(ref.fields)),
                )
            event(
                conn,
                rid,
                row["version"] + index,
                state if index == len(batch) else "queued",
                item.tool,
                at,
            )
        if not batch:
            event(conn, rid, version, state, finding["reason"] if finding else state, at)
        return True

    def run_once(self):
        job = self.claim()
        if not job:
            return None
        self.current = job["id"]
        try:
            self.execute(job)
            return job["id"]
        finally:
            self.current = None

    def inflight_count(self):
        return int(self.current is not None)
