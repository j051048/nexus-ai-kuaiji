"""F1/F2 agent orchestrator service.

The orchestrator only routes tasks to existing deterministic engines and
records findings, previews, human confirmations and receipts. No model is
called, no amount/tax/balance is computed here, and no task automatically
approves, posts, writes off or resends a failed write action.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import ValidationError

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.queries import page_bounds
from ..accounting.service import now
from ..analytics.service import AnalyticsService
from ..automation.models import (
    BankMatchRequest,
    DocumentClassificationRequest,
    SuggestionConfirm,
    SuggestionReject,
)
from ..automation.service import AutomationService, _NullIntelligence
from ..b04_close.service import CloseService
from ..agent_runtime.contracts import Effect, ToolSpec
from ..agent_runtime.registry import register
from ..exception_pool.service import ExceptionPoolService
from ..tax_policy.qa import TaxPolicyQaService
from . import investigation as business_investigation
from . import tools as tool_registry
from .baseline import synthetic_baseline_report
from .model_gateway import ModelGateway
from .models import (
    ACTION_KINDS,
    ACTION_STATUSES,
    FINDING_STATUSES,
    REVIEW_DECISIONS,
    TASK_INPUT_MODEL,
    TASK_STATUSES,
    TASK_TYPES,
    ActionConfirm,
    ActionPreview,
    AgentRunCreate,
    FindingReviewRequest,
    RunTakeoverRequest,
)

ACTION_TTL_SECONDS = 1800
AUTOMATION_TASKS = ("document_classification", "template_matching", "bank_match")

EXPENSE_LABELS = {
    "duplicate": "重复",
    "unreimbursed": "未报销",
    "unbooked": "未入账",
    "amount_mismatch": "金额不一致",
    "invoice_missing": "缺少发票",
    "ambiguous": "歧义待确认",
}
CLOSE_LABELS = {
    "unposted_periodic": "期末草稿未记账",
    "unapproved_drafts": "未复核草稿",
    "unposted_manual": "待审手工凭证",
    "fee_variance_pending": "规费差异待查",
    "subledger_control": "辅助核算控制不平",
    "bank_reconciliation": "银行对账未通过",
    "trial_balance": "试算不平衡",
    "report_checks": "报表勾稽未通过",
}


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _sha256(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _parse_dt(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class _InvestigationPermissionRevoked(Exception):
    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


class AgentOrchestratorService:
    def __init__(
        self,
        db,
        *,
        automation=None,
        analytics=None,
        close=None,
        tax_qa=None,
        exception_pool=None,
        model_gateway=None,
    ):
        self.db = db
        self.access = AccessControl()
        self.automation = automation or AutomationService(db)
        self.analytics = analytics or AnalyticsService(db)
        self.close = close or CloseService(db)
        self.tax_qa = tax_qa or TaxPolicyQaService(db)
        self.pool = exception_pool or ExceptionPoolService(db, intelligence=_NullIntelligence())
        self.model_gateway = model_gateway or ModelGateway()
        # Optional test/ops seam invoked at each investigation guard point.
        self._investigation_hook = None
        self._legacy = self._legacy_registry()

    def _cost_summary(self):
        usage = self.model_gateway.usage()
        return {
            "model_calls": usage["calls"],
            "model_tokens": usage["tokens"],
            "model_cost_micros": usage["cost_micros"],
            "currency": self.model_gateway.budget.currency,
            "budget": self.model_gateway.budget.as_dict(),
            "within_budget": self.model_gateway.within_budget(),
            "facts_only": True,
        }

    # ------------------------------------------------------------- primitives
    def _audit(self, conn, actor, book, action, object_id, details):
        conn.execute(
            "INSERT INTO audit_events(firm_id,book_id,company_id,user_id,action,object_id,"
            "details,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                book["id"],
                book["company_id"],
                actor.user_id,
                action,
                object_id,
                _json(details),
                now(),
            ),
        )

    def _event(
        self,
        conn,
        actor,
        book,
        event_type,
        *,
        run_id=None,
        finding_id=None,
        action_id=None,
        note="",
        payload=None,
    ):
        if run_id is None and finding_id:
            link = conn.execute(
                "SELECT run_id FROM agent_run_findings WHERE finding_id=? "
                "ORDER BY created_at DESC, run_id DESC LIMIT 1",
                (finding_id,),
            ).fetchone()
            if link is not None:
                run_id = link["run_id"]
        conn.execute(
            "INSERT INTO agent_events(id,firm_id,company_id,book_id,run_id,finding_id,"
            "action_id,event_type,actor_id,note,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "age_" + uuid4().hex[:24],
                book["firm_id"],
                book["company_id"],
                book["id"],
                run_id,
                finding_id,
                action_id,
                event_type,
                actor.user_id,
                note[:500],
                _json(payload or {}),
                now(),
            ),
        )

    def _step(self, conn, actor, book, run_id, sequence, tool_name, action, status, detail):
        conn.execute(
            "INSERT INTO agent_run_steps(id,firm_id,company_id,book_id,run_id,sequence,"
            "tool_name,action,status,detail_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                "agt_" + uuid4().hex[:24],
                book["firm_id"],
                book["company_id"],
                book["id"],
                run_id,
                sequence,
                tool_name[:80],
                action,
                status,
                _json(detail or {}),
                now(),
            ),
        )

    def _book_for_review(self, conn, actor, book_id):
        try:
            return self.access.book(conn, actor, book_id, "edit")
        except AccountingError as error:
            if error.status not in (403, 404):
                raise
            try:
                return self.access.book(conn, actor, book_id, "review")
            except AccountingError:
                raise error from None

    def _run_permissions(self, conn, actor, book_id, status):
        try:
            self.access.book(conn, actor, book_id, "edit")
            can_edit = True
        except AccountingError:
            can_edit = False
        return {
            "can_takeover": bool(can_edit and status != "taken_over"),
            "can_confirm": bool(can_edit),
        }

    def _latest_finding_run_status(self, conn, finding_id):
        row = conn.execute(
            "SELECT r.status AS status FROM agent_run_findings rf "
            "JOIN agent_runs r ON r.id=rf.run_id WHERE rf.finding_id=? "
            "ORDER BY rf.created_at DESC, r.created_at DESC, r.id DESC LIMIT 1",
            (finding_id,),
        ).fetchone()
        return row["status"] if row is not None else None

    # ---------------------------------------------------------------- views
    def _run_view(self, conn, row):
        by_status = {
            item["status"]: item["total"]
            for item in conn.execute(
                "SELECT f.status AS status, COUNT(*) AS total FROM agent_run_findings rf "
                "JOIN agent_findings f ON f.id=rf.finding_id WHERE rf.run_id=? "
                "GROUP BY f.status",
                (row["id"],),
            ).fetchall()
        }
        total_findings = sum(by_status.values())
        taken_over_by_name = None
        if row["taken_over_by"]:
            user_row = conn.execute(
                "SELECT name FROM users WHERE id=?", (row["taken_over_by"],)
            ).fetchone()
            if user_row is not None:
                taken_over_by_name = user_row["name"]
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "task_type": row["task_type"],
            "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
            "status": row["status"],
            "status_label": TASK_STATUSES.get(row["status"], row["status"]),
            "level": row["level"],
            "idempotency_key": row["idempotency_key"],
            "request_hash": row["request_hash"],
            "request": json.loads(row["request_json"]) if row["request_json"] else {},
            "summary": json.loads(row["summary_json"]) if row["summary_json"] else {},
            "degraded_reason": row["degraded_reason"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "finished_at": row["finished_at"],
            "taken_over_by": row["taken_over_by"],
            "taken_over_by_name": taken_over_by_name,
            "taken_over_at": row["taken_over_at"],
            "takeover_reason": row["takeover_reason"],
            "findings_count": total_findings,
            "findings_by_status": by_status,
            "model_used": False,
            "deterministic": True,
            "human_gate": True,
            "writes_performed": 0,
        }

    def _step_view(self, row):
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "sequence": row["sequence"],
            "tool_name": row["tool_name"],
            "action": row["action"],
            "status": row["status"],
            "detail": json.loads(row["detail_json"]) if row["detail_json"] else {},
            "created_at": row["created_at"],
        }

    def _finding_view(self, row):
        payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
        evidence = json.loads(row["evidence_json"]) if row["evidence_json"] else {}
        result = json.loads(row["result_json"]) if row["result_json"] else None
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "task_type": row["task_type"],
            "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
            "dedup_key": row["dedup_key"],
            "status": row["status"],
            "status_label": FINDING_STATUSES.get(row["status"], row["status"]),
            "confidence": row["confidence"],
            "confidence_band": row["confidence_band"],
            "rule_id": row["rule_id"],
            "title": row["title"],
            "summary": row["summary"],
            "source_type": row["source_type"],
            "source_ref": row["source_ref"],
            "payload": payload,
            "evidence": evidence,
            "action_kind": row["action_kind"],
            "action_kind_label": ACTION_KINDS.get(row["action_kind"], "")
            if row["action_kind"]
            else "",
            "requires_confirmation": bool(row["requires_confirmation"]),
            "automation_suggestion_id": row["automation_suggestion_id"],
            "exception_item_id": row["exception_item_id"],
            "result": result,
            "error": row["error"],
            "version": row["version"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_decision": row["review_decision"],
            "review_note": row["review_note"],
            "correction": json.loads(row["correction_json"]) if row["correction_json"] else None,
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_by": row["updated_by"],
            "updated_at": row["updated_at"],
            "model_used": False,
            "human_gate": row["status"] == "suggested" and bool(row["action_kind"]),
        }

    def _action_view(self, row):
        now_dt = _parse_dt(now())
        expires_dt = _parse_dt(row["expires_at"])
        expired = bool(
            row["status"] == "expired"
            or (row["status"] == "prepared" and expires_dt and now_dt and now_dt > expires_dt)
        )
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "finding_id": row["finding_id"],
            "task_type": row["task_type"],
            "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
            "action_kind": row["action_kind"],
            "action_kind_label": ACTION_KINDS.get(row["action_kind"], row["action_kind"]),
            "status": "expired" if expired and row["status"] == "prepared" else row["status"],
            "status_label": ACTION_STATUSES.get(
                "expired" if expired and row["status"] == "prepared" else row["status"],
                row["status"],
            ),
            "fingerprint": row["fingerprint"],
            "preview": json.loads(row["preview_json"]) if row["preview_json"] else {},
            "expected_suggestion_version": row["expected_suggestion_version"],
            "expected_finding_version": row["expected_finding_version"],
            "expires_at": row["expires_at"],
            "expired": bool(expired),
            "idempotency_key": row["idempotency_key"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error"],
            "version": row["version"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"],
            "confirmable": row["status"] == "prepared" and not expired,
        }

    def _receipt_view(self, row):
        return {
            "id": row["id"],
            "action_id": row["action_id"],
            "finding_id": row["finding_id"],
            "idempotency_key": row["idempotency_key"],
            "actor_id": row["actor_id"],
            "status": row["status"],
            "result": (
                json.loads(row["result_json"])
                if row["status"] != "failed" and row["result_json"]
                else None
            ),
            "error": row["error"],
            "created_at": row["created_at"],
        }

    def _review_view(self, row):
        return {
            "id": row["id"],
            "finding_id": row["finding_id"],
            "decision": row["decision"],
            "decision_label": REVIEW_DECISIONS.get(row["decision"], row["decision"]),
            "note": row["note"],
            "correction": json.loads(row["correction_json"]) if row["correction_json"] else None,
            "reviewer_id": row["reviewer_id"],
            "created_at": row["created_at"],
        }

    # ---------------------------------------------------------- policy/tools
    def list_tools(self):
        return {
            "tools": tool_registry.list_tools(),
            "principles": list(tool_registry.PRINCIPLES),
            "task_types": dict(TASK_TYPES),
            "model_used": False,
            "model_gateway": self.model_gateway.status(),
            "cost": self._cost_summary(),
            "auto_execution": False,
            "human_gate": True,
            "generated_at": now(),
        }

    def _policy_snapshot(self, actor, book_id):
        settings = None
        try:
            settings = self.automation.settings(actor, book_id)
        except Exception:  # noqa: BLE001 - policy lookup must not mask run results
            settings = None
        document_level = "L2"
        if settings:
            document_level = settings.get("effective_levels", {}).get(
                "document_classification", "L2"
            )
        return {
            "book_id": book_id,
            "default_level": "L2",
            "l3_enabled": bool(settings.get("l3_enabled")) if settings else False,
            "l3_whitelist": list(settings.get("l3_whitelist", [])) if settings else [],
            "effective_levels": {
                "document_classification": document_level,
                "template_matching": document_level,
                "bank_match": "L2",
                "expense_reconciliation": "L2",
                "close_attribution": "L2",
                "tax_policy_qa": "L2",
            },
            "human_gate": True,
            "model_used": False,
            "model_gateway": self.model_gateway.status(),
            "auto_retry": False,
            "allowed_write_actions": ["create_draft", "accept_match"],
            "forbidden_auto_actions": [
                "document_submit",
                "document_approve",
                "voucher_post",
                "bank_write_off",
                "payment_approve",
                "auto_retry_confirm",
            ],
        }

    # ------------------------------------------------------------- run entry
    def _parse_input(self, task_type, raw):
        if not isinstance(raw, dict):
            raise AccountingError("任务 input 必须为 JSON 对象", 422)
        if "book_id" in raw or "idempotency_key" in raw:
            raise AccountingError(
                "任务 input 中不要包含 book_id 或 idempotency_key；请使用顶层字段", 422
            )
        model = TASK_INPUT_MODEL[task_type]
        try:
            return model.model_validate(raw)
        except ValidationError as error:
            errors = error.errors()
            first = errors[0] if errors else {}
            loc = ".".join(str(part) for part in first.get("loc", ())) or "input"
            message = str(first.get("msg", "格式不正确"))
            raise AccountingError(f"任务输入校验失败（{loc}）：{message}", 422) from None

    def run(self, actor, payload: AgentRunCreate):
        task_type = payload.task_type
        parsed = self._parse_input(task_type, payload.input)
        request_data = parsed.model_dump()
        investigation_input = getattr(parsed, "investigation", None)
        if investigation_input is not None:
            if (
                task_type not in business_investigation.TASK_KINDS
                or investigation_input.kind not in business_investigation.TASK_KINDS[task_type]
            ):
                raise AccountingError("调查类型与任务类型不匹配", 422)
            capability = "edit" if investigation_input.kind == "bank_unmatched" else "read"
        else:
            capability = "edit" if tool_registry.requires_edit(task_type) else "read"
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, capability)
        company_id = book["company_id"]
        request_hash = _sha256(
            {"book_id": payload.book_id, "task_type": task_type, "input": request_data}
        )
        run_key = payload.idempotency_key
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, capability)
            if run_key:
                existing = conn.execute(
                    "SELECT * FROM agent_runs WHERE firm_id=? AND company_id=? AND "
                    "book_id=? AND task_type=? AND idempotency_key=?",
                    (
                        book["firm_id"],
                        book["company_id"],
                        payload.book_id,
                        task_type,
                        run_key,
                    ),
                ).fetchone()
                if existing is not None:
                    if existing["request_hash"] != request_hash:
                        raise AccountingError(
                            "同一幂等键已用于不同的 Agent 任务请求，请更换幂等键", 409
                        )
                    if existing["status"] == "running":
                        raise AccountingError(
                            "该任务仍在执行中，结果未知，不会自动重发；请稍后查询运行记录",
                            409,
                        )
                    if existing["status"] == "failed":
                        raise AccountingError(
                            "该任务上次执行失败，不会自动重发；请更换幂等键重新发起或人工接管",
                            409,
                        )
                    stored = json.loads(existing["result_json"]) if existing["result_json"] else {}
                    if not stored:
                        raise AccountingError("该任务已结束但结果不可回放，请查看运行记录", 409)
                    response = dict(stored)
                    response["idempotent_replay"] = True
                    response["permissions"] = self._run_permissions(
                        conn, actor, payload.book_id, existing["status"]
                    )
                    return response
            at = now()
            if run_key:
                run_id = (
                    "agr_"
                    + hashlib.sha256(
                        f"agent|{payload.book_id}|{task_type}|{run_key}".encode("utf-8")
                    ).hexdigest()[:24]
                )
            else:
                run_id = "agr_" + uuid4().hex[:24]
            conn.execute(
                "INSERT INTO agent_runs(id,firm_id,company_id,book_id,task_type,"
                "idempotency_key,request_hash,request_json,status,level,summary_json,"
                "result_json,degraded_reason,taken_over_by,taken_over_at,takeover_reason,"
                "created_by,created_at,finished_at) "
                "VALUES(?,?,?,?,?,?,?,?,'running','L2','{}','','',NULL,NULL,'',?,?,NULL)",
                (
                    run_id,
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                    task_type,
                    run_key,
                    request_hash,
                    _json({"task_type": task_type, "input": request_data}),
                    actor.user_id,
                    at,
                ),
            )
            self._step(
                conn,
                actor,
                book,
                run_id,
                1,
                task_type,
                "route_tool",
                "ok",
                {
                    "task_type": task_type,
                    "tool": task_type,
                    "requires_capability": capability,
                    "model_used": False,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "run_planned",
                run_id=run_id,
                note=f"受理 Agent 任务：{TASK_TYPES[task_type]}",
                payload={
                    "task_type": task_type,
                    "tool": task_type,
                    "input_keys": sorted(
                        key for key, value in request_data.items() if value is not None
                    ),
                    "model_used": False,
                },
            )
        # The tool runs in its own engine transactions; this transaction only
        # reserves the idempotency key, so an interrupted run is never resent.
        try:
            outcome = self._execute(actor, book, task_type, parsed, run_id)
        except business_investigation.InvestigationLeaseLost:
            outcome = None
        except AccountingError as error:
            outcome = self._degraded_outcome(task_type, str(error.detail))
        except Exception as error:  # noqa: BLE001
            outcome = self._degraded_outcome(
                task_type,
                f"执行工具时发生内部错误：{type(error).__name__}：{str(error)[:300]}",
            )
        policy = self._policy_snapshot(actor, payload.book_id)
        lease_lost = outcome is None
        if outcome is None:
            outcome = self._degraded_outcome(
                task_type, "任务租约已失效，迟到结果已丢弃，不写入任何发现"
            )
        response = self._finalize_run_work(
            actor,
            payload,
            task_type,
            capability,
            company_id,
            policy,
            outcome,
            run_id,
            investigation_input,
            lease_lost=lease_lost,
        )
        if isinstance(response, dict) and isinstance(response.get("run"), dict):
            with self.db.transaction(actor=actor) as conn:
                response["permissions"] = self._run_permissions(
                    conn, actor, payload.book_id, response["run"].get("status")
                )
        return response

    def _finalize_run_work(
        self,
        actor,
        payload,
        task_type,
        capability,
        company_id,
        policy,
        outcome,
        run_id,
        investigation_input,
        *,
        lease_lost=False,
    ):
        try:
            return self._finalize_run_tx(
                actor,
                payload,
                task_type,
                capability,
                company_id,
                policy,
                outcome,
                run_id,
                investigation_input,
                lease_lost=lease_lost,
            )
        except _InvestigationPermissionRevoked as revoked:
            return self._finalize_revoked_investigation(
                run_id, task_type, company_id, revoked.error
            )

    def _finalize_run_tx(
        self,
        actor,
        payload,
        task_type,
        capability,
        company_id,
        policy,
        outcome,
        run_id,
        investigation_input,
        *,
        lease_lost=False,
    ):
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            try:
                book = self.access.book(conn, actor, payload.book_id, capability)
            except AccountingError as error:
                if investigation_input is not None:
                    raise _InvestigationPermissionRevoked(error) from error
                raise
            current = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            if (
                investigation_input is not None
                and current is not None
                and current["status"] != "running"
            ):
                detail = self._run_detail(conn, book, current, actor=actor)
                detail["late_worker_discarded"] = True
                detail["idempotent_replay"] = False
                return detail
            at = now()
            status = outcome["status"]
            degraded_reason = str(outcome.get("degraded_reason") or "")[:1000]
            claim = conn.execute(
                "UPDATE agent_runs SET status=?, degraded_reason=?, finished_at=? "
                "WHERE id=? AND status='running'",
                (status, degraded_reason, at, run_id),
            )
            if claim.rowcount != 1:
                fresh = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
                detail = self._run_detail(conn, book, fresh, actor=actor)
                detail["late_worker_discarded"] = True
                detail["idempotent_replay"] = False
                return detail
            sequence = 2
            for step in outcome["steps"]:
                self._step(
                    conn,
                    actor,
                    book,
                    run_id,
                    sequence,
                    step["tool_name"],
                    "invoke_tool",
                    step["status"],
                    step["detail"],
                )
                sequence += 1
            stats = {"created": 0, "reused": 0, "escalated": 0}
            findings_views = []
            for spec in outcome["findings"]:
                row = self._store_finding(conn, actor, book, run_id, spec, at, stats)
                findings_views.append(self._finding_view(row))
            summary = {
                **outcome["summary"],
                "findings_created": stats["created"],
                "findings_reused": stats["reused"],
                "exceptions_escalated": stats["escalated"],
                "findings_total": len(findings_views),
                "model_used": False,
            }
            conn.execute(
                "UPDATE agent_runs SET summary_json=?, degraded_reason=?, finished_at=? "
                "WHERE id=? AND status=?",
                (_json(summary), degraded_reason, at, run_id, status),
            )
            run_row = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            run_view = self._run_view(conn, run_row)
            steps_view = [
                self._step_view(row)
                for row in conn.execute(
                    "SELECT * FROM agent_run_steps WHERE run_id=? ORDER BY sequence",
                    (run_id,),
                ).fetchall()
            ]
            response = {
                "run": run_view,
                "findings": findings_views,
                "steps": steps_view,
                "summary": summary,
                "policy": policy,
                "idempotent_replay": False,
                "permissions": self._run_permissions(conn, actor, payload.book_id, status),
            }
            conn.execute(
                "UPDATE agent_runs SET result_json=? WHERE id=?",
                (_json(response), run_id),
            )
            event_type = "tool_degraded" if status == "degraded" else "tool_invoked"
            self._event(
                conn,
                actor,
                book,
                event_type,
                run_id=run_id,
                note=f"调用确定性工具：{TASK_TYPES[task_type]}（{status}）",
                payload={
                    "tool": task_type,
                    "status": status,
                    "findings": len(findings_views),
                    "model_used": False,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "run_completed",
                run_id=run_id,
                note=f"任务结束：{TASK_TYPES[task_type]}（{TASK_STATUSES[status]}）",
                payload={"status": status, "summary": summary},
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.task.run",
                run_id,
                {
                    "task_type": task_type,
                    "status": status,
                    "summary": summary,
                    "degraded_reason": degraded_reason,
                    "findings": len(findings_views),
                    "model_used": False,
                },
            )
            return response

    def _finalize_revoked_investigation(self, run_id, task_type, company_id, error):
        at = now()
        detail = getattr(error, "detail", str(error))
        reason = f"调查过程中权限已撤销，未写入发现或写动作：{detail}"[:1000]
        with self.db.transaction(write=False, system=True) as pre_conn:
            pre = pre_conn.execute(
                "SELECT firm_id FROM agent_runs WHERE id=?", (run_id,)
            ).fetchone()
        if pre is None:
            raise error
        with self.db.transaction(
            write=True,
            system=True,
            firm_id=pre["firm_id"],
            company_id=company_id,
            write_scope="company",
        ) as conn:
            row = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise error
            if row["status"] == "running":
                summary = {
                    "tool": task_type,
                    "status": "degraded",
                    "degraded_reason": reason,
                    "permission_revoked": True,
                    "read_only": True,
                    "auto_retry": False,
                    "auto_execution": False,
                    "model_used": False,
                    "findings_created": 0,
                    "findings_reused": 0,
                    "exceptions_escalated": 0,
                    "findings_total": 0,
                }
                conn.execute(
                    "UPDATE agent_runs SET status='degraded', summary_json=?, "
                    "degraded_reason=?, finished_at=? WHERE id=? AND status='running'",
                    (_json(summary), reason, at, run_id),
                )
                fresh = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
                steps_view = [
                    self._step_view(item)
                    for item in conn.execute(
                        "SELECT * FROM agent_run_steps WHERE run_id=? ORDER BY sequence",
                        (run_id,),
                    ).fetchall()
                ]
                response = {
                    "run": self._run_view(conn, fresh),
                    "findings": [],
                    "steps": steps_view,
                    "summary": summary,
                    "policy": None,
                    "idempotent_replay": False,
                    "permission_revoked": True,
                }
                conn.execute(
                    "UPDATE agent_runs SET result_json=? WHERE id=?",
                    (_json(response), run_id),
                )
                return response
            if row["status"] == "taken_over":
                return {
                    "run": self._run_view(conn, row),
                    "findings": [],
                    "steps": [],
                    "summary": json.loads(row["summary_json"]) if row["summary_json"] else {},
                    "result": None,
                    "policy": None,
                    "idempotent_replay": False,
                    "permission_revoked": True,
                    "late_worker_discarded": True,
                }
            return {
                "run": self._run_view(conn, row),
                "findings": [],
                "steps": [],
                "summary": json.loads(row["summary_json"]) if row["summary_json"] else {},
                "result": None,
                "policy": None,
                "idempotent_replay": False,
                "permission_revoked": True,
            }

    # ----------------------------------------------------------- task router
    def _legacy_registry(self):
        handlers = {
            "document_classification": self._document_task,
            "template_matching": self._document_task,
            "bank_match": self._bank_task,
            "expense_reconciliation": lambda a, b, t, p, r: self._run_expense(a, b, p),
            "close_attribution": lambda a, b, t, p, r: self._run_close(a, b, p),
            "tax_policy_qa": lambda a, b, t, p, r: self._run_tax_qa(a, b, p),
        }
        return register(
            [
                ToolSpec(
                    tool["name"],
                    tool["requires_capability"],
                    Effect.LEGACY,
                    handlers.get(tool["name"]),
                    TASK_INPUT_MODEL[tool["name"]],
                    dict,
                    scenario="legacy",
                )
                for tool in tool_registry.TOOLS
            ],
            Effect.LEGACY,
            TASK_TYPES,
        )

    def _execute(self, actor, book, task_type, parsed, run_id):
        spec = self._legacy.get(task_type)
        if not spec:
            raise AccountingError("不支持的 Agent 任务类型", 422)
        if getattr(parsed, "investigation", None) is not None:
            return business_investigation.investigate(self, actor, book, task_type, parsed, run_id)
        return spec.handler(actor, book, task_type, parsed, run_id)

    def _document_task(self, actor, book, task_type, parsed, run_id):
        request = DocumentClassificationRequest(
            book_id=book["id"], idempotency_key=f"agent:{run_id}", **parsed.model_dump()
        )
        return self._outcome_from_automation(
            task_type, self.automation.run_document_classification(actor, request)
        )

    def _bank_task(self, actor, book, task_type, parsed, run_id):
        request = BankMatchRequest(book_id=book["id"], idempotency_key=f"agent:{run_id}")
        return self._outcome_from_automation(
            task_type, self.automation.run_bank_match(actor, request)
        )

    def _degraded_outcome(self, task_type, reason):
        reason = str(reason)[:1000]
        digest = hashlib.sha256(reason.encode("utf-8")).hexdigest()[:16]
        return {
            "status": "degraded",
            "degraded_reason": reason,
            "summary": {
                "tool": task_type,
                "status": "degraded",
                "degraded_reason": reason,
                "read_only": False,
                "auto_retry": False,
                "tool_degraded": True,
            },
            "steps": [
                {
                    "tool_name": task_type,
                    "status": "degraded",
                    "detail": {"tool": task_type, "error": reason, "auto_retry": False},
                }
            ],
            "findings": [
                {
                    "dedup_key": f"agent:degraded:{task_type}:{digest}"[:240],
                    "status": "manual_review",
                    "confidence": 0.0,
                    "confidence_band": "low",
                    "rule_id": "agent.degraded",
                    "title": f"任务执行降级：{TASK_TYPES[task_type]}转人工处理"[:200],
                    "summary": f"工具执行失败，未自动重试，已转人工处理：{reason}",
                    "source_type": "agent_degraded",
                    "source_ref": f"agent:{task_type}",
                    "payload": {
                        "tool": task_type,
                        "error": reason,
                        "retry_policy": "failed_no_resend",
                        "auto_retry": False,
                    },
                    "evidence": {
                        "rule_id": "agent.degraded",
                        "error": reason,
                        "degraded": True,
                        "auto_retry": False,
                        "links": [
                            {
                                "kind": "tool",
                                "id": task_type,
                                "label": "工具执行降级（转人工）",
                            }
                        ],
                    },
                    "action_kind": None,
                    "requires_confirmation": 0,
                    "automation_suggestion_id": None,
                    "result": None,
                    "error": reason,
                    "escalate": True,
                    "category": "source_missing",
                    "blocking": False,
                }
            ],
        }

    def _outcome_from_automation(self, task_type, result):
        run = result.get("run", {})
        suggestions = result.get("suggestions", []) or []
        status_map = {
            "suggested": "suggested",
            "manual_review": "manual_review",
            "confirmed": "confirmed",
            "confirm_failed": "action_failed",
            "rejected": "rejected",
        }
        findings = []
        for suggestion in suggestions:
            automation_status = suggestion.get("status", "manual_review")
            status = status_map.get(automation_status, "manual_review")
            action_kind = None
            if status == "suggested":
                action_kind = "accept_match" if task_type == "bank_match" else "create_draft"
            evidence = dict(suggestion.get("evidence") or {})
            evidence["automation_suggestion_id"] = suggestion["id"]
            evidence["automation_status"] = automation_status
            evidence["automation_status_label"] = suggestion.get("status_label", "")
            links = [
                {
                    "kind": "automation_suggestion",
                    "id": suggestion["id"],
                    "href": f"/api/automation/suggestions/{suggestion['id']}",
                    "label": "自动化建议",
                }
            ]
            if suggestion.get("exception_item_id"):
                links.append(
                    {
                        "kind": "exception_pool_item",
                        "id": suggestion["exception_item_id"],
                        "href": f"/api/exception-pool/items/{suggestion['exception_item_id']}",
                        "label": "异常池",
                    }
                )
            evidence["links"] = links
            payload_template = (suggestion.get("payload") or {}).get("template")
            if isinstance(payload_template, dict) and payload_template.get("id"):
                evidence.setdefault("template_id", payload_template.get("id"))
            reasons = suggestion.get("evidence", {}).get("reasons") or []
            reason_text = "；".join(
                str(reason.get("message") or reason.get("code") or "")
                for reason in reasons
                if isinstance(reason, dict)
            )
            title = str(suggestion.get("title") or "")
            summary = reason_text or title
            blocked_reason = ""
            if status == "action_failed":
                blocked_reason = str(suggestion.get("last_error") or "")[:1000]
            findings.append(
                {
                    "dedup_key": f"agent:auto:{suggestion['id']}"[:240],
                    "status": status,
                    "confidence": float(suggestion.get("confidence", 0.0)),
                    "confidence_band": suggestion.get("confidence_band", "low"),
                    "rule_id": str(suggestion.get("rule_id") or "automation")[:80],
                    "title": (title or TASK_TYPES[task_type])[:200],
                    "summary": (summary or title or TASK_TYPES[task_type])[:2000],
                    "source_type": "automation",
                    "source_ref": str(suggestion.get("source_ref") or "")[:500],
                    "payload": suggestion.get("payload") or {},
                    "evidence": evidence,
                    "action_kind": action_kind,
                    "requires_confirmation": 1 if action_kind else 0,
                    "automation_suggestion_id": suggestion["id"],
                    "exception_item_id": suggestion.get("exception_item_id"),
                    "result": suggestion.get("result")
                    if status in ("confirmed", "action_failed")
                    else None,
                    "error": blocked_reason,
                    "escalate": status == "manual_review"
                    and not suggestion.get("exception_item_id"),
                    "category": "other",
                    "blocking": False,
                }
            )
        summary = {
            "tool": task_type,
            "automation_run_id": run.get("id"),
            "suggestion_total": len(suggestions),
            "suggested": sum(1 for item in findings if item["status"] == "suggested"),
            "manual_review": sum(1 for item in findings if item["status"] == "manual_review"),
            "confirmed": sum(1 for item in findings if item["status"] == "confirmed"),
            "l3_auto_draft_count": len(result.get("l3_auto_drafts") or []),
            "automation_summary": result.get("summary") or {},
            "read_only": False,
            "auto_approval": False,
            "auto_posting": False,
            "write_off": False,
            "write_off_performed": False,
        }
        steps = [
            {
                "tool_name": task_type,
                "status": "ok",
                "detail": {
                    "tool": task_type,
                    "automation_run_id": run.get("id"),
                    "automation_task_type": "bank_match"
                    if task_type == "bank_match"
                    else "document_classification",
                    "automation_document_type": result.get("summary", {}).get("document_type")
                    if isinstance(result.get("summary"), dict)
                    else None,
                    "suggestion_count": len(suggestions),
                    "l3_auto_draft_count": len(result.get("l3_auto_drafts") or []),
                    "deduplicated": bool(result.get("idempotent_replay")),
                },
            }
        ]
        return {
            "status": "completed",
            "degraded_reason": "",
            "summary": summary,
            "steps": steps,
            "findings": findings,
        }

    def _manual_finding(
        self,
        *,
        task_type,
        dedup_key,
        rule_id,
        title,
        summary,
        confidence,
        source_type,
        source_ref,
        payload,
        evidence,
        escalate,
        category="other",
        blocking=False,
    ):
        return {
            "dedup_key": dedup_key[:240],
            "status": "manual_review",
            "confidence": confidence,
            "confidence_band": "high" if confidence >= 0.8 else "low",
            "rule_id": rule_id[:80],
            "title": title[:200],
            "summary": summary[:2000],
            "source_type": source_type,
            "source_ref": str(source_ref or "")[:500],
            "payload": payload,
            "evidence": evidence,
            "action_kind": None,
            "requires_confirmation": 0,
            "automation_suggestion_id": None,
            "exception_item_id": None,
            "result": None,
            "error": "",
            "escalate": escalate,
            "category": category,
            "blocking": blocking,
        }

    def _run_expense(self, actor, book, parsed):
        result = self.analytics.reimbursement_recon(
            actor,
            book["id"],
            parsed.period,
            as_of=parsed.as_of,
            batch_id=parsed.batch_id,
        )
        differences = (result.get("differences") or {}).get("items") or []
        definitions = (result.get("rules") or {}).get("definitions") or {}
        findings = []
        for item in differences:
            category = str(item.get("category") or "other")
            blocking = bool(item.get("blocking"))
            diff_id = str(item.get("id") or "")
            label = EXPENSE_LABELS.get(category, category)
            description = str(item.get("description") or "")
            confidence = 0.95 if blocking else (0.6 if category == "ambiguous" else 0.85)
            rule_id = f"reimbursement.{item.get('type', category)}"
            explanation = definitions.get(category, "")
            evidence = {
                "rule_id": rule_id[:80],
                "category": category,
                "type": item.get("type"),
                "blocking": blocking,
                "explanation": explanation,
                "source": "read_only_three_way_reconciliation",
                "model_used": False,
                "links": [
                    {
                        "kind": "analytics_reimbursement_difference",
                        "id": diff_id,
                        "href": (
                            f"/api/analytics/reimbursement?book_id={book['id']}"
                            f"&period={parsed.period}"
                        ),
                        "label": "报销三方比对（只读）",
                    }
                ],
            }
            findings.append(
                self._manual_finding(
                    task_type="expense_reconciliation",
                    dedup_key=f"agent:expense:{parsed.period}:{diff_id}",
                    rule_id=rule_id,
                    title=f"报销差异（{label}）：{description}",
                    summary=description or label,
                    confidence=confidence,
                    source_type="analytics_reimbursement",
                    source_ref=diff_id,
                    payload={
                        "period": parsed.period,
                        "as_of": result.get("as_of"),
                        "difference": item,
                        "amount_cents": item.get("amount_cents", 0),
                        "read_only": True,
                    },
                    evidence=evidence,
                    escalate=True,
                    category="amount_mismatch"
                    if category == "amount_mismatch"
                    else "incomplete"
                    if category in ("invoice_missing", "unreimbursed", "unbooked")
                    else "other",
                    blocking=blocking,
                )
            )
        difference_block = result.get("differences") or {}
        summary = {
            "tool": "expense_reconciliation",
            "period": parsed.period,
            "as_of": result.get("as_of"),
            "read_only": True,
            "difference_total": len(differences),
            "blocking_count": difference_block.get("blocking_count", 0),
            "by_category": difference_block.get("by_category") or {},
            "totals": result.get("totals"),
            "checks": result.get("checks"),
            "notice": result.get("notice"),
            "model_used": False,
        }
        steps = [
            {
                "tool_name": "expense_reconciliation",
                "status": "ok",
                "detail": {
                    "tool": "expense_reconciliation",
                    "period": parsed.period,
                    "difference_total": len(differences),
                    "blocking_count": summary["blocking_count"],
                    "read_only": True,
                    "model_used": False,
                },
            }
        ]
        return {
            "status": "completed",
            "degraded_reason": "",
            "summary": summary,
            "steps": steps,
            "findings": findings,
        }

    def _resolve_close_report(self, actor, book, parsed):
        if parsed.report_id:
            detail = self.close.get(actor, parsed.report_id)
            report = dict(detail.get("close") or {})
            if report.get("book_id") != book["id"]:
                raise AccountingError("月结报告不存在或不属于当前账套", 404)
            return report
        rows = self.close.list(actor, book["id"])
        candidates = [
            row
            for row in rows
            if row.get("status") in ("reviewed", "published")
            and (not parsed.period or row.get("period") == parsed.period)
        ]
        return dict(candidates[0]) if candidates else None

    def _run_close(self, actor, book, parsed):
        report = self._resolve_close_report(actor, book, parsed)
        if report is None:
            period_text = parsed.period or book["period"]
            findings = [
                self._manual_finding(
                    task_type="close_attribution",
                    dedup_key=f"agent:close:none:{period_text}",
                    rule_id="close.report_missing",
                    title="月结归因转人工：未找到已复核或已发布的月结报告",
                    summary=(
                        f"账套 {book['id']} 期间 {period_text} 未找到已复核或已发布的月结报告，"
                        "请先在月结与报表流程完成复核或发布。"
                    ),
                    confidence=0.5,
                    source_type="close_report",
                    source_ref=period_text,
                    payload={
                        "book_id": book["id"],
                        "period": parsed.period,
                        "report_id": None,
                    },
                    evidence={
                        "rule_id": "close.report_missing",
                        "explanation": "无已复核或已发布的月结报告可供只读归因",
                        "model_used": False,
                        "links": [
                            {
                                "kind": "b04_close",
                                "href": "/api/b04-close",
                                "label": "月结与报表发布",
                            }
                        ],
                    },
                    escalate=False,
                )
            ]
            summary = {
                "tool": "close_attribution",
                "period": period_text,
                "report_id": None,
                "checks_total": 0,
                "blocked_count": 0,
                "pass_count": 0,
                "read_only": True,
                "report_found": False,
                "model_used": False,
            }
            return {
                "status": "completed",
                "degraded_reason": "",
                "summary": summary,
                "steps": [
                    {
                        "tool_name": "close_attribution",
                        "status": "ok",
                        "detail": {
                            "tool": "close_attribution",
                            "period": period_text,
                            "report_found": False,
                            "read_only": True,
                        },
                    }
                ],
                "findings": findings,
            }
        if report.get("status") not in ("reviewed", "published"):
            findings = [
                self._manual_finding(
                    task_type="close_attribution",
                    dedup_key=f"agent:close:unreviewed:{report['id']}",
                    rule_id="close.report_unreviewed",
                    title="月结归因转人工：报表尚未复核或发布",
                    summary=(
                        f"月结报告 {report['id']} 当前状态为 {report.get('status')}，"
                        "尚未复核或发布，暂不能进行只读预检归因。"
                    ),
                    confidence=0.5,
                    source_type="close_report",
                    source_ref=report["id"],
                    payload={
                        "book_id": book["id"],
                        "period": report.get("period"),
                        "report_id": report["id"],
                        "status": report.get("status"),
                    },
                    evidence={
                        "rule_id": "close.report_unreviewed",
                        "explanation": "仅已复核或已发布的月结报告支持只读预检归因",
                        "model_used": False,
                        "links": [
                            {
                                "kind": "close_report",
                                "id": report["id"],
                                "href": f"/api/b04-close/{report['id']}",
                                "label": "月结报告",
                            }
                        ],
                    },
                    escalate=False,
                )
            ]
            summary = {
                "tool": "close_attribution",
                "report_id": report["id"],
                "period": report.get("period"),
                "checks_total": 0,
                "blocked_count": 0,
                "pass_count": 0,
                "read_only": True,
                "report_found": True,
                "report_status": report.get("status"),
                "model_used": False,
            }
            return {
                "status": "completed",
                "degraded_reason": "",
                "summary": summary,
                "steps": [
                    {
                        "tool_name": "close_attribution",
                        "status": "ok",
                        "detail": {
                            "tool": "close_attribution",
                            "report_id": report["id"],
                            "report_status": report.get("status"),
                            "blocked_count": 0,
                        },
                    }
                ],
                "findings": findings,
            }
        with self.db.transaction(actor=actor) as conn:
            book_row = self.access.book(conn, actor, book["id"], "read")
            checks, dependencies, fingerprint = self.close._snapshot(
                conn, actor, book_row, report["period"], report["id"]
            )
        findings = []
        dependency_count = len(dependencies or [])
        for check in checks:
            if check.get("status") != "blocked":
                continue
            code = str(check.get("code") or "unknown")
            detail = check.get("detail")
            detail_text = detail if isinstance(detail, str) else _json(detail)
            label = CLOSE_LABELS.get(code, code)
            rule_id = f"close.{code}"
            links = [
                {
                    "kind": "close_report",
                    "id": report["id"],
                    "href": f"/api/b04-close/{report['id']}",
                    "label": "月结报告",
                }
            ]
            target = check.get("action_target")
            if isinstance(target, dict) and target.get("kind"):
                links.append(
                    {
                        "kind": "close_guidance",
                        "id": str(target.get("kind")),
                        "label": f"处理入口：{target.get('kind')}",
                    }
                )
            evidence = {
                "rule_id": rule_id[:80],
                "check_code": code,
                "owner_role": check.get("owner_role"),
                "next_action": check.get("next_action"),
                "action_target": target,
                "fingerprint": fingerprint,
                "explanation": detail_text[:1000],
                "dependencies_count": dependency_count,
                "model_used": False,
                "links": links,
            }
            findings.append(
                self._manual_finding(
                    task_type="close_attribution",
                    dedup_key=f"agent:close:{report['id']}:{code}",
                    rule_id=rule_id,
                    title=f"月结阻断：{label}",
                    summary=detail_text or label,
                    confidence=0.99,
                    source_type="close_report",
                    source_ref=f"{report['id']}:{code}",
                    payload={
                        "report_id": report["id"],
                        "period": report["period"],
                        "book_id": book["id"],
                        "check": check,
                        "owner_role": check.get("owner_role"),
                        "next_action": check.get("next_action"),
                        "action_target": target,
                    },
                    evidence=evidence,
                    escalate=True,
                    category="other",
                    blocking=True,
                )
            )
        blocked_count = len(findings)
        pass_count = sum(1 for check in checks if check.get("status") != "blocked")
        summary = {
            "tool": "close_attribution",
            "report_id": report["id"],
            "period": report["period"],
            "checks_total": len(checks),
            "blocked_count": blocked_count,
            "pass_count": pass_count,
            "dependencies_count": dependency_count,
            "fingerprint": fingerprint,
            "read_only": True,
            "report_found": True,
            "model_used": False,
        }
        steps = [
            {
                "tool_name": "close_attribution",
                "status": "ok",
                "detail": {
                    "tool": "close_attribution",
                    "report_id": report["id"],
                    "period": report["period"],
                    "checks_total": len(checks),
                    "blocked_count": blocked_count,
                    "read_only": True,
                    "model_used": False,
                },
            }
        ]
        return {
            "status": "completed",
            "degraded_reason": "",
            "summary": summary,
            "steps": steps,
            "findings": findings,
        }

    def _run_tax_qa(self, actor, book, parsed):
        payload = {"question": parsed.question, "book_id": book["id"]}
        if parsed.period:
            payload["period"] = parsed.period
        if parsed.taxpayer_type:
            payload["taxpayer_type"] = parsed.taxpayer_type
        result = self.tax_qa.answer(actor, payload)
        status = str(result.get("status") or "refused")
        code = str(result.get("code") or "")
        grounded = status == "grounded"
        answer = str(result.get("answer") or "")
        citations = result.get("citations") or []
        matched = result.get("matched_entry")
        links = []
        matched_id = matched.get("id") if isinstance(matched, dict) else None
        if matched_id:
            links.append(
                {
                    "kind": "tax_policy_entry",
                    "id": matched_id,
                    "href": f"/api/tax-policy/entries/{matched_id}",
                    "label": "政策条目出处",
                }
            )
        for citation in citations:
            if not isinstance(citation, dict):
                continue
            entry_id = citation.get("entry_id") or citation.get("id")
            if entry_id and not any(link["id"] == entry_id for link in links):
                links.append(
                    {
                        "kind": "tax_policy_entry",
                        "id": entry_id,
                        "href": f"/api/tax-policy/entries/{entry_id}",
                        "label": "政策条目出处",
                    }
                )
        if not links:
            links.append(
                {
                    "kind": "tax_policy_qa",
                    "id": code or "qa",
                    "href": "/api/tax-policy/qa",
                    "label": "政策问答",
                }
            )
        question_short = parsed.question[:40]
        if grounded:
            title = f"政策问答：{question_short}"
        else:
            title = f"政策问答拒答（{code or 'refused'}）：{question_short[:30]}"
        summary_text = answer or str(result.get("disclaimer") or "") or title
        rule_id = "tax_policy.grounded" if grounded else f"tax_policy.{code or 'refused'}"
        dedup = (
            "agent:taxqa:"
            + hashlib.sha256(
                _canonical(
                    {
                        "question": parsed.question,
                        "period": parsed.period,
                        "taxpayer_type": parsed.taxpayer_type,
                    }
                )
            ).hexdigest()[:24]
        )
        evidence = {
            "rule_id": rule_id[:80],
            "status": status,
            "code": code,
            "citations": citations,
            "matched_entry": matched,
            "explanation": summary_text[:1000],
            "model_used": False,
            "calculation_performed": False,
            "deterministic": True,
            "links": links,
        }
        finding = self._manual_finding(
            task_type="tax_policy_qa",
            dedup_key=dedup,
            rule_id=rule_id,
            title=title,
            summary=summary_text,
            confidence=0.95 if grounded else 0.2,
            source_type="tax_policy",
            source_ref=str(matched_id or code or "policy"),
            payload={
                "question": parsed.question,
                "period": result.get("period", parsed.period),
                "taxpayer_type": result.get("taxpayer_type", parsed.taxpayer_type),
                "answer": answer,
                "citations": citations,
                "matched_entry": matched,
                "code": code,
                "status": status,
                "deterministic": result.get("deterministic", True),
                "calculation_performed": False,
                "disclaimer": result.get("disclaimer"),
            },
            evidence=evidence,
            escalate=not grounded,
            category="incomplete" if not grounded else "other",
            blocking=False,
        )
        summary = {
            "tool": "tax_policy_qa",
            "status": status,
            "code": code,
            "grounded": grounded,
            "citations_count": len(citations),
            "model_used": False,
            "calculation_performed": False,
            "read_only": True,
        }
        steps = [
            {
                "tool_name": "tax_policy_qa",
                "status": "ok",
                "detail": {
                    "tool": "tax_policy_qa",
                    "status": status,
                    "code": code,
                    "citations_count": len(citations),
                    "model_used": False,
                    "calculation_performed": False,
                },
            }
        ]
        return {
            "status": "completed",
            "degraded_reason": "",
            "summary": summary,
            "steps": steps,
            "findings": [finding],
        }

    # -------------------------------------------------------------- findings
    def _escalate(self, conn, actor, book, finding_row, spec, at):
        source = {
            "source_type": "automation",
            "source_id": f"agent:{finding_row['id']}",
            "source_ref": str(finding_row["source_ref"] or f"agent:{finding_row['id']}")[:500],
            "title": finding_row["title"][:200],
            "category": spec.get("category")
            if spec.get("category")
            in (
                "incomplete",
                "amount_mismatch",
                "source_missing",
                "approval_missing",
                "other",
                "case_overdue",
                "intelligence",
            )
            else "other",
            "severity": "blocking" if spec.get("blocking") else "warning",
            "priority": "high" if spec.get("blocking") else "normal",
            "book_id": book["id"],
            "dedup_key": f"agent:{finding_row['id']}"[:200],
            "occurred_at": at,
            "detail": (finding_row["summary"] or finding_row["title"])[:1000],
        }
        stats = {"items_created": 0, "sources_added": 0, "merged": 0, "unchanged": 0}
        item_id = self.pool._collect_source(
            conn,
            actor,
            book["firm_id"],
            book["company_id"],
            source,
            at,
            stats,
        )
        if item_id is None:
            existing = conn.execute(
                "SELECT item_id FROM exception_pool_sources WHERE firm_id=? AND "
                "company_id=? AND source_type='automation' AND source_id=?",
                (book["firm_id"], book["company_id"], source["source_id"]),
            ).fetchone()
            item_id = existing["item_id"] if existing else None
        return item_id

    def _store_finding(self, conn, actor, book, run_id, spec, at, stats):
        spec_task_type = spec.get("task_type")
        if not spec_task_type:
            run_row = conn.execute(
                "SELECT task_type FROM agent_runs WHERE id=?", (run_id,)
            ).fetchone()
            spec_task_type = run_row["task_type"]
        spec = {**spec, "task_type": spec_task_type}
        existing = conn.execute(
            "SELECT * FROM agent_findings WHERE firm_id=? AND company_id=? AND dedup_key=?",
            (book["firm_id"], book["company_id"], spec["dedup_key"]),
        ).fetchone()
        if existing is not None:
            conn.execute(
                "INSERT OR IGNORE INTO agent_run_findings(firm_id,company_id,book_id,"
                "run_id,finding_id,created_at) VALUES(?,?,?,?,?,?)",
                (
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    run_id,
                    existing["id"],
                    at,
                ),
            )
            stats["reused"] += 1
            self._event(
                conn,
                actor,
                book,
                "finding_reused",
                run_id=run_id,
                finding_id=existing["id"],
                note="相同证据已有发现，复用原发现，不重复创建",
                payload={"dedup_key": spec["dedup_key"], "status": existing["status"]},
            )
            row = existing
        else:
            finding_id = "agf_" + uuid4().hex[:24]
            title = str(spec["title"]).strip()[:200]
            if len(title) < 2:
                title = (title + "发现")[:200]
            result = spec.get("result")
            conn.execute(
                "INSERT INTO agent_findings(id,firm_id,company_id,book_id,task_type,"
                "dedup_key,status,confidence,confidence_band,rule_id,title,summary,"
                "source_type,source_ref,payload_json,evidence_json,action_kind,"
                "requires_confirmation,automation_suggestion_id,exception_item_id,"
                "result_json,error,version,reviewed_by,reviewed_at,review_decision,"
                "review_note,correction_json,created_by,created_at,updated_by,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,NULL,NULL,NULL,"
                "'','',?,?,?,?)",
                (
                    finding_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    spec["task_type"],
                    spec["dedup_key"],
                    spec["status"],
                    float(spec.get("confidence", 0.0)),
                    spec.get("confidence_band", "low"),
                    spec["rule_id"],
                    title,
                    str(spec.get("summary") or "")[:2000],
                    spec["source_type"],
                    str(spec.get("source_ref") or "")[:500],
                    _json(spec.get("payload") or {}),
                    _json(spec.get("evidence") or {}),
                    spec.get("action_kind"),
                    1 if spec.get("action_kind") else 0,
                    spec.get("automation_suggestion_id"),
                    spec.get("exception_item_id"),
                    _json(result) if result is not None else "",
                    str(spec.get("error") or "")[:1000],
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                ),
            )
            row = conn.execute("SELECT * FROM agent_findings WHERE id=?", (finding_id,)).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO agent_run_findings(firm_id,company_id,book_id,"
                "run_id,finding_id,created_at) VALUES(?,?,?,?,?,?)",
                (
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    run_id,
                    finding_id,
                    at,
                ),
            )
            stats["created"] += 1
            self._event(
                conn,
                actor,
                book,
                "finding_created",
                run_id=run_id,
                finding_id=finding_id,
                note="生成发现（证据与建议保留人工闸门）",
                payload={
                    "dedup_key": spec["dedup_key"],
                    "status": spec["status"],
                    "action_kind": spec.get("action_kind"),
                    "rule_id": spec["rule_id"],
                },
            )
        if spec.get("escalate") and not row["exception_item_id"]:
            item_id = self._escalate(conn, actor, book, row, spec, at)
            if item_id:
                conn.execute(
                    "UPDATE agent_findings SET exception_item_id=?, updated_by=?, "
                    "updated_at=? WHERE id=?",
                    (item_id, actor.user_id, at, row["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM agent_findings WHERE id=?", (row["id"],)
                ).fetchone()
                stats["escalated"] += 1
                self._event(
                    conn,
                    actor,
                    book,
                    "finding_escalated",
                    run_id=run_id,
                    finding_id=row["id"],
                    note="低置信/差异/阻断项汇入异常池，转人工处理",
                    payload={
                        "exception_item_id": item_id,
                        "category": spec.get("category", "other"),
                        "blocking": bool(spec.get("blocking")),
                    },
                )
        return row

    def list_runs(self, actor, book_id, *, limit=20, offset=0, request_key=None):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            scope = (book["firm_id"], book["company_id"], book_id)
            where = "firm_id=? AND company_id=? AND book_id=?"
            if request_key is not None:
                where += " AND created_by=? AND idempotency_key=?"
                scope = (*scope, actor.user_id, request_key)
            total = conn.execute(
                f"SELECT COUNT(*) AS total FROM agent_runs WHERE {where}", scope
            ).fetchone()["total"]
            rows = conn.execute(
                f"SELECT * FROM agent_runs WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (*scope, limit, offset),
            ).fetchall()
            return {
                "book_id": book_id,
                "runs": [self._run_view(conn, row) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def get_run(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise AccountingError("运行记录不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            return self._run_detail(conn, book, row, actor=actor)

    def _run_detail(self, conn, book, row, actor=None):
        findings = []
        for finding in conn.execute(
            "SELECT f.* FROM agent_run_findings rf JOIN agent_findings f "
            "ON f.id=rf.finding_id WHERE rf.run_id=? ORDER BY f.created_at, f.id",
            (row["id"],),
        ).fetchall():
            view = self._finding_view(finding)
            view["run_id"] = row["id"]
            findings.append(view)
        steps = [
            self._step_view(step)
            for step in conn.execute(
                "SELECT * FROM agent_run_steps WHERE run_id=? ORDER BY sequence",
                (row["id"],),
            ).fetchall()
        ]
        return {
            "run": self._run_view(conn, row),
            "findings": findings,
            "steps": steps,
            "summary": json.loads(row["summary_json"]) if row["summary_json"] else {},
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            **(
                {"permissions": self._run_permissions(conn, actor, row["book_id"], row["status"])}
                if actor is not None
                else {}
            ),
        }

    def list_findings(
        self,
        actor,
        book_id,
        *,
        status=None,
        task_type=None,
        limit=20,
        offset=0,
    ):
        page_bounds(limit, offset)
        if status and status not in FINDING_STATUSES:
            raise AccountingError("未知的发现状态筛选", 422)
        if task_type and task_type not in TASK_TYPES:
            raise AccountingError("未知的任务类型筛选", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            scope = [book["firm_id"], book["company_id"], book_id]
            where = "firm_id=? AND company_id=? AND book_id=?"
            if status:
                where += " AND status=?"
                scope.append(status)
            if task_type:
                where += " AND task_type=?"
                scope.append(task_type)
            total = conn.execute(
                f"SELECT COUNT(*) AS total FROM agent_findings WHERE {where}", scope
            ).fetchone()["total"]
            rows = conn.execute(
                f"SELECT * FROM agent_findings WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*scope, limit, offset],
            ).fetchall()
            return {
                "book_id": book_id,
                "findings": [self._finding_view(row) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def get_finding(self, actor, finding_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute("SELECT * FROM agent_findings WHERE id=?", (finding_id,)).fetchone()
            if row is None:
                raise AccountingError("发现不存在或无权访问", 404)
            self.access.book(conn, actor, row["book_id"], "read")
            view = self._finding_view(row)
            view["reviews"] = [
                self._review_view(review)
                for review in conn.execute(
                    "SELECT * FROM agent_reviews WHERE finding_id=? ORDER BY created_at",
                    (finding_id,),
                ).fetchall()
            ]
            view["actions"] = [
                self._action_view(action)
                for action in conn.execute(
                    "SELECT * FROM agent_actions WHERE finding_id=? "
                    "ORDER BY created_at DESC, id DESC",
                    (finding_id,),
                ).fetchall()
            ]
            view["runs"] = [
                run["run_id"]
                for run in conn.execute(
                    "SELECT run_id FROM agent_run_findings WHERE finding_id=? ORDER BY created_at",
                    (finding_id,),
                ).fetchall()
            ]
            return view

    def get_action(self, actor, action_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            if row is None:
                raise AccountingError("写动作不存在或无权访问", 404)
            self.access.book(conn, actor, row["book_id"], "read")
            view = self._action_view(row)
            receipt = conn.execute(
                "SELECT * FROM agent_action_receipts WHERE action_id=?", (action_id,)
            ).fetchone()
            view["receipt"] = self._receipt_view(receipt) if receipt else None
            return view

    # ----------------------------------------------------- action preview/confirm
    def preview_action(self, actor, finding_id, payload: ActionPreview | None = None):
        note = (payload.note if payload else None) or ""
        with self.db.transaction(actor=actor) as conn:
            finding = conn.execute(
                "SELECT * FROM agent_findings WHERE id=?", (finding_id,)
            ).fetchone()
            if finding is None:
                raise AccountingError("发现不存在或无权访问", 404)
            book = self.access.book(conn, actor, finding["book_id"], "edit")
            latest_run_status = self._latest_finding_run_status(conn, finding["id"])
        if latest_run_status == "taken_over":
            raise AccountingError(
                "该发现所属运行已由人工接管，不能生成或继续写动作；请人工办理或重新发起调查",
                409,
            )
        company_id = book["company_id"]
        suggestion_id = finding["automation_suggestion_id"]
        probe_payload = json.loads(finding["payload_json"]) if finding["payload_json"] else {}
        investigation_probe = (
            probe_payload.get("investigation") if isinstance(probe_payload, dict) else None
        )
        investigation_action = (
            investigation_probe.get("action")
            if isinstance(investigation_probe, dict)
            and isinstance(investigation_probe.get("action"), dict)
            else None
        )
        if investigation_action is not None:
            current_source = business_investigation.current_source_version(
                self,
                actor,
                book,
                investigation_probe.get("kind"),
                investigation_probe.get("target_id"),
                investigation_probe.get("period"),
            )
            if current_source != investigation_probe.get(
                "source_version"
            ) or current_source != investigation_action.get("source_version"):
                raise AccountingError("来源已变化，请重新调查后再预览写动作", 409)
            suggestion_version = 1
            suggestion_id = None
        else:
            if not suggestion_id:
                raise AccountingError("该发现没有关联自动化建议，不能预览写动作", 409)
            suggestion = self.automation.get_suggestion(actor, suggestion_id)
            if suggestion["status"] != "suggested":
                raise AccountingError("对应的自动化建议已处理，不能预览写动作", 409)
            suggestion_version = int(suggestion["version"])
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, finding["book_id"], "edit")
            finding = conn.execute(
                "SELECT * FROM agent_findings WHERE id=?", (finding_id,)
            ).fetchone()
            if finding["status"] != "suggested" or not finding["action_kind"]:
                raise AccountingError(
                    "当前发现不可预览写动作（仅待确认的自动建议可预览写动作）", 409
                )
            if self._latest_finding_run_status(conn, finding_id) == "taken_over":
                raise AccountingError(
                    "该发现所属运行已由人工接管，不能生成或继续写动作；请人工办理或重新发起调查",
                    409,
                )
            payload_data = json.loads(finding["payload_json"]) if finding["payload_json"] else {}
            action_kind = finding["action_kind"]
            task_type = finding["task_type"]
            action_kind_label = ACTION_KINDS.get(action_kind, action_kind)
            live_investigation = (
                payload_data.get("investigation") if isinstance(payload_data, dict) else None
            )
            live_action = (
                live_investigation.get("action")
                if isinstance(live_investigation, dict)
                and isinstance(live_investigation.get("action"), dict)
                else None
            )
            if action_kind == "create_draft" and live_action is not None:
                order_create = live_action.get("order_create")
                if live_action.get("kind") != "writeoff_order_create" or not isinstance(
                    order_create, dict
                ):
                    raise AccountingError("该调查发现没有可执行写动作，不能预览", 409)
                if live_investigation.get("source_version") != investigation_probe.get(
                    "source_version"
                ):
                    raise AccountingError("来源已变化，请重新调查后再预览写动作", 409)
                suggestion_id = None
                suggestion_version = 1
                preview_payload = {
                    "investigation": {
                        "kind": live_investigation.get("kind"),
                        "kind_label": live_investigation.get("kind_label"),
                        "target_id": live_investigation.get("target_id"),
                        "period": live_investigation.get("period"),
                        "source_version": live_investigation.get("source_version"),
                    },
                    "target": live_action.get("target"),
                    "order_create": order_create,
                    "write_off": False,
                }
                action_kind_label = "生成核销草稿单（核销服务既有幂等路径）"
                description = (
                    "经人工确认后，调用既有核销服务幂等创建一张核销草稿单"
                    "（建议待接受、核销未确认、不过账），不自动确认建议或核销。"
                )
                what = "调用既有核销服务 create_order 幂等创建一张核销草稿单"
                not_do = "不自动确认核销建议、不核销、不生成或过账凭证、不修改既有单据"
            elif action_kind == "create_draft":
                document = payload_data.get("document")
                if not isinstance(document, dict) or not document.get("lines"):
                    raise AccountingError("该发现缺少可生成的草稿内容，不能预览写动作", 409)
                preview_payload = {
                    "document": document,
                    "document_type": document.get("document_type"),
                    "title": finding["title"],
                    "source_ref": finding["source_ref"],
                }
                description = (
                    "经人工确认后，按下列草稿内容调用既有单据服务创建一张草稿单据"
                    "（不提交、不审批、不生成凭证、不过账）。"
                )
                what = "调用既有单据服务创建一张草稿单据"
                not_do = "不提交单据、不审批、不生成凭证、不过账、不修改任何既有凭证"
            elif action_kind == "accept_match":
                receipt_record_id = payload_data.get("receipt_record_id")
                statement_line_id = payload_data.get("statement_line_id")
                if not receipt_record_id or not statement_line_id:
                    raise AccountingError("该发现缺少匹配依据（回单或流水行），不能预览写动作", 409)
                preview_payload = {
                    "receipt_record_id": receipt_record_id,
                    "statement_line_id": statement_line_id,
                    "receipt": payload_data.get("receipt"),
                    "statement_line": payload_data.get("statement_line"),
                    "matched_fields": payload_data.get("matched_fields"),
                    "receipt_external_key": payload_data.get("receipt_external_key"),
                    "write_off": False,
                }
                description = (
                    "经人工确认后，仅接受该五字段精确匹配建议；"
                    "不写连接器匹配表、不改流水状态、不自动核销或过账。"
                )
                what = "记录一次人工接受匹配建议的回执（仅审计与建议状态）"
                not_do = "不自动核销、不生成凭证、不修改银行流水/回单/连接器匹配表、不过账"
            else:
                raise AccountingError("不支持的写动作类型", 409)
            for old in conn.execute(
                "SELECT * FROM agent_actions WHERE finding_id=? AND status IN "
                "('prepared','confirming')",
                (finding_id,),
            ).fetchall():
                conn.execute(
                    "UPDATE agent_actions SET status='expired', error=?, "
                    "version=version+1 WHERE id=?",
                    ("已被新的动作预览取代", old["id"]),
                )
                self._event(
                    conn,
                    actor,
                    book,
                    "action_expired",
                    finding_id=finding_id,
                    action_id=old["id"],
                    note="旧预览被新的预览取代",
                    payload={"reason": "superseded"},
                )
            at = now()
            at_dt = _parse_dt(at)
            expires_at = (
                (at_dt + timedelta(seconds=ACTION_TTL_SECONDS)).isoformat(timespec="microseconds")
                if at_dt
                else at
            )
            action_id = "aga_" + uuid4().hex[:24]
            preview = {
                "finding_id": finding_id,
                "finding_version": finding["version"],
                "book_id": finding["book_id"],
                "task_type": task_type,
                "task_type_label": TASK_TYPES.get(task_type, task_type),
                "action_kind": action_kind,
                "action_kind_label": action_kind_label,
                "automation_suggestion_id": suggestion_id,
                "expected_suggestion_version": suggestion_version,
                "title": f"写动作预览：{finding['title']}"[:200],
                "description": description,
                "payload": preview_payload,
                "what_it_will_do": what,
                "what_it_will_not_do": not_do,
                "warnings": [
                    "仅生成草稿/仅接受匹配建议；不执行核销、不自动审批、不自动过账",
                    "确认后以幂等键防重复执行；失败不会自动重发",
                ],
                "human_confirmation_required": True,
                "model_used": False,
                "note": note,
            }
            fingerprint = _sha256(
                {
                    "action_id": action_id,
                    "preview": preview,
                    "expected_suggestion_version": suggestion_version,
                    "expected_finding_version": finding["version"],
                    "expires_at": expires_at,
                }
            )
            conn.execute(
                "INSERT INTO agent_actions(id,firm_id,company_id,book_id,finding_id,"
                "task_type,action_kind,status,fingerprint,preview_json,"
                "expected_suggestion_version,expected_finding_version,expires_at,"
                "idempotency_key,result_json,error,version,created_by,created_at,"
                "confirmed_by,confirmed_at) "
                "VALUES(?,?,?,?,?,?,?,'prepared',?,?,?,?,?,NULL,'','',1,?,?,NULL,NULL)",
                (
                    action_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    finding_id,
                    task_type,
                    action_kind,
                    fingerprint,
                    _json(preview),
                    suggestion_version,
                    finding["version"],
                    expires_at,
                    actor.user_id,
                    at,
                ),
            )
            self._event(
                conn,
                actor,
                book,
                "action_previewed",
                finding_id=finding_id,
                action_id=action_id,
                note="生成写动作预览（须人工明确确认后执行）",
                payload={
                    "action_kind": action_kind,
                    "finding_id": finding_id,
                    "fingerprint": fingerprint,
                    "expires_at": expires_at,
                },
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.action.preview",
                action_id,
                {
                    "finding_id": finding_id,
                    "task_type": task_type,
                    "action_kind": action_kind,
                    "fingerprint": fingerprint,
                    "expires_at": expires_at,
                },
            )
            row = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            return self._action_view(row)

    def _expire_investigation_action(
        self, actor, action_id, book_id, error_text, reason="source_changed"
    ):
        with self.db.transaction(actor=actor) as conn:
            action = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            if action is None:
                raise AccountingError("写动作不存在或无权访问", 404)
            book = self.access.book(conn, actor, book_id, "edit")
            company_id = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            action = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            if action["status"] == "confirming":
                conn.execute(
                    "UPDATE agent_actions SET status='expired', error=?, "
                    "version=version+1 WHERE id=? AND status='confirming'",
                    (error_text, action_id),
                )
                self._event(
                    conn,
                    actor,
                    book,
                    "action_expired",
                    finding_id=action["finding_id"],
                    action_id=action_id,
                    note=(
                        "来源已变化，原写动作预览失效，未执行写动作"
                        if reason == "source_changed"
                        else "运行已由人工接管，原写动作失效，未执行写动作"
                    ),
                    payload={"reason": reason},
                )
        raise AccountingError(error_text, 409)

    def _confirm_investigation_action(self, actor, action_id, action, finding, inv, payload):
        action_data = inv.get("action") or {}
        order_create = dict(action_data.get("order_create") or {})
        try:
            with self.db.transaction(write=False, actor=actor) as conn:
                book = self.access.book(conn, actor, action["book_id"], "edit")
                latest_run_status = self._latest_finding_run_status(conn, finding["id"])
            if latest_run_status == "taken_over":
                self._expire_investigation_action(
                    actor,
                    action_id,
                    action["book_id"],
                    "运行已由人工接管，原写动作不可执行；请人工办理或重新发起调查",
                    reason="run_taken_over",
                )
            current = business_investigation.current_source_version(
                self,
                actor,
                book,
                inv.get("kind"),
                inv.get("target_id"),
                inv.get("period"),
            )
        except AccountingError as error:
            return self._finalize_action_failure(
                actor,
                action_id,
                action["book_id"],
                f"来源复核失败，未执行写动作：{error.detail}",
            )
        if current != action_data.get("source_version") or current != inv.get("source_version"):
            self._expire_investigation_action(
                actor, action_id, action["book_id"], "来源已变化，请重新调查并预览确认"
            )
        order_create["book_id"] = action["book_id"]
        try:
            from ..writeoff.models import WriteoffOrderCreate
            from ..writeoff.service import WriteoffService

            result = WriteoffService(self.db).create_order(
                actor, WriteoffOrderCreate(**order_create)
            )
        except AccountingError as error:
            return self._finalize_action_failure(
                actor,
                action_id,
                action["book_id"],
                f"核销草稿单创建失败：{error.detail}",
            )
        except Exception as error:  # noqa: BLE001
            return self._finalize_action_failure(
                actor,
                action_id,
                action["book_id"],
                f"写动作结果未知（{type(error).__name__}），不会自动重试；"
                f"请回查原核销单，幂等键 {order_create.get('idempotency_key')}",
            )
        normalized = result
        if isinstance(result, dict) and isinstance(result.get("order"), dict):
            normalized = {
                "order": result["order"],
                "replayed": bool(result.get("replay")),
                "path": "writeoff.create_order",
                "idempotency_key": order_create.get("idempotency_key"),
                "write_off": False,
                "auto_posting": False,
                "auto_approval": False,
            }
        return self._finalize_action_success(
            actor, action_id, action["book_id"], normalized, payload
        )

    def _confirm_replay(self, actor, action_id, receipt_row):
        with self.db.transaction(actor=actor) as conn:
            action = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            finding = conn.execute(
                "SELECT * FROM agent_findings WHERE id=?", (action["finding_id"],)
            ).fetchone()
            result = (
                json.loads(receipt_row["result_json"])
                if receipt_row["status"] != "failed" and receipt_row["result_json"]
                else None
            )
            return {
                "action": self._action_view(action),
                "receipt": self._receipt_view(receipt_row),
                "finding": self._finding_view(finding),
                "result": result,
                "replayed": True,
                "status": receipt_row["status"],
                "error": receipt_row["error"],
            }

    def confirm_action(self, actor, action_id, payload: ActionConfirm):
        if payload.confirmed is not True:
            raise AccountingError("必须明确确认（confirmed=true）后才能执行写动作", 409)
        with self.db.transaction(actor=actor) as conn:
            action = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            if action is None:
                raise AccountingError("写动作不存在或无权访问", 404)
            book = self.access.book(conn, actor, action["book_id"], "edit")
            receipt = conn.execute(
                "SELECT * FROM agent_action_receipts WHERE firm_id=? AND company_id=? "
                "AND idempotency_key=?",
                (book["firm_id"], book["company_id"], payload.idempotency_key),
            ).fetchone()
        if receipt is not None:
            if receipt["action_id"] != action_id:
                raise AccountingError("幂等键已用于其他写动作，请更换幂等键", 409)
            return self._confirm_replay(actor, action_id, receipt)
        company_id = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, action["book_id"], "edit")
            action = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            finding = conn.execute(
                "SELECT * FROM agent_findings WHERE id=?", (action["finding_id"],)
            ).fetchone()
            if action["fingerprint"] != payload.fingerprint:
                raise AccountingError("写动作指纹不一致，预览内容可能已变化，请重新预览", 409)
            if action["status"] == "confirmed":
                raise AccountingError("该动作已执行完成，不会重复执行；请查询原执行回执", 409)
            if action["status"] == "confirm_failed":
                raise AccountingError("该动作上次执行失败，不会自动重试；请重新预览并确认", 409)
            if action["status"] == "confirming":
                raise AccountingError("该动作正在执行中，请稍后查询执行回执，不会重复执行", 409)
            at = now()
            now_dt = _parse_dt(at)
            expires_dt = _parse_dt(action["expires_at"])
            pending_error = None
            run_taken_over = self._latest_finding_run_status(conn, finding["id"]) == "taken_over"
            if run_taken_over:
                if action["status"] == "prepared":
                    conn.execute(
                        "UPDATE agent_actions SET status='expired', error=?, "
                        "version=version+1 WHERE id=?",
                        ("运行已由人工接管，原写动作失效", action_id),
                    )
                    self._event(
                        conn,
                        actor,
                        book,
                        "action_expired",
                        finding_id=action["finding_id"],
                        action_id=action_id,
                        note="运行已由人工接管，原写动作失效，未执行写动作",
                        payload={"reason": "run_taken_over"},
                    )
                pending_error = AccountingError(
                    "该发现所属运行已由人工接管，原写动作不可执行；请人工办理或重新发起调查", 409
                )
            elif action["status"] != "prepared" or (expires_dt and now_dt and now_dt > expires_dt):
                conn.execute(
                    "UPDATE agent_actions SET status='expired', error=?, "
                    "version=version+1 WHERE id=?",
                    ("写动作预览已过期", action_id),
                )
                self._event(
                    conn,
                    actor,
                    book,
                    "action_expired",
                    finding_id=action["finding_id"],
                    action_id=action_id,
                    note="写动作预览已过期，需重新预览",
                    payload={"reason": "expired"},
                )
                pending_error = AccountingError("写动作预览已过期，请重新预览并确认", 409)
            elif (
                finding["status"] != "suggested"
                or finding["version"] != action["expected_finding_version"]
            ):
                conn.execute(
                    "UPDATE agent_actions SET status='expired', error=?, "
                    "version=version+1 WHERE id=?",
                    ("建议状态或版本已变化", action_id),
                )
                self._event(
                    conn,
                    actor,
                    book,
                    "action_expired",
                    finding_id=action["finding_id"],
                    action_id=action_id,
                    note="建议状态或版本已变化，原预览失效",
                    payload={"reason": "stale_finding"},
                )
                pending_error = AccountingError("建议状态或版本已变化，请重新预览并确认", 409)
            else:
                cursor = conn.execute(
                    "UPDATE agent_actions SET status='confirming', idempotency_key=?, "
                    "version=version+1 WHERE id=? AND status='prepared'",
                    (payload.idempotency_key, action_id),
                )
                if cursor.rowcount != 1:
                    raise AccountingError("该动作正在执行中，不会重复执行", 409)
                self._event(
                    conn,
                    actor,
                    book,
                    "action_confirming",
                    finding_id=action["finding_id"],
                    action_id=action_id,
                    note="收到人工明确确认，开始执行写动作（幂等键已登记）",
                    payload={"idempotency_key": payload.idempotency_key},
                )
                action = conn.execute(
                    "SELECT * FROM agent_actions WHERE id=?", (action_id,)
                ).fetchone()
        if pending_error is not None:
            raise pending_error
        confirm_payload = json.loads(finding["payload_json"]) if finding["payload_json"] else {}
        confirm_investigation = (
            confirm_payload.get("investigation") if isinstance(confirm_payload, dict) else None
        )
        if isinstance(confirm_investigation, dict) and isinstance(
            confirm_investigation.get("action"), dict
        ):
            return self._confirm_investigation_action(
                actor, action_id, action, finding, confirm_investigation, payload
            )
        if not finding["automation_suggestion_id"]:
            return self._finalize_action_failure(
                actor,
                action_id,
                action["book_id"],
                "该发现没有关联自动化建议，无法执行写动作",
            )
        try:
            result = self.automation.confirm(
                actor,
                finding["automation_suggestion_id"],
                SuggestionConfirm(
                    expected_version=action["expected_suggestion_version"],
                    note=payload.note or "Agent 建议经人工预览确认",
                ),
            )
        except AccountingError as error:
            return self._finalize_action_failure(
                actor, action_id, action["book_id"], str(error.detail)
            )
        except Exception as error:  # noqa: BLE001
            return self._finalize_action_failure(
                actor, action_id, action["book_id"], f"写动作执行异常：{type(error).__name__}"
            )
        if isinstance(result, dict) and isinstance(result.get("result"), dict):
            result = result["result"]
        return self._finalize_action_success(actor, action_id, action["book_id"], result, payload)

    def _finalize_action_failure(self, actor, action_id, book_id, error_text):
        error_text = str(error_text)[:1000]
        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, book_id, "edit")
            action_scope = conn.execute(
                "SELECT company_id FROM agent_actions WHERE id=?", (action_id,)
            ).fetchone()
        company_id = action_scope["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            action = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            at = now()
            conn.execute(
                "UPDATE agent_actions SET status='confirm_failed', error=?, "
                "version=version+1 WHERE id=?",
                (error_text, action_id),
            )
            receipt_id = "aar_" + uuid4().hex[:24]
            conn.execute(
                "INSERT INTO agent_action_receipts(id,firm_id,company_id,book_id,"
                "action_id,finding_id,idempotency_key,actor_id,status,result_json,"
                "error,created_at) VALUES(?,?,?,?,?,?,?,?,'failed','',?,?)",
                (
                    receipt_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    action_id,
                    action["finding_id"],
                    action["idempotency_key"] or "",
                    actor.user_id,
                    error_text,
                    at,
                ),
            )
            conn.execute(
                "UPDATE agent_findings SET status='action_failed', error=?, "
                "result_json='', version=version+1, updated_by=?, updated_at=? "
                "WHERE id=?",
                (error_text, actor.user_id, at, action["finding_id"]),
            )
            self._event(
                conn,
                actor,
                book,
                "action_failed",
                finding_id=action["finding_id"],
                action_id=action_id,
                note="写动作执行失败；已记录失败回执，不会自动重发",
                payload={"error": error_text, "auto_retry": False},
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.action.confirm",
                action_id,
                {
                    "finding_id": action["finding_id"],
                    "task_type": action["task_type"],
                    "action_kind": action["action_kind"],
                    "status": "failed",
                    "error": error_text,
                    "auto_retry": False,
                    "idempotency_key": action["idempotency_key"],
                },
            )
        raise AccountingError(f"写动作执行失败并已记录失败回执，不会自动重发：{error_text}", 409)

    def _finalize_action_success(self, actor, action_id, book_id, result, payload):
        result_json = _json(result)
        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, book_id, "edit")
            action_scope = conn.execute(
                "SELECT company_id FROM agent_actions WHERE id=?", (action_id,)
            ).fetchone()
        company_id = action_scope["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            action = conn.execute("SELECT * FROM agent_actions WHERE id=?", (action_id,)).fetchone()
            at = now()
            conn.execute(
                "UPDATE agent_actions SET status='confirmed', result_json=?, error='', "
                "confirmed_by=?, confirmed_at=?, version=version+1 WHERE id=?",
                (result_json, actor.user_id, at, action_id),
            )
            receipt_id = "aar_" + uuid4().hex[:24]
            conn.execute(
                "INSERT INTO agent_action_receipts(id,firm_id,company_id,book_id,"
                "action_id,finding_id,idempotency_key,actor_id,status,result_json,"
                "error,created_at) VALUES(?,?,?,?,?,?,?,?,'succeeded',?,'',?)",
                (
                    receipt_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    action_id,
                    action["finding_id"],
                    action["idempotency_key"],
                    actor.user_id,
                    result_json,
                    at,
                ),
            )
            conn.execute(
                "UPDATE agent_findings SET status='confirmed', result_json=?, "
                "error='', version=version+1, updated_by=?, updated_at=? WHERE id=?",
                (result_json, actor.user_id, at, action["finding_id"]),
            )
            self._event(
                conn,
                actor,
                book,
                "action_confirmed",
                finding_id=action["finding_id"],
                action_id=action_id,
                note="写动作已人工确认并执行成功（仅草稿/仅接受匹配建议）",
                payload={
                    "action_kind": action["action_kind"],
                    "write_off": False,
                    "auto_approval": False,
                    "auto_posting": False,
                },
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.action.confirm",
                action_id,
                {
                    "finding_id": action["finding_id"],
                    "task_type": action["task_type"],
                    "action_kind": action["action_kind"],
                    "status": "succeeded",
                    "idempotency_key": action["idempotency_key"],
                    "write_off": False,
                    "auto_approval": False,
                    "auto_posting": False,
                },
            )
            action_row = conn.execute(
                "SELECT * FROM agent_actions WHERE id=?", (action_id,)
            ).fetchone()
            receipt_row = conn.execute(
                "SELECT * FROM agent_action_receipts WHERE id=?", (receipt_id,)
            ).fetchone()
            finding_row = conn.execute(
                "SELECT * FROM agent_findings WHERE id=?", (action["finding_id"],)
            ).fetchone()
            return {
                "action": self._action_view(action_row),
                "receipt": self._receipt_view(receipt_row),
                "finding": self._finding_view(finding_row),
                "result": result,
                "replayed": False,
            }

    # --------------------------------------------------------------- reviews
    def review_finding(self, actor, finding_id, payload: FindingReviewRequest):
        note = (payload.note or "").strip()
        if payload.decision in ("rejected", "corrected") and len(note) < 2:
            raise AccountingError("驳回或修正必须填写 2–500 字原因说明", 422)
        if payload.correction is not None and payload.decision != "corrected":
            raise AccountingError("仅修正决定可以携带 correction", 422)
        if payload.correction is not None and len(_json(payload.correction)) > 20000:
            raise AccountingError("修正内容过大（最多 20000 字符）", 422)
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute("SELECT * FROM agent_findings WHERE id=?", (finding_id,)).fetchone()
            if row is None:
                raise AccountingError("发现不存在或无权访问", 404)
            book = self._book_for_review(conn, actor, row["book_id"])
            if row["status"] not in ("suggested", "manual_review"):
                raise AccountingError("该发现已处理结束，不能重复复核", 409)
            if row["version"] != payload.expected_version:
                raise AccountingError("发现版本已变化，请刷新后重试", 409)
            if payload.decision == "acknowledged" and row["action_kind"]:
                raise AccountingError(
                    "该发现带写动作，请使用动作预览确认或驳回，不能仅确认知悉", 409
                )
            if payload.decision == "corrected" and row["action_kind"]:
                raise AccountingError("该发现带写动作，请使用动作预览确认或驳回，不能直接修正", 409)
            suggestion = None
            if row["automation_suggestion_id"] and payload.decision == "rejected":
                suggestion = self.automation.get_suggestion(actor, row["automation_suggestion_id"])
                if suggestion["status"] not in (
                    "suggested",
                    "manual_review",
                    "rejected",
                ):
                    raise AccountingError(
                        f"对应的自动化建议已处理（状态：{suggestion.get('status_label', suggestion['status'])}），"
                        "请刷新后重试",
                        409,
                    )
        company_id = book["company_id"]
        if suggestion is not None and suggestion["status"] in ("suggested", "manual_review"):
            self.automation.reject(
                actor,
                suggestion["id"],
                SuggestionReject(expected_version=suggestion["version"], reason=note),
            )
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self._book_for_review(conn, actor, row["book_id"])
            row = conn.execute("SELECT * FROM agent_findings WHERE id=?", (finding_id,)).fetchone()
            if row["status"] not in ("suggested", "manual_review"):
                raise AccountingError("该发现已处理结束，不能重复复核", 409)
            if row["version"] != payload.expected_version:
                raise AccountingError("发现版本已变化，请刷新后重试", 409)
            at = now()
            correction_json = _json(payload.correction) if payload.correction is not None else ""
            conn.execute(
                "UPDATE agent_findings SET status=?, reviewed_by=?, reviewed_at=?, "
                "review_decision=?, review_note=?, correction_json=?, "
                "version=version+1, updated_by=?, updated_at=? WHERE id=?",
                (
                    payload.decision,
                    actor.user_id,
                    at,
                    payload.decision,
                    note,
                    correction_json,
                    actor.user_id,
                    at,
                    finding_id,
                ),
            )
            review_id = "agrv_" + uuid4().hex[:24]
            conn.execute(
                "INSERT INTO agent_reviews(id,firm_id,company_id,book_id,finding_id,"
                "decision,note,correction_json,reviewer_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    review_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    finding_id,
                    payload.decision,
                    note,
                    correction_json,
                    actor.user_id,
                    at,
                ),
            )
            self._event(
                conn,
                actor,
                book,
                "review_recorded",
                finding_id=finding_id,
                note=f"人工复核：{REVIEW_DECISIONS[payload.decision]}",
                payload={
                    "decision": payload.decision,
                    "note": note,
                    "correction": payload.correction is not None,
                },
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.finding.review",
                finding_id,
                {
                    "decision": payload.decision,
                    "note": note,
                    "task_type": row["task_type"],
                    "has_correction": payload.correction is not None,
                },
            )
            fresh = conn.execute(
                "SELECT * FROM agent_findings WHERE id=?", (finding_id,)
            ).fetchone()
            review = conn.execute(
                "SELECT * FROM agent_reviews WHERE finding_id=?", (finding_id,)
            ).fetchone()
            return {
                "finding": self._finding_view(fresh),
                "review": self._review_view(review),
                "replayed": False,
            }

    # -------------------------------------------------------------- takeover
    def takeover_run(self, actor, run_id, payload: RunTakeoverRequest):
        with self.db.transaction(actor=actor) as conn:
            run = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            if run is None:
                raise AccountingError("运行记录不存在或无权访问", 404)
            book = self.access.book(conn, actor, run["book_id"], "edit")
            try:
                request_data = json.loads(run["request_json"] or "{}")
            except ValueError:
                request_data = {}
            request_input = request_data.get("input") if isinstance(request_data, dict) else None
            investigation_input = (
                request_input.get("investigation") if isinstance(request_input, dict) else None
            )
            if run["status"] == "running" and not isinstance(investigation_input, dict):
                raise AccountingError("任务仍在执行中，无法接管", 409)
            if run["status"] == "taken_over":
                raise AccountingError("该运行已由人工接管，不能重复接管", 409)
        verification = None
        if isinstance(investigation_input, dict):
            period = investigation_input.get("period") or book["period"]
            expected = investigation_input.get("expected_version")
            try:
                current_source = business_investigation.current_source_version(
                    self,
                    actor,
                    book,
                    investigation_input.get("kind"),
                    investigation_input.get("target_id"),
                    period,
                )
                matches = (
                    None
                    if not expected
                    else bool(current_source == expected or current_source[:16] == expected)
                )
                verification = {
                    "book_id": book["id"],
                    "kind": investigation_input.get("kind"),
                    "target_id": investigation_input.get("target_id"),
                    "period": period,
                    "expected_version": expected,
                    "current_source_version": current_source,
                    "source_matches_expected": matches,
                    "source_changed_since_expected": bool(matches is False),
                }
            except AccountingError as error:
                verification = {
                    "book_id": book["id"],
                    "kind": investigation_input.get("kind"),
                    "target_id": investigation_input.get("target_id"),
                    "period": period,
                    "expected_version": expected,
                    "current_source_version": None,
                    "source_matches_expected": None,
                    "source_changed_since_expected": False,
                    "source_error": str(error.detail),
                }
        company_id = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, run["book_id"], "edit")
            row = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise AccountingError("运行记录不存在或无权访问", 404)
            if row["status"] == "taken_over":
                raise AccountingError("该运行已由人工接管，不能重复接管", 409)
            if row["status"] == "running" and not isinstance(investigation_input, dict):
                raise AccountingError("任务仍在执行中，无法接管", 409)
            at = now()
            cursor = conn.execute(
                "UPDATE agent_runs SET status='taken_over', taken_over_by=?, "
                "taken_over_at=?, takeover_reason=?, finished_at=COALESCE(finished_at, ?) "
                "WHERE id=? AND status=? AND taken_over_by IS NULL",
                (actor.user_id, at, payload.reason, at, run_id, row["status"]),
            )
            if cursor.rowcount != 1:
                fresh = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
                if fresh is not None and fresh["status"] == "taken_over":
                    raise AccountingError("该运行已由人工接管，不能重复接管", 409)
                raise AccountingError("运行状态已变化，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book,
                "run_taken_over",
                run_id=run_id,
                note="人工接管运行",
                payload={
                    "reason": payload.reason,
                    "previous_status": row["status"],
                    "takeover_verification": verification,
                },
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.run.takeover",
                run_id,
                {
                    "reason": payload.reason,
                    "previous_status": row["status"],
                    "takeover_verification": verification,
                },
            )
            fresh = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            detail = self._run_detail(conn, book, fresh, actor=actor)
            detail["takeover_verification"] = verification
            return detail

    # ------------------------------------------------------ evaluation/overview
    def evaluation(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            scope = (book["firm_id"], book["company_id"], book_id)
            run_rows = conn.execute(
                "SELECT status, task_type FROM agent_runs WHERE firm_id=? AND "
                "company_id=? AND book_id=?",
                scope,
            ).fetchall()
            finding_rows = conn.execute(
                "SELECT status, task_type, action_kind, exception_item_id FROM "
                "agent_findings WHERE firm_id=? AND company_id=? AND book_id=?",
                scope,
            ).fetchall()
            review_rows = conn.execute(
                "SELECT decision FROM agent_reviews WHERE firm_id=? AND company_id=? AND book_id=?",
                scope,
            ).fetchall()
            action_rows = conn.execute(
                "SELECT status FROM agent_actions WHERE firm_id=? AND company_id=? AND book_id=?",
                scope,
            ).fetchall()
        runs_by_status = {status: 0 for status in TASK_STATUSES}
        runs_by_task = {task: 0 for task in TASK_TYPES}
        for row in run_rows:
            runs_by_status[row["status"]] = runs_by_status.get(row["status"], 0) + 1
            runs_by_task[row["task_type"]] = runs_by_task.get(row["task_type"], 0) + 1
        findings_by_status = {status: 0 for status in FINDING_STATUSES}
        findings_by_task = {task: 0 for task in TASK_TYPES}
        for row in finding_rows:
            findings_by_status[row["status"]] = findings_by_status.get(row["status"], 0) + 1
            findings_by_task[row["task_type"]] = findings_by_task.get(row["task_type"], 0) + 1
        finding_total = len(finding_rows)
        auto_count = sum(1 for row in finding_rows if row["action_kind"])
        manual_count = finding_total - auto_count
        exception_linked = sum(1 for row in finding_rows if row["exception_item_id"])
        decisions = [row["decision"] for row in review_rows]
        reviews = {
            "total": len(decisions),
            "acknowledged": decisions.count("acknowledged"),
            "rejected": decisions.count("rejected"),
            "corrected": decisions.count("corrected"),
        }
        reviewed = reviews["acknowledged"] + reviews["rejected"] + reviews["corrected"]
        reviews["reviewed"] = reviewed
        reviews["accuracy"] = (
            round((reviews["acknowledged"] + reviews["corrected"]) / reviewed, 4)
            if reviewed
            else None
        )
        reviews["corrected_rate"] = round(reviews["corrected"] / reviewed, 4) if reviewed else None
        reviews["rejection_rate"] = round(reviews["rejected"] / reviewed, 4) if reviewed else None
        action_by_status = {status: 0 for status in ACTION_STATUSES}
        for row in action_rows:
            action_by_status[row["status"]] = action_by_status.get(row["status"], 0) + 1
        terminal_actions = action_by_status["confirmed"] + action_by_status["confirm_failed"]
        actions = {
            "total": len(action_rows),
            "prepared": action_by_status["prepared"],
            "confirming": action_by_status["confirming"],
            "confirmed": action_by_status["confirmed"],
            "confirm_failed": action_by_status["confirm_failed"],
            "expired": action_by_status["expired"],
            "confirmation_success_rate": (
                round(action_by_status["confirmed"] / terminal_actions, 4)
                if terminal_actions
                else None
            ),
        }
        human_correction_rate = {
            "value": reviews["corrected_rate"],
            "numerator": reviews["corrected"],
            "denominator": reviewed,
            "source": "agent_reviews_fact_table",
            "definition": "已修正 ÷ 已复核（已知悉+驳回+修正）；分母为 0 返回 null；"
            "合成标注基线不含人工修正记录，不参与该指标计算",
        }
        return {
            "book_id": book_id,
            "evaluation_mode": "fact_based_synthetic_baseline",
            "metrics_source": "agent_facts",
            "baseline_metrics_source": "synthetic_labeled_baseline",
            "model_used": False,
            "generated_at": now(),
            "runs": {
                "total": len(run_rows),
                "completed": runs_by_status.get("completed", 0),
                "degraded": runs_by_status.get("degraded", 0),
                "failed": runs_by_status.get("failed", 0),
                "taken_over": runs_by_status.get("taken_over", 0),
                "running": runs_by_status.get("running", 0),
                "by_status": runs_by_status,
                "by_task": runs_by_task,
            },
            "findings": {
                "total": finding_total,
                "suggested": findings_by_status.get("suggested", 0),
                "manual_review": findings_by_status.get("manual_review", 0),
                "confirmed": findings_by_status.get("confirmed", 0),
                "action_failed": findings_by_status.get("action_failed", 0),
                "rejected": findings_by_status.get("rejected", 0),
                "acknowledged": findings_by_status.get("acknowledged", 0),
                "corrected": findings_by_status.get("corrected", 0),
                "by_status": findings_by_status,
                "by_task": findings_by_task,
                "auto": auto_count,
                "manual": manual_count,
                "auto_suggestion_rate": round(auto_count / finding_total, 4)
                if finding_total
                else None,
                "manual_review_rate": round(manual_count / finding_total, 4)
                if finding_total
                else None,
                "exception_linked": exception_linked,
            },
            "reviews": reviews,
            "actions": actions,
            "human_correction_rate": human_correction_rate,
            "synthetic_baseline": synthetic_baseline_report(),
            "model_gateway": self.model_gateway.status(),
            "cost": self._cost_summary(),
            "definitions": {
                "auto": "发现带写动作（action_kind 非空，须人工预览确认）",
                "manual": "发现无写动作（只读建议或转人工，须人工复核/处理）",
                "auto_suggestion_rate": "auto ÷ 发现总数；分母为 0 时为 null",
                "manual_review_rate": "manual ÷ 发现总数；分母为 0 时为 null",
                "accuracy": "事实表准确率（已知悉 + 已修正）÷ 已复核（已知悉 + 驳回 + 修正）；"
                "分母为 0 时为 null；合成标注基线准确率见 synthetic_baseline.metrics.accuracy",
                "corrected_rate": "已修正 ÷ 已复核",
                "rejection_rate": "已驳回 ÷ 已复核",
                "confirmation_success_rate": "已确认执行 ÷（已确认执行 + 执行失败）",
                "human_correction_rate": "已修正 ÷ 已复核（agent_reviews 事实表）；"
                "分母为 0 时为 null；标注合成基线不含人工修正记录",
                "recall": "合成标注基线 TP ÷ (TP+FN)，合法正例未被错误转人工/拒答的比例；"
                "分母为 0 时为 null（见 synthetic_baseline.metrics.recall）",
                "false_block_rate": "合成标注基线 FN ÷ (TP+FN)，合法正例被规则错误转人工/拒答的比例，"
                "等于 1-recall；不同于事实表 manual_review_rate；分母为 0 时为 null",
                "facts_only": "全部指标从 agent_runs/findings/reviews/actions 事实表现场重算，不取埋点，不由模型生成",
                "synthetic_baseline": "六类任务合成标注正/反例基线，确定性规则现场重算，"
                "不调用模型、不使用真实数据、不编造指标；TP/FP/FN/TN 与分母、分子、样本数、按任务细分见该节",
            },
        }

    def overview(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            scope = (book["firm_id"], book["company_id"], book_id)
            run_count = conn.execute(
                "SELECT COUNT(*) AS total FROM agent_runs WHERE firm_id=? AND "
                "company_id=? AND book_id=?",
                scope,
            ).fetchone()["total"]
            open_findings = conn.execute(
                "SELECT COUNT(*) AS total FROM agent_findings WHERE firm_id=? AND "
                "company_id=? AND book_id=? AND status IN ('suggested','manual_review')",
                scope,
            ).fetchone()["total"]
            prepared_actions = conn.execute(
                "SELECT COUNT(*) AS total FROM agent_actions WHERE firm_id=? AND "
                "company_id=? AND book_id=? AND status IN ('prepared','confirming')",
                scope,
            ).fetchone()["total"]
        policy = self._policy_snapshot(actor, book_id)
        evaluation = self.evaluation(actor, book_id)
        return {
            "book_id": book_id,
            "tools": tool_registry.list_tools(),
            "principles": list(tool_registry.PRINCIPLES),
            "policy": policy,
            "evaluation": evaluation,
            "counts": {
                "runs": run_count,
                "open_findings": open_findings,
                "prepared_actions": prepared_actions,
            },
            "model_gateway": self.model_gateway.status(),
            "cost": self._cost_summary(),
            "human_gate": True,
            "model_used": False,
            "generated_at": now(),
        }
