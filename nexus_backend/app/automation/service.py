"""L2 automation task service for C7/C8.

Design boundaries:
- Rules only classify, extract literal fields and apply fixed/template account
  mappings. Amounts and taxes come from structured input or explicit literal
  text patterns as integer cents; nothing guesses or calculates tax/balances.
- Every suggestion stores its rule, evidence, confidence and reasons. Low
  confidence or incomplete evidence always becomes ``manual_review`` and is
  collected into the exception pool.
- Confirmation is an explicit human action (except L3 whitelisted auto draft
  generation, which is off by default). Confirmation only creates a draft
  document/voucher or accepts a matching suggestion; it never submits,
  approves, posts, writes off or approves payments.
- Runs are idempotent, suggestions are deduplicated, confirm attempts are
  idempotent per suggestion, and a failed confirmation is never auto-retried.
"""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import cents_to_money
from ..documents.models import DocumentCreate
from ..accounting.queries import page_bounds
from ..accounting.service import now
from ..connectors.business import _candidate_lines as connector_candidate_lines
from ..connectors.business import _receipt_from_record as connector_receipt
from ..documents.service import DocumentService
from ..exception_pool.service import ExceptionPoolService
from ..invoices.models import InvoiceAccrualItem, InvoiceAccrualRequest
from ..invoices.service import InvoiceImportService, normalize_tax_id, payment_invoice_numbers
from ..treasury.receipt_matcher import Receipt, StatementLine, match as match_receipts
from . import rules, draft_control
from .models import (
    AUTOMATION_LEVELS,
    SUGGESTION_STATUSES,
    TASK_TYPES,
    SettingsUpdate,
)

# Windows can record all three steps of an atomic confirmation on one tick.
# Preserve the actual clock; break ties by lifecycle phase, then by opaque id.
_EVENT_PHASE = {
    "suggestion_created": 0,
    "confirm_attempt": 2,
    "confirm_succeeded": 3,
    "confirm_failed": 3,
    "suggestion_rejected": 3,
}


POLICY_SUMMARY = {
    "model_role": "规则引擎只做分类、字面字段抽取、模板/科目映射与匹配建议；不使用真实模型或外部数据",
    "forbidden_auto_actions": [
        "document_submit",
        "document_approve",
        "voucher_post",
        "bank_write_off",
        "payment_approve",
        "auto_retry_confirm",
    ],
    "amount_policy": "金额与税额只取自结构化输入或显式字面文本，以整数分经确定性代码运算；不计算税额、余额，不臆造金额或匹配",
    "default_level": "L2",
    "l3_default": "off",
    "levels": AUTOMATION_LEVELS,
}

LEVEL_THRESHOLD = 0.8


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _short(value, size: int = 40) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:size]


def _money(cents: int) -> str:
    return cents_to_money(cents)


class _NullIntelligence:
    """Stand-in used only when the pool is constructed outside the app factory.

    Automation only calls the pool's source collection path, which never reads
    intelligence findings; the app factory still injects the real service.
    """

    def exceptions(self, actor, company_id=None, limit=50, offset=0):
        return {"findings": [], "total": 0}


class AutomationService:
    def __init__(self, db, documents=None, invoices=None, exception_pool=None):
        self.db = db
        self.access = AccessControl()
        self.documents = documents or DocumentService(db)
        self.invoices = invoices or InvoiceImportService(db, None, None)
        self.pool = exception_pool or ExceptionPoolService(db, intelligence=_NullIntelligence())

    # ------------------------------------------------------------- primitives
    def _scope(self, actor, book_id, capability):
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, capability)["company_id"]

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
        action,
        *,
        suggestion_id=None,
        run_id=None,
        note="",
        payload=None,
    ):
        conn.execute(
            "INSERT INTO automation_events(id,firm_id,company_id,book_id,suggestion_id,run_id,"
            "action,actor_id,note,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                f"aev_{_EVENT_PHASE.get(action, 1)}{uuid4().hex[:24]}",
                book["firm_id"],
                book["company_id"],
                book["id"],
                suggestion_id,
                run_id,
                action,
                actor.user_id,
                note,
                _json(payload or {}),
                now(),
            ),
        )

    # --------------------------------------------------------------- settings
    def _settings_row(self, conn, book_id):
        return conn.execute(
            "SELECT * FROM automation_settings WHERE book_id=?", (book_id,)
        ).fetchone()

    def _settings_view(self, row, book_id):
        enabled = bool(row["l3_enabled"]) if row else False
        whitelist = json.loads(row["l3_whitelist_json"]) if row else []
        effective_l3_types = [kind for kind in rules.AUTOMATION_DOCUMENT_TYPES if kind in whitelist]
        return {
            "book_id": book_id,
            "default_level": "L2",
            "l3_enabled": enabled,
            "l3_whitelist": whitelist,
            "allowed_l3_whitelist": list(rules.AUTOMATION_DOCUMENT_TYPES),
            "effective_levels": {
                "document_classification": "L3" if enabled and effective_l3_types else "L2",
                "bank_match": "L2",
                "invoice_voucher": "L2",
            },
            "version": row["version"] if row else 0,
            "updated_by": row["updated_by"] if row else None,
            "updated_at": row["updated_at"] if row else None,
            "policy": POLICY_SUMMARY,
        }

    def settings(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = self._settings_row(conn, book_id)
            return draft_control.describe(conn, actor, book, self._settings_view(row, book_id))

    def update_settings(self, actor, payload: SettingsUpdate):
        company_id = self._scope(actor, payload.book_id, "manage")
        whitelist = list(dict.fromkeys(payload.l3_whitelist))
        unknown = [item for item in whitelist if item not in rules.AUTOMATION_DOCUMENT_TYPES]
        if unknown:
            raise AccountingError(
                "L3 白名单只能包含本期支持的单据类型："
                + "、".join(rules.AUTOMATION_DOCUMENT_TYPES),
                422,
            )
        if payload.l3_enabled and not whitelist:
            raise AccountingError("启用 L3 必须至少指定一个白名单单据类型", 422)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "manage")
            row = self._settings_row(conn, book["id"])
            current_version = row["version"] if row else 0
            if payload.expected_version is not None and payload.expected_version != current_version:
                raise AccountingError("自动化设置已被他人更新，请刷新后重试", 409)
            at = now()
            draft_control.change(conn, actor, book, payload, self._settings_view(row, book["id"]))
            whitelist_json = _json(whitelist)
            if row is None:
                conn.execute(
                    "INSERT INTO automation_settings(book_id,firm_id,company_id,l3_enabled,"
                    "l3_whitelist_json,version,updated_by,updated_at,created_by,created_at) "
                    "VALUES(?,?,?,?,?,1,?,?,?,?)",
                    (
                        book["id"],
                        book["firm_id"],
                        book["company_id"],
                        1 if payload.l3_enabled else 0,
                        whitelist_json,
                        actor.user_id,
                        at,
                        actor.user_id,
                        at,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE automation_settings SET l3_enabled=?,l3_whitelist_json=?,"
                    "version=version+1,updated_by=?,updated_at=? WHERE book_id=?",
                    (
                        1 if payload.l3_enabled else 0,
                        whitelist_json,
                        actor.user_id,
                        at,
                        book["id"],
                    ),
                )
            self._event(
                conn,
                actor,
                book,
                "settings_updated",
                note="更新自动化级别与 L3 白名单",
                payload={
                    "l3_enabled": payload.l3_enabled,
                    "l3_whitelist": whitelist,
                    "reason": payload.reason,
                    "previous_version": current_version,
                },
            )
            self._audit(
                conn,
                actor,
                book,
                "automation.settings.update",
                book["id"],
                {
                    "l3_enabled": payload.l3_enabled,
                    "l3_whitelist": whitelist,
                    "reason": payload.reason,
                    "previous_version": current_version,
                },
            )
            row = self._settings_row(conn, book["id"])
            return draft_control.describe(conn, actor, book, self._settings_view(row, book["id"]))

    # ------------------------------------------------------------ item views
    def _view(self, row):
        payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
        evidence = json.loads(row["evidence_json"]) if row["evidence_json"] else {}
        result = json.loads(row["result_json"]) if row["result_json"] else None
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "run_id": row["run_id"],
            "task_type": row["task_type"],
            "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
            "status": row["status"],
            "status_label": SUGGESTION_STATUSES.get(row["status"], row["status"]),
            "level": row["level"],
            "level_label": AUTOMATION_LEVELS.get(row["level"], row["level"]),
            "confidence": row["confidence"],
            "confidence_band": row["confidence_band"],
            "rule_id": row["rule_id"],
            "title": row["title"],
            "source_ref": row["source_ref"],
            "payload": payload,
            "evidence": evidence,
            "exception_item_id": row["exception_item_id"],
            "result": result,
            "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"],
            "last_error": row["last_error"],
            "rejected_by": row["rejected_by"],
            "rejected_at": row["rejected_at"],
            "rejection_reason": row["rejection_reason"],
            "version": row["version"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_by": row["updated_by"],
            "updated_at": row["updated_at"],
            "confirmable": row["status"] == "suggested",
            "rejectable": row["status"] in ("suggested", "manual_review"),
        }

    def _checked_views(self, conn, rows):
        # All rows are from the same authorized book. Recheck an entire page in
        # one read. Never rewrite historical approval records or expose raw text.
        views = [self._view(row) for row in rows]
        pending = [
            item
            for item in views
            if item["task_type"] == "document_classification"
            and item["status"] in ("suggested", "confirmed")
            and item["payload"].get("document")
        ]
        if not pending:
            return views
        first = rows[0]
        run_ids = sorted({item["run_id"] for item in pending})
        requests = {
            r["id"]: json.loads(r["request_json"])
            for r in conn.execute(
                "SELECT id,request_json FROM automation_runs WHERE firm_id=? AND company_id=? "
                "AND book_id=? AND task_type='document_classification' AND id IN ("
                + ",".join("?" for _ in run_ids)
                + ")",
                (first["firm_id"], first["company_id"], first["book_id"], *run_ids),
            )
        }
        for item in pending:
            request = requests.get(item["run_id"], {})
            if (
                request.get("book_id") != item["book_id"]
                or request.get("source_ref") != item["source_ref"]
                or not rules.source_matches(request, item["payload"])
            ):
                item["confirmable"] = False
                item["last_error"] = (
                    "原建议金额口径已失效，请核对原单后重新分类"
                    if item["status"] == "suggested"
                    else "原建议金额口径需核对，已审核单据如有差错请走更正流程"
                )
        return views

    def _detail(self, conn, row, *, confirmation_replayed=False):
        detail = self._checked_views(conn, [row])[0]
        events = []
        for event in conn.execute(
            "SELECT * FROM automation_events WHERE suggestion_id=? ORDER BY created_at, id",
            (row["id"],),
        ).fetchall():
            events.append(
                {
                    "id": event["id"],
                    "action": event["action"],
                    "actor_id": event["actor_id"],
                    "note": event["note"],
                    "payload": json.loads(event["payload_json"]) if event["payload_json"] else {},
                    "created_at": event["created_at"],
                }
            )
        attempt = conn.execute(
            "SELECT * FROM automation_confirm_attempts WHERE suggestion_id=?", (row["id"],)
        ).fetchone()
        # Older event ids were completely random. Apply the same tie-break
        # when reading those immutable events without rewriting their history.
        detail["events"] = sorted(
            events, key=lambda e: (e["created_at"], _EVENT_PHASE.get(e["action"], 1), e["id"])
        )
        detail["attempt"] = (
            {
                "id": attempt["id"],
                "status": attempt["status"],
                "actor_id": attempt["actor_id"],
                "started_at": attempt["started_at"],
                "finished_at": attempt["finished_at"],
                "error": attempt["error"],
                "request_version": attempt["request_version"],
            }
            if attempt
            else None
        )
        detail["allowed_actions"] = (
            ["confirm", "reject"]
            if detail["confirmable"]
            else ["reject"]
            if detail["rejectable"]
            else []
        )
        detail["confirmation_replayed"] = confirmation_replayed
        return detail

    def list_suggestions(
        self,
        actor,
        book_id,
        *,
        task_type=None,
        status=None,
        limit=20,
        offset=0,
    ):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            scope = [book["firm_id"], book["company_id"], book_id]
            where = "firm_id=? AND company_id=? AND book_id=?"
            if task_type:
                where += " AND task_type=?"
                scope.append(task_type)
            if status:
                where += " AND status=?"
                scope.append(status)
            total = conn.execute(
                f"SELECT COUNT(*) AS total FROM automation_suggestions WHERE {where}", scope
            ).fetchone()["total"]
            rows = conn.execute(
                f"SELECT * FROM automation_suggestions WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*scope, limit, offset],
            ).fetchall()
            return {
                "items": self._checked_views(conn, rows),
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def get_suggestion(self, actor, suggestion_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("自动化建议不存在或无权访问", 404)
            self.access.book(conn, actor, row["book_id"], "read")
            return self._detail(conn, row)

    # --------------------------------------------------------- run evaluation
    def _run_view(self, row):
        result = json.loads(row["result_json"]) if row["result_json"] else {}
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "task_type": row["task_type"],
            "task_type_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
            "idempotency_key": row["idempotency_key"],
            "request_hash": row["request_hash"],
            "summary": result.get("summary", {}),
            "suggestion_count": len(result.get("suggestions", [])),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "finished_at": row["finished_at"],
        }

    def _run_task(self, actor, book_id, task_type, request_data, idempotency_key, evaluate):
        company_id = self._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            response, l3_candidates = self._record_task(
                conn, actor, book, task_type, request_data, idempotency_key, evaluate
            )
            run_id = response["run"]["id"]
        if l3_candidates:
            auto_results = []
            for suggestion_id in l3_candidates:
                try:
                    detail = self._confirm(
                        actor,
                        suggestion_id,
                        expected_version=1,
                        note="L3 白名单自动生成草稿（仅草稿，不提交不审批不过账）",
                        source="L3_whitelist",
                    )
                    auto_results.append(
                        {
                            "suggestion_id": suggestion_id,
                            "status": detail["status"],
                            "result": detail.get("result"),
                            "error": detail.get("last_error") or None,
                        }
                    )
                except AccountingError as error:
                    auto_results.append(
                        {
                            "suggestion_id": suggestion_id,
                            "status": "confirm_failed",
                            "result": None,
                            "error": error.detail,
                        }
                    )
            with self.db.transaction(
                write=True, actor=actor, company_id=company_id, write_scope="company"
            ) as conn:
                book = self.access.book(conn, actor, book_id, "edit")
                refreshed = []
                for item in response["suggestions"]:
                    row = conn.execute(
                        "SELECT * FROM automation_suggestions WHERE id=?", (item["id"],)
                    ).fetchone()
                    refreshed.append(self._view(row))
                response["suggestions"] = refreshed
                response["l3_auto_drafts"] = auto_results
                response["summary"] = {
                    **response["summary"],
                    "l3_auto_draft_count": sum(x["status"] == "confirmed" for x in auto_results),
                }
                self._event(
                    conn,
                    actor,
                    book,
                    "l3_auto_draft",
                    run_id=run_id,
                    note="L3 白名单自动草稿处理完成",
                    payload={
                        "results": [
                            {
                                "suggestion_id": entry["suggestion_id"],
                                "status": entry["status"],
                                "error": entry["error"],
                            }
                            for entry in auto_results
                        ]
                    },
                )
                conn.execute(
                    "UPDATE automation_runs SET result_json=?, finished_at=? WHERE id=?",
                    (_json(response), now(), run_id),
                )
        return response

    def _record_task(self, conn, actor, book, task_type, request_data, idempotency_key, evaluate):
        book_id = book["id"]
        request_full = {"task_type": task_type, **request_data}
        request_json = _json(request_full)
        request_hash = _short(request_json, 64)
        if idempotency_key:
            existing = conn.execute(
                "SELECT * FROM automation_runs WHERE firm_id=? AND company_id=? AND "
                "book_id=? AND task_type=? AND idempotency_key=?",
                (
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    task_type,
                    idempotency_key,
                ),
            ).fetchone()
            if existing is not None:
                if existing["request_hash"] != request_hash:
                    raise AccountingError("同一幂等键已用于不同的自动化请求，请更换幂等键", 409)
                stored = json.loads(existing["result_json"]) if existing["result_json"] else {}
                if task_type == "document_classification" and any(
                    item["payload"].get("document")
                    and not rules.source_matches(request_data, item["payload"])
                    for item in stored.get("suggestions", [])
                ):
                    raise AccountingError("原建议的金额口径已失效，请核对原始资料后重新分类", 409)
                response = dict(stored)
                response["idempotent_replay"] = True
                return response, []
        at = now()
        run_id = "aur_" + uuid4().hex[:24]
        settings_row = self._settings_row(conn, book_id)
        items, base_summary = evaluate(conn, book, settings_row)
        # The run row must exist before suggestions are stored because the
        # schema guards require every suggestion to reference its run in
        # the same firm/company/book scope.
        conn.execute(
            "INSERT INTO automation_runs(id,firm_id,company_id,book_id,task_type,"
            "idempotency_key,request_hash,request_json,result_json,created_by,created_at,"
            "finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                book["firm_id"],
                book["company_id"],
                book_id,
                task_type,
                idempotency_key,
                request_hash,
                request_json,
                "{}",
                actor.user_id,
                at,
                at,
            ),
        )
        suggestions = []
        stats = {
            "suggested_count": 0,
            "manual_count": 0,
            "reused_count": 0,
            "exception_linked": 0,
        }
        l3_candidates = []
        for item in items:
            if task_type == "document_classification":
                draft_control.guard(conn, actor, book, item)
                base_summary["auto_eligible"] = item["evidence"]["auto_eligible"]
            row, reused, linked = self._store_suggestion(
                conn, actor, book, run_id, task_type, item, at
            )
            if reused:
                stats["reused_count"] += 1
            elif row["status"] == "manual_review":
                stats["manual_count"] += 1
            else:
                stats["suggested_count"] += 1
            if linked:
                stats["exception_linked"] += 1
            if not reused and row["status"] == "suggested" and row["level"] == "L3":
                from .followups import enqueue

                enqueue(conn, actor, book, "auto_draft", row["id"], settings_row["version"])
                l3_candidates.append(row["id"])
            suggestions.append(self._view(row))
        summary = {
            **base_summary,
            **stats,
            "suggestion_total": len(items),
            "level": "L3" if l3_candidates else "L2",
            "model_used": False,
        }
        run_view = {
            "id": run_id,
            "book_id": book_id,
            "task_type": task_type,
            "task_type_label": TASK_TYPES.get(task_type, task_type),
            "idempotency_key": idempotency_key,
            "request_hash": request_hash,
            "summary": summary,
            "created_by": actor.user_id,
            "created_at": at,
            "finished_at": at,
        }
        response = {
            "run": run_view,
            "summary": summary,
            "suggestions": suggestions,
            "l3_auto_drafts": [],
            "idempotent_replay": False,
            "policy": POLICY_SUMMARY,
        }
        conn.execute(
            "UPDATE automation_runs SET result_json=?, finished_at=? WHERE id=?",
            (_json(response), at, run_id),
        )
        self._event(
            conn,
            actor,
            book,
            "task_run",
            run_id=run_id,
            note=f"执行自动化任务：{TASK_TYPES[task_type]}",
            payload={"task_type": task_type, "summary": summary, "request_hash": request_hash},
        )
        self._audit(
            conn,
            actor,
            book,
            "automation.task.run",
            run_id,
            {"task_type": task_type, "summary": summary, "request_hash": request_hash},
        )
        return response, l3_candidates

    def followups(self, actor, book_id, *, source_id=None, group=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = "SELECT id,source_id,kind,state,updated_at,summary_json FROM automation_followups WHERE book_id=? AND company_id=? AND firm_id=?"
            params = [book_id, book["company_id"], actor.firm_id]
            if source_id:
                sql += " AND source_id=?"
                params.append(source_id)
            if group == "bank":
                sql += " AND kind IN ('bank_intake','bank_import')"
            elif group == "invoice":
                sql += " AND kind='invoice'"
            sql += " ORDER BY created_at DESC,id DESC LIMIT 30"
            rows = conn.execute(sql, tuple(params)).fetchall()
            return {
                "book_id": book_id,
                "items": [
                    {
                        **{k: row[k] for k in ("id", "kind", "source_id", "state", "updated_at")},
                        "summary": json.loads(row["summary_json"]),
                    }
                    for row in rows
                ],
            }

    def _store_suggestion(self, conn, actor, book, run_id, task_type, item, at):
        existing = conn.execute(
            "SELECT * FROM automation_suggestions WHERE firm_id=? AND company_id=? AND dedup_key=?",
            (book["firm_id"], book["company_id"], item["dedup_key"]),
        ).fetchone()
        if existing is not None:
            self._event(
                conn,
                actor,
                book,
                "suggestion_reused",
                suggestion_id=existing["id"],
                run_id=run_id,
                note="相同输入已有建议，复用原建议，不重复生成",
                payload={"dedup_key": item["dedup_key"]},
            )
            linked = False
            if exists_manual := existing["status"] == "manual_review":
                if existing["exception_item_id"] is None:
                    existing, linked = self._ensure_exception(conn, actor, book, existing, item, at)
            del exists_manual
            return existing, True, linked
        suggestion_id = "asg_" + uuid4().hex[:24]
        status = "manual_review" if item["decision"] == "manual_review" else "suggested"
        conn.execute(
            "INSERT INTO automation_suggestions(id,firm_id,company_id,book_id,run_id,"
            "task_type,status,dedup_key,rule_id,level,confidence,confidence_band,title,"
            "source_ref,payload_json,evidence_json,exception_item_id,confirmed_by,"
            "confirmed_at,result_json,last_error,rejected_by,rejected_at,rejection_reason,"
            "version,created_by,created_at,updated_by,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,'','',NULL,NULL,'',1,?,?,?,?)",
            (
                suggestion_id,
                book["firm_id"],
                book["company_id"],
                book["id"],
                run_id,
                task_type,
                status,
                item["dedup_key"],
                item["rule_id"],
                item.get("level", "L2"),
                float(item["confidence"]),
                item["confidence_band"],
                item["title"],
                item["source_ref"],
                _json(item["payload"]),
                _json(item["evidence"]),
                actor.user_id,
                at,
                actor.user_id,
                at,
            ),
        )
        row = conn.execute(
            "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
        ).fetchone()
        self._event(
            conn,
            actor,
            book,
            "suggestion_created",
            suggestion_id=suggestion_id,
            run_id=run_id,
            note="生成自动化建议（待人工确认）"
            if status == "suggested"
            else "低置信或证据不足，转人工复核",
            payload={
                "status": status,
                "confidence": item["confidence"],
                "rule_id": item["rule_id"],
                "dedup_key": item["dedup_key"],
            },
        )
        linked = False
        if status == "manual_review":
            self._event(
                conn,
                actor,
                book,
                "manual_escalated",
                suggestion_id=suggestion_id,
                run_id=run_id,
                note="低置信/缺字段/歧义，转人工复核并汇入异常池",
                payload={"reasons": [reason["code"] for reason in item["reasons"]]},
            )
            row, linked = self._ensure_exception(conn, actor, book, row, item, at)
        return row, False, linked

    def _ensure_exception(self, conn, actor, book, row, item, at):
        exception = item.get("exception") or {}
        source = {
            "source_type": "automation",
            "source_id": row["id"],
            "source_ref": (exception.get("source_ref") or row["source_ref"] or row["title"])[:500],
            "title": (exception.get("title") or f"自动化任务待人工确认：{row['title']}")[:200],
            "category": exception.get("category", "other"),
            "severity": exception.get("severity", "warning"),
            "priority": exception.get("priority", "normal"),
            "book_id": book["id"],
            "dedup_key": f"automation:{row['id']}"[:200],
            "occurred_at": at,
            "detail": (exception.get("detail") or "")[:1000],
        }
        if row["task_type"] == "bank_match":
            bank_item = conn.execute(
                "SELECT e.dedup_key FROM connector_bank_matches m JOIN exception_pool_items e "
                "ON e.id=m.exception_item_id AND e.book_id=m.book_id AND e.company_id=m.company_id "
                "AND e.firm_id=m.firm_id WHERE m.book_id=? AND m.receipt_record_id=?",
                (book["id"], item["payload"]["receipt_record_id"]),
            ).fetchone()
            if bank_item:
                source["dedup_key"] = bank_item["dedup_key"]
        stats = {"items_created": 0, "sources_added": 0, "merged": 0, "unchanged": 0}
        self.pool._collect_source(
            conn, actor, book["firm_id"], book["company_id"], source, at, stats
        )
        link = conn.execute(
            "SELECT item_id FROM exception_pool_sources WHERE firm_id=? AND company_id=? "
            "AND source_type='automation' AND source_id=?",
            (book["firm_id"], book["company_id"], row["id"]),
        ).fetchone()
        linked = False
        if link is not None and row["exception_item_id"] is None:
            conn.execute(
                "UPDATE automation_suggestions SET exception_item_id=?,updated_by=?,updated_at=? "
                "WHERE id=?",
                (link["item_id"], actor.user_id, at, row["id"]),
            )
            self._event(
                conn,
                actor,
                book,
                "exception_linked",
                suggestion_id=row["id"],
                run_id=row["run_id"],
                note="已汇入异常池等待人工处理",
                payload={"exception_item_id": link["item_id"]},
            )
            linked = True
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (row["id"],)
            ).fetchone()
        return row, linked

    # -------------------------------------------------- document classification
    def run_document_classification(self, actor, payload):
        if payload.source_ref.strip().casefold().startswith("chuguan:"):
            raise AccountingError("出管应收须从资料导入核对来源", 409)
        request_data = payload.model_dump(exclude={"idempotency_key"})

        def evaluate(conn, book, settings_row):
            return self._evaluate_document(conn, book, settings_row, request_data)

        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, payload.book_id, "edit")
        return self._run_task(
            actor,
            payload.book_id,
            "document_classification",
            request_data,
            payload.idempotency_key,
            evaluate,
        )

    def _active_templates(self, conn, book_id):
        return conn.execute(
            "SELECT t.id,t.code,t.name,t.source_kind,t.description,t.current_version,"
            "v.debit_account_code,v.credit_account_code FROM accrual_mapping_templates t "
            "JOIN accrual_mapping_template_versions v ON v.template_id=t.id "
            "AND v.version=t.current_version WHERE t.book_id=? AND t.status='active' "
            "ORDER BY t.code,t.id",
            (book_id,),
        ).fetchall()

    def _evaluate_document(self, conn, book, settings_row, data):
        analysis = rules.classify_document_request(data)
        fields = analysis["fields"]
        reasons = list(analysis["reasons"])
        text = data.get("source_text") or ""
        document_type = analysis["document_type"]
        template = None
        active_templates = []
        if document_type in rules.AUTOMATION_DOCUMENT_TYPES:
            if document_type == "accrual_amortization":
                active_templates = self._active_templates(conn, book["id"])
                template, template_reason = self._resolve_template(
                    active_templates, data.get("template_id"), text
                )
                if template_reason is not None:
                    reasons.append(template_reason)
            else:
                requested = data.get("template_id")
                if requested:
                    reasons.append(
                        {
                            "code": "template_unsupported",
                            "message": "收入确认单使用固定科目模板，不接受自定义模板编号",
                        }
                    )
            active_accounts = {
                row["code"]: row["name"]
                for row in conn.execute(
                    "SELECT code,name FROM accounts WHERE book_id=? AND active=1",
                    (book["id"],),
                ).fetchall()
            }
            required_codes = list(rules.income_required_account_codes(fields["tax_cents"] or 0))
            if document_type == "accrual_amortization":
                if template is not None:
                    required_codes = [
                        template["debit_account_code"],
                        template["credit_account_code"],
                    ]
                else:
                    required_codes = []
            missing_accounts = [code for code in required_codes if code not in active_accounts]
            if missing_accounts:
                reasons.append(
                    {
                        "code": "account_mapping_missing",
                        "message": "科目缺失或已停用：" + "、".join(missing_accounts),
                    }
                )
            period_case = None
            if fields.get("document_date"):
                period = fields["document_date"][:7]
                period_row = conn.execute(
                    "SELECT status FROM periods WHERE book_id=? AND period=?",
                    (book["id"], period),
                ).fetchone()
                period_case = period
                if period_row is None or period_row["status"] != "open":
                    reasons.append(
                        {
                            "code": "period_not_open",
                            "message": f"会计期间 {period} 不存在或未开放，不能生成草稿",
                        }
                    )
            original_reason_count = len(analysis["reasons"])
            added = len(reasons) - original_reason_count
            confidence = analysis["confidence"]
            if added > 0:
                confidence = round(max(0.0, min(confidence - 0.15 * added, 0.6)), 2)
            auto_eligible = analysis["auto_eligible"] and added == 0
            confidence_band = "high" if auto_eligible else "low"
            template_brief = (
                {
                    "id": template["id"],
                    "code": template["code"],
                    "name": template["name"],
                    "source_kind": template["source_kind"],
                    "current_version": template["current_version"],
                    "debit_account_code": template["debit_account_code"],
                    "credit_account_code": template["credit_account_code"],
                }
                if template is not None
                else None
            )
            document = None
            if auto_eligible:
                amount_cents = fields["amount_cents"]
                tax_cents = fields["tax_cents"]
                try:
                    lines = rules.build_document_lines(
                        document_type,
                        amount_cents,
                        tax_cents,
                        debit_code=template["debit_account_code"] if template else None,
                        credit_code=template["credit_account_code"] if template else None,
                    )
                except ValueError as error:
                    reasons.append({"code": "draft_incomplete", "message": str(error)})
                    auto_eligible = False
                    confidence_band = "low"
                else:
                    document = {
                        "document_type": document_type,
                        "document_date": fields["document_date"],
                        "summary": fields["summary"],
                        "counterparty": fields["counterparty"],
                        "currency": "CNY",
                        "lines": lines,
                    }
            label = rules.DOCUMENT_TYPE_LABELS.get(
                document_type or "", document_type or "未识别单据"
            )
            if document is not None:
                title = f"{label}草稿建议：{fields['counterparty']} {fields['amount']}"[:200]
            else:
                title = f"{label}建议转人工：{fields['counterparty'] or '待补全字段'}"[:200]
            # Preserve existing keys for unchanged inputs. A corrected gross amount
            # or newly identified conflict must not retrieve a prior positive suggestion.
            money = analysis["signals"]["money"]
            revised = not money["consistent"] or any(x["kind"] == "gross" for x in money["labels"])
            namespace = "doccls2" if revised else "doccls"
            dedup_key = f"{namespace}:{book['id']}:{_short(_json(data), 40)}"
            evidence = {
                "rule_id": "document-classification.v1",
                "auto_eligible": auto_eligible,
                "confidence": confidence,
                "confidence_band": confidence_band,
                "threshold": LEVEL_THRESHOLD,
                "signals": analysis["signals"],
                "fields": fields,
                "checks": {
                    "template": template_brief,
                    "active_templates": [t["code"] for t in active_templates],
                    "required_account_codes": required_codes,
                    "accounts_active": {code: active_accounts.get(code) for code in required_codes},
                    "period": period_case,
                },
                "reasons": reasons,
                "policy": "规则只做分类、字面字段抽取与固定/模板科目映射；金额税额来自显式输入或字面文本，不计算臆造；确认后仅生成草稿，不提交审批不过账",
            }
            payload = {
                "document": document,
                "fields": fields,
                "reasons": reasons,
                "template": template_brief,
                "rejected_draft": None if document is not None else {"fields": fields},
            }
            whitelist = json.loads(settings_row["l3_whitelist_json"]) if settings_row else []
            l3_enabled = bool(settings_row["l3_enabled"]) if settings_row else False
            level = "L3" if auto_eligible and l3_enabled and document_type in whitelist else "L2"
            decision = "auto_suggest" if auto_eligible else "manual_review"
            item = {
                "decision": decision,
                "dedup_key": dedup_key,
                "rule_id": "document-classification.v1",
                "confidence": confidence,
                "confidence_band": confidence_band,
                "level": level,
                "title": title,
                "source_ref": (data.get("source_ref") or "")[:200],
                "payload": payload,
                "evidence": evidence,
                "reasons": reasons,
                "exception": None,
            }
            if decision == "manual_review":
                codes = {reason["code"] for reason in reasons}
                if codes & {
                    "date_missing",
                    "date_ambiguous",
                    "amount_missing",
                    "amount_ambiguous",
                    "amount_not_positive",
                    "tax_missing",
                    "tax_ambiguous",
                    "counterparty_missing",
                    "counterparty_ambiguous",
                    "account_mapping_missing",
                    "template_not_matched",
                    "template_not_found",
                    "period_not_open",
                    "amount_overflow",
                }:
                    category = "incomplete"
                else:
                    category = "other"
                detail = "；".join(reason["message"] for reason in reasons)[:1000]
                item["exception"] = {
                    "title": f"自动化单据分类待人工确认：{label}"[:200],
                    "category": category,
                    "severity": "warning",
                    "priority": "normal",
                    "source_ref": (data.get("source_ref") or " ".join(text.split())[:120])[:200],
                    "detail": detail,
                }
            base_summary = {
                "document_type": document_type,
                "auto_eligible": auto_eligible,
                "confidence": confidence,
                "confidence_band": confidence_band,
                "reasons": [reason["code"] for reason in reasons],
            }
            return [item], base_summary
        # Unsupported/unknown types simply route to manual review without DB checks.
        reasons = list(analysis["reasons"]) or [
            {"code": "type_missing", "message": "无法唯一确定单据类型，转人工核对"}
        ]
        confidence = min(analysis["confidence"], 0.6)
        label = rules.DOCUMENT_TYPE_LABELS.get(document_type or "", document_type or "未识别单据")
        evidence = {
            "rule_id": "document-classification.v1",
            "auto_eligible": False,
            "confidence": round(confidence, 2),
            "confidence_band": "low",
            "threshold": LEVEL_THRESHOLD,
            "signals": analysis["signals"],
            "fields": fields,
            "reasons": reasons,
            "policy": "规则只做分类、字面字段抽取与固定/模板科目映射；金额税额来自显式输入或字面文本，不计算臆造",
        }
        item = {
            "decision": "manual_review",
            "dedup_key": f"doccls:{book['id']}:{_short(_json(data), 40)}",
            "rule_id": "document-classification.v1",
            "confidence": round(confidence, 2),
            "confidence_band": "low",
            "level": "L2",
            "title": f"{label}建议转人工：{fields['counterparty'] or '待补全字段'}"[:200],
            "source_ref": (data.get("source_ref") or "")[:200],
            "payload": {
                "document": None,
                "fields": fields,
                "reasons": reasons,
                "template": None,
                "rejected_draft": {"fields": fields},
            },
            "evidence": evidence,
            "reasons": reasons,
            "exception": {
                "title": f"自动化单据分类待人工确认：{label}"[:200],
                "category": "incomplete",
                "severity": "warning",
                "priority": "normal",
                "source_ref": (data.get("source_ref") or " ".join(text.split())[:120])[:200],
                "detail": "；".join(reason["message"] for reason in reasons)[:1000],
            },
        }
        return [item], {
            "document_type": document_type,
            "auto_eligible": False,
            "confidence": round(confidence, 2),
            "confidence_band": "low",
            "reasons": [reason["code"] for reason in reasons],
        }

    def _resolve_template(self, active_templates, requested_id, text):
        if not active_templates:
            return None, {
                "code": "template_not_matched",
                "message": "账套没有生效的计提摊销模板，无法唯一确定科目",
            }
        if requested_id:
            matched = [t for t in active_templates if t["id"] == requested_id]
            if not matched:
                return None, {
                    "code": "template_not_found",
                    "message": "指定的计提摊销模板不存在、已停用或已更新版本",
                }
            return matched[0], None
        lowered = text.lower()
        candidates = []
        for template in active_templates:
            name_hit = len(template["name"]) >= 2 and template["name"] in text
            code_hit = template["code"].lower() in lowered
            if name_hit or code_hit:
                candidates.append(template)
        if not candidates:
            kinds = rules.infer_template_kinds(text)
            if len(kinds) == 1:
                candidates = [t for t in active_templates if t["source_kind"] == kinds[0]]
        if len(candidates) == 1:
            return candidates[0], None
        if len(candidates) > 1:
            names = "、".join(f"{t['code']}({t['name']})" for t in candidates)
            return None, {
                "code": "template_not_unique",
                "message": f"多个计提摊销模板同时匹配（{names}），不猜测模板，转人工唯一确定",
            }
        return None, {
            "code": "template_not_matched",
            "message": "未匹配到唯一的计提摊销模板，无法唯一确定借贷科目",
        }

    # ------------------------------------------------------------ bank matching
    def run_bank_match(self, actor, payload):
        request_data = payload.model_dump(exclude={"idempotency_key"})

        def evaluate(conn, book, settings_row):
            return self._evaluate_bank(conn, book, request_data)

        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, payload.book_id, "edit")
        return self._run_task(
            actor,
            payload.book_id,
            "bank_match",
            request_data,
            payload.idempotency_key,
            evaluate,
        )

    @staticmethod
    def _line_from_reference(row):
        reference = row["external_ref"] or ""
        if "|" not in reference:
            return None
        account, serial = reference.split("|", 1)
        description = row["description"] or ""
        suffix = " " + serial
        counterparty = description[: -len(suffix)] if description.endswith(suffix) else description
        return StatementLine(
            account=account,
            serial=serial,
            traded_on=row["line_date"],
            amount_cents=int(row["amount_cents"]),
            counterparty=counterparty,
            line_id=row["id"],
        )

    @staticmethod
    def _receipt_brief(receipt):
        return {
            "account": receipt.account,
            "serial": receipt.serial,
            "traded_on": receipt.traded_on,
            "amount_cents": receipt.amount_cents,
            "amount": _money(receipt.amount_cents)
            if 0 <= receipt.amount_cents <= 99_999_999_999_999
            else str(receipt.amount_cents),
            "counterparty": receipt.counterparty,
        }

    @staticmethod
    def _line_brief(line):
        return {
            "line_id": line.line_id,
            "account": line.account,
            "serial": line.serial,
            "traded_on": line.traded_on,
            "amount_cents": line.amount_cents,
            "amount": _money(line.amount_cents)
            if 0 <= line.amount_cents <= 99_999_999_999_999
            else str(line.amount_cents),
            "counterparty": line.counterparty,
        }

    def _evaluate_bank(self, conn, book, data):
        receipt_rows = conn.execute(
            "SELECT r.id AS record_id,r.external_key,r.record_json FROM connector_records r "
            "JOIN connector_imports i ON i.id=r.first_import_id WHERE r.firm_id=? "
            "AND r.company_id=? AND r.channel='bank_receipt' AND i.book_id=? "
            "ORDER BY r.external_key,r.id",
            (book["firm_id"], book["company_id"], book["id"]),
        ).fetchall()
        matches = {
            row["receipt_record_id"]: row
            for row in conn.execute(
                "SELECT * FROM connector_bank_matches WHERE firm_id=? AND company_id=? "
                "AND book_id=?",
                (book["firm_id"], book["company_id"], book["id"]),
            ).fetchall()
        }
        receipts = []
        meta = {}
        # Connector receipt keys are unique per account + serial. Retain the
        # full statement-side candidate set when checking the affected receipts.
        affected = data.get("receipt_ids")
        for row in receipt_rows:
            if affected is not None and row["record_id"] not in affected:
                continue
            try:
                record = json.loads(row["record_json"])
                receipt = connector_receipt(record, row["record_id"])
            except (ValueError, KeyError, TypeError):
                receipt = Receipt("", "", "", 0, "", row["record_id"])
            receipts.append(receipt)
            meta[receipt.receipt_id] = {
                "external_key": row["external_key"],
                "record": row,
            }
        lines = connector_candidate_lines(conn, book["id"])
        matched_existing = [
            receipt
            for receipt in receipts
            if receipt.receipt_id in matches and matches[receipt.receipt_id]["status"] == "matched"
        ]
        remaining = [
            receipt
            for receipt in receipts
            if not (
                receipt.receipt_id in matches and matches[receipt.receipt_id]["status"] == "matched"
            )
        ]
        outcomes = []
        line_issues = 0
        for receipt in matched_existing:
            connector_match = matches[receipt.receipt_id]
            line_row = conn.execute(
                "SELECT id,external_ref,line_date,description,amount_cents FROM "
                "bank_statement_lines WHERE id=? AND book_id=?",
                (connector_match["statement_line_id"], book["id"]),
            ).fetchone()
            line = self._line_from_reference(line_row) if line_row is not None else None
            if line is None:
                outcomes.append(
                    {
                        "receipt": receipt,
                        "kind": "manual",
                        "reason": "existing_match_invalid",
                        "detail": "连接器已登记匹配，但对应流水缺失或流水缺少账号/流水号引用",
                        "line_id": None,
                        "connector_match": connector_match,
                        "candidate_line_ids": [],
                    }
                )
            else:
                verification = match_receipts([receipt], [line])
                if verification.matched and verification.matched[0][1] == line.line_id:
                    outcomes.append(
                        {
                            "receipt": receipt,
                            "kind": "matched",
                            "line": line,
                            "connector_match": connector_match,
                        }
                    )
                else:
                    reason = (
                        verification.manual[0]["reason"]
                        if verification.manual
                        else "existing_match_invalid"
                    )
                    detail = (
                        verification.manual[0]["detail"]
                        if verification.manual
                        else "连接器已登记匹配与五字段精确匹配校验不一致"
                    )
                    outcomes.append(
                        {
                            "receipt": receipt,
                            "kind": "manual",
                            "reason": "existing_match_invalid",
                            "detail": f"连接器已登记匹配与五字段精确匹配校验不一致（{reason}）：{detail}",
                            "line_id": line.line_id,
                            "connector_match": connector_match,
                            "candidate_line_ids": [line.line_id],
                        }
                    )
        unmatched_lines_count = 0
        if remaining:
            result = match_receipts(remaining, lines)
            exact = {receipt_id: line_id for receipt_id, line_id in result.matched}
            manual_by_receipt = {}
            for entry in result.manual:
                receipt_id = entry.get("receipt")
                if receipt_id is None:
                    line_issues += 1
                    continue
                manual_by_receipt[receipt_id] = entry
            unmatched_lines_count = len(result.unmatched_lines)
            line_by_id = {line.line_id: line for line in lines}
            for receipt in remaining:
                if receipt.receipt_id in exact:
                    line_id = exact[receipt.receipt_id]
                    outcomes.append(
                        {
                            "receipt": receipt,
                            "kind": "matched",
                            "line": line_by_id.get(line_id),
                            "line_id": line_id,
                            "connector_match": matches.get(receipt.receipt_id),
                        }
                    )
                else:
                    entry = manual_by_receipt.get(receipt.receipt_id) or {
                        "reason": "no_candidate",
                        "detail": "没有唯一精确匹配的银行流水",
                    }
                    same_key_lines = []
                    for line in lines:
                        if (
                            line.account == receipt.account
                            and line.serial == receipt.serial
                            and line.traded_on == receipt.traded_on
                            and line.amount_cents == receipt.amount_cents
                            and line.counterparty == receipt.counterparty
                        ):
                            same_key_lines.append(line.line_id)
                    outcomes.append(
                        {
                            "receipt": receipt,
                            "kind": "manual",
                            "reason": entry.get("reason", "no_candidate"),
                            "detail": entry.get("detail", ""),
                            "connector_match": matches.get(receipt.receipt_id),
                            "line_id": entry.get("line_id"),
                            "candidate_line_ids": same_key_lines,
                        }
                    )
        items = []
        for outcome in outcomes:
            receipt = outcome["receipt"]
            info = meta.get(receipt.receipt_id, {})
            external_key = info.get("external_key") or receipt.receipt_id
            connector_match = outcome.get("connector_match")
            connector_brief = (
                {
                    "id": connector_match["id"],
                    "status": connector_match["status"],
                    "reason": connector_match["reason"],
                    "statement_line_id": connector_match["statement_line_id"],
                }
                if connector_match is not None
                else None
            )
            if outcome["kind"] == "matched":
                line = outcome["line"]
                if line is None:
                    continue
                matched_fields = [
                    "account",
                    "serial",
                    "traded_on",
                    "amount_cents",
                    "counterparty",
                ]
                comparison = {
                    "account": {"receipt": receipt.account, "statement": line.account},
                    "serial": {"receipt": receipt.serial, "statement": line.serial},
                    "traded_on": {
                        "receipt": receipt.traded_on,
                        "statement": line.traded_on,
                    },
                    "amount_cents": {
                        "receipt": receipt.amount_cents,
                        "statement": line.amount_cents,
                    },
                    "counterparty": {
                        "receipt": receipt.counterparty,
                        "statement": line.counterparty,
                    },
                }
                payload = {
                    "receipt_record_id": receipt.receipt_id,
                    "receipt_external_key": external_key,
                    "receipt": self._receipt_brief(receipt),
                    "statement_line_id": line.line_id,
                    "statement_line": self._line_brief(line),
                    "matched_fields": matched_fields,
                    "connector_match": connector_brief,
                    "write_off": False,
                    "note": "确认仅接受匹配/核销建议，不自动核销或过账；实际核销由有权人按连接器匹配与账务流程执行",
                }
                evidence = {
                    "rule_id": "bank-exact-five-fields.v1",
                    "auto_eligible": True,
                    "confidence": 1.0,
                    "confidence_band": "high",
                    "threshold": LEVEL_THRESHOLD,
                    "matched_fields": matched_fields,
                    "comparison": comparison,
                    "candidate_count": 1,
                    "receipt_record_id": receipt.receipt_id,
                    "statement_line_id": line.line_id,
                    "connector_match": connector_brief,
                    "write_off_performed": False,
                    "policy": "仅当账号/流水号/日期/金额/对方户名五项全部精确相等且候选流水唯一时给出建议；不自动核销，不修改连接器匹配记录",
                }
                items.append(
                    {
                        "decision": "auto_suggest",
                        "dedup_key": f"bankmatch:{book['id']}:{receipt.receipt_id}:matched:{line.line_id}"[
                            :200
                        ],
                        "rule_id": "bank-exact-five-fields.v1",
                        "confidence": 1.0,
                        "confidence_band": "high",
                        "level": "L2",
                        "title": f"银行回单精确匹配建议：{external_key}"[:200],
                        "source_ref": external_key[:200],
                        "payload": payload,
                        "evidence": evidence,
                        "reasons": [],
                        "exception": None,
                    }
                )
            else:
                reason = outcome["reason"]
                detail = outcome.get("detail") or ""
                reasons = [{"code": reason, "message": detail}]
                receipt_brief = None
                if (
                    receipt.account
                    or receipt.serial
                    or receipt.counterparty
                    or receipt.amount_cents
                ):
                    receipt_brief = self._receipt_brief(receipt)
                payload = {
                    "receipt_record_id": receipt.receipt_id,
                    "receipt_external_key": external_key,
                    "receipt": receipt_brief,
                    "reasons": reasons,
                    "candidate_line_ids": outcome.get("candidate_line_ids", []),
                    "candidate_line_id": outcome.get("line_id"),
                    "connector_match": connector_brief,
                    "write_off": False,
                    "note": "不唯一、不完整或不一致，转人工核对；不自动核销",
                }
                state_hash = _short(
                    _json(
                        {
                            "receipt": receipt_brief,
                            "reason": reason,
                            "detail": detail,
                            "candidates": outcome.get("candidate_line_ids", []),
                            "connector_match": connector_brief,
                        }
                    ),
                    16,
                )
                evidence = {
                    "rule_id": "bank-exact-five-fields.v1",
                    "auto_eligible": False,
                    "confidence": 0.3,
                    "confidence_band": "low",
                    "threshold": LEVEL_THRESHOLD,
                    "reasons": reasons,
                    "reason": reason,
                    "detail": detail,
                    "receipt_record_id": receipt.receipt_id,
                    "existing_connector_match": connector_brief,
                    "candidate_line_ids": outcome.get("candidate_line_ids", []),
                    "write_off_performed": False,
                    "policy": "仅当五项字段全部精确相等且候选流水唯一时给出建议；重复、拆分、部分、模糊或无候选一律转人工，不自动核销",
                }
                category = (
                    "incomplete"
                    if reason in ("receipt_incomplete", "line_incomplete")
                    else "source_missing"
                    if reason == "no_candidate"
                    else "other"
                )
                items.append(
                    {
                        "decision": "manual_review",
                        "dedup_key": f"bankmatch:{book['id']}:{receipt.receipt_id}:manual:{reason}:{state_hash}"[
                            :200
                        ],
                        "rule_id": "bank-exact-five-fields.v1",
                        "confidence": 0.3,
                        "confidence_band": "low",
                        "level": "L2",
                        "title": f"银行回单匹配转人工：{external_key}（{reason}）"[:200],
                        "source_ref": external_key[:200],
                        "payload": payload,
                        "evidence": evidence,
                        "reasons": reasons,
                        "exception": {
                            "title": f"自动化银行匹配待人工确认：回单 {external_key}"[:200],
                            "category": category,
                            "severity": "warning",
                            "priority": "normal",
                            "source_ref": external_key[:200],
                            "detail": f"{reason}: {detail}"[:1000],
                        },
                    }
                )
        base_summary = {
            "receipts_total": len(receipts),
            "candidate_lines": len(lines),
            "already_matched": len(matched_existing),
            "line_issues": line_issues,
            "unmatched_statement_lines": unmatched_lines_count,
            "write_off_performed": False,
        }
        return items, base_summary

    # -------------------------------------------------------- invoice vouchers
    def run_invoice_voucher(self, actor, payload):
        request_data = payload.model_dump(exclude={"idempotency_key"})

        def evaluate(conn, book, settings_row):
            return self._evaluate_invoice(conn, book, request_data)

        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, payload.book_id, "edit")
        return self._run_task(
            actor,
            payload.book_id,
            "invoice_voucher",
            request_data,
            payload.idempotency_key,
            evaluate,
        )

    def _evaluate_invoice(self, conn, book, data):
        batch_id = data["batch_id"]
        batch = conn.execute(
            "SELECT * FROM invoice_import_batches WHERE id=? AND book_id=? AND firm_id=? "
            "AND company_id=?",
            (batch_id, book["id"], book["firm_id"], book["company_id"]),
        ).fetchone()
        if batch is None:
            raise AccountingError("发票导入批次不存在或已归档", 404)
        rows = json.loads(batch["rows_json"])
        self.invoices._match(conn, book["id"], rows)
        payments = payment_invoice_numbers(conn, book["id"])
        accounts = {
            row["code"]: row["name"]
            for row in conn.execute(
                "SELECT code,name FROM accounts WHERE book_id=? AND active=1",
                (book["id"],),
            ).fetchall()
        }
        items = []
        skipped = {
            "void": 0,
            "red": 0,
            "duplicate": 0,
            "matched": 0,
            "direction": 0,
            "incomplete": 0,
            "out_of_period": 0,
        }
        rows_total = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            rows_total += 1
            if row.get("void"):
                skipped["void"] += 1
                continue
            if row.get("red"):
                skipped["red"] += 1
                continue
            if row.get("duplicate"):
                skipped["duplicate"] += 1
                continue
            if row.get("match") is not None:
                skipped["matched"] += 1
                continue
            direction = row.get("direction")
            mapping = rules.invoice_mapping(direction) if isinstance(direction, str) else None
            if mapping is None:
                skipped["direction"] += 1
                continue
            amount = row.get("amount_cents")
            tax = row.get("tax_cents")
            total = row.get("total_cents")
            line = row.get("line")
            invoice_date = row.get("date")
            numbers_ok = all(
                isinstance(value, int) and not isinstance(value, bool)
                for value in (amount, tax, total, line)
            )
            if (
                not numbers_ok
                or amount < 0
                or tax < 0
                or total <= 0
                or amount + tax != total
                or not isinstance(invoice_date, str)
                or len(invoice_date) < 8
                or len(invoice_date[:7]) != 7
            ):
                skipped["incomplete"] += 1
                continue
            if invoice_date[:7] != book["period"]:
                skipped["out_of_period"] += 1
                continue
            required = [mapping["settlement"], mapping["profit"]]
            if tax > 0:
                required.append(mapping["tax"])
            missing = [code for code in required if code not in accounts]
            invoice_brief = {
                "line": line,
                "number": row.get("number", ""),
                "date": invoice_date,
                "seller": row.get("seller", ""),
                "buyer": row.get("buyer", ""),
                "direction": direction,
                "amount_cents": amount,
                "tax_cents": tax,
                "total_cents": total,
                "item": row.get("item", ""),
            }
            if direction == "output":
                preview = [
                    {
                        "direction": "debit",
                        "account_code": mapping["settlement"],
                        "account_name": accounts.get(mapping["settlement"], ""),
                        "amount": _money(total),
                    },
                    {
                        "direction": "credit",
                        "account_code": mapping["profit"],
                        "account_name": accounts.get(mapping["profit"], ""),
                        "amount": _money(amount),
                    },
                ]
                if tax > 0:
                    preview.append(
                        {
                            "direction": "credit",
                            "account_code": mapping["tax"],
                            "account_name": accounts.get(mapping["tax"], ""),
                            "amount": _money(tax),
                        }
                    )
            else:
                preview = [
                    {
                        "direction": "debit",
                        "account_code": mapping["profit"],
                        "account_name": accounts.get(mapping["profit"], ""),
                        "amount": _money(amount),
                    }
                ]
                if tax > 0:
                    preview.append(
                        {
                            "direction": "debit",
                            "account_code": mapping["tax"],
                            "account_name": accounts.get(mapping["tax"], ""),
                            "amount": _money(tax),
                        }
                    )
                preview.append(
                    {
                        "direction": "credit",
                        "account_code": mapping["settlement"],
                        "account_name": accounts.get(mapping["settlement"], ""),
                        "amount": _money(total),
                    }
                )
            overlap = normalize_tax_id(row.get("number")) in payments
            if missing or overlap:
                reason = (
                    {
                        "code": "payment_overlap",
                        "message": "付款台账已有此发票号，请核对原业务，勿重复挂账",
                    }
                    if overlap
                    else {
                        "code": "account_mapping_missing",
                        "message": "科目映射缺失或已停用：" + "、".join(missing),
                    }
                )
                state_hash = _short(
                    _json(
                        {
                            "invoice": invoice_brief,
                            "mapping": mapping,
                            "missing": missing,
                            **({"payment_overlap": True} if overlap else {}),
                        }
                    ),
                    16,
                )
                items.append(
                    {
                        "decision": "manual_review",
                        "dedup_key": f"invoicevoucher:{book['id']}:{batch_id}:{line}:manual:{state_hash}"[
                            :200
                        ],
                        "rule_id": "invoice-standard-mapping.v1",
                        "confidence": 0.3,
                        "confidence_band": "low",
                        "level": "L2",
                        "title": f"发票 {row.get('number') or line} 转凭证建议转人工：{reason['message']}"[
                            :200
                        ],
                        "source_ref": f"invoice:{batch_id}:{line}"[:200],
                        "payload": {
                            "batch_id": batch_id,
                            "line": line,
                            "invoice": invoice_brief,
                            "mapping": mapping,
                            "missing_accounts": missing,
                            "accrual": None,
                            "reasons": [reason],
                            "note": reason["message"]
                            if overlap
                            else "不自动生成凭证；由人工补全科目映射后处理",
                        },
                        "evidence": {
                            "rule_id": "invoice-standard-mapping.v1",
                            "auto_eligible": False,
                            "confidence": 0.3,
                            "confidence_band": "low",
                            "threshold": LEVEL_THRESHOLD,
                            "reasons": [reason],
                            "mapping": mapping,
                            "accounts_checked": required,
                            "missing_accounts": missing,
                            "invoice": invoice_brief,
                            "policy": "相同发票号需人工确认"
                            if overlap
                            else "固定科目映射；映射缺失不猜测科目，转人工",
                        },
                        "reasons": [reason],
                        "exception": {
                            "title": f"自动化发票转凭证待人工确认：发票 {row.get('number') or line}"[
                                :200
                            ],
                            "category": "incomplete",
                            "severity": "warning",
                            "priority": "normal",
                            "source_ref": f"invoice:{batch_id}:{line}"[:200],
                            "detail": reason["message"][:1000],
                        },
                    }
                )
                continue
            state_hash = _short(
                _json(
                    {
                        "invoice": invoice_brief,
                        "mapping": mapping,
                        "journal_preview": preview,
                    }
                ),
                16,
            )
            items.append(
                {
                    "decision": "auto_suggest",
                    "dedup_key": f"invoicevoucher:{book['id']}:{batch_id}:{line}:{state_hash}"[
                        :200
                    ],
                    "rule_id": "invoice-standard-mapping.v1",
                    "confidence": 1.0,
                    "confidence_band": "high",
                    "level": "L2",
                    "title": f"发票 {row.get('number') or line} 转凭证建议"[:200],
                    "source_ref": f"invoice:{batch_id}:{line}"[:200],
                    "payload": {
                        "batch_id": batch_id,
                        "line": line,
                        "invoice": invoice_brief,
                        "mapping": mapping,
                        "accrual": {
                            "line": line,
                            "settlement_account": mapping["settlement"],
                            "profit_account": mapping["profit"],
                            "tax_account": mapping["tax"] if tax > 0 else "",
                        },
                        "journal_preview": preview,
                        "note": "确认后仅生成挂账草稿，不自动审批、不自动过账",
                    },
                    "evidence": {
                        "rule_id": "invoice-standard-mapping.v1",
                        "auto_eligible": True,
                        "confidence": 1.0,
                        "confidence_band": "high",
                        "threshold": LEVEL_THRESHOLD,
                        "mapping": mapping,
                        "accounts_checked": required,
                        "account_names": {code: accounts.get(code, "") for code in required},
                        "journal_preview": preview,
                        "invoice": invoice_brief,
                        "source": "发票导入批次行",
                        "policy": "固定科目映射+确定性整数分分录布局；凭证创建复用既有过账引擎（仅草稿）；不自动审批/过账",
                    },
                    "reasons": [],
                    "exception": None,
                }
            )
        base_summary = {
            "batch_id": batch_id,
            "rows_total": rows_total,
            "skipped": skipped,
        }
        return items, base_summary

    # ------------------------------------------------------------- confirmation
    def confirm(self, actor, suggestion_id, payload):
        return self._confirm(
            actor,
            suggestion_id,
            expected_version=payload.expected_version,
            note=payload.note,
            source="human",
        )

    def _build_plan(self, conn, actor, book, row, at):
        task = row["task_type"]
        payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
        if task == "document_classification":
            document = payload.get("document")
            if not isinstance(document, dict):
                raise AccountingError("该建议没有可生成的单据草稿（低置信建议不提供一键确认）", 409)
            marker = f"[自动化{row['id'][:12]}] "
            summary = f"{marker}{document.get('summary') or ''}"[:200]
            try:
                create = DocumentCreate(
                    document_type=document.get("document_type"),
                    document_date=document.get("document_date"),
                    summary=summary,
                    counterparty=document.get("counterparty") or "",
                    currency=document.get("currency") or "CNY",
                    lines=document.get("lines") or [],
                )
            except Exception as error:  # pydantic validation or bad payload
                raise AccountingError(f"建议中的单据草稿不完整：{error}", 409) from error
            return {"mode": "document", "create": create, "marker": marker}
        if task == "bank_match":
            if not payload.get("receipt_record_id") or not payload.get("statement_line_id"):
                raise AccountingError("该建议缺少回单或流水匹配依据，无法确认", 409)
            return {"mode": "accept", "payload": payload}
        if task == "invoice_voucher":
            accrual = payload.get("accrual")
            batch_id = payload.get("batch_id")
            if not isinstance(accrual, dict) or not batch_id:
                raise AccountingError("该建议缺少凭证挂账参数，无法确认", 409)
            try:
                item = InvoiceAccrualItem(**accrual)
            except Exception as error:
                raise AccountingError(f"建议中的凭证挂账参数不完整：{error}", 409) from error
            return {"mode": "invoice", "batch_id": batch_id, "item": item}
        raise AccountingError("不支持的自动化建议类型", 409)

    def _recover_plan(self, conn, actor, book, row, attempt, at):
        task = row["task_type"]
        if task == "document_classification":
            marker = f"[自动化{row['id'][:12]}] "
            document = conn.execute(
                "SELECT id,document_no,document_type,status,version FROM accounting_documents "
                "WHERE book_id=? AND firm_id=? AND company_id=? AND substr(summary,1,?)=? "
                "ORDER BY created_at LIMIT 1",
                (
                    book["id"],
                    book["firm_id"],
                    book["company_id"],
                    len(marker),
                    marker,
                ),
            ).fetchone()
            if document is not None:
                return {
                    "mode": "finalize",
                    "result": {
                        "document_id": document["id"],
                        "document_no": document["document_no"],
                        "document_type": document["document_type"],
                        "status": document["status"],
                        "version": document["version"],
                        "recovered": True,
                    },
                }
            raise AccountingError(
                "上次确认处理中断且未找到对应草稿，系统不会自动重发；请人工核对后重新运行任务生成新建议",
                409,
            )
        if task == "invoice_voucher":
            payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
            accrual = payload.get("accrual")
            batch_id = payload.get("batch_id")
            if not isinstance(accrual, dict) or not batch_id:
                raise AccountingError("建议缺少凭证挂账参数，无法恢复", 409)
            try:
                item = InvoiceAccrualItem(**accrual)
            except Exception as error:
                raise AccountingError(f"建议中的凭证挂账参数不完整：{error}", 409) from error
            return {"mode": "invoice", "batch_id": batch_id, "item": item}
        if task == "bank_match":
            payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
            if not payload.get("receipt_record_id") or not payload.get("statement_line_id"):
                raise AccountingError("该建议缺少回单或流水匹配依据，无法确认", 409)
            return {"mode": "accept", "payload": payload}
        raise AccountingError("不支持的自动化建议类型", 409)

    def _confirm(self, actor, suggestion_id, *, expected_version, note, source):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("自动化建议不存在或无权访问", 404)
            book_id = row["book_id"]
            company_id = self.access.book(conn, actor, book_id, "edit")["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("自动化建议不存在或无权访问", 404)
            attempt = conn.execute(
                "SELECT * FROM automation_confirm_attempts WHERE suggestion_id=?",
                (suggestion_id,),
            ).fetchone()
            at = now()
            if attempt is not None and attempt["status"] == "succeeded":
                return self._detail(conn, row, confirmation_replayed=True)
            if attempt is not None and attempt["status"] == "failed":
                raise AccountingError(
                    "该建议上次确认失败，系统不会自动重发；请人工核对原始业务或重新运行任务生成新建议后再操作",
                    409,
                )
            if book["period_status"] != "open":
                raise AccountingError("账期已关闭，请人工核对", 409)
            if source == "L3_whitelist":
                from .followups import validate_auto

                validate_auto(conn, self, book, row)
                draft_control.validate(conn, actor, book, row)
            if attempt is None:
                if row["status"] != "suggested":
                    raise AccountingError(
                        "仅待确认的自动建议可以确认；低置信建议已转人工，请在异常池或人工单据流程处理",
                        409,
                    )
                if row["version"] != expected_version:
                    raise AccountingError("建议已被更新，请刷新后重试", 409)
                plan = self._build_plan(conn, actor, book, row, at)
                attempt_id = "aca_" + uuid4().hex[:24]
                conn.execute(
                    "INSERT INTO automation_confirm_attempts(id,suggestion_id,firm_id,"
                    "company_id,book_id,task_type,status,actor_id,started_at,finished_at,"
                    "result_json,error,request_version) "
                    "VALUES(?,?,?,?,?,?,'started',?,?,NULL,'','',?)",
                    (
                        attempt_id,
                        suggestion_id,
                        book["firm_id"],
                        book["company_id"],
                        book["id"],
                        row["task_type"],
                        actor.user_id,
                        at,
                        expected_version,
                    ),
                )
                self._event(
                    conn,
                    actor,
                    book,
                    "confirm_attempt",
                    suggestion_id=row["id"],
                    run_id=row["run_id"],
                    note="人工确认建议，开始执行受控写动作",
                    payload={
                        "expected_version": expected_version,
                        "source": source,
                        "note": note,
                    },
                )
                plan["attempt_id"] = attempt_id
            else:
                plan = self._recover_plan(conn, actor, book, row, attempt, at)
                if plan["mode"] == "finalize":
                    self._event(
                        conn,
                        actor,
                        book,
                        "confirm_attempt",
                        suggestion_id=row["id"],
                        run_id=row["run_id"],
                        note="恢复上次中断的确认尝试，核对已产生的草稿",
                        payload={"attempt_id": attempt["id"], "source": source},
                    )
                    return self._finalize_success(
                        conn, actor, book, row, plan["result"], at, source=source, note=note
                    )
                plan["attempt_id"] = attempt["id"]
                self._event(
                    conn,
                    actor,
                    book,
                    "confirm_attempt",
                    suggestion_id=row["id"],
                    run_id=row["run_id"],
                    note="恢复上次中断的确认尝试（幂等重放业务动作）",
                    payload={"attempt_id": attempt["id"], "source": source},
                )
            if plan["mode"] == "document":
                from .followups import recheck_document

                recheck_document(conn, self, book, row)
                # Keep the attempt, draft and outcome under the same company fence.
                if draft_control.duplicate(conn, book, row["source_ref"], exclude=suggestion_id):
                    raise AccountingError("此来源已有单据，请核对原单", 409)
                detail = self.documents._insert_draft(conn, actor, book, plan["create"])
                if row["source_ref"].startswith("chuguan:"):
                    from ..connectors.income import link_registered

                    link_registered(self.db, conn, actor, book, row, detail)
                draft_control.link(conn, actor, book, row, detail)
                result = {
                    "document_id": detail["id"],
                    "document_no": detail["document_no"],
                    "document_type": detail["document_type"],
                    "status": detail["status"],
                    "version": detail["version"],
                    "recovered": False,
                }
                return self._finalize_success(
                    conn, actor, book, row, result, at, source=source, note=note
                )
        attempt_id = plan["attempt_id"]
        if plan["mode"] == "accept":
            payload = plan["payload"]
            result = {
                "accepted": True,
                "write_off": False,
                "receipt_record_id": payload.get("receipt_record_id"),
                "statement_line_id": payload.get("statement_line_id"),
                "message": "已接受匹配/核销建议；本系统不执行自动核销，实际核销需由有权人在连接器匹配与账务流程中人工完成",
            }
        elif plan["mode"] == "invoice":
            request = InvoiceAccrualRequest(
                items=[plan["item"]],
                reason="自动化发票转凭证建议经人工确认生成挂账草稿",
            )
            try:
                outcome = self.invoices.accrue(actor, book_id, plan["batch_id"], request)
            except Exception as error:
                return self._finalize_failure(
                    actor, book_id, suggestion_id, error, source=source, note=note
                )
            result = {
                "batch_id": plan["batch_id"],
                "created": outcome.get("created"),
                "replayed": outcome.get("replayed"),
                "items": outcome.get("items"),
            }
        else:
            raise AccountingError("不支持的确认动作", 409)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            return self._finalize_success(
                conn, actor, book, row, result, now(), source=source, note=note
            )

    def _finalize_success(self, conn, actor, book, row, result, at, *, source, note):
        result_json = _json(result)
        updated = conn.execute(
            "UPDATE automation_confirm_attempts SET status='succeeded',finished_at=?,"
            "result_json=?,error='' WHERE suggestion_id=? AND status='started'",
            (at, result_json, row["id"]),
        )
        if updated.rowcount != 1:
            current = conn.execute(
                "SELECT * FROM automation_confirm_attempts WHERE suggestion_id=?",
                (row["id"],),
            ).fetchone()
            if current is not None and current["status"] == "succeeded":
                fresh = conn.execute(
                    "SELECT * FROM automation_suggestions WHERE id=?", (row["id"],)
                ).fetchone()
                return self._detail(conn, fresh, confirmation_replayed=True)
            raise AccountingError("确认状态异常，未重复执行写动作；请人工核对", 409)
        conn.execute(
            "UPDATE automation_suggestions SET status='confirmed',confirmed_by=?,"
            "confirmed_at=?,result_json=?,last_error='',version=version+1,updated_by=?,"
            "updated_at=? WHERE id=? AND status='suggested'",
            (actor.user_id, at, result_json, actor.user_id, at, row["id"]),
        )
        self._event(
            conn,
            actor,
            book,
            "confirm_succeeded",
            suggestion_id=row["id"],
            run_id=row["run_id"],
            note="确认动作成功（仅生成草稿或接受建议，不自动审批/核销/过账）",
            payload={"result": result, "note": note, "source": source},
        )
        self._audit(
            conn,
            actor,
            book,
            "automation.suggestion.confirm",
            row["id"],
            {"task_type": row["task_type"], "result": result, "source": source, "note": note},
        )
        fresh = conn.execute(
            "SELECT * FROM automation_suggestions WHERE id=?", (row["id"],)
        ).fetchone()
        if row["level"] == "L3":
            from .followups import finish_auto

            finish_auto(conn, self, fresh, at)
        return self._detail(conn, fresh)

    def _finalize_failure(self, actor, book_id, suggestion_id, error, *, source, note):
        error_text = (
            getattr(error, "detail", None) or str(error) or error.__class__.__name__
        ).strip()[:1000]
        if len(error_text) < 2:
            error_text = "确认动作失败：" + (error_text or "未知错误")
        with self.db.transaction(actor=actor) as conn:
            company_id = self.access.book(conn, actor, book_id, "edit")["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            attempt = conn.execute(
                "SELECT * FROM automation_confirm_attempts WHERE suggestion_id=?",
                (suggestion_id,),
            ).fetchone()
            at = now()
            if attempt is not None and attempt["status"] == "succeeded":
                return self._detail(conn, row, confirmation_replayed=True)
            if attempt is not None:
                conn.execute(
                    "UPDATE automation_confirm_attempts SET status='failed',finished_at=?,"
                    "error=?,result_json='' WHERE suggestion_id=? AND status='started'",
                    (at, error_text, suggestion_id),
                )
            conn.execute(
                "UPDATE automation_suggestions SET status='confirm_failed',confirmed_by=?,"
                "confirmed_at=?,last_error=?,version=version+1,updated_by=?,updated_at=? "
                "WHERE id=? AND status='suggested'",
                (actor.user_id, at, error_text, actor.user_id, at, suggestion_id),
            )
            self._event(
                conn,
                actor,
                book,
                "confirm_failed",
                suggestion_id=row["id"],
                run_id=row["run_id"],
                note="确认动作失败，标记失败且不自动重发",
                payload={"error": error_text, "source": source, "note": note},
            )
            self._audit(
                conn,
                actor,
                book,
                "automation.suggestion.confirm_failed",
                row["id"],
                {"error": error_text, "source": source, "note": note},
            )
        raise AccountingError(
            "确认失败，建议已标记为确认失败且系统不会自动重发，请人工核对后处理：" + error_text,
            409,
        )

    def reject(self, actor, suggestion_id, payload):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("自动化建议不存在或无权访问", 404)
            book_id = row["book_id"]
            company_id = self.access.book(conn, actor, book_id, "edit")["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            row = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            if row["status"] not in ("suggested", "manual_review"):
                raise AccountingError("该建议已有确认结果或已驳回，不能再驳回", 409)
            if row["version"] != payload.expected_version:
                raise AccountingError("建议已被更新，请刷新后重试", 409)
            at = now()
            conn.execute(
                "UPDATE automation_suggestions SET status='rejected',rejected_by=?,"
                "rejected_at=?,rejection_reason=?,version=version+1,updated_by=?,updated_at=? "
                "WHERE id=?",
                (actor.user_id, at, payload.reason, actor.user_id, at, suggestion_id),
            )
            self._event(
                conn,
                actor,
                book,
                "suggestion_rejected",
                suggestion_id=row["id"],
                run_id=row["run_id"],
                note="人工驳回自动化建议",
                payload={"reason": payload.reason},
            )
            self._audit(
                conn,
                actor,
                book,
                "automation.suggestion.reject",
                row["id"],
                {"reason": payload.reason, "task_type": row["task_type"]},
            )
            fresh = conn.execute(
                "SELECT * FROM automation_suggestions WHERE id=?", (suggestion_id,)
            ).fetchone()
            return self._detail(conn, fresh)

    # -------------------------------------------------------- runs and metrics
    def list_runs(self, actor, book_id, *, limit=20, offset=0):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM automation_runs WHERE firm_id=? AND "
                "company_id=? AND book_id=?",
                (book["firm_id"], book["company_id"], book_id),
            ).fetchone()["total"]
            rows = conn.execute(
                "SELECT * FROM automation_runs WHERE firm_id=? AND company_id=? AND "
                "book_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (book["firm_id"], book["company_id"], book_id, limit, offset),
            ).fetchall()
            return {
                "items": [self._run_view(row) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def evaluation(self, actor, book_id):
        """Deterministic baseline report computed only from recorded facts."""

        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM automation_suggestions WHERE firm_id=? AND company_id=? "
                "AND book_id=? ORDER BY created_at,id",
                (book["firm_id"], book["company_id"], book_id),
            ).fetchall()
            attempts = conn.execute(
                "SELECT a.status, COUNT(*) AS total FROM automation_confirm_attempts a "
                "JOIN automation_suggestions s ON s.id=a.suggestion_id "
                "WHERE s.firm_id=? AND s.company_id=? AND s.book_id=? GROUP BY a.status",
                (book["firm_id"], book["company_id"], book_id),
            ).fetchall()
            settings_row = self._settings_row(conn, book_id)
            current = draft_control.describe(
                conn, actor, book, self._settings_view(settings_row, book_id)
            )
        by_task = {}
        total = 0
        auto = 0
        manual = 0
        status_counts = {}
        exception_linked = 0
        for row in rows:
            total += 1
            evidence = json.loads(row["evidence_json"]) if row["evidence_json"] else {}
            is_auto = bool(evidence.get("auto_eligible"))
            if is_auto:
                auto += 1
            else:
                manual += 1
            status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
            if row["exception_item_id"]:
                exception_linked += 1
            bucket = by_task.setdefault(
                row["task_type"],
                {
                    "total": 0,
                    "auto_suggest": 0,
                    "manual_review": 0,
                    "statuses": {},
                },
            )
            bucket["total"] += 1
            bucket["auto_suggest" if is_auto else "manual_review"] += 1
            bucket["statuses"][row["status"]] = bucket["statuses"].get(row["status"], 0) + 1
        denominator = auto + manual
        attempts_by_status = {row["status"]: row["total"] for row in attempts}
        terminal_attempts = attempts_by_status.get("succeeded", 0) + attempts_by_status.get(
            "failed", 0
        )

        def ratio(numerator, denominator_value):
            if denominator_value == 0:
                return None
            return round(numerator / denominator_value, 4)

        return {
            "book_id": book_id,
            "generated_at": now(),
            "evaluation_mode": "rule_based_synthetic_baseline",
            "model_used": False,
            "suggestions": {
                "total": total,
                "auto_suggest": auto,
                "manual_review": manual,
                "statuses": status_counts,
                "exception_linked": exception_linked,
                "auto_suggest_rate": ratio(auto, denominator),
                "manual_review_rate": ratio(manual, denominator),
                "by_task": by_task,
            },
            "confirmations": {
                "attempted": attempts_by_status.get("started", 0)
                + attempts_by_status.get("succeeded", 0)
                + attempts_by_status.get("failed", 0),
                "succeeded": attempts_by_status.get("succeeded", 0),
                "failed": attempts_by_status.get("failed", 0),
                "in_progress": attempts_by_status.get("started", 0),
                "success_rate": ratio(attempts_by_status.get("succeeded", 0), terminal_attempts),
            },
            "settings": {
                "default_level": "L2",
                "l3_enabled": current["l3_enabled"],
                "l3_whitelist": current["l3_whitelist"],
            },
            "definitions": {
                "auto_suggest": "规则置信度达到阈值且证据完整、无歧义、通过模板/科目/期间校验的待确认建议",
                "manual_review": "低置信、缺字段、歧义、多模板/多科目缺失或异常场景，一律转人工并入异常池",
                "auto_suggest_rate": "auto_suggest ÷ (auto_suggest + manual_review)；分母为 0 时为 null",
                "confirm_success_rate": "succeeded ÷ (succeeded + failed)；无终态确认尝试时为 null",
                "data_source": "自动化任务运行记录、建议与确认尝试事实表；不使用真实模型、真实客户数据或外部银行/发票数据",
                "synthetic_data": "评测与测试均使用合成账套与合成票据/流水数据",
            },
            "policy": POLICY_SUMMARY,
        }
