"""Unified exception pool service (B8).

The pool aggregates exception evidence from the existing business records
(document exception records, withdrawn voucher requests, exception cases and
intelligence findings) plus manual registrations.  It never replaces the
original records, never deletes evidence and never closes an exception
silently: every state change is an explicit audited action with a mandatory
resolution code and note.
"""

import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from ..accounting.book_permissions import permissions_view
from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError, Actor
from ..accounting.service import now
from ..intelligence.service import IntelligenceService
from .assignment import (
    SOURCE_STEPS,
    inspection_code,
    may_handle,
    resolution_blocker,
    restricted_handlers,
    stale_assignment,
)
from .locators import source_locator
from .models import (
    OPEN_STATUSES,
    POOL_ACTIONS,
    POOL_CATEGORIES,
    POOL_PRIORITIES,
    POOL_SEVERITIES,
    POOL_SOURCE_TYPES,
    POOL_STATUSES,
    RESOLUTION_CODES,
    SHANGHAI,
    normalize_due_at,
    parse_timestamp,
)
from .telemetry import record_metric_event

logger = logging.getLogger(__name__)

SHEET_INSPECTIONS = (
    "inspection:industry:",
    "inspection:sheetconfirm:",
    "inspection:sheetprepare:",
)
RESTRICTED_INSPECTIONS = ("inspection:materials:", *SHEET_INSPECTIONS)

DOCUMENT_ACTIONS_TO_METRIC = {
    "submitted": "document_submitted",
    "approved": "document_approved",
    "rejected": "document_rejected",
    "cancelled": "document_cancelled",
    "exception_recorded": "document_exception_recorded",
}
VOUCHER_KIND_LABELS = {"generation": "生成凭证", "reversal": "红冲凭证"}
BLOCKING_DOCUMENT_CATEGORIES = {"amount_mismatch", "approval_missing", "source_missing"}


class ExceptionPoolService:
    def __init__(self, db, intelligence=None):
        self.db = db
        self.access = AccessControl()
        self.intelligence = intelligence

    # ------------------------------------------------------------ permissions
    def _visible_company_ids(self, conn, actor):
        rows = conn.execute(
            "SELECT c.id FROM companies c JOIN firm_clients fc "
            "ON fc.company_id = c.id AND fc.firm_id = ? "
            "WHERE fc.status = 'active' AND c.status = 'active' ORDER BY c.id",
            (actor.firm_id,),
        ).fetchall()
        visible = []
        for row in rows:
            try:
                self.access.company(conn, actor, row["id"])
            except AccountingError:
                continue
            visible.append(row["id"])
        return visible

    def _can_manage(self, conn, actor, company_id):
        if self.access.firm_role(conn, actor) in ("owner", "admin"):
            return True
        if self.access.company_role(conn, actor, company_id) in (
            "owner",
            "admin",
            "finance",
        ):
            return True
        books = conn.execute(
            "SELECT id FROM books WHERE firm_id = ? AND company_id = ? ORDER BY id",
            (actor.firm_id, company_id),
        ).fetchall()
        for book in books:
            try:
                self.access.book(conn, actor, book["id"], "review")
            except AccountingError:
                continue
            return True
        return False

    def _require_manage(self, conn, actor, company_id):
        if not self._can_manage(conn, actor, company_id):
            raise AccountingError("需要异常池管理权限（企业财务/管理员或账套复核权限）", 403)

    def _assignee_allowed(self, conn, actor, company_id, assignee_id, item=None):
        if item is not None:
            handlers = restricted_handlers(conn, item)
            if handlers is not None:
                return any(row["user_id"] == assignee_id for row in handlers)
        assignee = Actor(user_id=assignee_id, firm_id=actor.firm_id)
        try:
            self.access.company(conn, assignee, company_id)
        except AccountingError:
            return False
        return item is None or may_handle(conn, assignee, item, access=self.access)

    # ------------------------------------------------------------- primitives
    @staticmethod
    def _user_name(conn, user_id):
        if not user_id:
            return None
        row = conn.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()
        return row["name"] if row else None

    @staticmethod
    def _check_version(row, expected_version):
        if int(row["version"]) != int(expected_version):
            raise AccountingError("异常已被其他人更新，请刷新后重试", 409)

    def _fetch_item(self, conn, item_id, for_update=False):
        sql = "SELECT * FROM exception_pool_items WHERE id = ?"
        if for_update and getattr(self.db, "is_postgres", False):
            sql += " FOR UPDATE"
        return conn.execute(sql, (item_id,)).fetchone()

    def _require_item_scope(self, conn, actor, row):
        if row["firm_id"] != actor.firm_id:
            raise AccountingError("异常不存在或无权访问", 404)
        if row["book_id"]:
            book = self.access.book(conn, actor, row["book_id"])
            if book["company_id"] != row["company_id"] or (
                row["dedup_key"].startswith(RESTRICTED_INSPECTIONS)
                and not book["permissions"]["edit"]
            ):
                raise AccountingError("异常不存在或无权访问", 404)

    def visible_rows(self, conn, actor, rows):
        """Apply the same book and material-request scope in listings and metrics."""
        allowed = {}
        for row in rows:
            scope = (
                row["firm_id"],
                row["company_id"],
                row["book_id"],
                row["dedup_key"].startswith(RESTRICTED_INSPECTIONS),
            )
            if scope not in allowed:
                try:
                    self._require_item_scope(conn, actor, row)
                    allowed[scope] = True
                except AccountingError:
                    allowed[scope] = False
            if allowed[scope]:
                yield row

    def _require_item(self, conn, item_id, for_update=False):
        row = self._fetch_item(conn, item_id, for_update=for_update)
        if row is None:
            raise AccountingError("异常不存在或无权访问", 404)
        return row

    def _require_visible_item(self, conn, actor, item_id, for_update=False):
        row = self._require_item(conn, item_id, for_update=for_update)
        self._require_item_scope(conn, actor, row)
        return row

    def _surviving_item(self, conn, item):
        """Follow explicit merge links to the surviving item of an exception."""
        seen = {item["id"]}
        row = item
        while row["merged_into"] and row["merged_into"] not in seen and len(seen) < 16:
            seen.add(row["merged_into"])
            target = self._fetch_item(conn, row["merged_into"])
            if target is None:
                break
            row = target
        return row

    def _append_event(
        self,
        conn,
        item,
        action,
        actor,
        at,
        *,
        note="",
        from_status=None,
        to_status=None,
        payload=None,
    ):
        event_id = uuid4().hex
        sequence = conn.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 FROM exception_pool_events WHERE item_id = ?",
            (item["id"],),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO exception_pool_events "
            "(id, firm_id, company_id, item_id, sequence, action, actor_id, note, "
            "from_status, to_status, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                item["firm_id"],
                item["company_id"],
                item["id"],
                int(sequence),
                action,
                actor.user_id,
                note,
                from_status,
                to_status,
                json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                at,
            ),
        )
        return event_id

    def _item_company(self, actor, item_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            row = self._require_visible_item(conn, actor, item_id)
            self.access.company(conn, actor, row["company_id"])
            return row["company_id"]

    def _emit_pool_event(
        self, actor, item, event_type, *, event_id, occurred_at=None, payload=None
    ):
        try:
            record_metric_event(
                self.db,
                actor,
                event_type=event_type,
                object_type="pool_item",
                object_id=item["id"],
                firm_id=item["firm_id"],
                company_id=item["company_id"],
                book_id=item["book_id"],
                document_type=None,
                period=None,
                occurred_at=occurred_at,
                dedup_key=f"{event_type}:{event_id}",
                payload=payload or {},
            )
        except Exception:  # telemetry must never fail an already-committed action
            logger.warning("exception pool telemetry failed for %s", item["id"], exc_info=True)

    # ---------------------------------------------------------- serialization
    @staticmethod
    def _is_overdue(row, now_dt):
        if row["status"] == "resolved":
            return False
        due = parse_timestamp(row["due_at"])
        return bool(due is not None and due < now_dt)

    def _serialize_item(self, conn, row, now_dt, *, detail=False, actor=None):
        data = {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "dedup_key": row["dedup_key"],
            "source_type": row["source_type"],
            "source_type_label": "主动检查"
            if row["dedup_key"].startswith("inspection:")
            else POOL_SOURCE_TYPES.get(row["source_type"], row["source_type"]),
            "source_id": row["source_id"],
            "source_ref": row["source_ref"],
            "title": row["title"],
            "category": row["category"],
            "category_label": POOL_CATEGORIES.get(row["category"], row["category"]),
            "severity": row["severity"],
            "severity_label": POOL_SEVERITIES.get(row["severity"], row["severity"]),
            "status": row["status"],
            "status_label": POOL_STATUSES.get(row["status"], row["status"]),
            "priority": row["priority"],
            "priority_label": POOL_PRIORITIES.get(row["priority"], row["priority"]),
            "assignee_id": row["assignee_id"],
            "assignee_name": self._user_name(conn, row["assignee_id"]),
            "due_at": row["due_at"],
            "is_overdue": self._is_overdue(row, now_dt),
            "first_seen_at": row["first_seen_at"],
            "last_seen_at": row["last_seen_at"],
            "resolved_at": row["resolved_at"],
            "resolved_by": row["resolved_by"],
            "resolved_by_name": self._user_name(conn, row["resolved_by"]),
            "resolution_code": row["resolution_code"],
            "resolution_code_label": (
                RESOLUTION_CODES.get(row["resolution_code"], row["resolution_code"])
                if row["resolution_code"]
                else None
            ),
            "resolution_note": row["resolution_note"],
            "merged_into": row["merged_into"],
            "merged_at": row["merged_at"],
            "merged_by": row["merged_by"],
            "merged_by_name": self._user_name(conn, row["merged_by"]),
            "version": int(row["version"]),
            "created_by": row["created_by"],
            "created_by_name": self._user_name(conn, row["created_by"]),
            "created_at": row["created_at"],
            "updated_by": row["updated_by"],
            "updated_at": row["updated_at"],
        }
        if detail:
            sources = conn.execute(
                "SELECT * FROM exception_pool_sources WHERE item_id = ? ORDER BY linked_at, id",
                (row["id"],),
            ).fetchall()
            events = conn.execute(
                "SELECT * FROM exception_pool_events WHERE item_id = ? ORDER BY sequence",
                (row["id"],),
            ).fetchall()
            merged_rows = conn.execute(
                "SELECT * FROM exception_pool_items WHERE merged_into = ? ORDER BY merged_at, id",
                (row["id"],),
            ).fetchall()
            sources_view = [
                self._source_view(conn, source, merged_from_item_id=None) for source in sources
            ]
            traces = [self._source_trace(conn, source, row) for source in sources]
            merged_items = []
            for merged in merged_rows:
                try:
                    self._require_item_scope(conn, actor, merged)
                except AccountingError:
                    continue
                merged_sources = conn.execute(
                    "SELECT * FROM exception_pool_sources WHERE item_id = ? ORDER BY linked_at, id",
                    (merged["id"],),
                ).fetchall()
                for source in merged_sources:
                    sources_view.append(
                        self._source_view(conn, source, merged_from_item_id=merged["id"])
                    )
                    trace = self._source_trace(conn, source, merged)
                    trace["merged_from_item_id"] = merged["id"]
                    traces.append(trace)
                merged_items.append(
                    self._serialize_item(conn, merged, now_dt, detail=True, actor=actor)
                )
            data["sources"] = sources_view
            data["traces"] = traces
            data["merged_items"] = merged_items
            data["events"] = [
                {
                    "id": event["id"],
                    "sequence": int(event["sequence"]),
                    "action": event["action"],
                    "action_label": POOL_ACTIONS.get(event["action"], event["action"]),
                    "actor_id": event["actor_id"],
                    "actor_name": self._user_name(conn, event["actor_id"]),
                    "note": event["note"],
                    "from_status": event["from_status"],
                    "to_status": event["to_status"],
                    "payload": json.loads(event["payload_json"] or "{}"),
                    "created_at": event["created_at"],
                }
                for event in events
            ]
        return data

    def _source_view(self, conn, source, *, merged_from_item_id=None):
        return {
            "id": source["id"],
            "item_id": source["item_id"],
            "merged_from_item_id": merged_from_item_id,
            "source_type": source["source_type"],
            "source_type_label": "主动检查"
            if source["source_id"].startswith("inspection:")
            else POOL_SOURCE_TYPES.get(source["source_type"], source["source_type"]),
            "source_id": source["source_id"],
            "source_ref": source["source_ref"],
            "detail": source["detail"],
            "linked_by": source["linked_by"],
            "linked_by_name": self._user_name(conn, source["linked_by"]),
            "linked_at": source["linked_at"],
        }

    @staticmethod
    def _document_summary(row):
        if row is None:
            return None
        return {
            "id": row["document_id"],
            "document_no": row["document_no"],
            "document_type": row["document_type"],
            "period": row["period"],
            "status": row["document_status"],
            "book_id": row["document_book_id"],
        }

    def _source_trace(self, conn, source, item):
        kind = source["source_type"]
        firm_id = source["firm_id"]
        company_id = source["company_id"]
        if kind == "document":
            row = conn.execute(
                "SELECT r.id, r.category, r.reason, r.registered_by, r.registered_at, "
                "d.id AS document_id, d.document_no, d.document_type, d.period, "
                "d.status AS document_status, d.book_id AS document_book_id "
                "FROM document_exception_records r "
                "JOIN accounting_documents d ON d.id = r.document_id "
                "WHERE r.id = ? AND r.firm_id = ? AND r.company_id = ?",
                (source["source_id"], firm_id, company_id),
            ).fetchone()
            if row is None:
                return {
                    "trace_type": "document",
                    "available": False,
                    "label": "单据异常记录已不可用",
                    "record_id": source["source_id"],
                }
            return {
                "trace_type": "document",
                "available": True,
                "label": "单据异常记录",
                "record_id": row["id"],
                "category": row["category"],
                "category_label": POOL_CATEGORIES.get(row["category"], row["category"]),
                "reason": row["reason"],
                "registered_by": row["registered_by"],
                "registered_at": row["registered_at"],
                "document": self._document_summary(row),
            }
        if kind == "document_voucher":
            row = conn.execute(
                "SELECT w.request_id, w.reason, w.withdrawn_by, w.created_at AS withdrawn_at, "
                "w.request_version, v.kind, v.attempt, r.status AS request_status, "
                "d.id AS document_id, d.document_no, d.document_type, d.period, "
                "d.status AS document_status, d.book_id AS document_book_id "
                "FROM manual_review_withdrawals w "
                "JOIN manual_review_requests r ON r.id = w.request_id AND r.book_id = w.book_id "
                "JOIN accounting_document_vouchers v ON v.review_request_id = w.request_id "
                "AND v.book_id = w.book_id "
                "JOIN accounting_documents d ON d.id = v.document_id "
                "WHERE w.request_id = ? AND v.firm_id = ? AND v.company_id = ?",
                (source["source_id"], firm_id, company_id),
            ).fetchone()
            if row is None:
                return {
                    "trace_type": "document_voucher",
                    "available": False,
                    "label": "凭证申请撤回记录已不可用",
                    "request_id": source["source_id"],
                }
            return {
                "trace_type": "document_voucher",
                "available": True,
                "label": "凭证申请撤回记录",
                "request_id": row["request_id"],
                "kind": row["kind"],
                "kind_label": VOUCHER_KIND_LABELS.get(row["kind"], row["kind"]),
                "attempt": int(row["attempt"]),
                "request_status": row["request_status"],
                "reason": row["reason"],
                "withdrawn_by": row["withdrawn_by"],
                "withdrawn_at": row["withdrawn_at"],
                "document": self._document_summary(row),
            }
        if kind == "case":
            row = conn.execute(
                "SELECT id, title, request_reason, kind, state, priority, due_on, "
                "assignee_id, recipient_id, book_id, event_id, created_by, created_at "
                "FROM case_tasks WHERE id = ? AND firm_id = ? AND company_id = ?",
                (source["source_id"], firm_id, company_id),
            ).fetchone()
            if row is None:
                return {
                    "trace_type": "case",
                    "available": False,
                    "label": "异常工单已不可用",
                    "case_id": source["source_id"],
                }
            return {
                "trace_type": "case",
                "available": True,
                "label": "异常工单",
                "case_id": row["id"],
                "title": row["title"],
                "request_reason": row["request_reason"],
                "state": row["state"],
                "priority": row["priority"],
                "due_on": row["due_on"],
                "assignee_id": row["assignee_id"],
                "book_id": row["book_id"],
                "event_id": row["event_id"],
                "created_at": row["created_at"],
            }
        if kind == "intelligence":
            event_id, _, code = source["source_id"].partition(":")
            row = conn.execute(
                "SELECT id, company_id, created_at, payload FROM business_events "
                "WHERE id = ? AND firm_id = ? AND company_id = ?",
                (event_id, firm_id, company_id),
            ).fetchone()
            description = ""
            if row is not None:
                try:
                    description = str(json.loads(row["payload"] or "{}").get("description", ""))
                except (TypeError, ValueError):
                    description = ""
            return {
                "trace_type": "intelligence",
                "available": row is not None,
                "label": "智能核查发现" if row is not None else "智能核查事件已不可用",
                "event_id": event_id,
                "code": code,
                "event_description": description,
                "event_created_at": row["created_at"] if row is not None else None,
            }
        if kind == "tplus_export":
            row = conn.execute(
                "SELECT ri.id, ri.receipt_id, ri.batch_id, ri.batch_version, ri.item_key, "
                "ri.result, ri.note, ri.reported_debit_cents, ri.reported_credit_cents, "
                "ri.reported_closing_cents, r.receipt_ref, r.received_at, r.received_by, "
                "b.dataset, b.period, b.book_id AS batch_book_id "
                "FROM tplus_export_receipt_items ri "
                "JOIN tplus_export_receipts r ON r.id = ri.receipt_id "
                "AND r.firm_id = ri.firm_id AND r.company_id = ri.company_id "
                "JOIN tplus_export_batches b ON b.id = ri.batch_id "
                "AND b.firm_id = ri.firm_id AND b.company_id = ri.company_id "
                "WHERE ri.id = ? AND ri.firm_id = ? AND ri.company_id = ?",
                (source["source_id"], firm_id, company_id),
            ).fetchone()
            if row is None:
                return {
                    "trace_type": "tplus_export",
                    "available": False,
                    "label": "T+ 回执差异记录已不可用",
                    "record_id": source["source_id"],
                }
            return {
                "trace_type": "tplus_export",
                "available": True,
                "label": "T+ 导出回执差异",
                "record_id": row["id"],
                "receipt_id": row["receipt_id"],
                "receipt_ref": row["receipt_ref"],
                "received_at": row["received_at"],
                "received_by": row["received_by"],
                "batch_id": row["batch_id"],
                "batch_version": int(row["batch_version"]),
                "item_key": row["item_key"],
                "result": row["result"],
                "result_label": {
                    "matched": "一致",
                    "amount_diff": "金额不一致",
                    "missing": "回执缺失",
                    "extra": "回执多出",
                    "rejected": "T+ 回执失败",
                }.get(row["result"], row["result"]),
                "note": row["note"],
                "dataset": row["dataset"],
                "period": row["period"],
                "book_id": row["batch_book_id"],
            }
        if kind == "manual" and source["source_id"].startswith("inspection:"):
            trace = {
                "trace_type": "manual",
                "available": True,
                "label": "主动检查",
                "source_ref": source["source_ref"],
                "detail": source["detail"],
            }
            if source["source_id"].startswith("inspection:invoice:"):
                from .inspection_rules import matching_invoice_rows

                trace["invoice_rows"] = matching_invoice_rows(
                    conn, item["book_id"], source["source_id"], source["source_ref"]
                )
            if item["dedup_key"] == source["source_id"] and item["dedup_key"].startswith(
                SHEET_INSPECTIONS
            ):
                from .sheet_checks import source_sheet

                sheet = source_sheet(conn, item)
                if sheet:
                    trace["sheet"] = sheet
            if (
                item["dedup_key"].startswith("inspection:materials:")
                and item["dedup_key"] == source["source_id"]
            ):
                row = conn.execute(
                    "SELECT id,title,due_on FROM material_requests WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                    (
                        source["source_id"].removeprefix("inspection:materials:"),
                        item["book_id"],
                        firm_id,
                        company_id,
                    ),
                ).fetchone()
                if row:
                    trace.update(
                        material_id=row["id"],
                        detail=f"{row['title']} · 截止 {row['due_on']} · {source['detail']}",
                    )
            return trace
        if kind == "manual" and item["dedup_key"].startswith("manual:"):
            return {
                "trace_type": "manual",
                "available": True,
                "label": "人工登记",
                "source_ref": source["source_ref"],
                "detail": source["detail"],
            }
        return source_locator(conn, source, item["book_id"])

    def _detail_in_tx(self, conn, actor, item, now_dt=None):
        now_dt = now_dt or datetime.now(timezone.utc)
        detail = self._serialize_item(conn, item, now_dt, detail=True, actor=actor)
        manageable = self._can_manage(conn, actor, item["company_id"])
        is_assignee = item["assignee_id"] == actor.user_id
        merged_into = item["merged_into"]
        active = item["status"] != "resolved"
        eligible = active and may_handle(conn, actor, item, access=self.access)
        released = eligible and not is_assignee and stale_assignment(conn, item)
        blocker = resolution_blocker(conn, item) if active else None
        if blocker:
            detail["resolution_blocker"] = blocker
        if released:
            detail["assignee_unavailable"] = True
        detail["permissions"] = {
            "can_manage": manageable,
            "can_assign": manageable and item["status"] != "resolved",
            "can_claim": eligible
            and (
                released
                or item["status"] == "open"
                and (item["assignee_id"] in (None, actor.user_id))
            ),
            "can_start": eligible
            and not released
            and item["status"] in ("open", "acknowledged")
            and (manageable or is_assignee or item["assignee_id"] is None),
            "can_comment": True,
            "can_resolve": active and not blocker and (manageable or (is_assignee and eligible)),
            "can_reopen": item["status"] == "resolved" and manageable and not merged_into,
            "can_merge": manageable
            and active
            and not merged_into
            and inspection_code(item) not in SOURCE_STEPS,
        }
        if item["dedup_key"].startswith("fleet:"):
            for flag in (
                "can_assign",
                "can_claim",
                "can_start",
                "can_resolve",
                "can_reopen",
                "can_merge",
            ):
                detail["permissions"][flag] = False
        if merged_into:
            target = self._fetch_item(conn, merged_into)
            if target is not None:
                try:
                    self._require_item_scope(conn, actor, target)
                except AccountingError:
                    return detail
                detail["merged_target"] = {
                    "id": target["id"],
                    "title": target["title"],
                    "status": target["status"],
                    "status_label": POOL_STATUSES.get(target["status"], target["status"]),
                    "source_type": target["source_type"],
                    "source_ref": target["source_ref"],
                }
        return detail

    # ----------------------------------------------------------------- queries
    def assignees(self, actor, company_id, item_id=None):
        """Active users who may be assigned exception items of this company."""
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            item = None
            if item_id is not None:
                item = self._require_visible_item(conn, actor, item_id)
                if item["company_id"] != company_id:
                    raise AccountingError("异常不存在或无权访问", 404)
                self._require_manage(conn, actor, company_id)
                if item["status"] == "resolved" or item["dedup_key"].startswith("fleet:"):
                    return {"assignees": []}
                handlers = restricted_handlers(conn, item)
                if handlers is not None:
                    return {"assignees": handlers}
            rows = conn.execute(
                "SELECT u.id AS user_id, u.name FROM users u WHERE u.active=1 AND ("
                "EXISTS (SELECT 1 FROM company_memberships m WHERE m.company_id=? "
                "AND m.user_id=u.id) OR EXISTS (SELECT 1 FROM memberships fm WHERE "
                "fm.firm_id=? AND fm.user_id=u.id AND (fm.role IN ('owner','admin') OR EXISTS("
                "SELECT 1 FROM effective_book_access a WHERE a.firm_id=fm.firm_id AND a.user_id=fm.user_id AND a.book_id=?)))"
                ") ORDER BY u.name, u.id",
                (company_id, actor.firm_id, item["book_id"] if item else None),
            ).fetchall()
            return {
                "assignees": [
                    dict(row)
                    for row in rows
                    if not item
                    or may_handle(
                        conn, Actor(row["user_id"], actor.firm_id), item, access=self.access
                    )
                ]
            }

    def list(
        self,
        actor,
        company_id=None,
        book_id=None,
        status=None,
        source_type=None,
        category=None,
        assignee_id=None,
        overdue=False,
        mine=False,
        q=None,
        limit=20,
        offset=0,
        source_id=None,
    ):
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise AccountingError("分页参数无效")
        if status and status not in POOL_STATUSES:
            raise AccountingError("异常状态无效")
        if source_type and source_type not in POOL_SOURCE_TYPES:
            raise AccountingError("异常来源无效")
        if category and category not in POOL_CATEGORIES:
            raise AccountingError("异常分类无效")
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            if company_id:
                self.access.company(conn, actor, company_id)
                companies = [company_id]
            else:
                companies = self._visible_company_ids(conn, actor)
            now_dt = datetime.now(timezone.utc)
            if not companies:
                return {
                    "items": [],
                    "total": 0,
                    "counts": {"total": 0, "open": 0, "overdue": 0, "mine": 0, "by_status": {}},
                    "as_of": now_dt.isoformat(),
                    "limit": limit,
                    "offset": offset,
                }
            parts = [
                "firm_id = ?",
                "company_id IN (" + ", ".join("?" for _ in companies) + ")",
            ]
            values = [actor.firm_id, *companies]
            for column, value in (
                ("book_id", book_id),
                ("status", status),
                ("source_type", None if source_id else source_type),
                ("category", category),
                ("assignee_id", assignee_id),
            ):
                if value:
                    parts.append(f"{column} = ?")
                    values.append(value)
            if source_id:
                if not source_type or not company_id:
                    raise AccountingError("请指定来源单位与类型")
                # Match the actual relation, including secondary sources of a merged item.
                # Findings use the event identifier followed by ':' and the check code.
                if source_type == "intelligence":
                    condition = "substr(s.source_id,1,?)=?"
                    args = [len(source_id) + 1, source_id + ":"]
                else:
                    condition = "s.source_id=?"
                    args = [source_id]
                parts.append(
                    "EXISTS (SELECT 1 FROM exception_pool_sources s "
                    "WHERE s.item_id=exception_pool_items.id AND s.firm_id=exception_pool_items.firm_id "
                    "AND s.company_id=exception_pool_items.company_id AND s.source_type=? AND "
                    + condition
                    + ")"
                )
                values.extend([source_type, *args])
            if q:
                like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                parts.append("(title LIKE ? ESCAPE '\\' OR source_ref LIKE ? ESCAPE '\\')")
                values.extend([like, like])
            rows = conn.execute(
                "SELECT * FROM exception_pool_items WHERE "
                + " AND ".join(parts)
                + " ORDER BY updated_at DESC, id DESC",
                tuple(values),
            ).fetchall()
            items = []
            for row in self.visible_rows(conn, actor, rows):
                is_overdue = self._is_overdue(row, now_dt)
                if overdue and not is_overdue:
                    continue
                if mine and row["assignee_id"] != actor.user_id:
                    continue
                items.append((row, is_overdue))
            by_status = {}
            for row, _ in items:
                by_status[row["status"]] = by_status.get(row["status"], 0) + 1
            counts = {
                "total": len(items),
                "open": sum(1 for row, _ in items if row["status"] in OPEN_STATUSES),
                "overdue": sum(1 for _, flag in items if flag),
                "mine": sum(1 for row, _ in items if row["assignee_id"] == actor.user_id),
                "by_status": by_status,
            }
            page = items[offset : offset + limit]
            return {
                "items": [self._serialize_item(conn, row, now_dt) for row, _ in page],
                "total": len(items),
                "counts": counts,
                "as_of": now_dt.isoformat(),
                "limit": limit,
                "offset": offset,
            }

    def get(self, actor, item_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            row = self._require_visible_item(conn, actor, item_id)
            self.access.company(conn, actor, row["company_id"])
            return self._detail_in_tx(conn, actor, row)

    # ------------------------------------------------------------- collection
    def _document_sources(self, conn, firm_id, company_id, book_id, actor):
        sources = []
        rows = conn.execute(
            "SELECT r.id, r.book_id, r.document_id, r.category, r.reason, r.registered_at, "
            "r.registered_by, d.document_no, d.document_type, d.period "
            "FROM document_exception_records r "
            "JOIN accounting_documents d ON d.id = r.document_id "
            "WHERE r.firm_id = ? AND r.company_id = ? "
            + ("AND r.book_id = ? " if book_id else "")
            + "ORDER BY r.registered_at, r.id",
            (firm_id, company_id, book_id) if book_id else (firm_id, company_id),
        ).fetchall()
        for row in rows:
            category = row["category"]
            sources.append(
                {
                    "source_type": "document",
                    "source_id": row["id"],
                    "source_ref": f"{row['document_no']} / {POOL_CATEGORIES.get(category, category)}",
                    "dedup_key": f"document:{row['book_id']}:{row['document_id']}:{category}",
                    "title": f"单据异常：{POOL_CATEGORIES.get(category, category)}（{row['document_no']}）",
                    "category": category,
                    "severity": "blocking"
                    if category in BLOCKING_DOCUMENT_CATEGORIES
                    else "warning",
                    "detail": row["reason"],
                    "occurred_at": row["registered_at"],
                    "book_id": row["book_id"],
                    "priority": "high" if category in BLOCKING_DOCUMENT_CATEGORIES else "normal",
                }
            )
        voucher_rows = conn.execute(
            "SELECT w.request_id, w.reason, w.created_at AS withdrawn_at, w.withdrawn_by, "
            "v.kind, v.attempt, v.document_id, v.book_id, r.status AS request_status, "
            "d.document_no, d.document_type, d.period "
            "FROM manual_review_withdrawals w "
            "JOIN manual_review_requests r ON r.id = w.request_id AND r.book_id = w.book_id "
            "JOIN accounting_document_vouchers v ON v.review_request_id = w.request_id "
            "AND v.book_id = w.book_id "
            "JOIN accounting_documents d ON d.id = v.document_id "
            "WHERE v.firm_id = ? AND v.company_id = ? "
            + ("AND v.book_id = ? " if book_id else "")
            + "ORDER BY w.created_at, w.request_id",
            (firm_id, company_id, book_id) if book_id else (firm_id, company_id),
        ).fetchall()
        for row in voucher_rows:
            kind_label = VOUCHER_KIND_LABELS.get(row["kind"], row["kind"])
            sources.append(
                {
                    "source_type": "document_voucher",
                    "source_id": row["request_id"],
                    "source_ref": f"{row['document_no']} / {kind_label}（第 {row['attempt']} 次申请）",
                    "dedup_key": (
                        f"document_voucher:{row['book_id']}:{row['document_id']}:"
                        f"{row['kind']}:{row['request_id']}"
                    ),
                    "title": f"凭证申请已撤回：{kind_label}（{row['document_no']}）",
                    "category": "approval_missing",
                    "severity": "blocking",
                    "detail": row["reason"],
                    "occurred_at": row["withdrawn_at"],
                    "book_id": row["book_id"],
                    "priority": "high",
                }
            )
        return sources

    def _case_sources(self, conn, firm_id, company_id, book_id):
        today = datetime.now(timezone.utc).astimezone(SHANGHAI).date()
        rows = conn.execute(
            "SELECT id, title, request_reason, priority, due_on, book_id, created_at, created_by "
            "FROM case_tasks WHERE firm_id = ? AND company_id = ? AND kind = 'exception' "
            "AND state <> 'closed' "
            + ("AND book_id = ? " if book_id else "")
            + "ORDER BY created_at, id",
            (firm_id, company_id, book_id) if book_id else (firm_id, company_id),
        ).fetchall()
        sources = []
        for row in rows:
            overdue = False
            if row["due_on"]:
                try:
                    from datetime import date as _date

                    overdue = _date.fromisoformat(str(row["due_on"])[:10]) < today
                except ValueError:
                    overdue = False
            category = "case_overdue" if overdue else "other"
            title = f"异常工单：{row['title']}"
            sources.append(
                {
                    "source_type": "case",
                    "source_id": row["id"],
                    "source_ref": f"工单 {row['id'][:12]}",
                    "dedup_key": f"case:{row['id']}",
                    "title": title[:200],
                    "category": category,
                    "severity": "blocking" if row["priority"] == "urgent" else "warning",
                    "detail": row["request_reason"],
                    "occurred_at": row["created_at"],
                    "book_id": row["book_id"],
                    "priority": row["priority"] if row["priority"] in POOL_PRIORITIES else "normal",
                }
            )
        return sources

    def _intelligence_findings(self, actor, company_id):
        """Read unresolved intelligence findings (own transaction) before sync."""
        findings = []
        warning = None
        try:
            offset = 0
            total = 0
            while offset < 1000:
                page = (self.intelligence or IntelligenceService(self.db, storage=None)).exceptions(
                    actor, company_id=company_id, limit=100, offset=offset
                )
                batch = page.get("findings") or []
                total = int(page.get("total") or 0)
                findings.extend(batch)
                offset += len(batch)
                if not batch or offset >= total:
                    break
            if total > len(findings):
                warning = f"智能发现超过 1000 条，本次仅汇总前 {len(findings)} 条"
        except AccountingError as error:
            warning = f"智能发现读取被跳过：{error.detail}"
        except Exception:  # noqa: BLE001 - other sources must still be collected
            logger.warning("intelligence findings read failed during pool sync", exc_info=True)
            warning = "智能发现读取失败，已跳过（异常池其他来源不受影响）"
        return findings, warning

    def _intelligence_sources(self, conn, actor, company_id, book_id, findings, at):
        """Map unresolved intelligence findings to pool sources inside a write tx."""
        sources = []
        for finding in findings:
            event_id = finding.get("event_id")
            code = finding.get("code")
            if not event_id or not code:
                continue
            book_row = conn.execute(
                "SELECT book_id FROM business_mappings WHERE event_id = ? ORDER BY book_id LIMIT 1",
                (event_id,),
            ).fetchone()
            mapped_book_id = book_row["book_id"] if book_row else None
            if mapped_book_id:
                valid = conn.execute(
                    "SELECT 1 FROM books WHERE id = ? AND firm_id = ? AND company_id = ?",
                    (mapped_book_id, actor.firm_id, company_id),
                ).fetchone()
                if valid is None:
                    mapped_book_id = None
            if book_id and mapped_book_id != book_id:
                continue
            payload = finding.get("payload") or {}
            message = ""
            if isinstance(payload, dict):
                message = str(payload.get("message") or "")
            severity = "blocking" if finding.get("severity") == "blocking" else "warning"
            sources.append(
                {
                    "source_type": "intelligence",
                    "source_id": f"{event_id}:{code}",
                    "source_ref": f"事件 {str(event_id)[:12]} / {code}",
                    "dedup_key": f"intelligence:{event_id}:{code}",
                    "title": f"智能发现：{code}"[:200],
                    "category": "intelligence",
                    "severity": severity,
                    "detail": message[:1000],
                    "occurred_at": at,
                    "book_id": mapped_book_id,
                    "priority": "high" if severity == "blocking" else "normal",
                }
            )
        return sources

    def _collect_source(self, conn, actor, firm_id, company_id, source, at, stats):
        existing_source = conn.execute(
            "SELECT * FROM exception_pool_sources "
            "WHERE firm_id = ? AND company_id = ? AND source_type = ? AND source_id = ?",
            (firm_id, company_id, source["source_type"], source["source_id"]),
        ).fetchone()
        if existing_source is not None:
            item = self._fetch_item(conn, existing_source["item_id"])
            if item is not None:
                if item["merged_into"]:
                    item = self._surviving_item(conn, item)
                seen = parse_timestamp(source.get("occurred_at"))
                current = parse_timestamp(item["last_seen_at"])
                if seen is not None and (current is None or seen > current):
                    seen_iso = seen.astimezone(timezone.utc).isoformat(timespec="microseconds")
                    conn.execute(
                        "UPDATE exception_pool_items SET last_seen_at = ? WHERE id = ?",
                        (seen_iso, item["id"]),
                    )
            stats["unchanged"] += 1
            return None
        item = conn.execute(
            "SELECT * FROM exception_pool_items "
            "WHERE firm_id = ? AND company_id = ? AND dedup_key = ?",
            (firm_id, company_id, source["dedup_key"]),
        ).fetchone()
        if item is not None and item["merged_into"]:
            item = self._surviving_item(conn, item)
        seen = parse_timestamp(source.get("occurred_at"))
        seen_iso = (
            seen.astimezone(timezone.utc).isoformat(timespec="microseconds")
            if seen is not None
            else at
        )
        if item is None:
            item_id = "epi_" + uuid4().hex[:24]
            conn.execute(
                "INSERT INTO exception_pool_items "
                "(id, firm_id, company_id, book_id, dedup_key, source_type, source_id, "
                "source_ref, title, category, severity, status, priority, assignee_id, "
                "due_at, first_seen_at, last_seen_at, resolved_at, resolved_by, "
                "resolution_code, resolution_note, version, created_by, created_at, "
                "updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, NULL, NULL, ?, ?, "
                "NULL, NULL, NULL, NULL, 1, ?, ?, ?, ?)",
                (
                    item_id,
                    firm_id,
                    company_id,
                    source["book_id"],
                    source["dedup_key"],
                    source["source_type"],
                    source["source_id"],
                    source["source_ref"][:500],
                    source["title"][:200],
                    source["category"],
                    source["severity"],
                    source.get("priority", "normal"),
                    seen_iso,
                    seen_iso,
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                ),
            )
            item = self._fetch_item(conn, item_id)
            conn.execute(
                "INSERT INTO exception_pool_sources "
                "(id, firm_id, company_id, item_id, source_type, source_id, source_ref, "
                "detail, linked_by, linked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid4().hex,
                    firm_id,
                    company_id,
                    item_id,
                    source["source_type"],
                    source["source_id"],
                    source["source_ref"][:500],
                    source.get("detail", "")[:1000],
                    actor.user_id,
                    at,
                ),
            )
            self._append_event(
                conn,
                item,
                "collected",
                actor,
                at,
                note=source.get("collection_note")
                or f"汇聚自{POOL_SOURCE_TYPES.get(source['source_type'], source['source_type'])}：{source['source_ref']}",
                from_status=None,
                to_status="open",
                payload={
                    "source_type": source["source_type"],
                    "source_id": source["source_id"],
                },
            )
            stats["items_created"] += 1
            stats["sources_added"] += 1
            return item_id
        conn.execute(
            "INSERT INTO exception_pool_sources "
            "(id, firm_id, company_id, item_id, source_type, source_id, source_ref, "
            "detail, linked_by, linked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                firm_id,
                company_id,
                item["id"],
                source["source_type"],
                source["source_id"],
                source["source_ref"][:500],
                source.get("detail", "")[:1000],
                actor.user_id,
                at,
            ),
        )
        current = parse_timestamp(item["last_seen_at"])
        last_seen = seen_iso
        if current is not None and seen is not None and current > seen:
            last_seen = item["last_seen_at"]
        conn.execute(
            "UPDATE exception_pool_items SET last_seen_at = ? WHERE id = ?",
            (last_seen, item["id"]),
        )
        self._append_event(
            conn,
            item,
            "merged",
            actor,
            at,
            note=f"合并来源{POOL_SOURCE_TYPES.get(source['source_type'], source['source_type'])}：{source['source_ref']}",
            from_status=item["status"],
            to_status=item["status"],
            payload={
                "source_type": source["source_type"],
                "source_id": source["source_id"],
            },
        )
        stats["merged"] += 1
        stats["sources_added"] += 1
        return None

    def sync(self, actor, company_id=None, book_id=None):
        """Collect exception sources into the pool; idempotent and auditable.

        Existing items are never auto-closed when a source disappears: closing
        requires an explicit resolve with resolution code and note.
        """
        at = now()
        warnings = []
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            if company_id:
                self.access.company(conn, actor, company_id)
                candidates = [company_id]
                manageable = {company_id: self._can_manage(conn, actor, company_id)}
                if not manageable[company_id]:
                    raise AccountingError(
                        "需要异常池管理权限（企业财务/管理员或账套复核权限）", 403
                    )
            else:
                candidates = self._visible_company_ids(conn, actor)
                manageable = {
                    company: self._can_manage(conn, actor, company) for company in candidates
                }
            if book_id:
                book = self.access.book(conn, actor, book_id, "read")
                book_company = book["company_id"]
                if company_id and book_company != company_id:
                    raise AccountingError("账套不属于该企业", 422)
                if not company_id:
                    if book_company not in candidates:
                        raise AccountingError("账套属于当前账号不可见的客户企业", 403)
                    if not manageable.get(book_company):
                        raise AccountingError(
                            "需要异常池管理权限（企业财务/管理员或账套复核权限）", 403
                        )
                    candidates = [book_company]
        targets = [c for c in candidates if manageable.get(c)]
        stats = {
            "items_created": 0,
            "sources_added": 0,
            "unchanged": 0,
            "merged": 0,
            "companies": [],
        }
        created_items = []
        for company in targets:
            findings, warning = self._intelligence_findings(actor, company)
            if warning:
                warnings.append(f"{company}: {warning}")
            with self.db.transaction(
                write=True, actor=actor, company_id=company, write_scope="company"
            ) as conn:
                self.access.require_user(conn, actor.user_id)
                self.access.company(conn, actor, company)
                if not self._can_manage(conn, actor, company):
                    warnings.append(f"{company}: 缺少异常池管理权限，已跳过")
                    continue
                if book_id:
                    from .inspections import schedule

                    schedule(conn, actor, self.access.book(conn, actor, book_id))
                sources = self._document_sources(conn, actor.firm_id, company, book_id, actor)
                sources.extend(self._case_sources(conn, actor.firm_id, company, book_id))
                intelligence_sources = self._intelligence_sources(
                    conn, actor, company, book_id, findings, at
                )
                sources.extend(intelligence_sources)
                company_stats = {
                    "items_created": 0,
                    "sources_added": 0,
                    "unchanged": 0,
                    "merged": 0,
                }
                for source in sources:
                    item_id = self._collect_source(
                        conn, actor, actor.firm_id, company, source, at, company_stats
                    )
                    if item_id:
                        created_items.append(
                            {
                                "id": item_id,
                                "firm_id": actor.firm_id,
                                "company_id": company,
                                "book_id": source["book_id"],
                                "occurred_at": source.get("occurred_at") or at,
                                "source_type": source["source_type"],
                            }
                        )
                stats["items_created"] += company_stats["items_created"]
                stats["sources_added"] += company_stats["sources_added"]
                stats["unchanged"] += company_stats["unchanged"]
                stats["merged"] += company_stats["merged"]
                stats["companies"].append({"company_id": company, **company_stats})
        for item in created_items:
            self._emit_pool_event(
                actor,
                item,
                "pool_item_collected",
                event_id=f"collected:{item['id']}",
                occurred_at=item["occurred_at"],
                payload={"source_type": item["source_type"]},
            )
        return {
            **stats,
            "warnings": warnings,
            "synced_at": at,
            "book_id": book_id,
        }

    # ------------------------------------------------------------ manual item
    def review_followup(self, actor, review, item, reason):
        """Project existing blockers to an audited task. Never change the draft."""
        from hashlib import sha256
        from .models import PoolManualCreate

        reasons = {
            "invoice": ("补齐发票", "approval_missing", "accounting_operator"),
            "payer": ("核实代付", "other", "funds_operator"),
            "amount": ("核对差额", "amount_mismatch", "accounting_operator"),
            "account": ("确认科目", "amount_mismatch", "accounting_operator"),
        }
        if reason not in reasons:
            raise AccountingError("此异常需逐项判断", 409)
        with self.db.transaction(actor=actor) as conn:
            company = self.access.book(conn, actor, item.book_id, "review")["company_id"]
        label, category, role = reasons[reason]
        identity = sha256(
            json.dumps([item.book_id, item.draft_id, item.expected_version, reason]).encode()
        ).hexdigest()
        payload = PoolManualCreate(
            company_id=company,
            book_id=item.book_id,
            title="凭证复核 · " + label,
            category=category,
            severity="blocking",
            priority="high",
            source_ref=f"凭证草稿 {item.draft_id} · 版本 {item.expected_version}",
            detail="请核对原件并在原业务中更正，异常登记不代替凭证审核。",
            idempotency_key="rv-" + identity,
        )

        def validate(conn):
            import re

            book = self.access.book(conn, actor, item.book_id, "review")
            if book["company_id"] != company or book["period_status"] != "open":
                raise AccountingError("账套已变化或期间已关闭", 409)
            draft = review.accounting._editable_draft(
                conn, item.book_id, item.draft_id, item.expected_version
            )
            data = review.accounting._draft_json(conn, draft, actor)
            responsibility = data["review_responsibility"]
            issues = " ".join(map(str, data["issues"]))
            if not responsibility["can_review"]:
                issues += " " + str(responsibility["blocked_reason"])
            priority = (
                ("conflict", "重复|冲突|撤权|关闭|锁期|申请人|本人|制单人|复核权"),
                ("invoice", "发票|补件|附件缺|缺少附件"),
                ("payer", "代付|付款人|收款人"),
                ("amount", "金额|差额|不平|借贷"),
                ("account", "科目|辅助核算"),
            )
            current = next((code for code, pattern in priority if re.search(pattern, issues)), None)
            if current != reason:
                raise AccountingError("异常原因已变化或需要主管判断，请重新核对", 409)
            # Other members' direct grants are hidden by the reviewer's RLS
            # scope. Read the effective permission view for this authorized book
            # only. Both dialects filter inactive users, clients and companies.
            people = conn.execute(
                f"SELECT DISTINCT d.user_id FROM book_duty_roles d JOIN {permissions_view(conn)} p "
                "ON p.book_id=d.book_id AND p.user_id=d.user_id "
                "JOIN books b ON b.id=d.book_id AND b.firm_id=d.firm_id "
                "WHERE b.firm_id=? AND b.company_id=? AND d.book_id=? AND d.role=? AND d.state='active' "
                "AND p.can_edit AND NOT p.can_review AND d.user_id<>?",
                (actor.firm_id, company, item.book_id, role, actor.user_id),
            ).fetchall()
            if len(people) == 1:
                return payload.model_copy(update={"assignee_id": people[0]["user_id"]})
            return payload

        return self._create_manual(actor, payload, validate=validate)

    def create_manual(self, actor, payload):
        return self._create_manual(actor, payload, validate=None)

    def _create_manual(self, actor, payload, *, validate):
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=payload.company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, payload.company_id)
            self._require_manage(conn, actor, payload.company_id)
            book_id = payload.book_id
            if book_id:
                book = self.access.book(conn, actor, book_id, "read")
                if book["company_id"] != payload.company_id:
                    raise AccountingError("账套不属于该企业", 422)
            if validate is not None:
                payload = validate(conn)
            elif payload.idempotency_key and payload.idempotency_key.startswith("rv-"):
                raise AccountingError("请从凭证复核转交", 422)
            elif payload.assignee_id and not self._assignee_allowed(
                conn,
                actor,
                payload.company_id,
                payload.assignee_id,
                {
                    "firm_id": actor.firm_id,
                    "company_id": payload.company_id,
                    "book_id": book_id,
                    "dedup_key": "manual:",
                },
            ):
                raise AccountingError("被分派人不存在或无权访问该企业", 422)
            dedup_key = (
                f"manual:{payload.company_id}:{payload.idempotency_key}"
                if payload.idempotency_key
                else f"manual:{payload.company_id}:{uuid4().hex}"
            )
            existing = conn.execute(
                "SELECT * FROM exception_pool_items WHERE firm_id = ? AND company_id = ? "
                "AND dedup_key = ?",
                (actor.firm_id, payload.company_id, dedup_key),
            ).fetchone()
            if existing is not None:
                return self._detail_in_tx(conn, actor, existing)
            item_id = "epi_" + uuid4().hex[:24]
            now_dt = datetime.now(timezone.utc)
            conn.execute(
                "INSERT INTO exception_pool_items "
                "(id, firm_id, company_id, book_id, dedup_key, source_type, source_id, "
                "source_ref, title, category, severity, status, priority, assignee_id, "
                "due_at, first_seen_at, last_seen_at, resolved_at, resolved_by, "
                "resolution_code, resolution_note, version, created_by, created_at, "
                "updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'manual', ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, "
                "NULL, NULL, NULL, NULL, 1, ?, ?, ?, ?)",
                (
                    item_id,
                    actor.firm_id,
                    payload.company_id,
                    book_id,
                    dedup_key,
                    payload.idempotency_key or item_id,
                    payload.source_ref,
                    payload.title,
                    payload.category,
                    payload.severity,
                    payload.priority,
                    payload.assignee_id,
                    normalize_due_at(payload.due_at),
                    at,
                    at,
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                ),
            )
            conn.execute(
                "INSERT INTO exception_pool_sources "
                "(id, firm_id, company_id, item_id, source_type, source_id, source_ref, "
                "detail, linked_by, linked_at) VALUES (?, ?, ?, ?, 'manual', ?, ?, ?, ?, ?)",
                (
                    uuid4().hex,
                    actor.firm_id,
                    payload.company_id,
                    item_id,
                    payload.idempotency_key or item_id,
                    payload.source_ref,
                    payload.detail,
                    actor.user_id,
                    at,
                ),
            )
            item = self._fetch_item(conn, item_id)
            self._append_event(
                conn,
                item,
                "collected",
                actor,
                at,
                note="人工登记异常",
                from_status=None,
                to_status="open",
                payload={"source_type": "manual"},
            )
            detail = self._detail_in_tx(conn, actor, item, now_dt)
        self._emit_pool_event(
            actor,
            item,
            "pool_item_collected",
            event_id=f"collected:{item_id}",
            occurred_at=at,
            payload={"source_type": "manual"},
        )
        return detail

    # ----------------------------------------------------------------- actions
    @staticmethod
    def _check_manual_item(row):
        if row["dedup_key"].startswith("fleet:"):
            raise AccountingError("车队退补须回欠费结算原单复检和收回回执", 409)

    def assign(self, actor, item_id, payload):
        company_id = self._item_company(actor, item_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            self._require_manage(conn, actor, company_id)
            row = self._require_visible_item(conn, actor, item_id, for_update=True)
            self._check_version(row, payload.expected_version)
            self._check_manual_item(row)
            if row["status"] == "resolved":
                raise AccountingError("已解决的异常不能分派，请先重新打开", 409)
            if not self._assignee_allowed(conn, actor, company_id, payload.assignee_id, row):
                raise AccountingError("被分派人没有当前账套或该事项的办理权限", 422)
            priority = payload.priority or row["priority"]
            due_at = normalize_due_at(payload.due_at) if payload.due_at else row["due_at"]
            conn.execute(
                "UPDATE exception_pool_items SET assignee_id = ?, priority = ?, due_at = ?, "
                "version = version + 1, updated_by = ?, updated_at = ? WHERE id = ? AND version = ?",
                (payload.assignee_id, priority, due_at, actor.user_id, at, item_id, row["version"]),
            )
            item = self._fetch_item(conn, item_id)
            event_id = self._append_event(
                conn,
                item,
                "assigned",
                actor,
                at,
                note=payload.note
                or f"分派给 {self._user_name(conn, payload.assignee_id) or payload.assignee_id}",
                from_status=row["status"],
                to_status=row["status"],
                payload={
                    "assignee_id": payload.assignee_id,
                    "priority": priority,
                    "due_at": due_at,
                },
            )
            detail = self._detail_in_tx(conn, actor, item)
        self._emit_pool_event(
            actor,
            item,
            "pool_item_assigned",
            event_id=event_id,
            payload={"assignee_id": payload.assignee_id},
        )
        return detail

    def claim(self, actor, item_id, payload):
        company_id = self._item_company(actor, item_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            row = self._require_visible_item(conn, actor, item_id, for_update=True)
            self._check_version(row, payload.expected_version)
            self._check_manual_item(row)
            if not may_handle(conn, actor, row, access=self.access):
                raise AccountingError("没有该事项的办理权限", 403)
            released = row["status"] != "resolved" and stale_assignment(conn, row)
            if row["status"] != "open" and not released:
                raise AccountingError("只有待处理异常可以认领", 409)
            if row["assignee_id"] and row["assignee_id"] != actor.user_id and not released:
                raise AccountingError("该异常已分派给他人，不能认领", 409)
            status = "in_progress" if row["status"] == "in_progress" else "acknowledged"
            conn.execute(
                "UPDATE exception_pool_items SET assignee_id = ?, status = ?, "
                "version = version + 1, updated_by = ?, updated_at = ? "
                "WHERE id = ? AND version = ?",
                (actor.user_id, status, actor.user_id, at, item_id, row["version"]),
            )
            item = self._fetch_item(conn, item_id)
            event_id = self._append_event(
                conn,
                item,
                "claimed",
                actor,
                at,
                note=payload.note or ("原经办人已无办理权限，接手异常" if released else "认领异常"),
                from_status=row["status"],
                to_status=status,
                payload={
                    "assignee_id": actor.user_id,
                    **({"previous_assignee_id": row["assignee_id"]} if released else {}),
                },
            )
            detail = self._detail_in_tx(conn, actor, item)
        self._emit_pool_event(
            actor,
            item,
            "pool_item_claimed",
            event_id=event_id,
            payload={"assignee_id": actor.user_id},
        )
        return detail

    def start(self, actor, item_id, payload):
        company_id = self._item_company(actor, item_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            row = self._require_visible_item(conn, actor, item_id, for_update=True)
            self._check_version(row, payload.expected_version)
            self._check_manual_item(row)
            if row["status"] not in ("open", "acknowledged"):
                raise AccountingError("当前状态不能开始处理", 409)
            if not may_handle(conn, actor, row, access=self.access):
                raise AccountingError("没有该事项的办理权限", 403)
            if stale_assignment(conn, row):
                raise AccountingError("原经办人已无办理权限，请先接手异常", 409)
            manageable = self._can_manage(conn, actor, company_id)
            if row["assignee_id"] and row["assignee_id"] != actor.user_id and not manageable:
                raise AccountingError("只有被分派人或管理人可以在该异常上开始处理", 403)
            assignee = row["assignee_id"] or actor.user_id
            if row["assignee_id"] is None:
                assignee = actor.user_id
            conn.execute(
                "UPDATE exception_pool_items SET status = 'in_progress', assignee_id = ?, "
                "version = version + 1, updated_by = ?, updated_at = ? "
                "WHERE id = ? AND version = ?",
                (assignee, actor.user_id, at, item_id, row["version"]),
            )
            item = self._fetch_item(conn, item_id)
            self._append_event(
                conn,
                item,
                "started",
                actor,
                at,
                note=payload.note or "开始处理",
                from_status=row["status"],
                to_status="in_progress",
                payload={"assignee_id": assignee},
            )
            return self._detail_in_tx(conn, actor, item)

    def comment(self, actor, item_id, payload):
        company_id = self._item_company(actor, item_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            row = self._require_visible_item(conn, actor, item_id, for_update=True)
            self._check_version(row, payload.expected_version)
            conn.execute(
                "UPDATE exception_pool_items SET version = version + 1, updated_by = ?, "
                "updated_at = ? WHERE id = ? AND version = ?",
                (actor.user_id, at, item_id, row["version"]),
            )
            item = self._fetch_item(conn, item_id)
            self._append_event(
                conn,
                item,
                "commented",
                actor,
                at,
                note=payload.note,
                from_status=row["status"],
                to_status=row["status"],
                payload={},
            )
            return self._detail_in_tx(conn, actor, item)

    def resolve(self, actor, item_id, payload):
        company_id = self._item_company(actor, item_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            row = self._require_visible_item(conn, actor, item_id, for_update=True)
            self._check_version(row, payload.expected_version)
            self._check_manual_item(row)
            if row["status"] == "resolved":
                raise AccountingError("该异常已解决，不能重复解决", 409)
            manageable = self._can_manage(conn, actor, company_id)
            is_assignee = row["assignee_id"] == actor.user_id
            if not (
                manageable or (is_assignee and may_handle(conn, actor, row, access=self.access))
            ):
                raise AccountingError("只有被分派人或管理人才能解决异常", 403)
            if blocker := resolution_blocker(conn, row):
                raise AccountingError(blocker, 409)
            conn.execute(
                "UPDATE exception_pool_items SET status = 'resolved', resolved_at = ?, "
                "resolved_by = ?, resolution_code = ?, resolution_note = ?, "
                "version = version + 1, updated_by = ?, updated_at = ? "
                "WHERE id = ? AND version = ?",
                (
                    at,
                    actor.user_id,
                    payload.resolution_code,
                    payload.resolution_note,
                    actor.user_id,
                    at,
                    item_id,
                    row["version"],
                ),
            )
            item = self._fetch_item(conn, item_id)
            event_id = self._append_event(
                conn,
                item,
                "resolved",
                actor,
                at,
                note=payload.note or payload.resolution_note,
                from_status=row["status"],
                to_status="resolved",
                payload={
                    "resolution_code": payload.resolution_code,
                    "resolution_note": payload.resolution_note,
                },
            )
            detail = self._detail_in_tx(conn, actor, item)
        self._emit_pool_event(
            actor,
            item,
            "pool_item_resolved",
            event_id=event_id,
            payload={"resolution_code": payload.resolution_code},
        )
        return detail

    def reopen(self, actor, item_id, payload):
        company_id = self._item_company(actor, item_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            self._require_manage(conn, actor, company_id)
            row = self._require_visible_item(conn, actor, item_id, for_update=True)
            self._check_version(row, payload.expected_version)
            self._check_manual_item(row)
            if row["status"] != "resolved":
                raise AccountingError("只有已解决的异常可以重新打开", 409)
            if row["merged_into"]:
                raise AccountingError("已合并的异常不能单独重新打开，请在被合并到的异常中处理", 409)
            conn.execute(
                "UPDATE exception_pool_items SET status = 'open', resolved_at = NULL, "
                "resolved_by = NULL, resolution_code = NULL, resolution_note = NULL, "
                "version = version + 1, updated_by = ?, updated_at = ? "
                "WHERE id = ? AND version = ?",
                (actor.user_id, at, item_id, row["version"]),
            )
            item = self._fetch_item(conn, item_id)
            event_id = self._append_event(
                conn,
                item,
                "reopened",
                actor,
                at,
                note=payload.note,
                from_status="resolved",
                to_status="open",
                payload={"previous_resolution_code": row["resolution_code"]},
            )
            detail = self._detail_in_tx(conn, actor, item)
        self._emit_pool_event(
            actor,
            item,
            "pool_item_reopened",
            event_id=event_id,
            payload={"note": payload.note},
        )
        return detail

    def merge(self, actor, item_id, payload):
        """Merge a duplicate exception item into a surviving item (manager only).

        Duplicates that came from different sources are linked explicitly here.
        The duplicate keeps all of its own sources, events and traces; it is
        closed as resolved/duplicate and points at the surviving item. Original
        business records are never changed, moved or deleted.
        """
        company_id = self._item_company(actor, item_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            self._require_manage(conn, actor, company_id)
            target = self._require_visible_item(conn, actor, item_id, for_update=True)
            self._check_version(target, payload.expected_version)
            self._check_manual_item(target)
            if target["merged_into"]:
                raise AccountingError("该异常已被合并到其他异常，不能作为合并目标", 409)
            if target["status"] == "resolved":
                raise AccountingError("已解决的异常不能作为合并目标，请先重新打开", 409)
            if payload.duplicate_item_id == item_id:
                raise AccountingError("不能将异常合并到自身", 422)
            duplicate = self._fetch_item(conn, payload.duplicate_item_id, for_update=True)
            if duplicate is not None:
                self._check_manual_item(duplicate)
            if (
                duplicate is None
                or duplicate["firm_id"] != target["firm_id"]
                or duplicate["company_id"] != target["company_id"]
            ):
                raise AccountingError("被合并的异常不存在或不属于同一企业", 404)
            self._require_item_scope(conn, actor, duplicate)
            if any(inspection_code(x) in SOURCE_STEPS for x in (target, duplicate)):
                raise AccountingError("原表待确认、待制单事项须分别回原表办理，不能合并", 409)
            self._check_version(duplicate, payload.duplicate_version)
            if duplicate["merged_into"]:
                raise AccountingError("该异常已被合并，不能重复合并", 409)
            if duplicate["status"] == "resolved":
                raise AccountingError("已解决的异常不能作为被合并项", 409)
            duplicate_sources = conn.execute(
                "SELECT * FROM exception_pool_sources WHERE item_id = ? ORDER BY linked_at, id",
                (duplicate["id"],),
            ).fetchall()
            target_seen = parse_timestamp(target["last_seen_at"])
            duplicate_seen = parse_timestamp(duplicate["last_seen_at"])
            last_seen = target["last_seen_at"]
            if duplicate_seen is not None and (target_seen is None or duplicate_seen > target_seen):
                last_seen = duplicate["last_seen_at"]
            conn.execute(
                "UPDATE exception_pool_items SET last_seen_at = ?, version = version + 1, "
                "updated_by = ?, updated_at = ? WHERE id = ? AND version = ?",
                (last_seen, actor.user_id, at, item_id, target["version"]),
            )
            target = self._fetch_item(conn, item_id)
            self._append_event(
                conn,
                target,
                "merged",
                actor,
                at,
                note=f"合并重复异常 {duplicate['id']}：{payload.note}",
                from_status=target["status"],
                to_status=target["status"],
                payload={
                    "merge_kind": "duplicate_item",
                    "merged_item_id": duplicate["id"],
                    "merged_source_type": duplicate["source_type"],
                    "merged_source_id": duplicate["source_id"],
                    "merged_source_ref": duplicate["source_ref"],
                    "merged_title": duplicate["title"],
                    "merged_sources": [
                        {
                            "source_type": source["source_type"],
                            "source_id": source["source_id"],
                            "source_ref": source["source_ref"],
                        }
                        for source in duplicate_sources
                    ],
                    "note": payload.note,
                },
            )
            conn.execute(
                "UPDATE exception_pool_items SET status = 'resolved', resolved_at = ?, "
                "resolved_by = ?, resolution_code = 'duplicate', resolution_note = ?, "
                "merged_into = ?, merged_at = ?, merged_by = ?, version = version + 1, "
                "updated_by = ?, updated_at = ? WHERE id = ? AND version = ?",
                (
                    at,
                    actor.user_id,
                    payload.note,
                    item_id,
                    at,
                    actor.user_id,
                    actor.user_id,
                    at,
                    duplicate["id"],
                    duplicate["version"],
                ),
            )
            duplicate = self._fetch_item(conn, payload.duplicate_item_id)
            self._append_event(
                conn,
                duplicate,
                "merged",
                actor,
                at,
                note=f"合并至异常 {item_id}：{payload.note}",
                from_status=duplicate["status"],
                to_status="resolved",
                payload={
                    "merge_kind": "merged_into",
                    "merged_into": item_id,
                    "resolution_code": "duplicate",
                    "target_source_type": target["source_type"],
                    "target_source_ref": target["source_ref"],
                    "note": payload.note,
                },
            )
            detail = self._detail_in_tx(conn, actor, target)
        return detail
