"""One request, one immutable attempt and one existing company cost row."""

from dataclasses import dataclass
from uuid import uuid4
import json

from ..accounting.service import fingerprint
from ..jobs.restore_hold import permitted_epoch
from ..operations.meter import BudgetError


@dataclass(frozen=True)
class Ticket:
    id: str
    token: str
    epoch: str


def usage(db, conn, rid):
    if db.is_postgres:
        rows = conn.execute("SELECT * FROM accounting.kernel_usage(?)", (rid,))
    else:
        rows = conn.execute(
            "SELECT a.seq,a.step,c.state,CASE WHEN c.state='released' THEN 0 "
            "ELSE COALESCE(c.confirmed_micro,c.estimated_micro,c.reserved_micro) END AS amount,"
            "c.period,c.input_tokens,c.output_tokens FROM kernel_model_attempts a "
            "JOIN model_costs c ON c.kernel_attempt_id=a.id WHERE a.run_id=? ORDER BY a.seq",
            (rid,),
        )
    return [dict(row) for row in rows.fetchall()]


def project_cost_state(db, conn, views):
    """Refresh authorized views only. Never rewrite or requeue a stopped run."""
    pending = [v["id"] for v in views if v["state"] == "needs_reconciliation"]
    if not pending:
        return
    # One bounded lookup per history page. PG exposes only this actor's usage
    # via the restricted billing function, not direct access to company costs.
    source = (
        "CROSS JOIN LATERAL accounting.kernel_usage(r.id) c "
        if db.is_postgres
        else "JOIN kernel_model_attempts a ON a.run_id=r.id "
        "JOIN model_costs c ON c.kernel_attempt_id=a.id "
    )
    rows = conn.execute(
        "SELECT r.id FROM kernel_runs r "
        + source
        + "WHERE r.id IN ("
        + ",".join("?" for _ in pending)
        + ") GROUP BY r.id "
        "HAVING SUM(CASE WHEN c.state='reconciled' THEN 1 ELSE 0 END)>0 "
        "AND SUM(CASE WHEN c.state IN ('reconciled','estimated','released') THEN 0 ELSE 1 END)=0",
        tuple(pending),
    ).fetchall()
    reconciled = {r["id"] for r in rows}
    for view in views:
        if view["id"] in reconciled:
            view["state"] = "cost_reconciled"


class Attempts:
    def __init__(self, runtime, meter, model, cap_micro):
        self.rt = runtime
        self.meter = meter
        self.model = model
        self.cap = cap_micro

    def _check(self, conn, actor, job):
        epoch = permitted_epoch(self.rt.db, conn)
        if epoch is None or epoch != job["restore_epoch"]:
            raise BudgetError("authorization_changed")
        row = self.rt.row(conn, actor, job["id"])
        if (
            row["mode"] != "planner"
            or row["state"] != "running"
            or row["generation"] != job["generation"]
            or row["version"] != job["version"]
            or row["lease_until"] <= self.rt.clock()
        ):
            raise BudgetError("authorization_changed")
        # Marking a cost as sent and dispatching HTTP are separate boundaries.
        # The PG mark function cannot attest to the policy after it commits.
        if not conn.execute(
            "SELECT 1 FROM ai_company_settings WHERE firm_id=? AND company_id=? AND enabled=1",
            (actor.firm_id, row["company_id"]),
        ).fetchone():
            raise BudgetError("authorization_changed")
        return row, epoch

    def reserve(self, actor, job, request, policy_hash, input_bound, output_bound):
        if (
            not 0 < input_bound <= 12000
            or not 0 < output_bound <= 1200
            or not self.cap
            or self.cap <= 0
        ):
            raise BudgetError("policy_invalid")
        vendor = "openai_compatible"
        price = self.meter.pricing.for_kind("chat").snapshot(vendor, self.model)
        if not price["configured"]:
            raise BudgetError("pricing_missing")
        upper = (
            price["input_per_million_micro"] * input_bound
            + price["output_per_million_micro"] * output_bound
            + 999999
        ) // 1000000
        request_hash = fingerprint(request)
        with self.rt.db.transaction(
            write=True, actor=actor, company_id=job["company_id"], write_scope="company"
        ) as conn:
            r, epoch = self._check(conn, actor, job)
            ticket = Ticket(uuid4().hex, uuid4().hex, epoch)
            if self.rt.db.is_postgres:
                status = conn.execute(
                    "SELECT accounting.kernel_reserve(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        r["id"],
                        r["generation"],
                        ticket.id,
                        ticket.token,
                        vendor,
                        self.model,
                        json.dumps(price),
                        request_hash,
                        policy_hash,
                        input_bound,
                        output_bound,
                        self.cap,
                    ),
                ).fetchone()[0]
                if status != "reserved":
                    raise BudgetError(status)
            else:
                previous = usage(self.rt.db, conn, r["id"])
                used = conn.execute(
                    "SELECT COALESCE(SUM(input_bound),0),COALESCE(SUM(output_bound),0) "
                    "FROM kernel_model_attempts WHERE run_id=?",
                    (r["id"],),
                ).fetchone()
                if (
                    len(previous) >= 3
                    or any(t["state"] in {"sent", "reserved", "uncertain"} for t in previous)
                    or used[0] + input_bound > 12000
                    or used[1] + output_bound > 1200
                ):
                    raise BudgetError("quota_exhausted")
                conn.execute(
                    "INSERT INTO kernel_model_attempts(id,run_id,seq,firm_id,company_id,created_by,"
                    "generation,step,request_hash,policy_hash,input_bound,output_bound) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ticket.id,
                        r["id"],
                        len(previous) + 1,
                        actor.firm_id,
                        r["company_id"],
                        actor.user_id,
                        r["generation"],
                        r["reads"],
                        request_hash,
                        policy_hash,
                        input_bound,
                        output_bound,
                    ),
                )
                self.meter.reserve(
                    conn,
                    actor,
                    dict(
                        id=ticket.id,
                        kernel_attempt_id=ticket.id,
                        created_by=actor.user_id,
                        company_id=r["company_id"],
                        firm_id=actor.firm_id,
                        provider=vendor,
                        kind="chat",
                        model=self.model,
                    ),
                    ticket.token,
                )
                if sum(t["amount"] for t in usage(self.rt.db, conn, r["id"])) > self.cap:
                    raise BudgetError("quota_exhausted")
            # Reject inside the reservation transaction: a known worst-case quote
            # exceeding the company reservation must never reach the transport.
            if usage(self.rt.db, conn, r["id"])[-1]["amount"] < upper:
                raise BudgetError("policy_invalid")
        return ticket

    def mark(self, actor, job, ticket):
        with self.rt.db.transaction(
            write=True, actor=actor, company_id=job["company_id"], write_scope="company"
        ) as conn:
            row, epoch = self._check(conn, actor, job)
            if (
                epoch != ticket.epoch
                or not conn.execute(
                    "SELECT 1 FROM kernel_model_attempts WHERE run_id=? AND id=? AND generation=?",
                    (row["id"], ticket.id, job["generation"]),
                ).fetchone()
            ):
                raise BudgetError("authorization_changed")
            if self.rt.db.is_postgres:
                if not conn.execute(
                    "SELECT accounting.kernel_mark_sent(?,?)", (ticket.id, ticket.token)
                ).fetchone()[0]:
                    raise BudgetError("authorization_changed")
            else:
                self.meter.mark_sent(conn, actor, {"id": ticket.id}, ticket.token)

    def finish(self, actor, ticket, usage=None, *, unsent=False):
        # Accounting survives cancellation and permission revocation. No new call here.
        return self.meter.settle(
            actor,
            {"id": ticket.id},
            ticket.token,
            usage,
            safe_rejection=unsent,
            restore_epoch=ticket.epoch,
        )
