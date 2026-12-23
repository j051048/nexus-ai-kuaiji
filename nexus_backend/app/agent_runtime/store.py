"""Durable control records. Actor transactions always check current book permissions."""

from __future__ import annotations

import json
import os
import time
from uuid import uuid4
from urllib.parse import urlencode
from pydantic import Field

from ..accounting.domain import AccountingError
from ..accounting.access import AccessControl
from ..accounting.service import fingerprint
from ..jobs.restore_hold import permitted_epoch
from .contracts import Contract, Observation, Scope
from .readers import verify
from .scope import bind, permitted_goals
from .attempts import project_cost_state, usage
from .verifier import assess
from . import cases, memory, notices, availability
from .case_verifier import assess_case

ACTIVE = {"queued", "running", "verifying", "waiting_input"}
EXPIRE_MS = 86400000
POLICY = "delivery-1"


class Start(Contract):
    book_id: str = Field(min_length=1, max_length=128)
    period: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    goal: cases.Goal = cases.DELIVERY
    selection: cases.Selection | None = None
    idempotency_key: str = Field(min_length=1, max_length=100)
    parent_run_id: str | None = Field(default=None, min_length=1, max_length=64)


class Command(Contract):
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=100)
    reason: str | None = Field(default=None, min_length=3, max_length=150)
    package_id: str | None = Field(default=None, min_length=1, max_length=128)


def clock_ms():
    return time.time_ns() // 1000000


def allowed_books():
    if os.getenv("ACCOUNTING_KERNEL_ENABLED") != "1":
        return set()
    return {v.strip() for v in os.getenv("ACCOUNTING_KERNEL_BOOKS", "").split(",") if v.strip()}


def scope_of(row):
    return Scope(**{key: row[key] for key in Scope.model_fields})


def event(conn, rid, version, state, code, at, key=None, digest=None):
    conn.execute(
        "INSERT INTO kernel_events(run_id,seq,state,code,at_ms,command_key,command_hash) "
        "VALUES(?,?,?,?,?,?,?)",
        (rid, version, state, code, at, key, digest),
    )


def observations(conn, rid):
    return [
        Observation.model_validate_json(r[0])
        for r in conn.execute(
            "SELECT observation FROM kernel_steps WHERE run_id=? ORDER BY seq", (rid,)
        ).fetchall()
    ]


def policy(goal):
    return POLICY if goal == cases.DELIVERY else goal + "-1"


def evaluate(row, items, state):
    if row["goal"] == cases.DELIVERY:
        return assess(scope_of(row), items, stop=state)
    return assess_case(scope_of(row), row["goal"], items, stop=state)


def recheck(db, conn, actor, row, item):
    if row["goal"] == cases.DELIVERY:
        return verify(db, conn, actor, scope_of(row), item)
    if cases.observe(db, conn, actor, scope_of(row), row, item.facts.get("selected")) != item:
        raise AccountingError("调查来源已更新", 409)


class Runtime:
    def __init__(
        self,
        db,
        *,
        enabled=allowed_books,
        clock=clock_ms,
        planner=None,
        goals=cases.scenarios,
        require_worker=False,
    ):
        self.goals = goals
        self.require_worker = require_worker
        self.planner = planner
        self.db, self.enabled, self.clock = db, enabled, clock

    def check(self, book_id, goal=cases.DELIVERY):
        if book_id not in self.enabled() or goal not in self.goals():
            raise AccountingError("此账套未开放调查", 404)

    def row(self, conn, actor, rid):
        row = conn.execute(
            "SELECT * FROM kernel_runs WHERE id=? AND firm_id=? AND actor_id=?",
            (rid, actor.firm_id, actor.user_id),
        ).fetchone()
        if not row or row["state"] == "revoked":
            raise AccountingError("调查不可见", 404)
        self.check(row["book_id"], row["goal"])
        if row["notice_id"]:
            AccessControl().book(conn, actor, row["book_id"], "edit")
        cases.check_access(self.db, conn, actor, scope_of(row), row["goal"])
        return row

    def start(self, actor, body: Start, *, notice=None):
        self.check(body.book_id, body.goal)
        with self.db.transaction(actor=actor) as conn:
            company_id = AccessControl().book(conn, actor, body.book_id)["company_id"]
        with self.db.transaction(
            actor=actor, write=True, company_id=company_id, write_scope="company"
        ) as conn:
            if permitted_epoch(self.db, conn) is None:
                raise AccountingError("恢复隔离期间禁止发起调查", 409)
            scope = bind(conn, actor, body.book_id, body.period, body.goal)
            if scope.company_id != company_id:
                raise AccountingError("账套归属已变化，请刷新后重试", 409)
            cases.check_access(self.db, conn, actor, scope, body.goal)
            selection = body.selection or cases.Selection()
            if notice and (
                not notices.enabled()
                or notices.snapshot(conn, actor, body.book_id, notice[0]) != notice[1]
            ):
                raise AccountingError("提醒已变化", 409)
            digest = fingerprint(
                body.model_dump(exclude={"selection"} if body.selection is None else set())
            )
            if notice:
                digest = fingerprint([digest, notice])
            prior = conn.execute(
                "SELECT * FROM kernel_runs WHERE actor_id=? AND firm_id=? AND company_id=? AND book_id=? AND request_key=?",
                (
                    scope.actor_id,
                    scope.firm_id,
                    scope.company_id,
                    body.book_id,
                    body.idempotency_key,
                ),
            ).fetchone()
            if prior:
                if prior["request_hash"] != digest:
                    raise AccountingError("同一请求键对应不同调查", 409)
                return self._view(conn, actor, self.row(conn, actor, prior["id"]))
            cases.validate_selection(conn, scope, body.goal, selection)
            if self.require_worker and not availability.ready(
                self.db, conn, body.book_id, body.goal, self.clock()
            ):
                raise AccountingError(
                    "此账套的后台核查服务未就绪，未提交任务。请稍后重试或联系管理员。", 503
                )
            if body.parent_run_id:
                parent = self.row(conn, actor, body.parent_run_id)
                if parent["goal"] != body.goal:
                    raise AccountingError("原调查目标与本次不一致", 409)
                if (
                    scope == scope_of(parent)
                    and parent["state"] == "waiting_input"
                    and self._view(conn, actor, parent)["state"] == "stale"
                ):
                    at = self.clock()
                    if (
                        conn.execute(
                            "UPDATE kernel_runs SET state='stale',version=version+1,updated_ms=? WHERE id=? AND version=? AND state='waiting_input'",
                            (at, parent["id"], parent["version"]),
                        ).rowcount
                        != 1
                    ):
                        raise AccountingError("调查状态已变化，请刷新", 409)
                    event(conn, parent["id"], parent["version"] + 1, "stale", "stale", at)
                    parent = self.row(conn, actor, parent["id"])
                if scope != scope_of(parent) or parent["state"] in ACTIVE:
                    raise AccountingError("原调查仍在运行或范围已变化", 409)
            rid, at = uuid4().hex, self.clock()
            pin = memory.pin(conn, body.book_id, at) if body.goal == cases.DELIVERY else None
            inserted = conn.execute(
                "INSERT INTO kernel_runs(id,actor_id,firm_id,company_id,book_id,period,"
                "scope_version,request_key,request_hash,goal,mode,policy_version,parent_run_id,"
                "state,created_ms,updated_ms,selectors,template_pin,notice_id,notice_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?,?) "
                "ON CONFLICT(actor_id,firm_id,company_id,book_id,request_key) DO NOTHING",
                (
                    rid,
                    actor.user_id,
                    actor.firm_id,
                    scope.company_id,
                    body.book_id,
                    body.period,
                    scope.scope_version,
                    body.idempotency_key,
                    digest,
                    body.goal,
                    "planner"
                    if body.goal == cases.DELIVERY
                    and not notice
                    and not pin
                    and self.planner
                    and self.planner.available(scope)
                    else "rules",
                    policy(body.goal),
                    body.parent_run_id,
                    at,
                    at,
                    selection.model_dump_json(exclude_none=True),
                    json.dumps(pin) if pin else None,
                    notice[0] if notice else None,
                    notice[1] if notice else None,
                ),
            )
            if inserted.rowcount != 1:
                # A prior request can become invisible after a duty change.
                raise AccountingError("调查授权或请求状态已变化，请刷新后重新发起", 409)
            if body.parent_run_id:
                conn.execute(
                    "INSERT INTO kernel_links(run_id,kind,target_id) VALUES(?,'parent',?)",
                    (rid, body.parent_run_id),
                )
            event(conn, rid, 1, "queued", "created", at)
            return self._view(conn, actor, self.row(conn, actor, rid))

    def _view(self, conn, actor, row):
        book = AccessControl().book(conn, actor, row["book_id"])
        result = {
            k: row[k]
            for k in (
                "id",
                "book_id",
                "company_id",
                "period",
                "state",
                "mode",
                "version",
                "reads",
                "active_ms",
                "created_ms",
                "updated_ms",
                "parent_run_id",
                "policy_version",
            )
        }
        result.update(
            template=json.loads(row["template_pin"]) if row["template_pin"] else None,
            inspection=bool(row["notice_id"]),
            queue_timeout=availability.queue_expired(row, self.clock()),
            finding=None,
            packages=[],
            package_versions={},
            choice_labels={},
            goal=row["goal"],
            handoff=False,
            book_name=book["name"],
            company_name=book["company_name"],
        )
        project_cost_state(self.db, conn, [result])
        if row["state"] in {"completed", "partial", "needs_review", "waiting_input"}:
            if not notices.current(conn, actor, row):
                result["state"] = "stale"
                return result
            items = observations(conn, row["id"])
            try:
                for item in items:
                    recheck(self.db, conn, actor, row, item)
            except AccountingError as e:
                if e.status not in {409, 404}:
                    raise
                result["state"] = "stale"
                return result
            if row["state"] == "waiting_input" and row["goal"] != cases.DELIVERY:
                facts = items[-1].facts
                result["packages"] = facts["candidates"]
                result["choice_labels"] = dict(
                    zip(facts["candidates"], facts["labels"], strict=True)
                )
            elif row["state"] == "waiting_input":
                result["packages"] = items[-1].facts["packages"]
                result["package_versions"] = {
                    r["id"]: r["version"]
                    for r in conn.execute(
                        "SELECT id,version FROM monthly_delivery_packages WHERE book_id=? AND period=? AND firm_id=? AND company_id=? ORDER BY version DESC LIMIT 10",
                        (row["book_id"], row["period"], actor.firm_id, row["company_id"]),
                    ).fetchall()
                    if r["id"] in result["packages"]
                }
            if row["result_json"]:
                saved = json.loads(row["result_json"])
                stop = {"handoff": "needs_review", "limit": "partial"}.get(saved.get("reason"))
                state, derived = evaluate(row, items, stop)
                if (
                    state != row["state"]
                    or saved != derived
                    or row["policy_version"] != policy(row["goal"])
                ):
                    result.update(state="stale", packages=[], package_versions={})
                    return result
                result["finding"] = derived
                result["handoff"] = os.getenv("ACCOUNTING_KERNEL_HANDOFF") == "1" and state in {
                    "completed",
                    "partial",
                    "needs_review",
                }
        return result

    def capabilities(self, actor, company_id, book_id=None):
        allowed = self.enabled()
        if not allowed or (book_id and book_id not in allowed):
            return []
        result = []
        with self.db.transaction(actor=actor) as conn:
            for key in [book_id] if book_id else sorted(allowed):
                try:
                    if not conn.execute(
                        "SELECT 1 FROM books WHERE id=? AND company_id=? AND firm_id=?",
                        (key, company_id, actor.firm_id),
                    ).fetchone():
                        continue
                    book = AccessControl().book(conn, actor, key)
                    goals = self.goals() & permitted_goals(conn, actor, book)
                    if "tplus_receipt" in goals and cases.receipt_restriction(conn, book):
                        goals.discard("tplus_receipt")
                except AccountingError as e:
                    if e.status not in {403, 404}:
                        raise
                    continue
                if goals and book["company_id"] == company_id:
                    result.append(
                        {
                            "company_id": company_id,
                            "book_id": key,
                            "goals": sorted(goals),
                            "book_name": book["name"],
                            "company_name": book["company_name"],
                            "period": book["period"],
                        }
                    )
        return result

    def options(self, actor, book_id, period, *, role=None, query="", offset=0):
        requested_role = role
        self.check(book_id)
        result = {}
        with self.db.transaction(actor=actor) as conn:
            s = bind(conn, actor, book_id, period, goal=None)
            for goal in sorted(self.goals() & cases.NAMES.keys()):
                try:
                    # Receipt summaries carry their own projection-specific scope.
                    target = (
                        bind(conn, actor, book_id, period, goal) if goal == "tplus_receipt" else s
                    )
                    cases.check_access(self.db, conn, actor, target, goal)
                except AccountingError as e:
                    if e.status not in {403, 404}:
                        raise
                    continue
                for role in ("business", "bank") if goal == "settlement" else (goal,):
                    if requested_role and requested_role != role:
                        continue
                    options = cases.candidates(conn, target, role, query=query, offset=offset)
                    result[role] = {
                        "items": [
                            dict(id=k, label=v) for k, v in list(options.items())[: cases.LIMIT]
                        ],
                        "more": len(options) > cases.LIMIT,
                    }
        return {
            "book_id": book_id,
            "period": period,
            "company_id": s.company_id,
            "options": result,
            "handoff": os.getenv("ACCOUNTING_KERNEL_HANDOFF") == "1",
        }

    def handoff(self, actor, rid, version):
        # Return only a same-site, scoped page. The original services own previews,
        # confirmation, expiry and idempotency. Never forward actions or approval.
        with self.db.transaction(actor=actor) as conn:
            row = self.row(conn, actor, rid)
            view = self._view(conn, actor, row)
            if row["version"] != version or not view["handoff"]:
                raise AccountingError("来源已变化或跳转未开放，请重新核查", 409)
            target = {
                "settlement": "settlement",
                "delivery_blocker": "delivery",
                "tplus_report": "documents",
                "tplus_receipt": "documents",
            }[row["goal"]]
            params = dict(book=row["book_id"], company=row["company_id"], period=row["period"])
            # Only forward identifiers from the revalidated observations. Never
            # select the first/newest document if this investigation had a target.
            finding = view["finding"]
            items = observations(conn, rid)
            fragment = ""
            if target == "documents":
                params["ledger_tab"] = "tplus"
                params["tplus_tab"] = "receipts" if row["goal"] == "tplus_receipt" else "recon"
                facts = items[-1].facts if items else {}
                if facts.get("batch") and facts.get("version"):
                    params.update(tplus_id=facts["batch"], tplus_version=str(facts["version"]))
            elif target == "settlement" and items:
                for ref in items[-1].evidence_refs:
                    if ref.object_type in {"settlement", "bank"}:
                        params[ref.object_type + "_source"] = ref.object_id
            elif finding["code"] == "pending_review":
                target = "review"
            elif finding["code"] in {"blocked", "unchecked"} or (
                finding["code"] == "no_package" and finding.get("close_state") != "published"
            ):
                target = "formal-books"
                params["desk"] = "reports"
                fragment = "#formal-close"
            elif finding["code"] in {"signed", "unsigned"} and items:
                params["package"] = items[-1].facts["selected"]
            return {"path": "/workspace/" + target + "?" + urlencode(params) + fragment}

    def replay(self, actor, rid):
        # Deliberately skip _view and all source readers. Snapshots are not current advice.
        with self.db.transaction(actor=actor) as conn:
            row = self.row(conn, actor, rid)
            steps = [
                dict(r)
                for r in conn.execute(
                    "SELECT seq,tool,version,duration_ms FROM kernel_steps WHERE run_id=? ORDER BY seq",
                    (rid,),
                ).fetchall()
            ]
            refs = [
                dict(
                    seq=r["seq"],
                    tool=r["object_type"],
                    **({"object_id": r["object_id"]} if row["goal"] != cases.DELIVERY else {}),
                    version=r["version"],
                    fields=json.loads(r["fields_json"]),
                )
                for r in conn.execute(
                    "SELECT * FROM kernel_evidence_refs WHERE run_id=? ORDER BY seq", (rid,)
                ).fetchall()
            ]
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT seq,state,code,at_ms FROM kernel_events WHERE run_id=? ORDER BY seq",
                    (rid,),
                ).fetchall()
            ]
            return dict(
                id=rid,
                book_id=row["book_id"],
                period=row["period"],
                state=row["state"],
                policy=row["policy_version"],
                template=json.loads(row["template_pin"]) if row["template_pin"] else None,
                inspection=bool(row["notice_id"]),
                active_ms=row["active_ms"],
                version=row["version"],
                events=history,
                steps=steps,
                references=refs,
                attempts=usage(self.db, conn, rid),
                reason=history[-1]["code"]
                if history and history[-1]["state"] == row["state"]
                else row["state"],
            )

    def get(self, actor, rid):
        with self.db.transaction(actor=actor) as conn:
            return self._view(conn, actor, self.row(conn, actor, rid))

    def recent(self, actor, book_id=None, *, company_id=None, offset=0, limit=20):
        books = sorted(self.enabled() & {book_id} if book_id is not None else self.enabled())
        if not books:
            return []
        with self.db.transaction(actor=actor) as conn:
            rows = conn.execute(
                "SELECT * FROM kernel_runs WHERE actor_id=? AND firm_id=? AND book_id IN ("
                + ",".join("?" for _ in books)
                + ") AND state<>'revoked' "
                + ("AND company_id=? " if company_id else "")
                + "ORDER BY created_ms DESC,id LIMIT ? OFFSET ?",
                (
                    actor.user_id,
                    actor.firm_id,
                    *books,
                    *([company_id] if company_id else []),
                    limit,
                    offset,
                ),
            ).fetchall()
            result = []
            for row in rows:
                try:
                    self.check(row["book_id"], row["goal"])
                    if row["notice_id"]:
                        AccessControl().book(conn, actor, row["book_id"], "edit")
                    cases.check_access(self.db, conn, actor, scope_of(row), row["goal"])
                    book = AccessControl().book(conn, actor, row["book_id"])
                except AccountingError:
                    continue
                result.append(
                    {
                        "company_name": book["company_name"],
                        "book_name": book["name"],
                        "goal": row["goal"],
                        **{
                            k: row[k]
                            for k in (
                                "id",
                                "company_id",
                                "book_id",
                                "period",
                                "state",
                                "created_ms",
                                "version",
                            )
                        },
                    }
                )
            project_cost_state(self.db, conn, result)
            return result

    def events(self, actor, rid, after):
        with self.db.transaction(actor=actor) as conn:
            row = self.row(conn, actor, rid)
            if after < 0 or after > row["version"]:
                raise AccountingError("无效进度位置", 409)
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT seq,state,code,at_ms FROM kernel_events "
                    "WHERE run_id=? AND seq>? ORDER BY seq LIMIT 50",
                    (rid, after),
                ).fetchall()
            ]

    def command(self, actor, rid, op, body: Command):
        if op not in {"input", "cancel", "takeover"}:
            raise AccountingError("不支持的调查命令", 422)
        if (op == "input") != bool(body.package_id) or (
            op == "takeover" and len((body.reason or "").strip()) < 3
        ):
            raise AccountingError("请选择交付批次或填写接管理由", 422)
        with self.db.transaction(actor=actor) as conn:
            company_id = self.row(conn, actor, rid)["company_id"]
        with self.db.transaction(
            actor=actor, write=True, company_id=company_id, write_scope="company"
        ) as conn:
            if permitted_epoch(self.db, conn) is None:
                raise AccountingError("恢复隔离期间禁止修改调查", 409)
            row = self.row(conn, actor, rid)
            if row["company_id"] != company_id:
                raise AccountingError("调查归属已变化，请刷新后重试", 409)
            digest = fingerprint([op, body.model_dump()])
            prior = conn.execute(
                "SELECT command_hash FROM kernel_events WHERE run_id=? AND command_key=?",
                (rid, body.idempotency_key),
            ).fetchone()
            if prior:
                if prior[0] != digest:
                    raise AccountingError("命令键已用于其他操作", 409)
                return self._view(conn, actor, row)
            if row["state"] not in ACTIVE or row["version"] != body.expected_version:
                raise AccountingError("调查状态已变化，请刷新", 409)
            at = self.clock()
            state = {"cancel": "cancelled", "takeover": "taken_over", "input": "queued"}[op]
            if op == "input":
                if row["state"] != "waiting_input":
                    raise AccountingError("当前无需补充资料", 409)
                view = self._view(conn, actor, row)
                if view["state"] == "stale" or at - row["updated_ms"] >= EXPIRE_MS:
                    state = "stale"
                elif body.package_id not in view["packages"]:
                    raise AccountingError("所选批次不可见", 404)
            updated = conn.execute(
                "UPDATE kernel_runs SET state=?,version=version+1,input_id=?,updated_ms=?,lease_until=0 "
                "WHERE id=? AND version=? AND generation=?",
                (state, body.package_id, at, rid, row["version"], row["generation"]),
            )
            if updated.rowcount != 1:
                raise AccountingError("调查已被接管或推进", 409)
            # Only predefined reasons are safe to retain in replay.
            code = (
                {
                    "来源有误": "source_issue",
                    "需要线下核对": "offline_review",
                    "客户已反馈": "client_feedback",
                }.get(body.reason, op)
                if op == "takeover"
                else op
            )
            event(conn, rid, row["version"] + 1, state, code, at, body.idempotency_key, digest)
            return self._view(conn, actor, self.row(conn, actor, rid))
