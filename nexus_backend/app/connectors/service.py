"""Connector foundation service (C1).

Two template/registration channels (tax invoice list and T+ opening balances)
share one adapter contract, versioned templates, idempotent import tasks,
per-row receipts, an error pool with retry and manual takeover, a fixed
exception-rate definition and append-only audit. Channels only register
template data: they never claim a live connection to any external system.
"""

import hashlib
import json

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.service import now
from ..assistant.scope import book_read_scope
from ..import_wizard.parser import convert_money, parse_file
from ..subledger.models import BankMatch
from ..writeoff.bank_overlap import specific_statements, check_mapped
from ..subledger.service import SubledgerService
from .contract_changes import check_change
from .adapters import (
    ADAPTERS,
    BOOK_CHANNELS,
    LINKED_CHANNELS,
    adapter_contract,
    get_adapter,
)
from .business import (
    apply_record,
    comment_pool_item,
    ensure_pool_item,
    pool_dedup_key,
    retry_pending_matches,
)
from .models import (
    AUDIT_ACTIONS,
    CHANNELS,
    CHANNEL_POSITIONS,
    DUTY_FOR_POSITION,
    ERROR_RESOLUTION_CODES,
    ERROR_STATES,
    IMPORT_STATES,
    ROW_STATES,
    SYNC_MODES,
)


def _sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _truncate(value: str, limit: int = 2000) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _user_name(conn, user_id):
    if not user_id:
        return None
    row = conn.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()
    return row["name"] if row else None


class ConnectorService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()

    # ------------------------------------------------------------ permissions
    def _require_company(self, conn, actor, company_id):
        self.access.require_user(conn, actor.user_id)
        self.access.company(conn, actor, company_id)

    def _can_manage(self, conn, actor, company_id):
        if self.access.firm_role(conn, actor) in ("owner", "admin"):
            return True
        return self.access.company_role(conn, actor, company_id) in (
            "owner",
            "admin",
            "finance",
        )

    def _require_manage(self, conn, actor, company_id):
        self._require_company(conn, actor, company_id)
        if not self._can_manage(conn, actor, company_id):
            raise AccountingError("需要连接器管理权限（企业财务/管理员）", 403)

    def import_channels(self, conn, actor, company_id, book_id):
        """Visible daily registration channels. Callers separately require book edit."""
        duties = self.access.duty_roles(conn, actor, book_id) if book_id else ()
        if not duties:
            return set(CHANNELS) if self._can_manage(conn, actor, company_id) else set()
        return {
            channel
            for channel, pos in CHANNEL_POSITIONS.items()
            if DUTY_FOR_POSITION[pos] in duties
        }

    @staticmethod
    def latest_templates(conn, actor, company_id):
        return {
            row["channel"]: row
            for row in conn.execute(
                "SELECT channel,version,mapping_json,options_json FROM connector_templates t WHERE firm_id=? AND company_id=? "
                "AND version=(SELECT MAX(v.version) FROM connector_templates v WHERE v.company_id=t.company_id AND v.firm_id=t.firm_id AND v.channel=t.channel)",
                (actor.firm_id, company_id),
            ).fetchall()
        }

    @staticmethod
    def _preview_only(book, channel):
        if channel == "bank_statement" and not book["permissions"]["review"]:
            return "通用流水登记须有账套复核权限，当前仅可试导入。请用银行专用格式交接原件。"
        return ""

    def import_options(self, actor, book_id):
        """Only disclose current headers for this editor's own daily file channels."""
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            company = book["company_id"]
            allowed = self.import_channels(conn, actor, company, book_id)
            current = self.latest_templates(conn, actor, company)
            templates = []
            for key in CHANNELS:
                if key not in allowed or key == "tplus_opening":
                    continue
                adapter = get_adapter(key)
                row = current.get(key)
                mapping = json.loads(row["mapping_json"]) if row else adapter.default_mapping
                templates.append(
                    dict(
                        channel=key,
                        operator=CHANNEL_POSITIONS[key],
                        preview_only=self._preview_only(book, key),
                        headers=[mapping[f] for f in adapter.fields if mapping.get(f)],
                        version=row["version"] if row else 0,
                    )
                )
            from .income import can_check_income

            return dict(
                company_id=company,
                book_id=book_id,
                period=book["period"],
                templates=templates,
                can_check_income="chuguan_receivable" in allowed
                and can_check_income(conn, self.access, actor, book),
            )

    def _require_import(self, conn, actor, company_id, book_id, channel):
        if book_id and self.access.duty_roles(conn, actor, book_id):
            book = self.access.book(conn, actor, book_id, "edit")
            if book["company_id"] != company_id:
                raise AccountingError("账套不属于该公司", 422)
            if channel not in self.import_channels(conn, actor, company_id, book_id):
                raise AccountingError("请交由该资料的授权岗位办理导入", 403)
            return
        self._require_manage(conn, actor, company_id)

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _audit(conn, actor, company_id, channel, action, object_type, object_id, detail, at):
        conn.execute(
            "INSERT INTO connector_audit_events "
            "(id, firm_id, company_id, channel, action, object_type, object_id, actor_id, "
            "detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                actor.firm_id,
                company_id,
                channel,
                action,
                object_type,
                object_id,
                actor.user_id,
                json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
                at,
            ),
        )

    @staticmethod
    def _channel_view(row, channel):
        adapter = get_adapter(channel)
        if row is None:
            return {
                "channel": channel,
                "label": CHANNELS.get(channel, channel),
                "description": adapter.description,
                "configured": False,
                "enabled": True,
                "schedule_minutes": None,
                "next_run_at": None,
                "last_run_at": None,
                "version": 0,
                "updated_by": None,
                "updated_by_name": None,
                "updated_at": None,
            }
        return {
            "channel": row["channel"],
            "label": CHANNELS.get(row["channel"], row["channel"]),
            "description": adapter.description,
            "configured": True,
            "enabled": bool(row["enabled"]),
            "schedule_minutes": row["schedule_minutes"],
            "next_run_at": row["next_run_at"],
            "last_run_at": row["last_run_at"],
            "version": int(row["version"]),
            "updated_by": row["updated_by"],
            "updated_by_name": None,
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _template_view(row):
        return {
            "id": row["id"],
            "channel": row["channel"],
            "channel_label": CHANNELS.get(row["channel"], row["channel"]),
            "version": int(row["version"]),
            "name": row["name"],
            "mapping": json.loads(row["mapping_json"]),
            "options": json.loads(row["options_json"]),
            "builtin": bool(row["builtin"]),
            "note": row["note"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "columns": None,
        }

    def _template_full(self, conn, row):
        view = self._template_view(row)
        view["created_by_name"] = _user_name(conn, row["created_by"])
        adapter = get_adapter(row["channel"])
        view["columns"] = [
            {
                "field": field,
                "label": adapter.fields.get(field, field),
                "header": view["mapping"].get(field),
                "required": field in adapter.required,
            }
            for field in adapter.fields
        ]
        return view

    @staticmethod
    def _import_view(row, include_content=False):
        view = {
            "id": row["id"],
            "company_id": row["company_id"],
            "channel": row["channel"],
            "channel_label": CHANNELS.get(row["channel"], row["channel"]),
            "template_id": row["template_id"],
            "template_version": int(row["template_version"]),
            "filename": row["filename"],
            "file_sha256": row["file_sha256"],
            "file_size": int(row["file_size"]),
            "idempotency_key": row["idempotency_key"],
            "trigger_source": row["trigger_source"],
            "state": row["state"],
            "state_label": IMPORT_STATES.get(row["state"], row["state"]),
            "total_rows": int(row["total_rows"]),
            "accepted_rows": int(row["accepted_rows"]),
            "duplicate_rows": int(row["duplicate_rows"]),
            "rejected_rows": int(row["rejected_rows"]),
            "error_message": row["error_message"],
            "book_id": row["book_id"],
            "sync_mode": row["sync_mode"],
            "sync_mode_label": SYNC_MODES.get(row["sync_mode"], row["sync_mode"]),
            "summary": json.loads(row["summary_json"] or "{}"),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "finished_at": row["finished_at"],
        }
        if include_content:
            view["content_text"] = row["content_text"]
        return view

    @staticmethod
    def _row_view(row):
        return {
            "id": row["id"],
            "import_id": row["import_id"],
            "row_number": int(row["row_number"]),
            "external_key": row["external_key"],
            "state": row["state"],
            "state_label": ROW_STATES.get(row["state"], row["state"]),
            "code": row["code"],
            "message": row["message"],
            "raw": json.loads(row["raw_json"]),
            "record": json.loads(row["record_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _error_view(self, conn, row):
        return {
            "id": row["id"],
            "company_id": row["company_id"],
            "channel": row["channel"],
            "channel_label": CHANNELS.get(row["channel"], row["channel"]),
            "import_id": row["import_id"],
            "row_id": row["row_id"],
            "row_number": int(row["row_number"]),
            "external_key": row["external_key"],
            "code": row["code"],
            "message": row["message"],
            "raw": json.loads(row["raw_json"]),
            "exception_item_id": row["exception_item_id"],
            "attempts": int(row["attempts"]),
            "state": row["state"],
            "state_label": ERROR_STATES.get(row["state"], row["state"]),
            "assignee_id": row["assignee_id"],
            "assignee_name": _user_name(conn, row["assignee_id"]),
            "resolution_code": row["resolution_code"],
            "resolution_code_label": ERROR_RESOLUTION_CODES.get(row["resolution_code"]),
            "resolution_note": row["resolution_note"],
            "resolved_by": row["resolved_by"],
            "resolved_by_name": _user_name(conn, row["resolved_by"]),
            "resolved_at": row["resolved_at"],
            "version": int(row["version"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _link_view(row):
        return {
            "id": row["id"],
            "engine": row["engine"],
            "entity_type": row["entity_type"],
            "entity_id": row["entity_id"],
            "status": row["status"],
            "detail": json.loads(row["detail_json"] or "{}"),
            "book_id": row["book_id"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _record_view(self, conn, row):
        links = [
            self._link_view(item)
            for item in conn.execute(
                "SELECT * FROM connector_record_links WHERE record_id = ? ORDER BY created_at, id",
                (row["id"],),
            ).fetchall()
        ]
        record = json.loads(row["record_json"])
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "channel": row["channel"],
            "channel_label": CHANNELS.get(row["channel"], row["channel"]),
            "external_key": row["external_key"],
            "record": record,
            "first_import_id": row["first_import_id"],
            "created_at": row["created_at"],
            "links": links,
            "engine": links[0]["engine"] if links else None,
            "engine_status": links[0]["status"] if links else None,
        }

    def _persist_links(self, conn, actor, *, company_id, book_id, channel, record_id, result, at):
        for link in result.get("links", []):
            conn.execute(
                "INSERT INTO connector_record_links "
                "(id, firm_id, company_id, channel, book_id, record_id, engine, entity_type, "
                "entity_id, status, detail_json, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid4().hex,
                    actor.firm_id,
                    company_id,
                    channel,
                    book_id,
                    record_id,
                    link["engine"],
                    link["entity_type"],
                    str(link.get("entity_id") or ""),
                    link["status"],
                    json.dumps(link.get("detail") or {}, ensure_ascii=False, sort_keys=True),
                    actor.user_id,
                    at,
                ),
            )

    def _link_record(
        self,
        conn,
        actor,
        *,
        row,
        book,
        record_id,
        external_key,
        record,
        at,
    ):
        """Hand one accepted connector record to its business engine."""
        result = apply_record(
            conn,
            actor,
            company_id=row["company_id"],
            book_id=row["book_id"],
            book=book,
            channel=row["channel"],
            external_key=external_key,
            record=record,
            record_id=record_id,
            at=at,
        )
        self._persist_links(
            conn,
            actor,
            company_id=row["company_id"],
            book_id=row["book_id"],
            channel=row["channel"],
            record_id=record_id,
            result=result,
            at=at,
        )
        issue = result.get("exception")
        pool_id = None
        if issue:
            pool_id, _ = ensure_pool_item(
                conn,
                actor,
                company_id=row["company_id"],
                book_id=row["book_id"],
                dedup_key=pool_dedup_key(row["company_id"], row["channel"], external_key),
                title=(
                    issue.get("title")
                    or f"{CHANNELS.get(row['channel'], row['channel'])} {external_key} 异常"
                )[:200],
                category=issue["category"],
                # A corrected input error keeps its own trace. A later
                # business exception belongs to the newly registered row.
                source_id=record_id,
                source_ref=issue.get("source_ref") or external_key,
                detail=issue.get("detail") or "",
                at=at,
            )
        for link in result.get("links", []):
            if link.get("engine") == "bank_receipt_match" and pool_id:
                conn.execute(
                    "UPDATE connector_bank_matches SET exception_item_id = ?, updated_by = ?, "
                    "updated_at = ?, version = version + 1 WHERE id = ?",
                    (pool_id, actor.user_id, at, link["entity_id"]),
                )
        if result.get("after_bank_statement") and row["book_id"]:
            retry_pending_matches(
                conn,
                actor,
                company_id=row["company_id"],
                book_id=row["book_id"],
                external_key=external_key,
                at=at,
            )
        return result

    # -------------------------------------------------------------- channels
    def list_channels(self, actor, company_id):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            can_manage = self._can_manage(conn, actor, company_id)
            rows = {
                row["channel"]: row
                for row in conn.execute(
                    "SELECT * FROM connector_channels WHERE firm_id = ? AND company_id = ?",
                    (actor.firm_id, company_id),
                ).fetchall()
            }
            channels = []
            for channel in ADAPTERS:
                view = self._channel_view(rows.get(channel), channel)
                view["updated_by_name"] = _user_name(conn, view["updated_by"])
                channels.append(view)
            return {
                "company_id": company_id,
                "can_manage": can_manage,
                "channels": channels,
                "adapters": adapter_contract(),
                "as_of": now(),
            }

    def update_channel(self, actor, company_id, channel, payload):
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self._require_manage(conn, actor, company_id)
            row = conn.execute(
                "SELECT * FROM connector_channels WHERE firm_id = ? AND company_id = ? AND channel = ?",
                (actor.firm_id, company_id, channel),
            ).fetchone()
            current_version = int(row["version"]) if row else 0
            if payload.expected_version is not None and payload.expected_version != current_version:
                raise AccountingError("通道配置已被更新，请刷新后重试", 409)
            enabled = (
                int(payload.enabled)
                if payload.enabled is not None
                else (int(row["enabled"]) if row else 1)
            )
            if payload.clear_schedule:
                schedule = None
            elif payload.schedule_minutes is not None:
                schedule = int(payload.schedule_minutes)
            else:
                schedule = row["schedule_minutes"] if row else None
            if schedule is None:
                next_run_at = None
            elif row and row["schedule_minutes"] == schedule and row["next_run_at"]:
                next_run_at = row["next_run_at"]
            else:
                next_run_at = (
                    datetime.now(timezone.utc) + timedelta(minutes=int(schedule))
                ).isoformat()
            if row is None:
                conn.execute(
                    "INSERT INTO connector_channels "
                    "(id, firm_id, company_id, channel, enabled, schedule_minutes, next_run_at, "
                    "last_run_at, version, created_by, created_at, updated_by, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, ?, ?, ?)",
                    (
                        uuid4().hex,
                        actor.firm_id,
                        company_id,
                        channel,
                        enabled,
                        schedule,
                        next_run_at,
                        actor.user_id,
                        at,
                        actor.user_id,
                        at,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE connector_channels SET enabled = ?, schedule_minutes = ?, "
                    "next_run_at = ?, version = version + 1, updated_by = ?, updated_at = ? "
                    "WHERE id = ?",
                    (enabled, schedule, next_run_at, actor.user_id, at, row["id"]),
                )
            self._audit(
                conn,
                actor,
                company_id,
                channel,
                "channel.updated",
                "channel",
                channel,
                {"enabled": bool(enabled), "schedule_minutes": schedule},
                at,
            )
            updated = conn.execute(
                "SELECT * FROM connector_channels WHERE firm_id = ? AND company_id = ? AND channel = ?",
                (actor.firm_id, company_id, channel),
            ).fetchone()
            view = self._channel_view(updated, channel)
            view["updated_by_name"] = _user_name(conn, updated["updated_by"])
            return view

    # ------------------------------------------------------------- templates
    def _builtin_template(self, conn, actor, company_id, channel):
        adapter = get_adapter(channel)
        rows = conn.execute(
            "SELECT * FROM connector_templates WHERE firm_id = ? AND company_id = ? "
            "AND channel = ? ORDER BY version",
            (actor.firm_id, company_id, channel),
        ).fetchall()
        if rows:
            return rows[0], rows[-1]
        at = now()
        template_id = uuid4().hex
        conn.execute(
            "INSERT INTO connector_templates "
            "(id, firm_id, company_id, channel, version, name, mapping_json, options_json, "
            "builtin, note, created_by, created_at) VALUES (?, ?, ?, ?, 1, ?, ?, ?, 1, ?, ?, ?)",
            (
                template_id,
                actor.firm_id,
                company_id,
                channel,
                adapter.template_name,
                json.dumps(adapter.default_mapping, ensure_ascii=False, sort_keys=True),
                json.dumps(adapter.default_options, ensure_ascii=False, sort_keys=True),
                "内置模板（来自适配器契约）",
                actor.user_id,
                at,
            ),
        )
        self._audit(
            conn,
            actor,
            company_id,
            channel,
            "template.created",
            "template",
            template_id,
            {"version": 1, "builtin": True, "name": adapter.template_name},
            at,
        )
        row = conn.execute(
            "SELECT * FROM connector_templates WHERE id = ?", (template_id,)
        ).fetchone()
        return row, row

    def list_templates(self, actor, company_id, channel=None):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            sql = "SELECT * FROM connector_templates WHERE firm_id = ? AND company_id = ?"
            params = [actor.firm_id, company_id]
            if channel:
                sql += " AND channel = ?"
                params.append(channel)
            sql += " ORDER BY channel, version"
            rows = conn.execute(sql, params).fetchall()
            return {
                "company_id": company_id,
                "templates": [self._template_full(conn, row) for row in rows],
                "adapters": adapter_contract(),
                "as_of": now(),
            }

    def create_template(self, actor, payload):
        with self.db.transaction(
            write=True, actor=actor, company_id=payload.company_id, write_scope="company"
        ) as conn:
            return self.create_template_in_transaction(conn, actor, payload)

    def create_template_in_transaction(self, conn, actor, payload):
        adapter = get_adapter(payload.channel)
        mapping = {key.strip(): value.strip() for key, value in payload.mapping.items()}
        unknown = [key for key in mapping if key not in adapter.fields]
        if unknown:
            raise AccountingError(f"模板包含未知字段：{'、'.join(unknown)}", 422)
        missing = [field for field in adapter.required if not mapping.get(field)]
        if missing:
            raise AccountingError(f"模板缺少必填字段映射：{'、'.join(missing)}", 422)
        headers = [value for value in mapping.values() if value]
        if any(not value or len(value) > 60 for value in headers):
            raise AccountingError("模板表头须为 1–60 字", 422)
        if len(headers) != len(set(headers)):
            raise AccountingError("模板中一个表头只能对应一个字段", 422)
        options = dict(payload.options or {})
        unknown_options = [key for key in options if key not in ("date_format", "allow_grouping")]
        if unknown_options:
            raise AccountingError(f"模板包含未知选项：{'、'.join(unknown_options)}", 422)
        if "date_format" in options and options["date_format"] not in (
            "ymd",
            "dmy",
            "mdy",
            "excel_serial",
        ):
            raise AccountingError("日期格式选项无效", 422)
        if "allow_grouping" in options:
            value = options["allow_grouping"]
            if isinstance(value, str):
                if value not in ("true", "false"):
                    raise AccountingError("千位分隔选项须为布尔值", 422)
                options["allow_grouping"] = value == "true"
        at = now()
        self._require_manage(conn, actor, payload.company_id)
        current = conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM connector_templates "
            "WHERE firm_id = ? AND company_id = ? AND channel = ?",
            (actor.firm_id, payload.company_id, payload.channel),
        ).fetchone()[0]
        version = int(current) + 1
        template_id = uuid4().hex
        conn.execute(
            "INSERT INTO connector_templates "
            "(id, firm_id, company_id, channel, version, name, mapping_json, options_json, "
            "builtin, note, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
            (
                template_id,
                actor.firm_id,
                payload.company_id,
                payload.channel,
                version,
                payload.name.strip(),
                json.dumps(mapping, ensure_ascii=False, sort_keys=True),
                json.dumps(options, ensure_ascii=False, sort_keys=True),
                payload.note.strip(),
                actor.user_id,
                at,
            ),
        )
        self._audit(
            conn,
            actor,
            payload.company_id,
            payload.channel,
            "template.created",
            "template",
            template_id,
            {"version": version, "builtin": False, "name": payload.name.strip()},
            at,
        )
        row = conn.execute(
            "SELECT * FROM connector_templates WHERE id = ?", (template_id,)
        ).fetchone()
        return self._template_full(conn, row)

    # --------------------------------------------------------------- imports
    def _resolve_template(self, conn, actor, company_id, channel, template_id):
        if template_id:
            row = conn.execute(
                "SELECT * FROM connector_templates WHERE id = ? AND firm_id = ? "
                "AND company_id = ? AND channel = ?",
                (template_id, actor.firm_id, company_id, channel),
            ).fetchone()
            if row is None:
                raise AccountingError("导入模板不存在或不属于该通道", 404)
            return row
        _, latest = self._builtin_template(conn, actor, company_id, channel)
        return latest

    def preview_import(self, actor, payload):
        with self.db.transaction(actor=actor) as conn:
            self._require_import(conn, actor, payload.company_id, payload.book_id, payload.channel)
            book = self.access.book(conn, actor, payload.book_id, "edit")
            if book["company_id"] != payload.company_id:
                raise AccountingError("账套不属于该公司", 422)
            return self._preview(conn, actor, book, payload)

    def _preview(self, conn, actor, book, p):
        from ..accounting.intake_range import intake_range

        window = intake_range(book["period"], p)
        if not p.auto_run or p.channel not in CHANNEL_POSITIONS or p.channel == "tplus_opening":
            raise AccountingError("请使用资料导入支持的文件模板同步核对", 422)
        if book["period_status"] != "open":
            raise AccountingError("当前期间未开放", 409)
        adapter = get_adapter(p.channel)
        template = conn.execute(
            "SELECT * FROM connector_templates WHERE firm_id=? AND company_id=? AND channel=? ORDER BY version DESC LIMIT 1",
            (actor.firm_id, p.company_id, p.channel),
        ).fetchone()
        if p.template_id and (not template or template["id"] != p.template_id):
            raise AccountingError("请使用最新模板重新核对", 409)
        mapping = json.loads(template["mapping_json"]) if template else adapter.default_mapping
        options = json.loads(template["options_json"]) if template else adapter.default_options
        parsed = parse_file(p.filename, p.content.encode())
        headers = parsed["headers"]
        index = {h: i for i, h in enumerate(headers)}
        missing = [mapping.get(k, k) for k in adapter.required if mapping.get(k) not in index]
        if missing:
            raise AccountingError("缺少必填列：" + "、".join(missing), 422)
        items = []
        other_route = specific_statements(conn, book, p.channel)
        seen = {}
        positions = parsed.get("row_positions") or []
        dates = {
            "chuguan_contract": "signed_date",
            "chuguan_receivable": "receivable_date",
            "chuguan_receipt": "receipt_date",
            "chuguan_settlement": "settlement_date",
            "chuguan_payment": "payment_date",
            "weaver_oa_paid": "payment_date",
            "weaver_oa_approval": "approved_date",
            "bank_statement": "trade_date",
            "bank_receipt": "trade_date",
            "tax_invoice_list": "invoice_date",
        }
        for i, cells in enumerate(parsed["rows"]):
            line = int(positions[i]) if i < len(positions) else i + 2
            raw = {k: cells[index[h]] if h in index else "" for k, h in mapping.items()}
            for field in adapter.fields:
                raw.setdefault(
                    field,
                    cells[index[adapter.fields[field]]]
                    if (
                        p.channel == "chuguan_contract"
                        or (p.channel == "chuguan_receivable" and field == "included_tax")
                    )
                    and adapter.fields[field] in index
                    else "",
                )
            try:
                result = adapter.parse_row(raw, options)
                key = result["external_key"]
                record = result["record"]
                check_mapped(record, other_route)
                check_change(conn, actor, book, record)
                date = (
                    record.get("effective_date")
                    or record.get(dates.get(p.channel, ""))
                    or record.get("submit_date")
                )
                if window and not date:
                    raise ValueError("缺少业务日期，无法核对采集区间")
                if window and not window[0] <= date <= window[1]:
                    raise ValueError("业务日期超出采集区间")
                if date and p.channel != "chuguan_contract" and date[:7] != book["period"]:
                    raise ValueError("业务日期与办理期间不一致")
                previous = seen.get(key)
                if previous is not None and previous != record:
                    raise ValueError("同一业务编号出现不同内容，请更正")
                seen[key] = record
                items.append(
                    dict(
                        line=line,
                        number=key,
                        amount=convert_money(record["amount"])
                        if p.channel == "tax_invoice_list"
                        else record.get("amount_cents"),
                        party=record.get("customer_name")
                        or record.get("supplier_name")
                        or record.get("counterparty_name")
                        or record.get("seller_name"),
                        date=date,
                        status="duplicate" if previous else "ready",
                        reason="文件内重复" if previous else "待确认",
                    )
                )
            except (ValueError, AccountingError) as exc:
                items.append(
                    dict(
                        line=line,
                        status="error",
                        column=mapping.get(dates.get(p.channel, ""))
                        if "日期" in str(exc)
                        else next((v for v in mapping.values() if v and v in str(exc)), None),
                        reason=exc.detail if isinstance(exc, AccountingError) else str(exc),
                    )
                )
        for offset in range(0, len(seen), 400):
            keys = list(seen)[offset : offset + 400]
            marks = ",".join("?" for _ in keys)
            prior = conn.execute(
                "SELECT external_key,record_json FROM connector_records WHERE firm_id=? AND company_id=? AND channel=? "
                f"AND external_key IN ({marks})",
                [actor.firm_id, p.company_id, p.channel, *keys],
            ).fetchall()
            known = {row["external_key"]: json.loads(row["record_json"]) for row in prior}
            for item in items:
                key = item.get("number")
                if key in known:
                    if seen[key] == known[key]:
                        item.update(status="duplicate", reason="已有相同来源登记")
                    else:
                        item.update(status="error", reason="已登记的来源内容变化，请走原单更正")
        stamp = [
            actor.firm_id,
            actor.user_id,
            p.company_id,
            p.book_id,
            book["period"],
            p.channel,
            p.sync_mode,
            _sha256(p.content),
            mapping,
            options,
            template["version"] if template else 1,
            items,
            *([window] if window else []),
        ]
        return dict(
            preview_only=self._preview_only(book, p.channel),
            template_version=template["version"] if template else 1,
            book_id=book["id"],
            period=book["period"],
            fingerprint=_sha256(json.dumps(stamp, sort_keys=True, ensure_ascii=False)),
            rows=items,
            headers=headers,
            unknown=[h for h in headers if h not in mapping.values()],
            errors=sum(r["status"] == "error" for r in items),
        )

    def create_import(self, actor, payload, *, preview=None):
        preview = preview or payload.preview_fingerprint
        if (payload.date_from is not None or payload.date_to is not None) and not preview:
            raise AccountingError("请先检查本次采集区间与资料", 409)
        if not payload.filename.lower().endswith(".csv"):
            raise AccountingError("登记通道当前仅接受 CSV 文件（.csv）", 422)
        filename = payload.filename.replace("\\", "/").split("/")[-1].strip()
        if not 1 <= len(filename) <= 150:
            raise AccountingError("文件名称须为1–150字", 422)
        content = payload.content
        file_sha = _sha256(content)
        file_size = len(content.encode("utf-8"))
        idempotency_key = payload.idempotency_key or f"imp:{uuid4().hex}"
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=payload.company_id, write_scope="company"
        ) as conn:
            self._require_import(conn, actor, payload.company_id, payload.book_id, payload.channel)
            if payload.book_id:
                book = self.access.book(conn, actor, payload.book_id, "edit")
                if book["company_id"] != payload.company_id:
                    raise AccountingError("账套不属于该公司", 422)
            elif payload.channel in BOOK_CHANNELS:
                raise AccountingError("该通道的导入任务必须指定账套（book_id）", 422)
            existing = conn.execute(
                "SELECT * FROM connector_imports WHERE firm_id = ? AND company_id = ? "
                "AND channel = ? AND idempotency_key = ?",
                (actor.firm_id, payload.company_id, payload.channel, idempotency_key),
            ).fetchone()
            if existing is not None:
                if (
                    existing["date_from"] != payload.date_from
                    or existing["date_to"] != payload.date_to
                    or existing["file_sha256"] != file_sha
                    or existing["book_id"] != payload.book_id
                    or existing["sync_mode"] != payload.sync_mode
                    or (payload.template_id and payload.template_id != existing["template_id"])
                ):
                    raise AccountingError("同一导入标识已用于其他内容或范围，请先核对原任务", 409)
                detail = self._import_detail(conn, existing, include_content=False)
                detail["idempotent"] = True
                return detail
            if payload.book_id and (reason := self._preview_only(book, payload.channel)):
                raise AccountingError(reason, 403)
            if preview:
                if not payload.book_id:
                    raise AccountingError("请选择办理账套", 422)
                result = self._preview(conn, actor, book, payload)
                if (
                    result["errors"]
                    or result["fingerprint"] != preview
                    or not any(r["status"] == "ready" for r in result["rows"])
                ):
                    raise AccountingError("资料存在错误、全部重复或来源已变化，请重新核对", 409)
            template = self._resolve_template(
                conn, actor, payload.company_id, payload.channel, payload.template_id
            )
            import_id = uuid4().hex
            conn.execute(
                "INSERT INTO connector_imports "
                "(id, firm_id, company_id, channel, template_id, template_version, filename, "
                "file_sha256, file_size, content_text, idempotency_key, trigger_source, state, "
                "total_rows, accepted_rows, duplicate_rows, rejected_rows, error_message, "
                "book_id, sync_mode, summary_json, "
                "created_by, created_at, date_from,date_to,finished_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', 'queued', 0, 0, 0, 0, '', "
                "?, ?, '{}', ?, ?, ?, ?, NULL)",
                (
                    import_id,
                    actor.firm_id,
                    payload.company_id,
                    payload.channel,
                    template["id"],
                    template["version"],
                    filename,
                    file_sha,
                    file_size,
                    content,
                    idempotency_key,
                    payload.book_id,
                    payload.sync_mode,
                    actor.user_id,
                    at,
                    payload.date_from,
                    payload.date_to,
                ),
            )
            self._audit(
                conn,
                actor,
                payload.company_id,
                payload.channel,
                "import.created",
                "import",
                import_id,
                {
                    "filename": filename,
                    "file_sha256": file_sha,
                    "template_version": int(template["version"]),
                    "idempotency_key": idempotency_key,
                    "book_id": payload.book_id,
                    "sync_mode": payload.sync_mode,
                },
                at,
            )
            if payload.auto_run:
                self._execute_import(conn, actor, import_id)
            row = conn.execute(
                "SELECT * FROM connector_imports WHERE id = ?", (import_id,)
            ).fetchone()
            if preview and (row["rejected_rows"] or row["state"] == "failed"):
                raise AccountingError("登记校验失败，整批未写入，请重新检查", 409)
            detail = self._import_detail(conn, row, include_content=False)
            detail["idempotent"] = False
            return detail

    @staticmethod
    def _existing_record(conn, row, external_key, record):
        existing = conn.execute(
            "SELECT record_json FROM connector_records WHERE firm_id = ? AND company_id = ? "
            "AND channel = ? AND external_key = ?",
            (row["firm_id"], row["company_id"], row["channel"], external_key),
        ).fetchone()
        if (
            existing is not None
            and row["channel"] in {"bank_statement", "bank_receipt"}
            and json.loads(existing["record_json"]) != record
        ):
            raise ValueError("已登记的银行来源内容变化，请核对原件后走原单更正")
        return existing

    def _execute_import(self, conn, actor, import_id, trigger_source=None):
        row = conn.execute("SELECT * FROM connector_imports WHERE id = ?", (import_id,)).fetchone()
        if row is None:
            raise AccountingError("导入任务不存在或无权访问", 404)
        self._require_import(conn, actor, row["company_id"], row["book_id"], row["channel"])
        if row["state"] != "queued":
            raise AccountingError("该导入任务已结束，无需重复执行", 409)
        adapter = get_adapter(row["channel"])
        template = conn.execute(
            "SELECT * FROM connector_templates WHERE id = ?", (row["template_id"],)
        ).fetchone()
        mapping = json.loads(template["mapping_json"])
        options = json.loads(template["options_json"])
        book = None
        if row["book_id"]:
            book = self.access.book(conn, actor, row["book_id"], "edit")
        at = now()
        failure = ""
        totals = {"total": 0, "accepted": 0, "duplicate": 0, "rejected": 0}
        current_keys: list[str] = []
        try:
            parsed = parse_file(row["filename"], row["content_text"].encode("utf-8"))
        except AccountingError as error:
            failure = error.detail
            parsed = None
        if parsed is not None:
            headers = parsed["headers"]
            index = {header: position for position, header in enumerate(headers)}
            missing = [
                header
                for field, header in mapping.items()
                if field in adapter.required and header not in index
            ]
            if missing:
                failure = f"模板映射的必填表头在文件中不存在：{'、'.join(missing)}"
                parsed = None
        if parsed is not None:
            rows = parsed["rows"]
            other_route = specific_statements(conn, book, row["channel"])
            positions = parsed.get("row_positions") or []
            totals["total"] = len(rows)
            for offset, cells in enumerate(rows):
                row_number = int(positions[offset]) if offset < len(positions) else offset + 2
                raw = {
                    field: (cells[index[header]] if header in index else "")
                    for field, header in mapping.items()
                }
                if adapter.channel == "tax_invoice_list" or adapter.channel in LINKED_CHANNELS:
                    # Optional canonical fields keep their values even when the
                    # active template does not map them.
                    for field in adapter.fields:
                        raw.setdefault(
                            field,
                            cells[index[adapter.fields[field]]]
                            if (
                                row["channel"] == "chuguan_contract"
                                or (
                                    row["channel"] == "chuguan_receivable"
                                    and field == "included_tax"
                                )
                            )
                            and adapter.fields[field] in index
                            else "",
                        )
                raw_json = json.dumps(
                    {key: _truncate(value) for key, value in raw.items()},
                    ensure_ascii=False,
                    sort_keys=True,
                )
                row_id = uuid4().hex
                try:
                    parsed_row = adapter.parse_row(raw, options)
                    external_key = parsed_row["external_key"]
                    record = parsed_row["record"]
                    check_mapped(record, other_route)
                    check_change(conn, actor, book, record)
                    existing = self._existing_record(conn, row, external_key, record)
                except (ValueError, AccountingError) as error:
                    message = error.detail if isinstance(error, AccountingError) else str(error)
                    code = "invalid_value" if isinstance(error, AccountingError) else "invalid_row"
                    message = _truncate(message, 500)
                    totals["rejected"] += 1
                    error_id = uuid4().hex
                    conn.execute(
                        "INSERT INTO connector_import_rows "
                        "(id, firm_id, company_id, import_id, row_number, external_key, state, "
                        "code, message, raw_json, record_json, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, '', 'rejected', ?, ?, ?, '{}', ?, ?)",
                        (
                            row_id,
                            row["firm_id"],
                            row["company_id"],
                            import_id,
                            row_number,
                            code,
                            message,
                            raw_json,
                            at,
                            at,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO connector_errors "
                        "(id, firm_id, company_id, channel, import_id, row_id, row_number, "
                        "external_key, code, message, raw_json, attempts, state, assignee_id, "
                        "resolution_code, resolution_note, resolved_by, resolved_at, version, "
                        "created_by, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, 1, 'open', NULL, NULL, NULL, "
                        "NULL, NULL, 1, ?, ?, ?)",
                        (
                            error_id,
                            row["firm_id"],
                            row["company_id"],
                            row["channel"],
                            import_id,
                            row_id,
                            row_number,
                            code,
                            message,
                            raw_json,
                            actor.user_id,
                            at,
                            at,
                        ),
                    )
                    pool_id, _ = ensure_pool_item(
                        conn,
                        actor,
                        company_id=row["company_id"],
                        book_id=row["book_id"],
                        dedup_key=pool_dedup_key(
                            row["company_id"], row["channel"], f"row:{row_number}:{row_id}"
                        ),
                        title=f"{CHANNELS.get(row['channel'], row['channel'])}第 {row_number} 行校验失败",
                        category="incomplete",
                        source_id=error_id,
                        source_ref=f"row:{row_number}",
                        detail=message,
                        at=at,
                    )
                    conn.execute(
                        "UPDATE connector_errors SET exception_item_id = ? WHERE id = ?",
                        (pool_id, error_id),
                    )
                    continue
                if existing is not None:
                    totals["duplicate"] += 1
                    conn.execute(
                        "INSERT INTO connector_import_rows "
                        "(id, firm_id, company_id, import_id, row_number, external_key, state, "
                        "code, message, raw_json, record_json, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, 'duplicate', 'duplicate', ?, ?, '{}', ?, ?)",
                        (
                            row_id,
                            row["firm_id"],
                            row["company_id"],
                            import_id,
                            row_number,
                            external_key,
                            "已存在相同来源键，跳过重复登记",
                            raw_json,
                            at,
                            at,
                        ),
                    )
                    current_keys.append(external_key)
                    continue
                totals["accepted"] += 1
                conn.execute(
                    "INSERT INTO connector_import_rows "
                    "(id, firm_id, company_id, import_id, row_number, external_key, state, "
                    "code, message, raw_json, record_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'accepted', '', '', ?, ?, ?, ?)",
                    (
                        row_id,
                        row["firm_id"],
                        row["company_id"],
                        import_id,
                        row_number,
                        external_key,
                        raw_json,
                        json.dumps(record, ensure_ascii=False, sort_keys=True),
                        at,
                        at,
                    ),
                )
                record_id = uuid4().hex
                conn.execute(
                    "INSERT INTO connector_records "
                    "(id, firm_id, company_id, channel, external_key, record_json, "
                    "first_import_id, first_row_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record_id,
                        row["firm_id"],
                        row["company_id"],
                        row["channel"],
                        external_key,
                        json.dumps(record, ensure_ascii=False, sort_keys=True),
                        import_id,
                        row_id,
                        at,
                    ),
                )
                result = self._link_record(
                    conn,
                    actor,
                    row=row,
                    book=book,
                    record_id=record_id,
                    external_key=external_key,
                    record=record,
                    at=at,
                )
                if result.get("message"):
                    conn.execute(
                        "UPDATE connector_import_rows SET code = ?, message = ? WHERE id = ?",
                        (
                            "exception" if result.get("exception") else "",
                            _truncate(result["message"], 500),
                            row_id,
                        ),
                    )
                current_keys.append(external_key)
        if failure:
            state = "failed"
            error_message = failure
        elif totals["total"] == 0:
            state = "failed"
            error_message = "文件没有可导入的数据行"
        elif totals["rejected"] == 0:
            state = "completed"
            error_message = ""
        elif totals["accepted"] > 0 or totals["duplicate"] > 0:
            state = "partial"
            error_message = ""
        else:
            state = "failed"
            error_message = "全部行校验失败"
        if trigger_source:
            conn.execute(
                "UPDATE connector_imports SET trigger_source = ? WHERE id = ?",
                (trigger_source, import_id),
            )
        summary = {}
        if row["sync_mode"] == "full" and state in ("completed", "partial"):
            previous = conn.execute(
                "SELECT id, summary_json FROM connector_imports WHERE firm_id = ? "
                "AND company_id = ? AND channel = ? AND sync_mode = 'full' "
                "AND state IN ('completed', 'partial') AND id <> ? "
                "ORDER BY finished_at DESC, created_at DESC LIMIT 1",
                (row["firm_id"], row["company_id"], row["channel"], import_id),
            ).fetchone()
            current = sorted(set(current_keys))
            previous_keys = []
            previous_id = None
            if previous is not None:
                previous_id = previous["id"]
                previous_keys = json.loads(previous["summary_json"] or "{}").get("all_keys", [])
            previous_set = set(previous_keys)
            current_set = set(current)
            summary = {
                "mode": "full",
                "previous_import_id": previous_id,
                "current_key_count": len(current),
                "added_count": len(current_set - previous_set),
                "missing_count": len(previous_set - current_set),
                "added_keys": sorted(current_set - previous_set)[:100],
                "missing_keys": sorted(previous_set - current_set)[:100],
                "all_keys": current[:1000],
            }
        summary_json = json.dumps(summary, ensure_ascii=False, sort_keys=True)
        conn.execute(
            "UPDATE connector_imports SET state = ?, total_rows = ?, accepted_rows = ?, "
            "duplicate_rows = ?, rejected_rows = ?, error_message = ?, summary_json = ?, "
            "finished_at = ? WHERE id = ?",
            (
                state,
                totals["total"],
                totals["accepted"],
                totals["duplicate"],
                totals["rejected"],
                error_message,
                summary_json,
                at,
                import_id,
            ),
        )
        self._audit(
            conn,
            actor,
            row["company_id"],
            row["channel"],
            "import.completed",
            "import",
            import_id,
            {
                "state": state,
                "total_rows": totals["total"],
                "accepted_rows": totals["accepted"],
                "duplicate_rows": totals["duplicate"],
                "rejected_rows": totals["rejected"],
                "error_message": error_message,
                "sync_mode": row["sync_mode"],
                "book_id": row["book_id"],
                "summary": {
                    key: summary.get(key)
                    for key in (
                        "previous_import_id",
                        "current_key_count",
                        "added_count",
                        "missing_count",
                    )
                }
                if summary
                else {},
            },
            at,
        )
        if totals["accepted"] and row["channel"] in ("bank_statement", "bank_receipt") and book:
            from ..writeoff.recheck import schedule_import

            schedule_import(conn, actor, book, row)
        if (
            book
            and state == "completed"
            and totals["accepted"]
            and row["channel"] == "chuguan_receivable"
        ):
            from .income import prepare_registered

            prepare_registered(self.db, conn, actor, book, import_id)
        return state

    def _import_detail(self, conn, row, include_content=False):
        view = self._import_view(row, include_content=include_content)
        view["created_by_name"] = _user_name(conn, row["created_by"])
        view["rows"] = [
            self._row_view(item)
            for item in conn.execute(
                "SELECT * FROM connector_import_rows WHERE import_id = ? ORDER BY row_number, id",
                (row["id"],),
            ).fetchall()
        ]
        view["errors"] = [
            self._error_view(conn, item)
            for item in conn.execute(
                "SELECT * FROM connector_errors WHERE import_id = ? ORDER BY row_number, id",
                (row["id"],),
            ).fetchall()
        ]
        return view

    @staticmethod
    def _import_visibility(actor, company_id):
        """Filter by ledger rights before counts and pages, including error lists."""
        books, args = book_read_scope(actor)
        return (
            "firm_id=? AND company_id=? AND (book_id IS NULL OR book_id IN "
            f"(SELECT b.id FROM books b WHERE b.company_id=? AND {books}))",
            [actor.firm_id, company_id, company_id, *args],
        )

    def _require_import_access(self, conn, actor, row):
        if actor.firm_id != row["firm_id"]:
            raise AccountingError("导入记录不存在或无权访问", 404)
        if row["book_id"]:
            book = self.access.book(conn, actor, row["book_id"])
            if book["company_id"] != row["company_id"]:
                raise AccountingError("导入记录不存在或无权访问", 404)

    def _require_error_access(self, conn, actor, error):
        source = conn.execute(
            "SELECT firm_id, company_id, book_id FROM connector_imports "
            "WHERE id=? AND firm_id=? AND company_id=?",
            (error["import_id"], error["firm_id"], error["company_id"]),
        ).fetchone()
        if not source:
            raise AccountingError("错误记录不存在或无权访问", 404)
        self._require_import_access(conn, actor, source)
        return source

    def get_import(self, actor, import_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM connector_imports WHERE id = ?", (import_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导入任务不存在或无权访问", 404)
            self._require_company(conn, actor, row["company_id"])
            self._require_import_access(conn, actor, row)
            return self._import_detail(conn, row)

    def list_imports(self, actor, company_id, channel=None, state=None, limit=20, offset=0):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            where, params = self._import_visibility(actor, company_id)
            if channel:
                where += " AND channel = ?"
                params.append(channel)
            if state:
                where += " AND state = ?"
                params.append(state)
            total = conn.execute(
                f"SELECT COUNT(*) FROM connector_imports WHERE {where}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM connector_imports WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            imports = []
            for row in rows:
                view = self._import_view(row)
                view["created_by_name"] = _user_name(conn, row["created_by"])
                imports.append(view)
            return {
                "company_id": company_id,
                "imports": imports,
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "as_of": now(),
            }

    def run_import(self, actor, import_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT company_id FROM connector_imports WHERE id = ?", (import_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导入任务不存在或无权访问", 404)
            company_id = row["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            state = self._execute_import(conn, actor, import_id)
            at = now()
            self._audit(
                conn,
                actor,
                company_id,
                None,
                "import.dispatched",
                "import",
                import_id,
                {"state": state},
                at,
            )
            row = conn.execute(
                "SELECT * FROM connector_imports WHERE id = ?", (import_id,)
            ).fetchone()
            return self._import_detail(conn, row)

    def run_due(self, actor, company_id):
        """Dispatch queued imports for channels whose schedule is due.

        Channels are template-registration only: the scheduler never pulls
        from an external system; it only executes imports already registered
        in the queue for due channels.
        """
        at_dt = datetime.now(timezone.utc)
        at = at_dt.isoformat()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self._require_manage(conn, actor, company_id)
            channels = conn.execute(
                "SELECT * FROM connector_channels WHERE firm_id = ? AND company_id = ? "
                "AND enabled = 1 AND schedule_minutes IS NOT NULL ORDER BY channel",
                (actor.firm_id, company_id),
            ).fetchall()
            results = []
            dispatched_total = 0
            for channel_row in channels:
                due = False
                if not channel_row["next_run_at"]:
                    due = True
                else:
                    try:
                        due = (
                            datetime.fromisoformat(
                                channel_row["next_run_at"].replace("Z", "+00:00")
                            )
                            <= at_dt
                        )
                    except ValueError:
                        due = True
                if not due:
                    results.append(
                        {
                            "channel": channel_row["channel"],
                            "due": False,
                            "dispatched": 0,
                            "next_run_at": channel_row["next_run_at"],
                        }
                    )
                    continue
                queued = conn.execute(
                    "SELECT id FROM connector_imports WHERE firm_id = ? AND company_id = ? "
                    "AND channel = ? AND state = 'queued' ORDER BY created_at, id LIMIT 20",
                    (actor.firm_id, company_id, channel_row["channel"]),
                ).fetchall()
                dispatched = 0
                for item in queued:
                    self._execute_import(conn, actor, item["id"], trigger_source="scheduler")
                    dispatched += 1
                dispatched_total += dispatched
                next_run_at = (
                    at_dt + timedelta(minutes=int(channel_row["schedule_minutes"]))
                ).isoformat()
                conn.execute(
                    "UPDATE connector_channels SET last_run_at = ?, next_run_at = ?, "
                    "updated_by = ?, updated_at = ?, version = version + 1 WHERE id = ?",
                    (at, next_run_at, actor.user_id, at, channel_row["id"]),
                )
                self._audit(
                    conn,
                    actor,
                    company_id,
                    channel_row["channel"],
                    "schedule.dispatched",
                    "channel",
                    channel_row["channel"],
                    {"dispatched": dispatched, "next_run_at": next_run_at},
                    at,
                )
                results.append(
                    {
                        "channel": channel_row["channel"],
                        "due": True,
                        "dispatched": dispatched,
                        "next_run_at": next_run_at,
                    }
                )
            return {
                "company_id": company_id,
                "dispatched": dispatched_total,
                "channels": results,
                "note": "模板登记通道不连接外部系统；调度仅执行已登记的排队导入任务",
                "as_of": at,
            }

    # ------------------------------------------------------------ error pool
    def _error_company(self, actor, error_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT company_id FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("错误记录不存在或无权访问", 404)
            return row["company_id"]

    def list_errors(
        self,
        actor,
        company_id,
        channel=None,
        state=None,
        import_id=None,
        limit=20,
        offset=0,
    ):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            imports, args = self._import_visibility(actor, company_id)
            base = f"firm_id=? AND company_id=? AND import_id IN (SELECT id FROM connector_imports WHERE {imports})"
            scope = [actor.firm_id, company_id, *args]
            where, params = base, list(scope)
            for field, value in (
                ("channel", channel),
                ("state", state),
                ("import_id", import_id),
            ):
                if value:
                    where += f" AND {field} = ?"
                    params.append(value)
            total = conn.execute(
                f"SELECT COUNT(*) FROM connector_errors WHERE {where}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM connector_errors WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            counts = {"open": 0, "taken_over": 0, "resolved": 0}
            for item in conn.execute(
                "SELECT state, COUNT(*) AS amount FROM connector_errors "
                f"WHERE {base} GROUP BY state",
                scope,
            ).fetchall():
                counts[item["state"]] = int(item["amount"])
            return {
                "company_id": company_id,
                "errors": [self._error_view(conn, row) for row in rows],
                "total": int(total),
                "counts": counts,
                "limit": limit,
                "offset": offset,
                "as_of": now(),
            }

    def get_error(self, actor, error_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("错误记录不存在或无权访问", 404)
            self._require_company(conn, actor, row["company_id"])
            source = self._require_error_access(conn, actor, row)
            return {**self._error_view(conn, row), "book_id": source["book_id"]}

    @staticmethod
    def _check_version(row, expected_version):
        if int(row["version"]) != int(expected_version):
            raise AccountingError("错误记录已被其他人更新，请刷新后重试", 409)

    def takeover_error(self, actor, error_id, payload):
        company_id = self._error_company(actor, error_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self._require_manage(conn, actor, company_id)
            row = conn.execute(
                "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("错误记录不存在或无权访问", 404)
            self._require_error_access(conn, actor, row)
            self._check_version(row, payload.expected_version)
            if row["state"] == "resolved":
                raise AccountingError("错误已解决，无需重复接管", 409)
            conn.execute(
                "UPDATE connector_errors SET state = 'taken_over', assignee_id = ?, "
                "version = version + 1, updated_at = ? WHERE id = ?",
                (actor.user_id, at, error_id),
            )
            self._audit(
                conn,
                actor,
                company_id,
                row["channel"],
                "error.takeover",
                "error",
                error_id,
                {"note": payload.note, "assignee_id": actor.user_id},
                at,
            )
            row = conn.execute(
                "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            return self._error_view(conn, row)

    def resolve_error(self, actor, error_id, payload):
        company_id = self._error_company(actor, error_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self._require_manage(conn, actor, company_id)
            row = conn.execute(
                "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("错误记录不存在或无权访问", 404)
            self._require_error_access(conn, actor, row)
            self._check_version(row, payload.expected_version)
            if row["state"] == "resolved":
                raise AccountingError("错误已解决，无需重复处理", 409)
            conn.execute(
                "UPDATE connector_errors SET state = 'resolved', resolution_code = 'ignored', "
                "resolution_note = ?, resolved_by = ?, resolved_at = ?, version = version + 1, "
                "updated_at = ? WHERE id = ?",
                (payload.note.strip(), actor.user_id, at, at, error_id),
            )
            self._audit(
                conn,
                actor,
                company_id,
                row["channel"],
                "error.resolve",
                "error",
                error_id,
                {"resolution_code": "ignored", "note": payload.note.strip()},
                at,
            )
            row = conn.execute(
                "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            return self._error_view(conn, row)

    def _recount_import(self, conn, import_id):
        counts = {
            "accepted": 0,
            "duplicate": 0,
            "rejected": 0,
        }
        for item in conn.execute(
            "SELECT state, COUNT(*) AS amount FROM connector_import_rows "
            "WHERE import_id = ? GROUP BY state",
            (import_id,),
        ).fetchall():
            counts[item["state"]] = int(item["amount"])
        total = counts["accepted"] + counts["duplicate"] + counts["rejected"]
        if total == 0:
            state = "failed"
        elif counts["rejected"] == 0:
            state = "completed"
        elif counts["accepted"] > 0 or counts["duplicate"] > 0:
            state = "partial"
        else:
            state = "failed"
        conn.execute(
            "UPDATE connector_imports SET state = ?, total_rows = ?, accepted_rows = ?, "
            "duplicate_rows = ?, rejected_rows = ? WHERE id = ?",
            (
                state,
                total,
                counts["accepted"],
                counts["duplicate"],
                counts["rejected"],
                import_id,
            ),
        )
        return state, counts

    def retry_error(self, actor, error_id, payload):
        company_id = self._error_company(actor, error_id)
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self._require_manage(conn, actor, company_id)
            row = conn.execute(
                "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("错误记录不存在或无权访问", 404)
            self._require_error_access(conn, actor, row)
            self._check_version(row, payload.expected_version)
            if row["state"] == "resolved":
                raise AccountingError("错误已解决，无需重复重试", 409)
            adapter = get_adapter(row["channel"])
            unknown = [key for key in payload.corrections if key not in adapter.fields]
            if unknown:
                raise AccountingError(f"更正字段不在该通道模板内：{'、'.join(unknown)}", 422)
            import_row = conn.execute(
                "SELECT * FROM connector_imports WHERE id = ?", (row["import_id"],)
            ).fetchone()
            template = conn.execute(
                "SELECT * FROM connector_templates WHERE id = ?",
                (import_row["template_id"],),
            ).fetchone()
            options = json.loads(template["options_json"])
            book = None
            if import_row["book_id"]:
                book = self.access.book(conn, actor, import_row["book_id"], "edit")
            raw = json.loads(row["raw_json"])
            for key, value in payload.corrections.items():
                raw[key] = _truncate(value)
            raw_json = json.dumps(raw, ensure_ascii=False, sort_keys=True)
            receipt = conn.execute(
                "SELECT * FROM connector_import_rows WHERE id = ?", (row["row_id"],)
            ).fetchone()
            try:
                parsed_row = adapter.parse_row(raw, options)
                external_key = parsed_row["external_key"]
                record = parsed_row["record"]
                check_mapped(record, specific_statements(conn, book, row["channel"]))
                check_change(conn, actor, book, record)
                existing = self._existing_record(conn, row, external_key, record)
            except (ValueError, AccountingError) as error:
                message = error.detail if isinstance(error, AccountingError) else str(error)
                code = "invalid_value" if isinstance(error, AccountingError) else "invalid_row"
                message = _truncate(message, 500)
                conn.execute(
                    "UPDATE connector_import_rows SET raw_json = ?, code = ?, message = ?, "
                    "updated_at = ? WHERE id = ?",
                    (raw_json, code, message, at, row["row_id"]),
                )
                conn.execute(
                    "UPDATE connector_errors SET raw_json = ?, code = ?, message = ?, "
                    "attempts = attempts + 1, version = version + 1, updated_at = ? "
                    "WHERE id = ?",
                    (raw_json, code, message, at, error_id),
                )
                if row["exception_item_id"]:
                    comment_pool_item(
                        conn,
                        actor,
                        company_id=company_id,
                        item_id=row["exception_item_id"],
                        note=f"连接器行 {row['row_number']} 重试仍未通过：{message}",
                        at=at,
                    )
                self._audit(
                    conn,
                    actor,
                    company_id,
                    row["channel"],
                    "error.retry",
                    "error",
                    error_id,
                    {"resolved": False, "message": message, "attempts": int(row["attempts"]) + 1},
                    at,
                )
                updated = conn.execute(
                    "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
                ).fetchone()
                return {
                    "error": self._error_view(conn, updated),
                    "resolved": False,
                    "import": self._import_view(import_row),
                }
            if existing is not None:
                row_state = "duplicate"
                resolution_code = "duplicate"
                row_message = "已存在相同来源键，跳过重复登记"
                conn.execute(
                    "UPDATE connector_import_rows SET external_key = ?, state = ?, code = ?, "
                    "message = ?, raw_json = ?, record_json = '{}', updated_at = ? WHERE id = ?",
                    (
                        external_key,
                        row_state,
                        "duplicate",
                        row_message,
                        raw_json,
                        at,
                        row["row_id"],
                    ),
                )
            else:
                row_state = "accepted"
                resolution_code = "corrected"
                conn.execute(
                    "UPDATE connector_import_rows SET external_key = ?, state = 'accepted', "
                    "code = '', message = '', raw_json = ?, record_json = ?, updated_at = ? "
                    "WHERE id = ?",
                    (
                        external_key,
                        raw_json,
                        json.dumps(record, ensure_ascii=False, sort_keys=True),
                        at,
                        row["row_id"],
                    ),
                )
                record_id = uuid4().hex
                conn.execute(
                    "INSERT INTO connector_records "
                    "(id, firm_id, company_id, channel, external_key, record_json, "
                    "first_import_id, first_row_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record_id,
                        row["firm_id"],
                        row["company_id"],
                        row["channel"],
                        external_key,
                        json.dumps(record, ensure_ascii=False, sort_keys=True),
                        row["import_id"],
                        row["row_id"],
                        at,
                    ),
                )
                result = self._link_record(
                    conn,
                    actor,
                    row=import_row,
                    book=book,
                    record_id=record_id,
                    external_key=external_key,
                    record=record,
                    at=at,
                )
                if result.get("message"):
                    conn.execute(
                        "UPDATE connector_import_rows SET code = ?, message = ? WHERE id = ?",
                        (
                            "exception" if result.get("exception") else "",
                            _truncate(result["message"], 500),
                            row["row_id"],
                        ),
                    )
            note = payload.note.strip() or (
                "更正后重新登记" if resolution_code == "corrected" else "重复数据已验证"
            )
            conn.execute(
                "UPDATE connector_errors SET external_key = ?, message = ?, state = 'resolved', "
                "resolution_code = ?, resolution_note = ?, resolved_by = ?, resolved_at = ?, "
                "attempts = attempts + 1, version = version + 1, updated_at = ? WHERE id = ?",
                (
                    external_key,
                    _truncate(note, 500),
                    resolution_code,
                    note,
                    actor.user_id,
                    at,
                    at,
                    error_id,
                ),
            )
            if row["exception_item_id"]:
                comment_pool_item(
                    conn,
                    actor,
                    company_id=company_id,
                    item_id=row["exception_item_id"],
                    note=f"连接器行 {row['row_number']} 已更正并重新登记（{resolution_code}），等待人工在异常池确认处理",
                    at=at,
                )
            state, counts = self._recount_import(conn, row["import_id"])
            if (
                row_state == "accepted"
                and row["channel"] in ("bank_statement", "bank_receipt")
                and book
            ):
                from ..writeoff.recheck import schedule_import

                schedule_import(conn, actor, book, import_row, record_id)
            self._audit(
                conn,
                actor,
                company_id,
                row["channel"],
                "error.retry",
                "error",
                error_id,
                {
                    "resolved": True,
                    "row_state": row_state,
                    "resolution_code": resolution_code,
                    "import_state": state,
                },
                at,
            )
            updated = conn.execute(
                "SELECT * FROM connector_errors WHERE id = ?", (error_id,)
            ).fetchone()
            import_row = conn.execute(
                "SELECT * FROM connector_imports WHERE id = ?", (row["import_id"],)
            ).fetchone()
            return {
                "error": self._error_view(conn, updated),
                "resolved": True,
                "import": self._import_view(import_row),
            }

    # ------------------------------------------------------- business records
    def list_records(
        self,
        actor,
        company_id,
        channel=None,
        book_id=None,
        search=None,
        limit=20,
        offset=0,
    ):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            imports, args = self._import_visibility(actor, company_id)
            books, rights = book_read_scope(actor)
            where = (
                "firm_id = ? AND company_id = ? AND first_import_id IN "
                f"(SELECT id FROM connector_imports WHERE {imports}) "
                "AND NOT EXISTS (SELECT 1 FROM connector_record_links l "
                "WHERE l.record_id = connector_records.id AND l.book_id IS NOT NULL "
                f"AND NOT EXISTS (SELECT 1 FROM books b WHERE b.id=l.book_id AND b.company_id=? AND {books}))"
            )
            params = [actor.firm_id, company_id, *args, company_id, *rights]
            if channel:
                where += " AND channel = ?"
                params.append(channel)
            if book_id:
                where += (
                    " AND EXISTS (SELECT 1 FROM connector_record_links l "
                    "WHERE l.record_id = connector_records.id AND l.book_id = ?)"
                )
                params.append(book_id)
            if search:
                where += " AND (external_key LIKE ? OR record_json LIKE ?)"
                params.extend([f"%{search}%", f"%{search}%"])
            total = conn.execute(
                f"SELECT COUNT(*) FROM connector_records WHERE {where}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM connector_records WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            return {
                "company_id": company_id,
                "records": [self._record_view(conn, row) for row in rows],
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "as_of": now(),
            }

    def list_bank_matches(
        self,
        actor,
        company_id,
        book_id=None,
        status=None,
        limit=20,
        offset=0,
    ):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            books, args = book_read_scope(actor)
            where = (
                "m.firm_id = ? AND m.company_id = ? AND m.book_id IN "
                f"(SELECT b.id FROM books b WHERE b.company_id=? AND {books})"
            )
            params = [actor.firm_id, company_id, company_id, *args]
            if book_id:
                where += " AND m.book_id = ?"
                params.append(book_id)
            if status:
                where += " AND m.status = ?"
                params.append(status)
            total = conn.execute(
                f"SELECT COUNT(*) FROM connector_bank_matches m WHERE {where}", params
            ).fetchone()[0]
            rows = conn.execute(
                "SELECT m.*, l.line_date AS statement_line_date, "
                "l.description AS statement_description, "
                "l.amount_cents AS statement_amount_cents, "
                "e.title AS exception_title, e.status AS exception_status "
                "FROM connector_bank_matches m "
                "LEFT JOIN bank_statement_lines l ON l.id = m.statement_line_id "
                "LEFT JOIN exception_pool_items e ON e.id = m.exception_item_id "
                f"WHERE {where} ORDER BY m.created_at DESC, m.id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            line_ids = [
                row["statement_line_id"] for row in rows if row["statement_line_id"] is not None
            ]
            writeoffs = {}
            if line_ids:
                marks = ",".join("?" for _ in line_ids)
                for link in conn.execute(
                    f"SELECT * FROM connector_record_links WHERE firm_id = ? "
                    f"AND company_id = ? AND engine = 'subledger' "
                    f"AND entity_type = 'bank_statement_line' "
                    f"AND entity_id IN ({marks}) ORDER BY created_at, id",
                    [actor.firm_id, company_id, *line_ids],
                ).fetchall():
                    writeoffs.setdefault(link["entity_id"], []).append(link)
            matches = []
            for row in rows:
                detail = json.loads(row["detail_json"] or "{}")
                links = (
                    writeoffs.get(row["statement_line_id"], [])
                    if row["statement_line_id"] is not None
                    else []
                )
                writeoff = self._writeoff_view(links[-1]) if links else None
                matches.append(
                    {
                        "id": row["id"],
                        "book_id": row["book_id"],
                        "receipt_record_id": row["receipt_record_id"],
                        "receipt_external_key": row["receipt_external_key"],
                        "statement_record_id": row["statement_record_id"],
                        "statement_line_id": row["statement_line_id"],
                        "statement_line_date": row["statement_line_date"],
                        "statement_description": row["statement_description"],
                        "statement_amount_cents": row["statement_amount_cents"],
                        "status": row["status"],
                        "status_label": "精确匹配" if row["status"] == "matched" else "待人工处理",
                        "reason": row["reason"],
                        "detail": detail,
                        "exception_item_id": row["exception_item_id"],
                        "exception_title": row["exception_title"],
                        "exception_status": row["exception_status"],
                        "created_by": row["created_by"],
                        "created_at": row["created_at"],
                        "updated_by": row["updated_by"],
                        "updated_at": row["updated_at"],
                        "version": int(row["version"]),
                        "writeoff": writeoff,
                        "writeoff_confirmed": writeoff is not None,
                    }
                )
            return {
                "company_id": company_id,
                "matches": matches,
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "as_of": now(),
            }

    @staticmethod
    def _writeoff_view(link):
        detail = json.loads(link["detail_json"] or "{}")
        return {
            "link_id": link["id"],
            "match_id": detail.get("match_id", ""),
            "voucher_line_id": detail.get("voucher_line_id", ""),
            "note": detail.get("note", ""),
            "confirmed_by": link["created_by"],
            "confirmed_at": link["created_at"],
        }

    def confirm_bank_writeoff(self, actor, match_id, payload):
        """Confirm the write-off of an exact receipt-statement match.

        The connector only registers exact matches; it never posts or writes off
        by itself. A human with book review permission selects an existing formal
        posted bank/cash voucher line, and the existing
        SubledgerService.match_bank_line step performs the statement-line
        matching. The confirmation is appended as an immutable link and audit
        event; the exception item, if any, stays open and gets a comment.
        """
        with self.db.transaction(actor=actor) as conn:
            match = conn.execute(
                "SELECT * FROM connector_bank_matches WHERE id = ?", (match_id,)
            ).fetchone()
            if match is None:
                raise AccountingError("银行回单匹配记录不存在或无权访问", 404)
            company_id = match["company_id"]
            self._require_company(conn, actor, company_id)
            if match["status"] != "matched" or not match["statement_line_id"]:
                raise AccountingError(
                    "只有精确匹配的回单-流水关系可以确认核销，模糊匹配请在异常池处理",
                    409,
                )
            self.access.book(conn, actor, match["book_id"], "review")
            existing = conn.execute(
                "SELECT * FROM connector_record_links WHERE firm_id = ? AND company_id = ? "
                "AND record_id = ? AND engine = 'subledger' "
                "AND entity_type = 'bank_statement_line' AND entity_id = ? "
                "ORDER BY created_at, id",
                (
                    actor.firm_id,
                    company_id,
                    match["receipt_record_id"],
                    match["statement_line_id"],
                ),
            ).fetchall()
            if existing:
                detail = json.loads(existing[-1]["detail_json"] or "{}")
                if detail.get("voucher_line_id") != payload.voucher_line_id:
                    raise AccountingError("该回单-流水匹配已确认核销，不能改绑其他正式分录", 409)
                return {
                    "match_id": match_id,
                    "book_id": match["book_id"],
                    "statement_line_id": match["statement_line_id"],
                    "voucher_line_id": payload.voucher_line_id,
                    "status": "writeoff_confirmed",
                    "writeoff": self._writeoff_view(existing[-1]),
                    "idempotent": True,
                }
            line_id = match["statement_line_id"]
            voucher_line_id = payload.voucher_line_id
        matched_before = False
        try:
            SubledgerService(self.db).match_bank_line(
                actor, line_id, BankMatch(voucher_line_id=voucher_line_id)
            )
        except AccountingError:
            with self.db.transaction(actor=actor) as conn:
                line = conn.execute(
                    "SELECT * FROM bank_statement_lines WHERE id = ?", (line_id,)
                ).fetchone()
            if (
                line is not None
                and line["status"] == "matched"
                and line["matched_voucher_line_id"] == voucher_line_id
            ):
                matched_before = True
            else:
                raise
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self._require_company(conn, actor, company_id)
            match = conn.execute(
                "SELECT * FROM connector_bank_matches WHERE id = ?", (match_id,)
            ).fetchone()
            if (
                match is None
                or match["status"] != "matched"
                or match["statement_line_id"] != line_id
            ):
                raise AccountingError("银行回单匹配记录已变化，请刷新后重试", 409)
            self.access.book(conn, actor, match["book_id"], "review")
            link = conn.execute(
                "SELECT * FROM connector_record_links WHERE firm_id = ? AND company_id = ? "
                "AND record_id = ? AND engine = 'subledger' "
                "AND entity_type = 'bank_statement_line' AND entity_id = ? "
                "ORDER BY created_at, id",
                (actor.firm_id, company_id, match["receipt_record_id"], line_id),
            ).fetchone()
            if link is not None:
                detail = json.loads(link["detail_json"] or "{}")
                if detail.get("voucher_line_id") != voucher_line_id:
                    raise AccountingError("该回单-流水匹配已确认核销，不能改绑其他正式分录", 409)
                return {
                    "match_id": match_id,
                    "book_id": match["book_id"],
                    "statement_line_id": line_id,
                    "voucher_line_id": voucher_line_id,
                    "status": "writeoff_confirmed",
                    "writeoff": self._writeoff_view(link),
                    "idempotent": True,
                }
            note = payload.note.strip()
            link_id = uuid4().hex
            conn.execute(
                "INSERT INTO connector_record_links "
                "(id, firm_id, company_id, channel, book_id, record_id, engine, "
                "entity_type, entity_id, status, detail_json, created_by, created_at) "
                "VALUES (?, ?, ?, 'bank_receipt', ?, ?, 'subledger', "
                "'bank_statement_line', ?, 'matched', ?, ?, ?)",
                (
                    link_id,
                    actor.firm_id,
                    company_id,
                    match["book_id"],
                    match["receipt_record_id"],
                    line_id,
                    json.dumps(
                        {
                            "match_id": match_id,
                            "voucher_line_id": voucher_line_id,
                            "match": "exact_unique_five_fields",
                            "writeoff": "subledger.match_bank_line",
                            "note": note,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                actor,
                company_id,
                "bank_receipt",
                "bank_writeoff.confirmed",
                "bank_match",
                match_id,
                {
                    "statement_line_id": line_id,
                    "voucher_line_id": voucher_line_id,
                    "note": note,
                    "reused_already_matched": matched_before,
                },
                at,
            )
            if match["exception_item_id"]:
                comment_pool_item(
                    conn,
                    actor,
                    company_id=company_id,
                    item_id=match["exception_item_id"],
                    note=(
                        f"回单-流水已由 {actor.user_id} 人工确认核销，"
                        f"正式分录 {voucher_line_id}，异常项仍需按流程处理"
                    ),
                    at=at,
                    payload={
                        "match_id": match_id,
                        "statement_line_id": line_id,
                        "voucher_line_id": voucher_line_id,
                    },
                )
            link_row = conn.execute(
                "SELECT * FROM connector_record_links WHERE id = ?", (link_id,)
            ).fetchone()
            return {
                "match_id": match_id,
                "book_id": match["book_id"],
                "statement_line_id": line_id,
                "voucher_line_id": voucher_line_id,
                "status": "writeoff_confirmed",
                "writeoff": self._writeoff_view(link_row),
                "idempotent": False,
            }

    # ------------------------------------------------------------- audit
    def list_audit(self, actor, company_id, channel=None, limit=50, offset=0):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            where = "firm_id = ? AND company_id = ?"
            params = [actor.firm_id, company_id]
            if channel:
                where += " AND channel = ?"
                params.append(channel)
            total = conn.execute(
                f"SELECT COUNT(*) FROM connector_audit_events WHERE {where}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM connector_audit_events WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            events = []
            for row in rows:
                events.append(
                    {
                        "id": row["id"],
                        "channel": row["channel"],
                        "channel_label": CHANNELS.get(row["channel"]) if row["channel"] else None,
                        "action": row["action"],
                        "action_label": AUDIT_ACTIONS.get(row["action"], row["action"]),
                        "object_type": row["object_type"],
                        "object_id": row["object_id"],
                        "actor_id": row["actor_id"],
                        "actor_name": _user_name(conn, row["actor_id"]),
                        "detail": json.loads(row["detail_json"]),
                        "created_at": row["created_at"],
                    }
                )
            return {
                "company_id": company_id,
                "events": events,
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "as_of": now(),
            }

    # ------------------------------------------------------------ overview
    def overview(self, actor, company_id):
        with self.db.transaction(actor=actor) as conn:
            self._require_company(conn, actor, company_id)
            can_manage = self._can_manage(conn, actor, company_id)
            channel_rows = {
                row["channel"]: row
                for row in conn.execute(
                    "SELECT * FROM connector_channels WHERE firm_id = ? AND company_id = ?",
                    (actor.firm_id, company_id),
                ).fetchall()
            }
            channels = []
            for channel in ADAPTERS:
                view = self._channel_view(channel_rows.get(channel), channel)
                view["updated_by_name"] = _user_name(conn, view["updated_by"])
                view["template_count"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM connector_templates WHERE firm_id = ? "
                        "AND company_id = ? AND channel = ?",
                        (actor.firm_id, company_id, channel),
                    ).fetchone()[0]
                )
                view["open_errors"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM connector_errors WHERE firm_id = ? "
                        "AND company_id = ? AND channel = ? AND state <> 'resolved'",
                        (actor.firm_id, company_id, channel),
                    ).fetchone()[0]
                )
                channels.append(view)
            import_counts = {
                row["state"]: int(row["amount"])
                for row in conn.execute(
                    "SELECT state, COUNT(*) AS amount FROM connector_imports "
                    "WHERE firm_id = ? AND company_id = ? GROUP BY state",
                    (actor.firm_id, company_id),
                ).fetchall()
            }
            row_counts = {
                row["state"]: int(row["amount"])
                for row in conn.execute(
                    "SELECT state, COUNT(*) AS amount FROM connector_import_rows "
                    "WHERE firm_id = ? AND company_id = ? GROUP BY state",
                    (actor.firm_id, company_id),
                ).fetchall()
            }
            error_counts = {"open": 0, "taken_over": 0, "resolved": 0}
            for row in conn.execute(
                "SELECT state, COUNT(*) AS amount FROM connector_errors "
                "WHERE firm_id = ? AND company_id = ? GROUP BY state",
                (actor.firm_id, company_id),
            ).fetchall():
                error_counts[row["state"]] = int(row["amount"])
            accepted = row_counts.get("accepted", 0)
            duplicate = row_counts.get("duplicate", 0)
            rejected = row_counts.get("rejected", 0)
            denominator = accepted + duplicate + rejected
            rate = round(rejected / denominator, 4) if denominator else None
            recent = conn.execute(
                "SELECT * FROM connector_imports WHERE firm_id = ? AND company_id = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 10",
                (actor.firm_id, company_id),
            ).fetchall()
            recent_imports = []
            for row in recent:
                view = self._import_view(row)
                view["created_by_name"] = _user_name(conn, row["created_by"])
                recent_imports.append(view)
            recent_errors = conn.execute(
                "SELECT * FROM connector_errors WHERE firm_id = ? AND company_id = ? "
                "AND state <> 'resolved' ORDER BY created_at DESC, id DESC LIMIT 10",
                (actor.firm_id, company_id),
            ).fetchall()
            return {
                "company_id": company_id,
                "can_manage": can_manage,
                "channels": channels,
                "adapters": adapter_contract(),
                "imports": {
                    "total": sum(import_counts.values()),
                    "by_state": {key: import_counts.get(key, 0) for key in IMPORT_STATES},
                },
                "rows": {
                    "total": denominator,
                    "accepted": accepted,
                    "duplicate": duplicate,
                    "rejected": rejected,
                },
                "errors": {
                    "total": sum(error_counts.values()),
                    "open": error_counts["open"],
                    "taken_over": error_counts["taken_over"],
                    "resolved": error_counts["resolved"],
                },
                "exception_rate": {
                    "code": "connector_exception_rate",
                    "label": "连接器导入异常率",
                    "numerator": rejected,
                    "denominator": denominator,
                    "value": rate,
                    "display": f"{rate * 100:.2f}%" if rate is not None else "—",
                    "definition": "校验失败行 ÷（已登记行 + 重复跳过行 + 校验失败行），按公司全部已处理导入行口径，分母为 0 时显示 —（不冒充 0%）",
                },
                "pending_error_count": error_counts["open"] + error_counts["taken_over"],
                "recent_imports": recent_imports,
                "pending_errors": [self._error_view(conn, row) for row in recent_errors],
                "definitions": {
                    "connectivity": "template_registration_only：模板登记通道，不连接外部系统，不虚构接口回执",
                    "idempotency": "导入任务幂等键：同公司同通道同幂等键返回已有任务；行级去重键：同公司同通道同来源键仅登记一次",
                    "exception_rate": "校验失败行 ÷（已登记行 + 重复跳过行 + 校验失败行）；分母为 0 时显示 —",
                    "audit": "通道配置、模板版本、导入任务、错误接管/重试/解决全部写入只追加审计事件",
                    "sync_mode": "incremental=日增量：仅追加新来源键；full=月末全量：登记新键并与上一次全量任务对比，列出新增与缺失来源键（仅对比，不删除、不修改历史记录）",
                    "business_linkage": "出管/银行/OA 导入行按来源键写入既有业务表或登记关联：付款台账行→payment_ledger_entries（未通过审批/金额不一致/缺科目映射/疑似重复进入异常池），银行流水行→bank_statement_lines（待勾对），银行回单仅五字段唯一精确匹配自动登记匹配关系，不能唯一匹配的转入异常池等待人工；其余出管单据登记合同/应收/实收/结算关联",
                    "bank_matching": "银行回单与流水行按账号、流水号、交易日期、金额、对方户名五字段精确匹配，且候选唯一时才自动登记匹配关系；任何字段不完整、无候选或存在多个候选都转入异常池，不自动核销",
                    "pool_handling": "连接器异常会同步登记到异常池（source_type=manual，去重键按公司+通道+来源键），人员更正/重试只追加连接器审计与异常池事件，不自动关闭异常池条目，须在异常池由有权限人员处理",
                },
                "as_of": now(),
            }
