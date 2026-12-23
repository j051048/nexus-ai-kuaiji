"""Reviewed read-order hints. The two possible policies cannot add or remove a read."""

import json
import os
from typing import Literal
from uuid import uuid4
from pydantic import Field
from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from .contracts import Contract
from .verifier import assess

PAIR = ("review.pending", "voucher.status")


class Correction(Contract):
    prefer: Literal["review.pending", "voucher.status"]
    days: int = Field(ge=1, le=90, default=30)
    previous_id: str | None = Field(default=None, min_length=1, max_length=64)
    acknowledged: Literal[True]


class Decision(Contract):
    operation: Literal["approve", "revoke", "rollback"]
    revision: int = Field(ge=1)


def enabled():
    return os.getenv("ACCOUNTING_KERNEL_MEMORY") == "1"


def require_enabled(rt, book):
    rt.check(book)
    if not enabled():
        raise AccountingError("经验建议未开放", 404)


def compare(scope, items, prefer):
    if (
        len(items) != 4
        or [i.tool for i in items[:2]] != ["delivery.status", "close.blockers"]
        or set(items[1].next_candidates) != set(PAIR)
        or {i.tool for i in items[2:]} != set(PAIR)
    ):
        raise AccountingError("本次运行没有可比较的独立读取", 409)
    ordered = items[:2] + sorted(items[2:], key=lambda i: i.tool != prefer)
    review = next(i for i in ordered if i.tool == "review.pending")
    zero = review.model_copy(update={"facts": dict(review.facts, pending=0)})
    negative = [zero if i is review else i for i in ordered]
    vectors = [
        ("original", items, "pending_review"),
        ("reordered", ordered, "pending_review"),
        ("missing_review", [i for i in ordered if i.tool != "review.pending"], "partial"),
        ("missing_vouchers", [i for i in ordered if i.tool != "voucher.status"], "partial"),
        ("zero_pending", negative, "needs_review"),
    ]
    checks = []
    for name, chain, expected in vectors:
        _, out = assess(scope, chain)
        checks.append(
            dict(case=name, order=[i.tool for i in chain], code=out["code"], expected=expected)
        )
    if any(c["code"] != c["expected"] for c in checks):
        raise AccountingError("对照或负样本未通过", 409)
    return checks


def _get(conn, book, key):
    row = conn.execute(
        "SELECT * FROM kernel_templates WHERE id=? AND book_id=?", (key, book)
    ).fetchone()
    if not row:
        raise AccountingError("模板不可见", 404)
    return row


def _entry(conn, tid, rev, actor, op, at):
    conn.execute(
        "INSERT INTO kernel_template_events(template_id,revision,actor_id,operation,at_ms) VALUES(?,?,?,?,?)",
        (tid, rev, actor.user_id, op, at),
    )


def _view(conn, row, at):
    prior = row["previous_id"]
    data = {
        k: row[k]
        for k in ("id", "version", "prefer", "revision", "state", "expires_ms", "previous_id")
    }
    data.update(
        expired=row["expires_ms"] <= at,
        condition="delivery_dual_blocker",
        required=list(PAIR),
        exit="verify_all",
        evaluation=json.loads(row["evaluation"]),
        history=[
            dict(r)
            for r in conn.execute(
                "SELECT revision,operation,at_ms FROM kernel_template_events WHERE template_id=? ORDER BY revision",
                (row["id"],),
            ).fetchall()
        ],
    )
    if prior:
        data["previous_version"] = _get(conn, row["book_id"], prior)["version"]
    return data


def propose(rt, actor, rid, body):
    from .store import observations, scope_of

    with rt.db.transaction(actor=actor) as conn:
        probe = rt.row(conn, actor, rid)
        company_id = probe["company_id"]
    with rt.db.transaction(
        actor=actor, write=True, company_id=company_id, write_scope="company"
    ) as conn:
        run = rt.row(conn, actor, rid)
        if run["company_id"] != company_id:
            raise AccountingError("调查归属已变化，请刷新后重试", 409)
        b = run["book_id"]
        require_enabled(rt, b)
        if run["goal"] != "delivery_blocker" or rt._view(conn, actor, run)["state"] != "completed":
            raise AccountingError("只能从当前有效的已核实交付调查提议", 409)
        checks = compare(scope_of(run), observations(conn, rid), body.prefer)
        existing = conn.execute(
            "SELECT * FROM kernel_templates WHERE origin=? AND prefer=?", (rid, body.prefer)
        ).fetchone()
        at = rt.clock()
        if existing:
            if (
                existing["previous_id"] != body.previous_id
                or existing["expires_ms"] - existing["created_ms"] != body.days * 86400000
            ):
                raise AccountingError("同一次修正已有不同提议", 409)
            return _view(conn, existing, at)
        if body.previous_id and _get(conn, b, body.previous_id)["state"] != "active":
            raise AccountingError("上一版本已变化", 409)
        version = conn.execute(
            "SELECT COALESCE(MAX(version),0)+1 FROM kernel_templates WHERE book_id=?", (b,)
        ).fetchone()[0]
        tid = uuid4().hex
        conn.execute(
            "INSERT INTO kernel_templates(id,firm_id,company_id,book_id,version,prefer,proposed_by,origin,evaluation,created_ms,expires_ms,previous_id,state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending')",
            (
                tid,
                actor.firm_id,
                run["company_id"],
                b,
                version,
                body.prefer,
                actor.user_id,
                rid,
                json.dumps(checks),
                at,
                at + body.days * 86400000,
                body.previous_id,
            ),
        )
        _entry(conn, tid, 1, actor, "propose", at)
        return _view(conn, _get(conn, b, tid), at)


def pin(conn, book, at):
    if not enabled():
        return None
    rows = conn.execute(
        "SELECT id,version,prefer,expires_ms FROM kernel_templates WHERE book_id=? AND state='active' AND expires_ms>? ORDER BY version DESC",
        (book, at),
    ).fetchall()
    if not rows:
        return None
    if len({r["prefer"] for r in rows}) != 1:
        return {"status": "conflict", "versions": [r["version"] for r in rows]}
    return {"status": "approved", **dict(rows[0])}


def preferred(row, items, at):
    if not enabled() or not row["template_pin"] or len(items) != 2:
        return None
    hint = json.loads(row["template_pin"])
    if (
        hint["status"] != "approved"
        or at >= hint["expires_ms"]
        or items[-1].tool != "close.blockers"
        or set(items[-1].next_candidates) != set(PAIR)
    ):
        return None
    return hint["prefer"] if hint["prefer"] in PAIR else None


def catalog(rt, actor, b):
    require_enabled(rt, b)
    with rt.db.transaction(actor=actor) as conn:
        AccessControl().book(conn, actor, b, "review")
        rows = conn.execute(
            "SELECT * FROM kernel_templates WHERE book_id=? AND firm_id=? ORDER BY version DESC LIMIT 50",
            (b, actor.firm_id),
        ).fetchall()
        at = rt.clock()
        return {"selection": pin(conn, b, at), "items": [_view(conn, r, at) for r in rows]}


def decide(rt, actor, b, tid, body):
    require_enabled(rt, b)
    with rt.db.transaction(actor=actor) as conn:
        company_id = AccessControl().book(conn, actor, b, "review")["company_id"]
    with rt.db.transaction(
        actor=actor, write=True, company_id=company_id, write_scope="company"
    ) as conn:
        acl = AccessControl()
        book = acl.book(conn, actor, b, "review")
        if book["company_id"] != company_id:
            raise AccountingError("账套归属已变化，请刷新后重试", 409)
        acl.company(conn, actor, book["company_id"], manage=True)
        acl.require_manager(conn, actor)
        row = _get(conn, b, tid)
        at = rt.clock()

        def transition(r, state, op):
            if state == "active" and (r["expires_ms"] <= at or r["proposed_by"] == actor.user_id):
                raise AccountingError("模板已过期或不能批准本人提议", 403)
            updated = conn.execute(
                "UPDATE kernel_templates SET state=?,revision=revision+1,approved_by=? WHERE id=? AND revision=? AND state=?",
                (
                    state,
                    actor.user_id if op == "approve" else r["approved_by"],
                    r["id"],
                    r["revision"],
                    r["state"],
                ),
            )
            if updated.rowcount != 1:
                raise AccountingError("审核版本已变化", 409)
            _entry(conn, r["id"], r["revision"] + 1, actor, op, at)

        op = body.operation
        if row["revision"] != body.revision or row["state"] == "revoked":
            raise AccountingError("模板版本或状态已变化", 409)
        if op == "approve" and row["state"] == "pending":
            if row["previous_id"]:
                prev = _get(conn, b, row["previous_id"])
                if prev["state"] != "active":
                    raise AccountingError("前置版本不再生效", 409)
                transition(prev, "superseded", "replace")
            transition(row, "active", op)
        elif op == "revoke":
            transition(row, "revoked", op)
        elif op == "rollback" and row["state"] == "active" and row["previous_id"]:
            prev = _get(conn, b, row["previous_id"])
            if prev["state"] != "superseded":
                raise AccountingError("上一版本已撤销或变更", 409)
            transition(row, "revoked", op)
            transition(prev, "active", "restore")
        else:
            raise AccountingError("不允许此操作", 409)
        return _view(conn, _get(conn, b, tid), at)
