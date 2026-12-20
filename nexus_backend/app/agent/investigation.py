"""OPT11 业务中的 Agent 调查（确定性、只读、证据驱动）。

- 只通过既有服务/表读取事实，不调用模型，不自动执行任何正式业务操作。
- 每步重验权限、来源版本、预算与运行租约；权限撤销/接管/超时/预算不足时中止并转人工。
- 受控写入只有一个：银行未匹配回执经人工预览确认后调用既有幂等 WriteoffService.create_order
  生成核销草稿单（不确认核销、不生成/过账凭证、不核减往来余额）。
- 跨企业缓存键包含 firm_id/company_id/book_id，绝不共享。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import OrderedDict
from threading import RLock
from typing import Any

from ..accounting.domain import AccountingError
from ..accounting.invariants import money_to_cents
from ..tax_workbench.facts import project as tax_facts_project
from ..writeoff.models import WriteoffSuggestionQuery
from ..writeoff.service import WriteoffService

INVESTIGATION_KIND_TASK = {
    "bank_unmatched": "bank_match",
    "invoice_exception": "expense_reconciliation",
    "close_blocker": "close_attribution",
    "revenue_anomaly": "expense_reconciliation",
    "tax_missing": "tax_policy_qa",
}
KIND_LABELS = {
    "bank_unmatched": "银行未匹配事项",
    "invoice_exception": "发票异常",
    "close_blocker": "月结阻断",
    "revenue_anomaly": "收入异常",
    "tax_missing": "税务缺件",
}
SOURCE_TYPES = {
    "bank_unmatched": "automation",
    "invoice_exception": "analytics_reimbursement",
    "close_blocker": "close_report",
    "revenue_anomaly": "analytics_reimbursement",
    "tax_missing": "tax_policy",
}
TASK_KINDS = {
    "bank_match": ("bank_unmatched",),
    "expense_reconciliation": ("invoice_exception", "revenue_anomaly"),
    "close_attribution": ("close_blocker",),
    "tax_policy_qa": ("tax_missing",),
}
STOP_LABELS = {
    "budget_exhausted": "预算不足",
    "timeout": "超时",
    "permission_revoked": "权限已撤销",
    "source_changed": "来源已变化",
    "source_stale": "来源版本失效",
    "unsupported_amount": "叙述含无依据金额",
    "source_unavailable": "来源不可用",
    "lease_lost": "租约失效",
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

# 仅缓存只读快照，键严格包含 firm/company/book；跨企业不共享。
# 有界 LRU + TTL：默认最多 256 条、5 分钟过期，可通过模块常量配置。
# 注意：调查结论/写动作始终从数据库重读来源并重验版本；缓存仅保存只读快照，
# 淘汰或过期后必须重新计算，绝不返回旧快照替代来源。
INVESTIGATION_CACHE_MAX_ENTRIES = 256
INVESTIGATION_CACHE_TTL_SECONDS = 300.0
_CACHE: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
_CACHE_LOCK = RLock()


def cache_key(firm_id: str, company_id: str, book_id: str, kind: str, target_id: str, version: str):
    return (firm_id, company_id, book_id, kind, target_id, version)


def cache_clear():
    with _CACHE_LOCK:
        _CACHE.clear()


def cache_snapshot():
    now = _cache_now()
    with _CACHE_LOCK:
        _prune_expired_locked(now)
        return {key: entry["value"] for key, entry in _CACHE.items()}


def _cache_now() -> float:
    return time.monotonic()


def _prune_expired_locked(now: float):
    expired = [key for key, entry in _CACHE.items() if now >= entry["expires_at"]]
    for key in expired:
        _CACHE.pop(key, None)


def _cache_get(key):
    now = _cache_now()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            return None
        if now >= entry["expires_at"]:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return entry["value"]


def _cache_put(key, value):
    now = _cache_now()
    max_entries = int(INVESTIGATION_CACHE_MAX_ENTRIES)
    ttl = float(INVESTIGATION_CACHE_TTL_SECONDS)
    with _CACHE_LOCK:
        _prune_expired_locked(now)
        if max_entries <= 0 or ttl <= 0:
            _CACHE.pop(key, None)
            return value
        _CACHE[key] = {"value": value, "expires_at": now + ttl}
        _CACHE.move_to_end(key)
        while len(_CACHE) > max_entries:
            _CACHE.popitem(last=False)
    return value


def _hash(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _money(cents: int) -> str:
    cents = int(cents)
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def _rv(row, key, default=None):
    if row is None:
        return default
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return default if value is None else value


class InvestigationStop(Exception):
    """调查中止（权限/预算/超时/来源/无依据金额等），转人工且不生成写动作。"""

    def __init__(self, code: str, message: str, http_status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class InvestigationLeaseLost(Exception):
    """运行已被人工接管或租约失效，迟到结果必须丢弃。"""


def _collect_cents(value, out: set):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.endswith("_cents") and isinstance(item, int):
                out.add(item)
            else:
                _collect_cents(item, out)
    elif isinstance(value, list):
        for item in value:
            _collect_cents(item, out)


def _bank_version(conn, book_id: str, target_id: str) -> str:
    receipt = conn.execute(
        "SELECT * FROM writeoff_receipts WHERE id=? AND book_id=?", (target_id, book_id)
    ).fetchone()
    if receipt is not None:
        payload = {
            "target": "receipt",
            "receipt": {
                key: receipt[key]
                for key in receipt.keys()
                if key not in ("created_at", "created_by")
            },
            "items": [
                dict(row)
                for row in conn.execute(
                    "SELECT i.id,i.status,i.amount_cents,i.counterparty_id,i.control_account_id,"
                    "i.control_account_version,i.original_date,i.due_date,"
                    "CAST(r.cents AS BIGINT) AS remaining_cents "
                    "FROM subledger_items i JOIN c01_item_residuals r ON r.id=i.id AND r.book_id=i.book_id "
                    "WHERE i.book_id=? AND i.status IN ('open','partial') AND r.cents>0 "
                    "ORDER BY i.id",
                    (book_id,),
                ).fetchall()
            ],
        }
        return _hash(payload)
    line = conn.execute(
        "SELECT * FROM bank_statement_lines WHERE id=? AND book_id=?", (target_id, book_id)
    ).fetchone()
    if line is not None:
        meta = conn.execute(
            "SELECT * FROM writeoff_statement_meta WHERE line_id=?", (target_id,)
        ).fetchone()
        receipts = conn.execute(
            "SELECT id,state,matched_line_id FROM writeoff_receipts WHERE book_id=? ORDER BY id",
            (book_id,),
        ).fetchall()
        payload = {
            "target": "statement_line",
            "line": dict(line),
            "meta": dict(meta) if meta is not None else None,
            "receipts": [dict(row) for row in receipts],
        }
        return _hash(payload)
    return _hash({"target": "missing", "book_id": book_id, "target_id": target_id})


def _invoice_item(db, conn, actor, book_id, target_id):
    from ..exception_pool.service import ExceptionPoolService

    row = conn.execute(
        "SELECT * FROM exception_pool_items WHERE id=? AND book_id=?", (target_id, book_id)
    ).fetchone()
    if row is not None:
        ExceptionPoolService(db)._require_item_scope(conn, actor, row)
    return row


def _invoice_version(db, conn, actor, book_id: str, target_id: str) -> str:
    row = _invoice_item(db, conn, actor, book_id, target_id)
    if row is None:
        return _hash({"target": "missing", "book_id": book_id, "target_id": target_id})
    return _hash({"target": "exception_pool_item", "row": dict(row)})


def _close_version(conn, book_id: str, target_id: str) -> str:
    row = _load_close_run(conn, book_id, target_id)
    if row is None:
        return _hash({"target": "missing", "book_id": book_id, "target_id": target_id})
    return _hash({"target": "internal_close_run", "row": row})


def _load_close_run(conn, book_id: str, target_id: str):
    row = conn.execute(
        "SELECT * FROM internal_close_runs WHERE id=? AND book_id=?", (target_id, book_id)
    ).fetchone()
    return dict(row) if row is not None else None


def _revenue_payload(service, actor, book_id: str, period: str) -> dict:
    try:
        result = service.analytics.revenue_recon(actor, book_id, period)
    except AccountingError as error:
        return {"error": str(getattr(error, "detail", error)), "period": period}
    return {
        "period": period,
        "differences": result.get("differences"),
        "aggregate": result.get("aggregate_differences"),
        "checks": result.get("checks"),
        "month_end": (result.get("month_end_checklist") or {}).get("ready"),
    }


def _tax_payload(service, actor, book_id: str, period: str) -> dict:
    with service.db.transaction(actor=actor) as conn:
        book_row = service.access.book(conn, actor, book_id, "read")
        facts = tax_facts_project(conn, book_row, period)
        kinds = {}
        for key, fact in (facts.get("kinds") or {}).items():
            kinds[key] = {
                "supported": fact.get("supported"),
                "external_state": fact.get("external_state"),
                "external_verified": fact.get("external_verified"),
                "pending_manual": fact.get("pending_manual"),
                "stages": {
                    stage_key: {
                        "status": stage.get("status"),
                        "done": stage.get("done"),
                        "reason": stage.get("reason"),
                    }
                    for stage_key, stage in (fact.get("stages") or {}).items()
                },
            }
        return kinds


def current_source_version(
    service, actor, book, kind: str, target_id: str, period: str | None = None
) -> str:
    """重算来源版本（只读）。预览/确认与调查每步都用它检测来源变化。"""
    period = period or book["period"]
    if kind == "bank_unmatched":
        with service.db.transaction(actor=actor) as conn:
            book_row = service.access.book(conn, actor, book["id"], "read")
            return _bank_version(conn, book_row["id"], target_id)
    if kind == "invoice_exception":
        with service.db.transaction(actor=actor) as conn:
            book_row = service.access.book(conn, actor, book["id"], "read")
            return _invoice_version(service.db, conn, actor, book_row["id"], target_id)
    if kind == "close_blocker":
        with service.db.transaction(actor=actor) as conn:
            book_row = service.access.book(conn, actor, book["id"], "read")
            return _close_version(conn, book_row["id"], target_id)
    if kind == "revenue_anomaly":
        return _hash(_revenue_payload(service, actor, book["id"], period))
    if kind == "tax_missing":
        return _hash(_tax_payload(service, actor, book["id"], period))
    raise AccountingError("未知的调查类型", 422)


class Investigation:
    def __init__(self, service, actor, book, task_type, inv, run_id):
        self.service = service
        self.actor = actor
        self.book = book
        self.task_type = task_type
        self.inv = inv
        self.run_id = run_id
        self.kind = inv.kind
        self.target_id = inv.target_id
        self.period = inv.period or book["period"]
        self.capability = "edit" if self.kind == "bank_unmatched" else "read"
        self.started = time.monotonic()
        self.deadline = self.started + (inv.timeout_ms / 1000.0)
        self.used = 0
        self.stages: list[dict] = []
        self.evidence: list[dict] = []
        self.differences: list[dict] = []
        self.unchecked: list[str] = []
        self.allowed_cents: set[int] = set()
        self.data: dict = {}
        self.action: dict | None = None
        self.owner: dict = {"role": "accountant", "user_id": None, "label": "核算会计"}
        self.next_step = ""
        self.entry: dict = {}
        self.conclusion = {"state": "abstain", "label": "待调查", "text": ""}
        self.source_version_value = ""
        self.confidence = 0.0
        self.finding_status = "manual_review"
        self.title = ""
        self.rule_suffix = "ready"
        self.narrative = ""
        self.narrative_guard = None

    # ---------------------------------------------------------------- guards
    def guard(self, stage: str, label: str):
        self.used += 1
        if self.used > self.inv.max_steps:
            raise InvestigationStop(
                "budget_exhausted",
                f"调查预算不足（预算 {self.inv.max_steps} 步，已尝试第 {self.used} 步），"
                "已中止，不生成写动作，请人工处理",
            )
        if time.monotonic() > self.deadline:
            raise InvestigationStop(
                "timeout",
                f"调查超时（时限 {self.inv.timeout_ms} 毫秒），已中止，不生成写动作，请人工处理",
            )
        try:
            with self.service.db.transaction(actor=self.actor) as conn:
                self.service.access.book(conn, self.actor, self.book["id"], self.capability)
        except AccountingError as error:
            raise InvestigationStop(
                "permission_revoked",
                "权限已撤销或无权访问，调查中止，未生成写动作或发现，请人工处理",
                error.status,
            ) from None
        with self.service.db.transaction(actor=self.actor) as conn:
            row = conn.execute(
                "SELECT status FROM agent_runs WHERE id=?", (self.run_id,)
            ).fetchone()
            if row is not None and row["status"] != "running":
                raise InvestigationLeaseLost("任务已被人工接管或租约失效，迟到结果已丢弃")
        hook = getattr(self.service, "_investigation_hook", None)
        if callable(hook):
            hook(
                stage,
                {
                    "run_id": self.run_id,
                    "book_id": self.book["id"],
                    "task_type": self.task_type,
                    "kind": self.kind,
                    "target_id": self.target_id,
                    "step": self.used,
                    "actor_id": self.actor.user_id,
                },
            )
        if self.source_version_value:
            current = current_source_version(
                self.service, self.actor, self.book, self.kind, self.target_id, self.period
            )
            if current != self.source_version_value:
                raise InvestigationStop(
                    "source_changed",
                    "来源在调查过程中发生变化，调查中止，未生成写动作，请重新发起调查",
                )
        self.stages.append(
            {
                "stage": stage,
                "label": label,
                "status": "ok",
                "budget_used": self.used,
                "budget_limit": self.inv.max_steps,
                "elapsed_ms": int((time.monotonic() - self.started) * 1000),
            }
        )

    def _version(self) -> str:
        return current_source_version(
            self.service, self.actor, self.book, self.kind, self.target_id, self.period
        )

    def _check_expected_version(self):
        if not self.source_version_value:
            self.source_version_value = self._version()
        expected = (self.inv.expected_version or "").strip()
        if expected and expected not in (
            self.source_version_value,
            self.source_version_value[:16],
        ):
            raise InvestigationStop(
                "source_stale",
                f"来源版本已变化（期望 {expected[:32]}，实际 {self.source_version_value[:16]}…），"
                "请重新发起调查",
            )

    # -------------------------------------------------------------- evidence
    def _ev(self, *, id, label, object_type, object_id, version, detail="", href=""):
        entry = {
            "id": id,
            "label": label,
            "object_type": object_type,
            "object_id": object_id,
            "version": str(version),
            "detail": detail,
            "href": href,
        }
        self.evidence.append(entry)
        return entry

    def _diff(self, *, id, label, detail, blocking=False, **extra):
        item = {"id": id, "label": label, "detail": detail, "blocking": bool(blocking)}
        item.update(extra)
        self.differences.append(item)

    def _narrative(self):
        text = (self.inv.narrative or "").strip()
        if not text:
            return
        unsupported = []
        for match in re.finditer(
            r"(?:¥|￥)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)|([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*元",
            text,
        ):
            raw = (match.group(1) or match.group(2) or "").replace(",", "")
            try:
                cents = money_to_cents(raw)
            except ValueError:
                unsupported.append(raw)
                continue
            if cents not in self.allowed_cents:
                unsupported.append(raw)
        if unsupported:
            self.narrative = text
            self.narrative_guard = {
                "submitted": True,
                "accepted": False,
                "unsupported_amounts": unsupported[:5],
                "reason": "叙述包含无依据金额，已弃权，不采纳该叙述",
            }
            raise InvestigationStop(
                "unsupported_amount",
                "调查叙述包含无依据金额（"
                + "、".join(unsupported[:3])
                + "），已弃权，不采纳该叙述，不生成写动作",
            )
        self.narrative = text
        self.narrative_guard = {
            "submitted": True,
            "accepted": True,
            "unsupported_amounts": [],
            "reason": "",
        }
        self.conclusion["text"] = (self.conclusion["text"] + f" 调查叙述：{text}").strip()

    # ---------------------------------------------------------------- outcome
    def _entry_payload(self, action):
        return {
            "investigation": {
                "kind": self.kind,
                "kind_label": KIND_LABELS[self.kind],
                "target_id": self.target_id,
                "period": self.period,
                "source_version": self.source_version_value,
                "expected_version": self.inv.expected_version,
                "conclusion": self.conclusion,
                "differences": self.differences,
                "evidence": self.evidence,
                "unchecked": self.unchecked,
                "owner": self.owner,
                "next_step": self.next_step,
                "entry": self.entry,
                "budget": {"limit": self.inv.max_steps, "used": self.used},
                "timeout_ms": self.inv.timeout_ms,
                "stages": self.stages,
                "action": action,
                "auto_execute": False,
                "auto_approval": False,
                "auto_posting": False,
                "human_confirmation_required": bool(action),
                "model_used": False,
                "narrative_guard": self.narrative_guard,
            }
        }

    def _steps(self, failed: dict | None = None):
        items = []
        for stage in self.stages:
            items.append(
                {
                    "tool_name": self.task_type,
                    "status": "ok",
                    "detail": {
                        "tool": self.task_type,
                        "investigation_kind": self.kind,
                        "budget_limit": self.inv.max_steps,
                        **stage,
                    },
                }
            )
        if failed is not None:
            items.append(
                {
                    "tool_name": self.task_type,
                    "status": "degraded",
                    "detail": {
                        "tool": self.task_type,
                        "investigation_kind": self.kind,
                        "budget_limit": self.inv.max_steps,
                        **failed,
                    },
                }
            )
        if not items:
            items.append(
                {
                    "tool_name": self.task_type,
                    "status": "degraded" if failed is not None else "ok",
                    "detail": {
                        "tool": self.task_type,
                        "investigation_kind": self.kind,
                        "stage": failed.get("stage") if failed else "investigation",
                        "budget_limit": self.inv.max_steps,
                    },
                }
            )
        return items

    def _summary(self, state: str, extra: dict | None = None):
        base = {
            "tool": self.task_type,
            "investigation_kind": self.kind,
            "kind_label": KIND_LABELS[self.kind],
            "target_id": self.target_id,
            "period": self.period,
            "source_version": self.source_version_value,
            "conclusion_state": self.conclusion.get("state"),
            "differences_count": len(self.differences),
            "evidence_count": len(self.evidence),
            "unchecked_count": len(self.unchecked),
            "action_available": bool(self.action),
            "proposed_status": state,
            "auto_execution": False,
            "auto_approval": False,
            "auto_posting": False,
            "model_used": False,
            "read_only": True,
        }
        if extra:
            base.update(extra)
        return base

    def _finding_spec(self, *, status, confidence, rule_suffix, title, summary, error=""):
        payload = self._entry_payload(self.action)
        rule_id = f"agent.investigation.{self.kind}.{rule_suffix}"[:80]
        dedup = (
            f"agent:inv:{self.kind}:{self.target_id}:{rule_suffix}:{self.source_version_value[:16]}"
        )[:200]
        evidence = {
            "rule_id": rule_id,
            "kind": self.kind,
            "source_version": self.source_version_value,
            "evidence": self.evidence,
            "differences": self.differences,
            "unchecked": self.unchecked,
            "rules": "确定性只读调查；证据均来自既有业务表，不调用模型、不投票、缺依据弃权",
            "model_used": False,
            "links": [
                {
                    "kind": "evidence",
                    "id": item["id"],
                    "href": item["href"],
                    "label": item["label"],
                }
                for item in self.evidence
                if item.get("href")
            ],
        }
        return {
            "task_type": self.task_type,
            "dedup_key": dedup,
            "status": status,
            "confidence": float(confidence),
            "confidence_band": "high" if confidence >= 0.8 else "low",
            "rule_id": rule_id,
            "title": title[:200],
            "summary": summary[:2000],
            "source_type": SOURCE_TYPES[self.kind],
            "source_ref": f"{self.kind}:{self.target_id}:{self.source_version_value[:16]}"[:500],
            "payload": payload,
            "evidence": evidence,
            "action_kind": "create_draft" if self.action else None,
            "requires_confirmation": bool(self.action),
            "automation_suggestion_id": None,
            "exception_item_id": None,
            "result": None,
            "error": error[:1000],
            "escalate": False,
        }

    def _success_outcome(self):
        payload = self._entry_payload(self.action)
        summary = self._summary("suggested" if self.action else self.finding_status)
        payload["investigation"]["summary"] = summary
        spec = self._finding_spec(
            status="suggested" if self.action else self.finding_status,
            confidence=self.confidence,
            rule_suffix=self.rule_suffix,
            title=self.title or f"{KIND_LABELS[self.kind]}调查结论",
            summary=self.conclusion["text"],
        )
        return {
            "status": "completed",
            "degraded_reason": "",
            "summary": summary,
            "steps": self._steps(),
            "findings": [spec],
        }

    def _stop_outcome(self, stop: InvestigationStop):
        if stop.code == "permission_revoked":
            self.evidence = []
            self.differences = []
            self.unchecked = ["权限撤销后未继续读取任何业务数据"]
            self.owner = {"role": "administrator", "user_id": None, "label": "账套管理员"}
            self.entry = {"route": "", "target_id": self.target_id, "label": "返回原事项"}
        elif stop.code == "source_stale":
            self.unchecked = self.unchecked or ["来源版本已变化，未基于旧版本生成任何写动作"]
        else:
            if not self.unchecked:
                self.unchecked = ["因调查中止，后续检查未完成"]
            else:
                self.unchecked = list(self.unchecked) + ["因调查中止，后续检查未完成"]
        self.source_version_value = self.source_version_value or _hash(
            {"kind": self.kind, "target_id": self.target_id, "stop": stop.code}
        )
        self.conclusion = {
            "state": "abstain"
            if stop.code not in ("source_changed", "source_stale")
            else "conflict",
            "label": STOP_LABELS.get(stop.code, "已中止"),
            "text": stop.message,
        }
        self.action = None
        self.finding_status = "manual_review"
        self.confidence = 0.0
        self.rule_suffix = stop.code
        self.title = f"{KIND_LABELS[self.kind]}调查中止（{STOP_LABELS.get(stop.code, stop.code)}）"
        if not self.owner or not self.owner.get("label"):
            self.owner = {"role": "accountant", "user_id": None, "label": "核算会计"}
        if not self.next_step:
            self.next_step = "请人工在原事项入口核实并处理；本调查未生成任何写动作"
        if not self.entry:
            self.entry = {"route": "", "target_id": self.target_id, "label": "返回原事项"}
        failed_stage = {
            "stage": f"stopped:{stop.code}",
            "label": STOP_LABELS.get(stop.code, stop.code),
            "status": "degraded",
            "budget_used": self.used,
            "budget_limit": self.inv.max_steps,
            "elapsed_ms": int((time.monotonic() - self.started) * 1000),
        }
        summary = self._summary(
            "degraded", {"degraded": True, "degraded_code": stop.code, "error": stop.message}
        )
        spec = self._finding_spec(
            status="manual_review",
            confidence=0.0,
            rule_suffix=stop.code,
            title=self.title,
            summary=stop.message,
            error=stop.message,
        )
        return {
            "status": "degraded",
            "degraded_reason": stop.message[:1000],
            "summary": summary,
            "steps": self._steps(failed_stage),
            "findings": [spec],
        }

    def run(self):
        if self.task_type not in TASK_KINDS or self.kind not in TASK_KINDS[self.task_type]:
            raise AccountingError("调查类型与任务类型不匹配", 422)
        try:
            if self.kind == "bank_unmatched":
                self._bank()
            elif self.kind == "invoice_exception":
                self._invoice()
            elif self.kind == "close_blocker":
                self._close()
            elif self.kind == "revenue_anomaly":
                self._revenue()
            elif self.kind == "tax_missing":
                self._tax()
            return self._success_outcome()
        except InvestigationStop as stop:
            if stop.code == "lease_lost":
                raise InvestigationLeaseLost(stop.message) from None
            return self._stop_outcome(stop)

    # ------------------------------------------------------------------ bank
    def _bank(self):
        self.guard("load_target", "加载银行未匹配事项与来源版本")
        self.source_version_value = self._version()
        self._check_expected_version()
        book_id = self.book["id"]
        with self.service.db.transaction(actor=self.actor) as conn:
            book_row = self.service.access.book(conn, self.actor, book_id, self.capability)
            receipt = conn.execute(
                "SELECT * FROM writeoff_receipts WHERE id=? AND book_id=?",
                (self.target_id, book_id),
            ).fetchone()
            line = None
            meta = None
            source_file = None
            receipts_in_book = []
            if receipt is not None:
                if receipt["source_file_id"]:
                    source_file = conn.execute(
                        "SELECT * FROM writeoff_bank_files WHERE id=?", (receipt["source_file_id"],)
                    ).fetchone()
            else:
                line = conn.execute(
                    "SELECT * FROM bank_statement_lines WHERE id=? AND book_id=?",
                    (self.target_id, book_id),
                ).fetchone()
                if line is not None:
                    meta = conn.execute(
                        "SELECT * FROM writeoff_statement_meta WHERE line_id=?", (self.target_id,)
                    ).fetchone()
                    receipts_in_book = [
                        dict(row)
                        for row in conn.execute(
                            "SELECT id,receipt_no,state,matched_line_id FROM writeoff_receipts "
                            "WHERE book_id=? ORDER BY id",
                            (book_id,),
                        ).fetchall()
                    ]
        self.data = {
            "book_id": book_id,
            "book_period": book_row["period"],
            "receipt": dict(receipt) if receipt is not None else None,
            "source_file": dict(source_file) if source_file is not None else None,
            "line": dict(line) if line is not None else None,
            "meta": dict(meta) if meta is not None else None,
            "receipts": receipts_in_book,
        }
        _collect_cents(self.data, self.allowed_cents)

        self.guard("build_evidence", "构建证据、差异与候选分摊")
        href = f"/api/writeoff/overview?book_id={book_id}"
        receipt_data = self.data["receipt"]
        line_data = self.data["line"]
        if receipt_data is None and line_data is None:
            self.conclusion = {
                "state": "abstain",
                "label": "来源缺失",
                "text": f"未找到目标银行回单或流水（目标 {self.target_id} 或不属于当前账套），缺依据不生成结论或写动作。",
            }
            self.owner = {"role": "accountant", "user_id": None, "label": "核算会计/出纳"}
            self.next_step = "请返回核销工作台确认目标回单或银行流水是否存在"
            self.entry = {
                "route": "writeoff",
                "target_id": self.target_id,
                "label": "返回核销工作台",
            }
            self.unchecked = ["目标不存在或不属于当前账套，未读取任何业务数据"]
            self.confidence = 0.85
            self.rule_suffix = "source_missing"
            self.title = "银行未匹配调查：来源缺失"
            return

        if receipt_data is not None:
            version = self.source_version_value[:16]
            self._ev(
                id="receipt",
                label=f"银行回单 {receipt_data.get('receipt_no', '')}",
                object_type="writeoff_receipt",
                object_id=receipt_data["id"],
                version=version,
                detail=(
                    f"银行 {receipt_data.get('bank', '')}，交易日 {receipt_data.get('trade_date', '')}，"
                    f"方向 {receipt_data.get('direction', '')}，金额 {_money(receipt_data.get('amount_cents', 0))}，"
                    f"相对方 {receipt_data.get('counterparty_name', '')}，状态 {receipt_data.get('state', '')}"
                ),
                href=href,
            )
            source_file = self.data["source_file"]
            if source_file is not None:
                self._ev(
                    id="source_file",
                    label=f"银行导入文件 {source_file.get('filename', '')}",
                    object_type="writeoff_bank_file",
                    object_id=source_file["id"],
                    version=str(source_file.get("sha256", ""))[:16] or "v1",
                    detail=f"银行 {source_file.get('bank', '')}，原始文件累计摘要 {str(source_file.get('sha256', ''))[:16]}…",
                    href=href,
                )
            self.owner = {
                "role": "accountant",
                "user_id": receipt_data.get("created_by"),
                "label": "核算会计/出纳（核销经办人）",
            }
            self.entry = {
                "route": "writeoff",
                "target_id": receipt_data["id"],
                "label": "返回核销工作台回单",
            }
            state = receipt_data.get("state")
            if state not in ("unmatched", "ambiguous"):
                self.conclusion = {
                    "state": "conflict",
                    "label": "已处理/不可重复",
                    "text": f"回单 {receipt_data.get('receipt_no', '')} 当前状态为 {state}，已匹配或已转入异常，不能重复发起核销调查，请人工核对原记录。",
                }
                self._diff(
                    id="receipt_state",
                    label="回单状态冲突",
                    detail=f"当前状态 {state}，仅未匹配/歧义回单可调查生成核销草稿单",
                    blocking=True,
                )
                self.unchecked = ["未检查已匹配核销单的历史处理链", "未修改回单或流水状态"]
                self.confidence = 0.9
                self.rule_suffix = "state_conflict"
                self.title = f"银行回单调查冲突：{receipt_data.get('receipt_no', '')} 已{state}"
                self.next_step = "请在核销工作台查看该回单已有订单或异常记录"
                return
            # 读取既有核销建议（只读）
            proposals = {}
            suggestion_error = ""
            try:
                suggestions = WriteoffService(self.service.db).suggestions(
                    self.actor,
                    WriteoffSuggestionQuery(book_id=book_id, receipt_id=receipt_data["id"]),
                )
                for proposal in suggestions.get("proposals") or []:
                    if proposal.get("receipt_id") == receipt_data["id"]:
                        proposals = proposal
                        break
            except AccountingError as error:
                suggestion_error = str(getattr(error, "detail", error))
            cache = cache_key(
                self.book.get("firm_id")
                if isinstance(self.book, dict)
                else _rv(self.book, "firm_id"),
                self.book.get("company_id")
                if isinstance(self.book, dict)
                else _rv(self.book, "company_id"),
                book_id,
                self.kind,
                self.target_id,
                self.source_version_value,
            )
            _cache_put(cache, {"proposal": proposals})
            proposal = proposals
            item_rows = []
            if proposal:
                allocations = proposal.get("candidate_allocations") or []
                item_ids = [a.get("item_id") for a in allocations if a.get("item_id")]
                if item_ids:
                    with self.service.db.transaction(actor=self.actor) as conn:
                        marks = ",".join("?" for _ in item_ids)
                        item_rows = [
                            dict(row)
                            for row in conn.execute(
                                "SELECT i.*, e.name AS counterparty_name FROM subledger_items i "
                                "LEFT JOIN company_master_entities e ON e.id=i.counterparty_id "
                                f"AND e.kind='counterparty' WHERE i.id IN ({marks}) ORDER BY i.id",
                                item_ids,
                            ).fetchall()
                        ]
                    self.data["candidate_items"] = item_rows
                    _collect_cents(item_rows, self.allowed_cents)
                    _collect_cents(proposal, self.allowed_cents)
                    for row in item_rows:
                        self._ev(
                            id=f"item:{row['id']}",
                            label=f"未结往来事项 {row.get('counterparty_name') or row.get('counterparty_id') or row['id']}",
                            object_type="subledger_item",
                            object_id=row["id"],
                            version=f"v{row.get('control_account_version', 1)}-{str(row.get('status', ''))}",
                            detail=(
                                f"类型 {row.get('kind', '')}，原币金额 {_money(row.get('amount_cents', 0))}，"
                                f"状态 {row.get('status', '')}，原始日期 {row.get('original_date', '')}"
                            ),
                            href=href,
                        )
                self._ev(
                    id="candidate_allocations",
                    label="候选分摊与凭证草稿建议",
                    object_type="writeoff_proposal",
                    object_id=receipt_data["id"],
                    version=str(proposal.get("match_state", ""))
                    + "-"
                    + self.source_version_value[:12],
                    detail=(
                        f"匹配状态 {proposal.get('match_state', '')}，候选 {len(proposal.get('candidates') or [])} 项，"
                        f"未分配 {proposal.get('unallocated', '0.00')}，"
                        f"{'含' if proposal.get('voucher_draft') else '无'}凭证分录草稿"
                    ),
                    href=href,
                )
                for candidate in proposal.get("candidates") or []:
                    if isinstance(candidate, dict):
                        self._diff(
                            id=f"candidate:{candidate.get('item_id') or candidate.get('id', '')}",
                            label="候选未结事项",
                            detail=(
                                f"事项 {candidate.get('item_id') or candidate.get('id', '')}，"
                                f"相对方 {candidate.get('counterparty_name', '')}，"
                                f"剩余 {candidate.get('remaining', candidate.get('remaining_before', ''))}"
                            ),
                        )
            self._diff(
                id="bank_unmatched",
                label="银行未匹配回单",
                detail=(
                    f"回单 {receipt_data.get('receipt_no', '')}（{_money(receipt_data.get('amount_cents', 0))}）"
                    f"状态 {state}，尚未匹配银行流水/形成核销单"
                ),
                blocking=False,
                amount=_money(receipt_data.get("amount_cents", 0)),
            )
            if not proposal or suggestion_error:
                self.conclusion = {
                    "state": "abstain",
                    "label": "缺少依据",
                    "text": (
                        "缺少可行核销建议"
                        + (f"（{suggestion_error}）" if suggestion_error else "")
                        + "，无法确定候选未结事项与凭证草稿，转人工在核销工作台办理。"
                    ),
                }
                self.unchecked = [
                    "未读取/修改任何往来余额、凭证或银行流水状态",
                    "缺少回单与未结事项的自动匹配依据，未生成写动作",
                ]
                self.confidence = 0.85
                self.rule_suffix = "no_proposal"
                self.title = f"银行回单调查：{receipt_data.get('receipt_no', '')} 缺少可行核销建议"
                self.next_step = "请在核销工作台人工选择对应回单/未结事项或新建核销单"
                return
            match_state = proposal.get("match_state")
            candidate_count = len(proposal.get("candidates") or [])
            allocations = proposal.get("candidate_allocations") or []
            voucher_draft = proposal.get("voucher_draft")
            total_cents = int(proposal.get("amount_cents") or receipt_data.get("amount_cents") or 0)
            unallocated = int(proposal.get("unallocated_cents") or 0)
            if candidate_count > 1 or match_state == "ambiguous":
                self.conclusion = {
                    "state": "conflict",
                    "label": "候选冲突",
                    "text": (
                        f"回单 {receipt_data.get('receipt_no', '')} 存在 {candidate_count} 个候选未结事项，"
                        "依据不唯一，不投票选择、不生成写动作，转人工核销。"
                    ),
                }
                self._diff(
                    id="ambiguous_candidates",
                    label="候选不唯一",
                    detail=f"存在 {candidate_count} 个候选未结事项，需人工确认",
                    blocking=True,
                )
                self.unchecked = [
                    "未自动选择候选或修改往来余额/凭证",
                    "未检查候选事项之外的线下合同、押金抵扣与减免资料",
                ]
                self.confidence = 0.85
                self.rule_suffix = "ambiguous"
                self.title = f"银行回单调查冲突：{receipt_data.get('receipt_no', '')} 候选不唯一"
                self.next_step = "请在核销工作台人工核对候选未结事项并确认核销方案"
                return
            if match_state != "unique" or candidate_count != 1:
                self.conclusion = {
                    "state": "abstain",
                    "label": "缺少依据",
                    "text": (
                        f"回单 {receipt_data.get('receipt_no', '')} 未找到唯一候选未结事项（匹配状态 {match_state}），"
                        "缺依据不生成写动作，请人工在核销工作台办理。"
                    ),
                }
                self._diff(
                    id="no_candidate",
                    label="无唯一候选",
                    detail="未找到同相对方/金额的唯一未结往来事项",
                    blocking=True,
                )
                self.unchecked = [
                    "未自动创建往来事项或核销单",
                    "未检查线下合同、押金抵扣与减免资料",
                ]
                self.confidence = 0.85
                self.rule_suffix = "no_candidate"
                self.title = f"银行回单调查：{receipt_data.get('receipt_no', '')} 无唯一候选"
                self.next_step = "请在核销工作台人工核对合同/未结事项或补录业务单据"
                return
            if not voucher_draft or not allocations or unallocated != 0:
                self.conclusion = {
                    "state": "abstain",
                    "label": "缺少依据",
                    "text": (
                        f"回单 {receipt_data.get('receipt_no', '')} 虽有唯一候选，但"
                        + (
                            f"仍有未分配金额 {proposal.get('unallocated', '')} "
                            if unallocated
                            else ""
                        )
                        + ("缺少凭证分录草稿（如银行科目未配置）" if not voucher_draft else "")
                        + ("缺少候选分摊" if not allocations else "")
                        + "，不能生成核销草稿单，请人工处理。"
                    ),
                }
                self._diff(
                    id="draft_incomplete",
                    label="分摊/凭证草稿不完整",
                    detail=(
                        f"候选分摊 {len(allocations)} 条，未分配 {proposal.get('unallocated', '0.00')}，"
                        f"凭证草稿 {'有' if voucher_draft else '无'}"
                    ),
                    blocking=True,
                )
                self.unchecked = [
                    "未自动补全分摊或凭证分录",
                    "未修改回单状态、往来余额或银行流水",
                ]
                self.confidence = 0.85
                self.rule_suffix = "draft_incomplete"
                self.title = (
                    f"银行回单调查：{receipt_data.get('receipt_no', '')} 分摊/凭证草稿不完整"
                )
                self.next_step = "请在核销工作台补齐分摊或配置银行科目后人工建单"
                return
            alloc_sum = sum(
                money_to_cents(str(a.get("amount", "0"))) for a in allocations if a.get("item_id")
            )
            counterparty_name = str(
                proposal.get("counterparty_name")
                or (item_rows[0].get("counterparty_name") if item_rows else "")
                or ""
            ).strip()
            if alloc_sum <= 0 or alloc_sum > total_cents or not counterparty_name:
                self.conclusion = {
                    "state": "abstain",
                    "label": "缺少依据",
                    "text": "候选分摊合计不合法或缺少相对方名称，不能生成核销草稿单，请人工核对。",
                }
                self._diff(
                    id="allocation_invalid",
                    label="分摊/相对方校验未通过",
                    detail=f"分摊合计 {_money(alloc_sum)}，回单金额 {_money(total_cents)}，相对方名称 {'有' if counterparty_name else '缺失'}",
                    blocking=True,
                )
                self.unchecked = ["未生成写动作", "未修改任何业务数据"]
                self.confidence = 0.85
                self.rule_suffix = "allocation_invalid"
                self.title = f"银行回单调查：{receipt_data.get('receipt_no', '')} 分摊校验未通过"
                self.next_step = "请在核销工作台人工核对未结事项与相对方信息"
                return
            allocation_parts = [
                {"item_id": a["item_id"], "amount": a["amount"]}
                for a in allocations
                if a.get("item_id")
            ]
            voucher_lines = [
                {
                    key: line[key]
                    for key in (
                        "account_id",
                        "account_version",
                        "debit",
                        "credit",
                        "source_ref",
                    )
                    if key in line
                }
                | {"auxiliary_values": line.get("auxiliary_values") or {}}
                for line in (voucher_draft.get("lines") or [])
            ]
            voucher_spec = {
                "voucher_date": voucher_draft.get("voucher_date"),
                "voucher_type": voucher_draft.get("voucher_type") or "记",
                "description": voucher_draft.get("description") or "",
                "lines": voucher_lines,
            }
            firm_id = _rv(self.book, "firm_id", "")
            company_id = _rv(self.book, "company_id", "")
            order_key = (
                "agent-inv-"
                + _hash(
                    {
                        "firm": firm_id,
                        "company": company_id,
                        "book": book_id,
                        "target": "receipt",
                        "receipt_id": receipt_data["id"],
                        "source_version": self.source_version_value,
                    }
                )[:32]
            )
            order_create = {
                "book_id": book_id,
                "scenario": "other",
                "counterparty_name": counterparty_name[:200],
                "counterparty_id": proposal.get("counterparty_id"),
                "contract_no": str(proposal.get("contract_no") or "")[:100],
                "source_type": "receipt",
                "receipt_id": receipt_data["id"],
                "total": _money(total_cents),
                "allocations": allocation_parts,
                "voucher_spec": voucher_spec,
                "idempotency_key": order_key,
                "reason": "Agent 调查：银行未匹配回单与唯一未结事项匹配，经人工预览确认后仅生成核销草稿单（不自动确认核销、不生成/过账凭证、不核减余额）",
            }
            self.action = {
                "kind": "writeoff_order_create",
                "label": "生成核销草稿单（需人工预览并明确确认）",
                "source_version": self.source_version_value,
                "target": {
                    "kind": self.kind,
                    "target_id": receipt_data["id"],
                    "period": self.period,
                },
                "order_create": order_create,
            }
            self.conclusion = {
                "state": "ready",
                "label": "可生成核销草稿单（待人工确认）",
                "text": (
                    f"回单 {receipt_data.get('receipt_no', '')} 未匹配，金额 {_money(total_cents)}、"
                    f"相对方 {counterparty_name} 与唯一未结事项匹配（分摊 {len(allocation_parts)} 条，合计逐分一致，"
                    "已附凭证分录草稿）。建议调用既有核销服务生成一张核销草稿单；须人工预览并明确确认，"
                    "不自动确认核销、不生成/过账凭证、不核减往来余额。"
                ),
            }
            self._diff(
                id="candidate_match",
                label="唯一候选匹配",
                detail=(
                    f"匹配唯一未结事项 {allocation_parts[0]['item_id']}，分摊合计 {_money(alloc_sum)}，"
                    f"与回单金额 {_money(total_cents)} 一致"
                ),
                blocking=False,
            )
            self.unchecked = [
                "未检查线下合同、押金抵扣与减免等外部资料",
                "未自动确认核销、未生成/复核/过账凭证、未修改银行流水或往来余额",
                "未检查该回单在其他账套/期间是否存在人工处理记录",
            ]
            self.confidence = 0.92
            self.rule_suffix = "suggest_order"
            self.title = f"银行未匹配回单：{receipt_data.get('receipt_no', '')} 可生成核销草稿单"
            self.next_step = (
                "预览写动作并由人工明确确认后生成核销草稿单；随后在核销工作台由独立复核人复核并过账"
                "（本调查不自动执行）"
            )
        else:
            # 银行流水目标：可给证据与明确办理入口，但不自动伪造回单/分摊/凭证。
            line_version = f"v1-{self.source_version_value[:12]}"
            self._ev(
                id="statement_line",
                label=f"银行流水 {line_data.get('id')}",
                object_type="bank_statement_line",
                object_id=line_data["id"],
                version=line_version,
                detail=(
                    f"日期 {line_data.get('line_date', '')}，描述 {line_data.get('description', '')}，"
                    f"金额 {_money(line_data.get('amount_cents', 0))}，状态 {line_data.get('status', '')}"
                ),
                href=href,
            )
            meta = self.data.get("meta")
            if meta is not None:
                self._ev(
                    id="statement_meta",
                    label=f"流水元数据 {meta.get('bank', '')} {meta.get('serial_no', '')}",
                    object_type="writeoff_statement_meta",
                    object_id=line_data["id"],
                    version=str(meta.get("source_file_id") or "v1")[:16],
                    detail=(
                        f"银行 {meta.get('bank', '')}，对方 {meta.get('counterparty_name', '')}，"
                        f"用途 {meta.get('purpose', '')}，合同 {meta.get('contract_no', '')}"
                    ),
                    href=href,
                )
            self.entry = {
                "route": "writeoff",
                "target_id": line_data["id"],
                "label": "返回核销工作台流水",
            }
            self.owner = {"role": "accountant", "user_id": None, "label": "核算会计/出纳"}
            if line_data.get("status") != "unmatched":
                self.conclusion = {
                    "state": "conflict",
                    "label": "流水已处理",
                    "text": f"银行流水 {line_data.get('id')} 当前状态 {line_data.get('status')}，已匹配或已排除，不能重复调查生成核销单。",
                }
                self._diff(
                    id="statement_state",
                    label="流水状态冲突",
                    detail=f"当前状态 {line_data.get('status')}，仅未匹配流水可调查",
                    blocking=True,
                )
                self.confidence = 0.9
                self.rule_suffix = "statement_conflict"
                self.title = "银行流水调查冲突：流水已处理"
                self.next_step = "请在核销工作台查看该流水已有匹配或排除记录"
            else:
                self.conclusion = {
                    "state": "abstain",
                    "label": "缺少依据",
                    "text": (
                        "银行流水未匹配，但该目标只有流水记录、缺少唯一回单与候选分摊/凭证草稿依据，"
                        "不猜测匹配，请人工在核销工作台选择对应回单或手工建单。"
                    ),
                }
                self._diff(
                    id="statement_unmatched",
                    label="银行未匹配流水",
                    detail=(
                        f"流水 {line_data.get('id')} 金额 {_money(line_data.get('amount_cents', 0))} 未匹配，"
                        "需人工核对回单与往来事项"
                    ),
                )
                self.unchecked = [
                    "未核对未匹配回单/合同/往来事项",
                    "未生成写动作，未修改流水或往来余额",
                ]
                self.confidence = 0.8
                self.rule_suffix = "statement_manual"
                self.title = "银行流水调查：未匹配流水转人工办理"
                self.next_step = "请在核销工作台人工选择对应回单/未结事项或新建核销单"

        self.guard("cross_check", "叙述校验与结论固化")
        self._narrative()

    # --------------------------------------------------------------- invoice
    def _invoice(self):
        self.guard("load_target", "加载发票异常事项与来源版本")
        self.source_version_value = self._version()
        self._check_expected_version()
        book_id = self.book["id"]
        with self.service.db.transaction(actor=self.actor) as conn:
            self.service.access.book(conn, self.actor, book_id, self.capability)
            row = _invoice_item(self.service.db, conn, self.actor, book_id, self.target_id)
        self.data = {"item": dict(row) if row is not None else None}
        _collect_cents(self.data, self.allowed_cents)

        self.guard("build_evidence", "构建发票异常证据与差异")
        item = self.data["item"]
        self.entry = {"route": "exceptions", "target_id": self.target_id, "label": "打开异常池事项"}
        self.owner = {
            "role": "reviewer",
            "user_id": _rv(item, "assignee_id") if item else None,
            "label": "异常池负责人/复核会计",
        }
        self.next_step = "在异常池查看来源单据并人工处理（本调查不修改发票、报销、凭证或异常状态）"
        if item is None:
            self.conclusion = {
                "state": "abstain",
                "label": "来源缺失",
                "text": f"未找到发票异常事项 {self.target_id} 或不属于当前账套，缺依据不生成结论或写动作。",
            }
            self.unchecked = ["目标不存在或不属于当前账套，未读取任何业务数据"]
            self.confidence = 0.85
            self.rule_suffix = "source_missing"
            self.title = "发票异常调查：来源缺失"
            return
        version = f"v{_rv(item, 'version', 1)}"
        category = _rv(item, "category", "other")
        severity = _rv(item, "severity", "warning")
        status = _rv(item, "status", "open")
        source_type = _rv(item, "source_type", "")
        source_id = _rv(item, "source_id", "")
        source_ref = _rv(item, "source_ref", "")
        self._ev(
            id="exception_item",
            label=f"异常池事项：{_rv(item, 'title', '')}",
            object_type="exception_pool_item",
            object_id=self.target_id,
            version=version,
            detail=(
                f"类别 {category}，严重度 {severity}，状态 {status}，优先级 {_rv(item, 'priority', 'normal')}，"
                f"来源 {source_type}:{source_id}，来源引用 {source_ref or '（空）'}，"
                f"负责人 {_rv(item, 'assignee_id') or '未指派'}"
            ),
            href=f"/api/exception-pool/items/{self.target_id}",
        )
        self._diff(
            id="invoice_exception",
            label=f"发票异常（{category}）",
            detail=f"{_rv(item, 'title', '')}；严重度 {severity}，状态 {status}，来源引用 {source_ref or '缺失'}",
            blocking=severity == "blocking",
            category=category,
            severity=severity,
            status=status,
        )
        if status == "resolved":
            self.conclusion = {
                "state": "conflict",
                "label": "事项已办结",
                "text": f"发票异常事项已办结（处理结果 {_rv(item, 'resolution_code', '') or '未记录'}：{_rv(item, 'resolution_note', '') or ''}），不重复调查或生成写动作。",
            }
            self._diff(
                id="resolved",
                label="事项已办结",
                detail=f"resolution_code={_rv(item, 'resolution_code', '')}，resolution_note={_rv(item, 'resolution_note', '')}",
                blocking=True,
            )
            self.unchecked = ["未重新打开已办结事项", "未修改发票、报销、凭证或异常状态"]
            self.confidence = 0.9
            self.rule_suffix = "resolved"
            self.title = "发票异常调查冲突：事项已办结"
            return
        if not source_ref or not source_id:
            self.conclusion = {
                "state": "abstain",
                "label": "证据部分缺失",
                "text": "证据部分缺失：异常池事项缺少来源引用，无法定位原始单据，不做确定结论；请人工核对原件与入账依据。",
            }
            self._diff(
                id="missing_source_ref",
                label="证据缺失",
                detail="异常池事项缺少来源引用（source_ref 为空），仅有事项记录",
                blocking=True,
            )
            self._ev(
                id="missing_source",
                label="缺少原始单据引用",
                object_type=source_type or "source",
                object_id=source_id or self.target_id,
                version="missing",
                detail="仅有异常池事项记录，未读取到原始单据明细",
                href=f"/api/exception-pool/items/{self.target_id}",
            )
            self.unchecked = [
                "缺少来源单据明细，未核对发票真伪与入账凭证",
                "未修改任何业务数据或异常状态",
            ]
            self.confidence = 0.8
            self.rule_suffix = "evidence_missing"
            self.title = "发票异常调查：证据部分缺失"
            return
        self._ev(
            id="source_reference",
            label=f"来源单据引用（{source_type}:{source_id}）",
            object_type=source_type or "source",
            object_id=source_id,
            version="referenced",
            detail=f"由异常池事项引用，来源引用 {source_ref}；本调查仅引用，不复核原始影像真伪",
            href=f"/api/exception-pool/items/{self.target_id}",
        )
        self.conclusion = {
            "state": "ready",
            "label": "事实已核对（无自动写动作）",
            "text": (
                f"发票异常事项「{_rv(item, 'title', '')}」（类别 {category}，严重度 {severity}，状态 {status}）"
                "已核对异常池记录与来源引用；本类无自动写动作，请按来源引用人工核对并在异常池办理。"
            ),
        }
        self.unchecked = [
            "未修改发票、报销、凭证或异常状态",
            "未检查来源引用之外的原始影像真伪、合同与线下资料",
        ]
        self.confidence = 0.85
        self.rule_suffix = "ready"
        self.title = f"发票异常调查：{_rv(item, 'title', '')}"[:200]

        self.guard("cross_check", "叙述校验与结论固化")
        self._narrative()

    # ----------------------------------------------------------------- close
    def _close(self):
        self.guard("load_target", "加载月结报告与来源版本")
        self.source_version_value = self._version()
        self._check_expected_version()
        book_id = self.book["id"]
        with self.service.db.transaction(actor=self.actor) as conn:
            self.service.access.book(conn, self.actor, book_id, self.capability)
            row = _load_close_run(conn, book_id, self.target_id)
        self.data = {"close": row}
        _collect_cents(self.data, self.allowed_cents)

        self.guard("build_evidence", "解析月结检查项与阻断差异")
        close = self.data["close"]
        self.entry = {"route": "month-end", "target_id": self.target_id, "label": "打开月结与报表"}
        self.owner = {
            "role": "reviewer",
            "user_id": _rv(close, "reviewed_by") if close else None,
            "label": "月结复核人/主管会计",
        }
        self.next_step = (
            "在月结与报表工作台逐项处理阻断项并重新预检（本调查不自动调账/过账/改报表）"
        )
        if close is None:
            self.conclusion = {
                "state": "abstain",
                "label": "来源缺失",
                "text": f"未找到月结报告 {self.target_id} 或不属于当前账套，缺依据不生成结论或写动作。",
            }
            self.unchecked = ["目标不存在或不属于当前账套，未读取任何业务数据"]
            self.confidence = 0.85
            self.rule_suffix = "source_missing"
            self.title = "月结阻断调查：来源缺失"
            return
        version = f"v{_rv(close, 'version', 1)}-{str(_rv(close, 'inputs_fingerprint', ''))[:8]}"
        status = _rv(close, "status", "draft")
        try:
            checks = json.loads(_rv(close, "checks_json", "[]") or "[]")
        except (TypeError, ValueError):
            checks = []
        if not isinstance(checks, list):
            checks = []
        blocked = [
            check
            for check in checks
            if isinstance(check, dict) and check.get("status") == "blocked"
        ]
        self._ev(
            id="close_report",
            label=f"月结报告 {self.target_id}（期间 {_rv(close, 'period', '')}）",
            object_type="internal_close_run",
            object_id=self.target_id,
            version=version,
            detail=(
                f"期间 {_rv(close, 'period', '')}，状态 {status}，检查 {len(checks)} 项，"
                f"阻断 {len(blocked)} 项，输入指纹 {str(_rv(close, 'inputs_fingerprint', ''))[:16]}…"
            ),
            href="/api/b04-close",
        )
        self._ev(
            id="close_checks",
            label="月结检查快照",
            object_type="close_checks",
            object_id=self.target_id,
            version=str(_rv(close, "inputs_fingerprint", ""))[:16] or version,
            detail="只读检查快照；不自动调账、过账或修改报表",
            href="/api/b04-close",
        )
        for check in blocked:
            code = str(check.get("code") or "blocked")
            self._diff(
                id=code,
                label=CLOSE_LABELS.get(code, code),
                detail=str(check.get("detail") or "月结检查阻断"),
                blocking=True,
                code=code,
            )
        owner = self.owner
        if status not in ("reviewed", "published"):
            self.conclusion = {
                "state": "conflict",
                "label": "报告未复核/发布",
                "text": (
                    f"月结报告状态为 {status}，尚未复核或发布，不能作为已确认结论；"
                    f"当前记录含 {len(blocked)} 项阻断，请先完成复核/发布并重新预检。"
                ),
            }
            self._diff(
                id="status",
                label="月结报告状态",
                detail=f"当前状态 {status}，仅 reviewed/published 可作为调查结论依据",
                blocking=True,
            )
            self.unchecked = [
                "未检查未纳入月结快照的期后事项",
                "未自动复核、发布、调账或过账",
            ]
            self.confidence = 0.85
            self.rule_suffix = "status_conflict"
            self.title = f"月结阻断调查冲突：报告状态 {status}"
            return
        if blocked:
            self.conclusion = {
                "state": "conflict",
                "label": "存在月结阻断项",
                "text": (
                    f"月结报告（期间 {_rv(close, 'period', '')}，状态 {status}）存在 {len(blocked)} 项阻断："
                    + "、".join(
                        f"{check.get('code')}（{check.get('detail') or ''}）"
                        for check in blocked[:4]
                    )
                    + "。本调查不自动调账、过账或修改报表，请人工逐项处理后重新预检。"
                ),
            }
            self.unchecked = [
                "未检查未纳入月结快照的期后事项",
                "未自动调整凭证、报表或账套状态",
            ]
            self.confidence = 0.9
            self.rule_suffix = "blocked"
            self.title = f"月结阻断调查：发现 {len(blocked)} 项阻断"
        else:
            self.conclusion = {
                "state": "ready",
                "label": "未发现阻断项",
                "text": f"月结报告（期间 {_rv(close, 'period', '')}，状态 {status}）检查 {len(checks)} 项，未发现阻断项。",
            }
            self.unchecked = [
                "未检查未纳入月结快照的期后事项",
                "未自动执行月结锁定或发布",
            ]
            self.confidence = 0.88
            self.rule_suffix = "ready"
            self.title = "月结阻断调查：未发现阻断项"
        self.owner = owner

        self.guard("cross_check", "叙述校验与结论固化")
        self._narrative()

    # --------------------------------------------------------------- revenue
    def _revenue(self):
        self.guard("load_target", "加载收入对账结果与来源版本")
        self.source_version_value = self._version()
        self._check_expected_version()
        try:
            result = self.service.analytics.revenue_recon(self.actor, self.book["id"], self.period)
        except AccountingError as error:
            raise InvestigationStop(
                "source_unavailable", f"收入对账数据不可用：{getattr(error, 'detail', error)}"
            ) from None
        self.data = {"revenue": result, "period": self.period}
        _collect_cents(result, self.allowed_cents)

        self.guard("build_evidence", "筛选收入差异并构建证据")
        items = list(((result.get("differences") or {}).get("items")) or [])
        aggregate = list(result.get("aggregate_differences") or [])
        blocking_count = (result.get("differences") or {}).get("blocking_count", 0)
        href = f"/api/analytics/revenue?book_id={self.book['id']}&period={self.period}"
        self.entry = {"route": "analytics", "target_id": self.target_id, "label": "打开收入对账"}
        self.owner = {"role": "accountant", "user_id": None, "label": "收入核算会计/财务主管"}
        self.next_step = (
            "在收入对账与月结清单中核实差异并人工调整（本调查只读，不修改发票/凭证/申报）"
        )
        self._ev(
            id="revenue_recon",
            label=f"收入对账（期间 {self.period}）",
            object_type="revenue_reconciliation",
            object_id=f"{self.book['id']}:{self.period}",
            version=self.source_version_value[:16],
            detail=(
                f"期间 {self.period}，明细差异 {len(items)} 项（阻断 {blocking_count} 项），"
                f"汇总差异 {len(aggregate)} 项，月结清单就绪 {bool((result.get('month_end_checklist') or {}).get('ready'))}"
            ),
            href=href,
        )
        target = self.target_id.strip()
        selected = []
        if target in ("all", "latest", "current", "summary"):
            blocking_items = [item for item in items if item.get("blocking")]
            selected = blocking_items or items
            if not selected and aggregate:
                selected = aggregate
            missing_target = False
        else:
            for pool in (items, aggregate):
                for item in pool:
                    if isinstance(item, dict) and str(item.get("id")) == target:
                        selected = [item]
                        break
                if selected:
                    break
            missing_target = not selected
        if missing_target:
            self.conclusion = {
                "state": "abstain",
                "label": "来源缺失",
                "text": f"未在当前期间 {self.period} 收入对账中发现差异 {self.target_id}（可能已消除或不属于本期），请重新对账后再调查。",
            }
            self._diff(
                id="target_missing",
                label="差异不存在",
                detail=f"目标差异 {self.target_id} 不在本期收入对账结果中",
                blocking=False,
            )
            self.unchecked = ["未检查已消除或跨期差异", "未修改任何发票、凭证、申报或账套状态"]
            self.confidence = 0.85
            self.rule_suffix = "source_missing"
            self.title = "收入异常调查：目标差异不存在"
            return
        for item in selected:
            if not isinstance(item, dict):
                continue
            diff_id = str(item.get("id") or "difference")
            amount = item.get("amount")
            if not amount and isinstance(item.get("amount_cents"), int):
                amount = _money(item["amount_cents"])
            self._diff(
                id=diff_id,
                label=str(
                    item.get("category_label")
                    or item.get("category")
                    or item.get("type")
                    or "收入差异"
                ),
                detail=str(item.get("description") or item.get("label") or "收入对账差异"),
                blocking=bool(item.get("blocking")),
                amount=amount,
                category=item.get("category"),
                refs=item.get("refs"),
            )
            self._ev(
                id=f"difference:{diff_id}",
                label=f"收入差异 {diff_id}",
                object_type="revenue_difference",
                object_id=diff_id,
                version=_hash(item)[:16],
                detail=(
                    f"{item.get('description') or ''}；类别 {item.get('category_label') or item.get('category') or ''}，"
                    f"金额 {amount or '—'}，阻断 {'是' if item.get('blocking') else '否'}"
                ),
                href=href,
            )
        if selected:
            blocking_selected = sum(
                1 for item in selected if isinstance(item, dict) and item.get("blocking")
            )
            self.conclusion = {
                "state": "conflict",
                "label": "收入对账存在差异",
                "text": (
                    f"收入对账（期间 {self.period}）发现 {len(selected)} 项差异"
                    + (f"（含阻断 {blocking_selected} 项）" if blocking_selected else "")
                    + "，需人工核实；本调查只读，不自动调账、开票或申报。"
                ),
            }
            self.unchecked = [
                "只读比对，未修改任何发票、凭证、申报或账套状态",
                "未检查未纳入本期对账范围的外部资料与期后事项",
            ]
            self.confidence = 0.88
            self.rule_suffix = "difference"
            self.title = f"收入异常调查：发现 {len(selected)} 项收入差异"
        else:
            self.conclusion = {
                "state": "ready",
                "label": "未发现收入差异",
                "text": f"收入对账（期间 {self.period}）未发现明细或汇总差异。",
            }
            self.unchecked = [
                "只读比对，未修改任何发票、凭证、申报或账套状态",
                "未检查未纳入本期对账范围的外部资料与期后事项",
            ]
            self.confidence = 0.88
            self.rule_suffix = "ready"
            self.title = "收入异常调查：未发现收入差异"

        self.guard("cross_check", "叙述校验与结论固化")
        self._narrative()

    # ------------------------------------------------------------------- tax
    def _tax(self):
        self.guard("load_target", "加载税款事实投影与来源版本")
        self.source_version_value = self._version()
        self._check_expected_version()
        with self.service.db.transaction(actor=self.actor) as conn:
            book_row = self.service.access.book(conn, self.actor, self.book["id"], "read")
            facts = tax_facts_project(conn, book_row, self.period)
        self.data = {"facts": facts, "period": self.period}
        _collect_cents(facts, self.allowed_cents)

        self.guard("build_evidence", "识别税务缺件与待人工事项")
        kinds_map = facts.get("kinds") or {}
        target = self.target_id.strip()
        if target in kinds_map:
            kind_key = target
        elif target in ("all", "latest", "current", "summary"):
            kind_key = "vat" if "vat" in kinds_map else (next(iter(kinds_map), ""))
        else:
            kind_key = ""
        self.entry = {
            "route": "tax",
            "target_id": self.target_id,
            "label": "打开税款事实",
        }
        self.owner = {"role": "tax_accountant", "user_id": None, "label": "税务会计/独立复核人"}
        self.next_step = "在税款事实页补齐并独立核验外部回执、登记缴款与资金核验（本调查不连接税局、不代申报/缴款）"
        href = f"/api/tax-workbench/facts?book_id={self.book['id']}"
        if not kind_key:
            self.conclusion = {
                "state": "abstain",
                "label": "来源缺失",
                "text": f"未找到税种 {self.target_id} 的本期税款事实投影，缺依据不生成结论或写动作。",
            }
            self._diff(
                id="tax_kind_missing",
                label="税种不存在",
                detail=f"可用税种：{', '.join(kinds_map.keys()) or '无'}",
            )
            self.unchecked = ["未读取任何申报/回执业务数据", "不连接税局、不代申报/缴款"]
            self.confidence = 0.85
            self.rule_suffix = "source_missing"
            self.title = "税务缺件调查：税种不存在"
            return
        fact = kinds_map.get(kind_key) or {}
        label = str(fact.get("label") or kind_key)
        supported = fact.get("supported")
        external_state = str(fact.get("external_state") or "missing")
        external_label = str(fact.get("external_state_label") or external_state)
        external_verified = bool(fact.get("external_verified"))
        pending = list(fact.get("pending_manual") or [])
        stages = fact.get("stages") or {}
        kind_version = _hash(
            {
                "kind": kind_key,
                "external_state": external_state,
                "external_verified": external_verified,
                "pending_manual": pending,
                "stages": {
                    key: {"status": value.get("status"), "done": value.get("done")}
                    for key, value in stages.items()
                    if isinstance(value, dict)
                },
            }
        )[:16]
        self._ev(
            id=f"tax_fact:{kind_key}",
            label=f"税款事实：{label}（期间 {self.period}）",
            object_type="tax_fact",
            object_id=f"{kind_key}:{self.period}",
            version=kind_version,
            detail=(
                f"税种 {label}，支持投影 {'是' if supported else '否'}，外部回执状态 {external_label}，"
                f"申报口径 {'可用' if external_verified else '不可用'}，待人工事项 {len(pending)} 项"
            ),
            href=href,
        )
        for stage_key, stage_value in stages.items():
            if not isinstance(stage_value, dict):
                continue
            if stage_value.get("done"):
                continue
            self._diff(
                id=f"stage:{stage_key}",
                label=str(stage_value.get("label") or stage_key),
                detail=(
                    f"状态 {stage_value.get('status') or ''}；"
                    f"{stage_value.get('reason') or stage_value.get('evidence') or '阶段未完成'}"
                ),
                blocking=stage_value.get("status") == "blocked",
                stage=stage_key,
                status=stage_value.get("status"),
            )
        for index, text in enumerate(pending):
            self._diff(
                id=f"pending_manual:{index}",
                label="待人工事项",
                detail=str(text),
                blocking=False,
            )
        if not external_verified:
            self._diff(
                id="external_receipt",
                label="外部申报回执",
                detail=(
                    f"外部申报回执状态：{external_label}；"
                    f"{fact.get('external_reason') or '未取得经独立复核人核验的有效外部回执'}"
                ),
                blocking=external_state in ("missing", "stale", "rejected", "revoked"),
                external_state=external_state,
            )
        if supported is False:
            self.conclusion = {
                "state": "abstain",
                "label": "暂不支持自动投影",
                "text": f"税种 {label} 暂不支持自动税款事实投影，无法判断缺件，转人工核对；不预测税率、不代申报/缴款。",
            }
            self.unchecked = ["税种未纳入自动事实投影", "不连接税局、不代申报、不代缴款"]
            self.confidence = 0.85
            self.rule_suffix = "unsupported_kind"
            self.title = f"税务缺件调查：{label}暂不支持自动核对"
        elif external_verified and not pending and not self.differences:
            self.conclusion = {
                "state": "ready",
                "label": "税款事实完整",
                "text": f"{label}（期间 {self.period}）税款事实完整且外部回执已通过独立核验；本调查不代申报、不代缴款。",
            }
            self.unchecked = [
                "不连接真实税局、不代申报、不代缴款",
                "未核验的外部回执/线下资料不在本调查范围",
            ]
            self.confidence = 0.9
            self.rule_suffix = "ready"
            self.title = f"税务缺件调查：{label}未发现缺件"
        else:
            self.conclusion = {
                "state": "blocked",
                "label": "外部回执未核验/缺件",
                "text": (
                    f"{label}（期间 {self.period}）外部回执状态为 {external_label}，"
                    f"待人工事项 {len(pending)} 项；在取得并经独立复核人核验外部回执前不能按已申报口径处理，"
                    "不代申报、不代缴款，请人工补齐。"
                ),
            }
            self.unchecked = [
                "不连接真实税局、不代申报、不代缴款",
                "未核验的外部回执/线下资料不在本调查范围",
            ]
            self.confidence = 0.88
            self.rule_suffix = "missing_external"
            self.title = f"税务缺件调查：{label}外部回执未核验或缺失"

        self.guard("cross_check", "叙述校验与结论固化")
        self._narrative()


def investigate(service, actor, book, task_type, parsed, run_id):
    inv = getattr(parsed, "investigation", None)
    if inv is None:
        raise AccountingError("缺少调查请求", 422)
    return Investigation(service, actor, book, task_type, inv, run_id).run()
