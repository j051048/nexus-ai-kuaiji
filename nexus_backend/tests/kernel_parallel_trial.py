"""K7 capacity experiment. This worker is excluded from application entry points."""

import time
from typing import Literal
from app.accounting.domain import AccountingError
from app.accounting.time_budget import remaining
from app.assistant.parallel_reads import ReadPair
from app.agent_runtime.contracts import Contract, Scope
from app.agent_runtime.memory import PAIR
from app.agent_runtime.store import scope_of
from app.agent_runtime import notices, readers
from app.agent_runtime.worker import KernelWorker

_POOL = ReadPair()


class TrialWorker(KernelWorker):
    def __init__(self, runtime, *, parallelism):
        super().__init__(runtime)
        self.parallelism = parallelism

    def pair_enabled(self):
        return self.parallelism() == 2 and self.rt.planner is None

    def _needs_branches(self, row, items, tool):
        return self.pair_enabled() and bool(plan(row, items, tool))

    def _read_batch(self, actor, job, row, items, tool, start):
        children = plan(row, items, tool) if self.pair_enabled() else ()
        if children:
            result = collect(self, actor, job, row, children, start)
            if result is not None:
                return result
        return super()._read_batch(actor, job, row, items, tool, start)


class Branch(Contract):
    scope: Scope
    tool: Literal["review.pending", "voucher.status"]
    depth: Literal[1] = 1
    reads: Literal[1] = 1


def plan(row, items, first):
    if (
        row["goal"] != "delivery_blocker"
        or row["mode"] != "rules"
        or row["reads"] != 2
        or first not in PAIR
        or [i.tool for i in items] != ["delivery.status", "close.blockers"]
        or any(i.status != "ok" or i.coverage != "complete" or i.missing for i in items)
        or len(items[1].next_candidates) != 2
        or set(items[1].next_candidates) != set(PAIR)
    ):
        return ()
    return tuple(
        Branch(scope=scope_of(row), tool=n) for n in sorted(PAIR, key=lambda n: n != first)
    )


def collect(worker, actor, job, row, children, start):
    # Wall time is charged once to the parent. Each leaf has exactly one read.
    deadline = min(
        start + (45000 - row["active_ms"]) / 1000,
        time.monotonic()
        + min(
            (row["lease_until"] - worker.clock()) / 1000,
            remaining() or 5,
            *(readers.TOOLS[b.tool].timeout_seconds for b in children),
        ),
    )

    def leaf(branch):
        begin = time.monotonic()
        with worker.db.transaction(actor=actor) as conn:
            current = worker.rt.row(conn, actor, job["id"])
            if (
                not worker._live(current, job)
                or branch.scope != scope_of(current)
                or not notices.current(conn, actor, current)
            ):
                raise AccountingError("父调查已变化", 409)
            if not worker.pair_enabled():
                return None
            item = readers.read(worker.db, conn, actor, branch.scope, branch.tool)
            if item.next_candidates or item.tool != branch.tool:
                raise AccountingError("子任务不能继续派生", 409)
            return item, max(1, int((time.monotonic() - begin) * 1000))

    result = _POOL.run(leaf, children, deadline)
    if result is None:
        return None
    if None in result or not worker.pair_enabled():
        return [], [], None

    def guard():
        if not worker.pair_enabled():
            return "queued"
        return "partial" if time.monotonic() >= deadline else None

    return [i for i, _ in result], [ms for _, ms in result], guard
