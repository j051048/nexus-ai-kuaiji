"""H4 management group consolidation workpapers (multi-standard, read-only).

The consolidation workpaper is a management view only. It reads formal single
entity reports that have already been reviewed or published and approved,
evidence-backed adjustments; it never writes back to statutory books, never
generates vouchers and never posts entries. All amounts are integer cents and
all computations are deterministic and traceable to source reports and source
vouchers. A workpaper or adjustment can only be reviewed by a firm manager who
is not its creator.
"""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from ..accounting.access import FIRM_EDITORS, FIRM_MANAGERS, AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import validate_period
from .models import (
    ACCOUNTING_BASIS_NOTE,
    BOUNDARY_NOTE,
    SOURCE_NOTE,
    AdjustmentCreate,
    GroupCreate,
    MappingCreate,
    ReviewRequest,
    ScopeCreate,
    WorkpaperCreate,
)

STANDARDS = ("enterprise", "small_enterprise")
STANDARD_LABELS = {"enterprise": "企业会计准则", "small_enterprise": "小企业会计准则"}
SECTION_ORDER = ("asset", "liability", "equity", "income", "expense")
BALANCE_SECTIONS = ("asset", "liability", "equity")
PROFIT_SECTIONS = ("income", "expense")
STATEMENT_SECTIONS = {"balance_sheet": BALANCE_SECTIONS, "profit_statement": PROFIT_SECTIONS}
ADJUSTMENT_STATUSES = ("draft", "approved", "rejected")
MINORITY_BASIS_NOTE = (
    "少数股东权益按合并范围内各主体直接持股比例（万分比）对调整后净资产（权益与未结转利润口径）"
    "与调整后利润向下取整计算，折算余数归母公司；不计算多层间接持股穿透；"
    "未归属具体主体的调整不参与少数股东计算。"
)


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _fingerprint(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _clean(value: str, label: str, minimum: int, maximum: int) -> str:
    text = (value or "").strip()
    if not (minimum <= len(text) <= maximum):
        raise AccountingError(f"{label}长度须为 {minimum}-{maximum} 个字符", 422)
    return text


def _period(value: str) -> str:
    try:
        return validate_period(value)
    except ValueError as exc:
        raise AccountingError(str(exc), 422) from exc


def _sort_items(items):
    return sorted(items, key=lambda item: (SECTION_ORDER.index(item["section"]), item["code"]))


class GroupConsolidationService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()

    # ------------------------------------------------------------------ helpers
    def _require_read(self, conn, actor):
        role = self.access.firm_role(conn, actor)
        if role not in FIRM_EDITORS and role != "viewer":
            raise AccountingError("当前账号无权访问集团合并", 403)
        return role

    def _require_prepare(self, conn, actor):
        role = self.access.firm_role(conn, actor)
        if role not in FIRM_EDITORS:
            raise AccountingError("需要事务所编辑或复核权限", 403)
        return role

    def _permissions(self, role):
        return {
            "role": role,
            "can_manage": role in FIRM_MANAGERS,
            "can_prepare": role in FIRM_EDITORS,
        }

    def _group_row(self, conn, actor, group_id):
        row = conn.execute(
            "SELECT * FROM group_consolidation_groups WHERE id=? AND firm_id=?",
            (group_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("合并主体不存在或无权访问", 404)
        return row

    def _active_scope(self, conn, firm_id, group_id):
        return conn.execute(
            "SELECT * FROM group_consolidation_scopes WHERE firm_id=? AND group_id=? "
            "AND status='active'",
            (firm_id, group_id),
        ).fetchone()

    def _active_mapping(self, conn, firm_id, target_standard):
        return conn.execute(
            "SELECT * FROM group_consolidation_mapping_versions WHERE firm_id=? "
            "AND target_standard=? AND status='active'",
            (firm_id, target_standard),
        ).fetchone()

    def _event(self, conn, actor, group_id, action, object_id, details):
        conn.execute(
            "INSERT INTO group_consolidation_events "
            "(id,firm_id,group_id,actor_id,action,object_id,details_json,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                actor.firm_id,
                group_id,
                actor.user_id,
                action,
                object_id or "",
                _dump(details),
                _now(),
            ),
        )

    def _audit(self, conn, actor, action, object_id, details):
        conn.execute(
            "INSERT INTO audit_events "
            "(firm_id,book_id,user_id,action,object_id,details,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                None,
                actor.user_id,
                action,
                object_id,
                _dump(details),
                _now(),
            ),
        )

    # ------------------------------------------------------------------- views
    def _group_view(self, row, role):
        return {
            "id": row["id"],
            "name": row["name"],
            "target_standard": row["target_standard"],
            "target_standard_label": STANDARD_LABELS.get(row["target_standard"], row["target_standard"]),
            "reporting_currency": row["reporting_currency"],
            "status": row["status"],
            "note": row["note"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "permissions": self._permissions(role),
        }

    def _scope_entities(self, conn, scope_row):
        rows = conn.execute(
            "SELECT e.*, c.name AS company_name FROM group_consolidation_scope_entities e "
            "JOIN companies c ON c.id=e.company_id WHERE e.firm_id=? AND e.scope_id=? "
            "ORDER BY e.company_id",
            (scope_row["firm_id"], scope_row["id"]),
        ).fetchall()
        id_to_company = {row["id"]: row["company_id"] for row in rows}
        return [
            {
                "id": row["id"],
                "company_id": row["company_id"],
                "company_name": row["company_name"],
                "parent_company_id": (
                    id_to_company.get(row["parent_company_id"]) if row["parent_company_id"] else None
                ),
                "ownership_bp": row["ownership_bp"],
                "note": row["note"],
            }
            for row in rows
        ]

    def _scope_view(self, conn, row):
        entities = self._scope_entities(conn, row)
        return {
            "id": row["id"],
            "group_id": row["group_id"],
            "version": row["version"],
            "status": row["status"],
            "note": row["note"],
            "content_sha256": row["content_sha256"],
            "supersedes_id": row["supersedes_id"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "entities": entities,
            "entity_count": len(entities),
        }

    def _mapping_view(self, conn, row):
        line_rows = conn.execute(
            "SELECT * FROM group_consolidation_mapping_lines WHERE firm_id=? AND mapping_id=? "
            "ORDER BY source_standard, source_section, source_code",
            (row["firm_id"], row["id"]),
        ).fetchall()
        lines = [
            {
                "id": line["id"],
                "source_standard": line["source_standard"],
                "source_section": line["source_section"],
                "source_code": line["source_code"],
                "source_name": line["source_name"],
                "target_section": line["target_section"],
                "target_code": line["target_code"],
                "target_name": line["target_name"],
                "sign_multiplier": line["sign_multiplier"],
            }
            for line in line_rows
        ]
        return {
            "id": row["id"],
            "target_standard": row["target_standard"],
            "target_standard_label": STANDARD_LABELS.get(row["target_standard"], row["target_standard"]),
            "version": row["version"],
            "status": row["status"],
            "note": row["note"],
            "content_sha256": row["content_sha256"],
            "supersedes_id": row["supersedes_id"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "lines": lines,
            "line_count": len(lines),
        }

    def _adjustment_view(self, conn, row, role, actor, with_detail=False):
        line_rows = conn.execute(
            "SELECT * FROM group_consolidation_adjustment_lines WHERE firm_id=? AND adjustment_id=? "
            "ORDER BY line_no",
            (row["firm_id"], row["id"]),
        ).fetchall()
        source_rows = conn.execute(
            "SELECT * FROM group_consolidation_adjustment_sources WHERE firm_id=? AND adjustment_id=? "
            "ORDER BY company_id, voucher_id",
            (row["firm_id"], row["id"]),
        ).fetchall()
        debit_total = sum(line["debit_cents"] for line in line_rows)
        credit_total = sum(line["credit_cents"] for line in line_rows)
        view = {
            "id": row["id"],
            "group_id": row["group_id"],
            "period": row["period"],
            "kind": row["kind"],
            "description": row["description"],
            "basis_type": row["basis_type"],
            "basis_ref": row["basis_ref"],
            "status": row["status"],
            "state_version": row["state_version"],
            "content_sha256": row["content_sha256"],
            "idempotency_key": row["idempotency_key"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
            "line_count": len(line_rows),
            "source_count": len(source_rows),
            "debit_total_cents": debit_total,
            "credit_total_cents": credit_total,
            "can_review": (
                role in FIRM_MANAGERS and row["status"] == "draft" and row["created_by"] != actor.user_id
            ),
        }
        if with_detail:
            view["lines"] = [
                {
                    "line_no": line["line_no"],
                    "statement": line["statement"],
                    "section": line["section"],
                    "line_code": line["line_code"],
                    "line_name": line["line_name"],
                    "debit_cents": line["debit_cents"],
                    "credit_cents": line["credit_cents"],
                    "entity_company_id": line["entity_company_id"],
                }
                for line in line_rows
            ]
            view["sources"] = [
                {
                    "company_id": source["company_id"],
                    "voucher_id": source["voucher_id"],
                    "note": source["note"],
                }
                for source in source_rows
            ]
        return view

    def _workpaper_summary(self, content):
        if not isinstance(content, dict):
            return None
        try:
            bs = content["statements"]["balance_sheet"]
            ps = content["statements"]["profit_statement"]
            totals = content["minority_totals"]
            return {
                "assets_cents": int(bs["assets_cents"]),
                "liabilities_cents": int(bs["liabilities_cents"]),
                "equity_cents": int(bs["equity_cents"]),
                "unclosed_profit_cents": int(bs["unclosed_profit_cents"]),
                "revenue_cents": int(ps["revenue_cents"]),
                "expense_cents": int(ps["expense_cents"]),
                "profit_cents": int(ps["profit_cents"]),
                "minority_net_assets_cents": int(totals["minority_net_assets_cents"]),
                "minority_profit_cents": int(totals["minority_profit_cents"]),
                "checks_passed": bool(content["checks"]["all_passed"]),
            }
        except (KeyError, TypeError, ValueError):
            return None

    def _workpaper_view(self, conn, row, role, actor, with_content=False):
        content = None
        if with_content:
            parsed = _load(row["content_json"])
            content = parsed
            summary = self._workpaper_summary(parsed)
        else:
            summary = self._workpaper_summary(_load(row["content_json"]))
        view = {
            "id": row["id"],
            "group_id": row["group_id"],
            "period": row["period"],
            "version": row["version"],
            "status": row["status"],
            "scope_id": row["scope_id"],
            "scope_version": row["scope_version"],
            "scope_sha256": row["scope_sha256"],
            "mapping_id": row["mapping_id"],
            "mapping_version": row["mapping_version"],
            "mapping_sha256": row["mapping_sha256"],
            "content_sha256": row["content_sha256"],
            "note": row["note"],
            "idempotency_key": row["idempotency_key"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
            "supersedes_id": row["supersedes_id"],
            "summary": summary,
            "can_review": (
                role in FIRM_MANAGERS and row["status"] == "draft" and row["created_by"] != actor.user_id
            ),
        }
        if with_content:
            view["content"] = content
        return view

    # ------------------------------------------------------------------ groups
    def overview(self, actor):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            group_rows = conn.execute(
                "SELECT * FROM group_consolidation_groups WHERE firm_id=? ORDER BY created_at, id",
                (actor.firm_id,),
            ).fetchall()
            groups = []
            for group in group_rows:
                scope = self._active_scope(conn, actor.firm_id, group["id"])
                entity_count = 0
                if scope:
                    entity_count = conn.execute(
                        "SELECT COUNT(*) AS n FROM group_consolidation_scope_entities "
                        "WHERE firm_id=? AND scope_id=?",
                        (actor.firm_id, scope["id"]),
                    ).fetchone()["n"]
                counts = {
                    "adjustments_approved": conn.execute(
                        "SELECT COUNT(*) AS n FROM group_consolidation_adjustments "
                        "WHERE firm_id=? AND group_id=? AND status='approved'",
                        (actor.firm_id, group["id"]),
                    ).fetchone()["n"],
                    "adjustments_draft": conn.execute(
                        "SELECT COUNT(*) AS n FROM group_consolidation_adjustments "
                        "WHERE firm_id=? AND group_id=? AND status='draft'",
                        (actor.firm_id, group["id"]),
                    ).fetchone()["n"],
                    "workpapers_reviewed": conn.execute(
                        "SELECT COUNT(*) AS n FROM group_consolidation_workpapers "
                        "WHERE firm_id=? AND group_id=? AND status='reviewed'",
                        (actor.firm_id, group["id"]),
                    ).fetchone()["n"],
                }
                latest = conn.execute(
                    "SELECT id, period, version, status FROM group_consolidation_workpapers "
                    "WHERE firm_id=? AND group_id=? ORDER BY created_at DESC, version DESC LIMIT 1",
                    (actor.firm_id, group["id"]),
                ).fetchone()
                item = self._group_view(group, role)
                item["active_scope"] = (
                    {
                        "id": scope["id"],
                        "version": scope["version"],
                        "content_sha256": scope["content_sha256"],
                        "entity_count": entity_count,
                    }
                    if scope
                    else None
                )
                item["counts"] = counts
                item["latest_workpaper"] = dict(latest) if latest else None
                groups.append(item)
            mapping_rows = conn.execute(
                "SELECT m.*, (SELECT COUNT(*) FROM group_consolidation_mapping_lines l "
                "WHERE l.firm_id=m.firm_id AND l.mapping_id=m.id) AS line_count "
                "FROM group_consolidation_mapping_versions m WHERE m.firm_id=? AND m.status='active' "
                "ORDER BY m.target_standard",
                (actor.firm_id,),
            ).fetchall()
            mappings = [
                {
                    "id": row["id"],
                    "target_standard": row["target_standard"],
                    "target_standard_label": STANDARD_LABELS.get(
                        row["target_standard"], row["target_standard"]
                    ),
                    "version": row["version"],
                    "content_sha256": row["content_sha256"],
                    "line_count": row["line_count"],
                    "created_at": row["created_at"],
                }
                for row in mapping_rows
            ]
            return {
                "groups": groups,
                "mappings": mappings,
                "notes": {
                    "boundary": BOUNDARY_NOTE,
                    "source": SOURCE_NOTE,
                    "accounting_basis": ACCOUNTING_BASIS_NOTE,
                    "minority_basis": MINORITY_BASIS_NOTE,
                },
                "standards": dict(STANDARD_LABELS),
                "permissions": self._permissions(role),
                "counts": {"groups": len(groups), "mappings": len(mappings)},
            }

    def create_group(self, actor, payload: GroupCreate):
        with self.db.transaction(write=True, actor=actor) as conn:
            role = self._require_read(conn, actor)
            self.access.require_manager(conn, actor)
            name = _clean(payload.name, "合并主体名称", 2, 80)
            note = (payload.note or "").strip()
            if len(note) > 1000:
                raise AccountingError("备注长度不能超过 1000 个字符", 422)
            group_id = uuid4().hex
            now = _now()
            conn.execute(
                "INSERT INTO group_consolidation_groups "
                "(id,firm_id,name,target_standard,reporting_currency,status,note,"
                "created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    group_id,
                    actor.firm_id,
                    name,
                    payload.target_standard,
                    payload.reporting_currency,
                    "active",
                    note,
                    actor.user_id,
                    now,
                    now,
                ),
            )
            self._event(
                conn,
                actor,
                group_id,
                "group.create",
                group_id,
                {
                    "name": name,
                    "target_standard": payload.target_standard,
                    "reporting_currency": payload.reporting_currency,
                },
            )
            row = self._group_row(conn, actor, group_id)
            return self._group_view(row, role)

    def get_group(self, actor, group_id):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            group = self._group_row(conn, actor, group_id)
            scope = self._active_scope(conn, actor.firm_id, group_id)
            scope_versions = conn.execute(
                "SELECT * FROM group_consolidation_scopes WHERE firm_id=? AND group_id=? "
                "ORDER BY version DESC",
                (actor.firm_id, group_id),
            ).fetchall()
            scope_summaries = []
            for row in scope_versions:
                entity_count = conn.execute(
                    "SELECT COUNT(*) AS n FROM group_consolidation_scope_entities "
                    "WHERE firm_id=? AND scope_id=?",
                    (actor.firm_id, row["id"]),
                ).fetchone()["n"]
                scope_summaries.append(
                    {
                        "id": row["id"],
                        "version": row["version"],
                        "status": row["status"],
                        "note": row["note"],
                        "content_sha256": row["content_sha256"],
                        "supersedes_id": row["supersedes_id"],
                        "created_by": row["created_by"],
                        "created_at": row["created_at"],
                        "entity_count": entity_count,
                    }
                )
            mapping = self._active_mapping(conn, actor.firm_id, group["target_standard"])
            mapping_versions = conn.execute(
                "SELECT m.*, (SELECT COUNT(*) FROM group_consolidation_mapping_lines l "
                "WHERE l.firm_id=m.firm_id AND l.mapping_id=m.id) AS line_count "
                "FROM group_consolidation_mapping_versions m "
                "WHERE m.firm_id=? AND m.target_standard=? ORDER BY m.version DESC",
                (actor.firm_id, group["target_standard"]),
            ).fetchall()
            mapping_summaries = [
                {
                    "id": row["id"],
                    "version": row["version"],
                    "status": row["status"],
                    "note": row["note"],
                    "content_sha256": row["content_sha256"],
                    "supersedes_id": row["supersedes_id"],
                    "created_by": row["created_by"],
                    "created_at": row["created_at"],
                    "line_count": row["line_count"],
                }
                for row in mapping_versions
            ]
            return {
                "group": self._group_view(group, role),
                "active_scope": self._scope_view(conn, scope) if scope else None,
                "scope_versions": scope_summaries,
                "mapping": self._mapping_view(conn, mapping) if mapping else None,
                "mapping_versions": mapping_summaries,
                "notes": {
                    "boundary": BOUNDARY_NOTE,
                    "source": SOURCE_NOTE,
                    "accounting_basis": ACCOUNTING_BASIS_NOTE,
                    "minority_basis": MINORITY_BASIS_NOTE,
                },
                "permissions": self._permissions(role),
            }

    # ------------------------------------------------------------------ scopes
    def create_scope(self, actor, group_id, payload: ScopeCreate):
        with self.db.transaction(write=True, actor=actor) as conn:
            role = self._require_read(conn, actor)
            self.access.require_manager(conn, actor)
            group = self._group_row(conn, actor, group_id)
            if group["status"] != "active":
                raise AccountingError("合并主体已归档，不能新增合并范围", 409)
            note = (payload.note or "").strip()
            if len(note) > 1000:
                raise AccountingError("备注长度不能超过 1000 个字符", 422)
            inputs = {}
            for item in payload.entities:
                company_id = item.company_id.strip()
                if not company_id:
                    raise AccountingError("合并范围企业不能为空", 422)
                if company_id in inputs:
                    raise AccountingError(f"合并范围企业重复：{company_id}", 422)
                parent = (item.parent_company_id or "").strip() or None
                if parent == company_id:
                    raise AccountingError("上级企业不能是自身", 422)
                item_note = (item.note or "").strip()
                if len(item_note) > 500:
                    raise AccountingError("范围明细备注长度不能超过 500 个字符", 422)
                inputs[company_id] = {
                    "company_id": company_id,
                    "parent_company_id": parent,
                    "ownership_bp": item.ownership_bp,
                    "note": item_note,
                }
            placeholders = ",".join("?" for _ in inputs)
            company_rows = conn.execute(
                "SELECT c.id, c.name FROM companies c JOIN firm_clients fc ON fc.company_id=c.id "
                f"WHERE fc.firm_id=? AND fc.status='active' AND c.status='active' AND c.id IN ({placeholders})",
                (actor.firm_id, *inputs.keys()),
            ).fetchall()
            valid = {row["id"] for row in company_rows}
            for company_id in inputs:
                if company_id not in valid:
                    raise AccountingError(f"企业不存在、未启用或不属于当前事务所：{company_id}", 422)
            for item in inputs.values():
                parent = item["parent_company_id"]
                if parent is not None and parent not in inputs:
                    raise AccountingError(f"上级企业必须在本合并范围内：{parent}", 422)
            for company_id in inputs:
                seen = set()
                cursor = company_id
                while cursor is not None:
                    if cursor in seen:
                        raise AccountingError("合并范围上级关系不能形成循环", 422)
                    seen.add(cursor)
                    cursor = inputs[cursor]["parent_company_id"]

            def depth(company_id):
                level = 0
                cursor = inputs[company_id]["parent_company_id"]
                while cursor is not None:
                    level += 1
                    cursor = inputs[cursor]["parent_company_id"]
                return level

            content = [
                {
                    "company_id": inputs[cid]["company_id"],
                    "parent_company_id": inputs[cid]["parent_company_id"],
                    "ownership_bp": inputs[cid]["ownership_bp"],
                    "note": inputs[cid]["note"],
                }
                for cid in sorted(inputs)
            ]
            sha = _fingerprint(content)
            previous = self._active_scope(conn, actor.firm_id, group_id)
            max_version = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM group_consolidation_scopes "
                "WHERE firm_id=? AND group_id=?",
                (actor.firm_id, group_id),
            ).fetchone()["v"]
            version = max_version + 1
            scope_id = uuid4().hex
            now = _now()
            if previous:
                conn.execute(
                    "UPDATE group_consolidation_scopes SET status='superseded' "
                    "WHERE id=? AND firm_id=?",
                    (previous["id"], actor.firm_id),
                )
            conn.execute(
                "INSERT INTO group_consolidation_scopes "
                "(id,firm_id,group_id,version,status,note,content_sha256,supersedes_id,"
                "created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    scope_id,
                    actor.firm_id,
                    group_id,
                    version,
                    "active",
                    note,
                    sha,
                    previous["id"] if previous else None,
                    actor.user_id,
                    now,
                ),
            )
            entity_ids = {}
            ordered = sorted(inputs, key=lambda cid: (depth(cid), cid))
            for company_id in ordered:
                item = inputs[company_id]
                row_id = uuid4().hex
                parent_company = item["parent_company_id"]
                parent_row_id = entity_ids.get(parent_company)
                conn.execute(
                    "INSERT INTO group_consolidation_scope_entities "
                    "(id,firm_id,scope_id,group_id,company_id,parent_company_id,ownership_bp,note,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        row_id,
                        actor.firm_id,
                        scope_id,
                        group_id,
                        company_id,
                        parent_row_id,
                        item["ownership_bp"],
                        item["note"],
                        now,
                    ),
                )
                entity_ids[company_id] = row_id
            self._event(
                conn,
                actor,
                group_id,
                "scope.create",
                scope_id,
                {
                    "scope_id": scope_id,
                    "version": version,
                    "entity_count": len(inputs),
                    "content_sha256": sha,
                    "supersedes_id": previous["id"] if previous else None,
                },
            )
            row = conn.execute(
                "SELECT * FROM group_consolidation_scopes WHERE id=? AND firm_id=?",
                (scope_id, actor.firm_id),
            ).fetchone()
            view = self._scope_view(conn, row)
            view["permissions"] = self._permissions(role)
            return view

    def list_scopes(self, actor, group_id):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            self._group_row(conn, actor, group_id)
            rows = conn.execute(
                "SELECT * FROM group_consolidation_scopes WHERE firm_id=? AND group_id=? "
                "ORDER BY version DESC",
                (actor.firm_id, group_id),
            ).fetchall()
            return {
                "scopes": [self._scope_view(conn, row) for row in rows],
                "permissions": self._permissions(role),
            }

    # ---------------------------------------------------------------- mappings
    def create_mapping(self, actor, payload: MappingCreate):
        with self.db.transaction(write=True, actor=actor) as conn:
            role = self._require_read(conn, actor)
            self.access.require_manager(conn, actor)
            note = (payload.note or "").strip()
            if len(note) > 1000:
                raise AccountingError("备注长度不能超过 1000 个字符", 422)
            normalized = []
            seen = set()
            for line in payload.lines:
                if line.source_standard == payload.target_standard:
                    raise AccountingError("映射源准则与目标准则不能相同", 422)
                sections = STATEMENT_SECTIONS.get(line.source_section)
                if sections is None or line.target_section not in sections:
                    raise AccountingError("映射的来源报表与目标报表分区不匹配", 422)
                source_code = _clean(line.source_code, "源科目编码", 1, 40)
                source_name = _clean(line.source_name, "源科目名称", 1, 120)
                target_code = _clean(line.target_code, "目标科目编码", 1, 40)
                target_name = _clean(line.target_name, "目标科目名称", 1, 120)
                key = (line.source_standard, line.source_section, source_code)
                if key in seen:
                    raise AccountingError(f"映射明细重复：{source_code}", 422)
                seen.add(key)
                normalized.append(
                    {
                        "source_standard": line.source_standard,
                        "source_section": line.source_section,
                        "source_code": source_code,
                        "source_name": source_name,
                        "target_section": line.target_section,
                        "target_code": target_code,
                        "target_name": target_name,
                        "sign_multiplier": line.sign_multiplier,
                    }
                )
            if not normalized:
                raise AccountingError("映射明细不能为空", 422)
            sha = _fingerprint(normalized)
            previous = self._active_mapping(conn, actor.firm_id, payload.target_standard)
            max_version = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM group_consolidation_mapping_versions "
                "WHERE firm_id=? AND target_standard=?",
                (actor.firm_id, payload.target_standard),
            ).fetchone()["v"]
            version = max_version + 1
            mapping_id = uuid4().hex
            now = _now()
            if previous:
                conn.execute(
                    "UPDATE group_consolidation_mapping_versions SET status='superseded' "
                    "WHERE id=? AND firm_id=?",
                    (previous["id"], actor.firm_id),
                )
            conn.execute(
                "INSERT INTO group_consolidation_mapping_versions "
                "(id,firm_id,target_standard,version,status,note,content_sha256,supersedes_id,"
                "created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    mapping_id,
                    actor.firm_id,
                    payload.target_standard,
                    version,
                    "active",
                    note,
                    sha,
                    previous["id"] if previous else None,
                    actor.user_id,
                    now,
                ),
            )
            for line in normalized:
                conn.execute(
                    "INSERT INTO group_consolidation_mapping_lines "
                    "(id,firm_id,mapping_id,source_standard,source_section,source_code,"
                    "source_name,target_section,target_code,target_name,sign_multiplier,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        actor.firm_id,
                        mapping_id,
                        line["source_standard"],
                        line["source_section"],
                        line["source_code"],
                        line["source_name"],
                        line["target_section"],
                        line["target_code"],
                        line["target_name"],
                        line["sign_multiplier"],
                        now,
                    ),
                )
            self._audit(
                conn,
                actor,
                "group_consolidation.mapping.create",
                mapping_id,
                {
                    "target_standard": payload.target_standard,
                    "version": version,
                    "line_count": len(normalized),
                    "content_sha256": sha,
                    "supersedes_id": previous["id"] if previous else None,
                },
            )
            row = conn.execute(
                "SELECT * FROM group_consolidation_mapping_versions WHERE id=? AND firm_id=?",
                (mapping_id, actor.firm_id),
            ).fetchone()
            view = self._mapping_view(conn, row)
            view["permissions"] = self._permissions(role)
            return view

    def list_mappings(self, actor, target_standard=None):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            if target_standard is not None and target_standard not in STANDARDS:
                raise AccountingError("目标准则参数无效", 422)
            if target_standard:
                rows = conn.execute(
                    "SELECT * FROM group_consolidation_mapping_versions WHERE firm_id=? "
                    "AND target_standard=? ORDER BY version DESC",
                    (actor.firm_id, target_standard),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM group_consolidation_mapping_versions WHERE firm_id=? "
                    "ORDER BY target_standard, version DESC",
                    (actor.firm_id,),
                ).fetchall()
            return {
                "mappings": [self._mapping_view(conn, row) for row in rows],
                "permissions": self._permissions(role),
            }

    def get_mapping(self, actor, mapping_id):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            row = conn.execute(
                "SELECT * FROM group_consolidation_mapping_versions WHERE id=? AND firm_id=?",
                (mapping_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("科目映射不存在或无权访问", 404)
            view = self._mapping_view(conn, row)
            view["permissions"] = self._permissions(role)
            return view

    # ------------------------------------------------------------- adjustments
    def _active_scope_companies(self, conn, actor, group):
        scope = self._active_scope(conn, actor.firm_id, group["id"])
        if not scope:
            raise AccountingError("请先设置合并范围（合并范围版本）", 409)
        rows = conn.execute(
            "SELECT company_id FROM group_consolidation_scope_entities "
            "WHERE firm_id=? AND scope_id=?",
            (actor.firm_id, scope["id"]),
        ).fetchall()
        return scope, {row["company_id"] for row in rows}

    def create_adjustment(self, actor, group_id, payload: AdjustmentCreate):
        with self.db.transaction(write=True, actor=actor) as conn:
            role = self._require_prepare(conn, actor)
            group = self._group_row(conn, actor, group_id)
            if group["status"] != "active":
                raise AccountingError("合并主体已归档，不能新增合并调整", 409)
            scope, companies = self._active_scope_companies(conn, actor, group)
            description = _clean(payload.description, "调整说明", 2, 500)
            basis_ref = _clean(payload.basis_ref, "依据编号", 4, 120)
            note = (payload.note or "").strip()
            if len(note) > 1000:
                raise AccountingError("备注长度不能超过 1000 个字符", 422)
            lines = []
            for item in payload.lines:
                sections = STATEMENT_SECTIONS.get(item.statement)
                if sections is None or item.section not in sections:
                    raise AccountingError("调整分录的报表与分区不匹配", 422)
                debit = item.debit_cents
                credit = item.credit_cents
                if not ((debit > 0 and credit == 0) or (credit > 0 and debit == 0)):
                    raise AccountingError("调整分录每行须且仅须借方或贷方之一大于 0", 422)
                line_code = _clean(item.line_code, "调整行编码", 1, 40)
                line_name = _clean(item.line_name, "调整行名称", 1, 120)
                entity_id = (item.entity_company_id or "").strip() or None
                if entity_id is not None and entity_id not in companies:
                    raise AccountingError(f"调整分录归属企业不在合并范围内：{entity_id}", 422)
                lines.append(
                    {
                        "statement": item.statement,
                        "section": item.section,
                        "line_code": line_code,
                        "line_name": line_name,
                        "debit_cents": debit,
                        "credit_cents": credit,
                        "entity_company_id": entity_id,
                    }
                )
            debit_total = sum(line["debit_cents"] for line in lines)
            credit_total = sum(line["credit_cents"] for line in lines)
            if debit_total == 0 or debit_total != credit_total:
                raise AccountingError("调整分录借贷必须相等且大于 0", 422)
            sources = []
            seen_vouchers = set()
            for source in payload.sources:
                company_id = source.company_id.strip()
                voucher_id = source.voucher_id.strip()
                if company_id not in companies:
                    raise AccountingError(f"调整来源企业不在合并范围内：{company_id}", 422)
                if voucher_id in seen_vouchers:
                    raise AccountingError(f"调整来源凭证重复：{voucher_id}", 422)
                seen_vouchers.add(voucher_id)
                voucher = conn.execute(
                    "SELECT id FROM vouchers WHERE id=? AND firm_id=? AND company_id=?",
                    (voucher_id, actor.firm_id, company_id),
                ).fetchone()
                if not voucher:
                    raise AccountingError(f"调整来源凭证不存在或不属于该企业：{voucher_id}", 422)
                source_note = (source.note or "").strip()
                if len(source_note) > 500:
                    raise AccountingError("来源备注长度不能超过 500 个字符", 422)
                sources.append(
                    {
                        "company_id": company_id,
                        "voucher_id": voucher_id,
                        "note": source_note,
                    }
                )
            sources.sort(key=lambda item: (item["company_id"], item["voucher_id"]))
            if payload.kind == "elimination" and not sources:
                raise AccountingError("抵消调整必须引用来源凭证作为依据", 422)
            content = {
                "group_id": group_id,
                "period": payload.period,
                "kind": payload.kind,
                "description": description,
                "basis_type": payload.basis_type,
                "basis_ref": basis_ref,
                "lines": lines,
                "sources": sources,
            }
            sha = _fingerprint(content)
            existing = conn.execute(
                "SELECT * FROM group_consolidation_adjustments WHERE firm_id=? AND group_id=? "
                "AND period=? AND idempotency_key=?",
                (actor.firm_id, group_id, payload.period, payload.idempotency_key),
            ).fetchone()
            if existing:
                if existing["content_sha256"] != sha:
                    raise AccountingError("幂等键已用于不同的调整内容", 409)
                view = self._adjustment_view(conn, existing, role, actor, with_detail=True)
                view["idempotent_replay"] = True
                return view
            adjustment_id = uuid4().hex
            now = _now()
            conn.execute(
                "INSERT INTO group_consolidation_adjustments "
                "(id,firm_id,group_id,period,kind,description,basis_type,basis_ref,status,"
                "state_version,content_sha256,idempotency_key,created_by,created_at,"
                "reviewed_by,reviewed_at,review_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    adjustment_id,
                    actor.firm_id,
                    group_id,
                    payload.period,
                    payload.kind,
                    description,
                    payload.basis_type,
                    basis_ref,
                    "draft",
                    1,
                    sha,
                    payload.idempotency_key,
                    actor.user_id,
                    now,
                    None,
                    None,
                    "",
                ),
            )
            for index, line in enumerate(lines, start=1):
                conn.execute(
                    "INSERT INTO group_consolidation_adjustment_lines "
                    "(id,firm_id,adjustment_id,line_no,statement,section,line_code,line_name,"
                    "debit_cents,credit_cents,entity_company_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        actor.firm_id,
                        adjustment_id,
                        index,
                        line["statement"],
                        line["section"],
                        line["line_code"],
                        line["line_name"],
                        line["debit_cents"],
                        line["credit_cents"],
                        line["entity_company_id"],
                    ),
                )
            for source in sources:
                conn.execute(
                    "INSERT INTO group_consolidation_adjustment_sources "
                    "(id,firm_id,adjustment_id,company_id,voucher_id,note,created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        actor.firm_id,
                        adjustment_id,
                        source["company_id"],
                        source["voucher_id"],
                        source["note"],
                        now,
                    ),
                )
            self._event(
                conn,
                actor,
                group_id,
                "adjustment.create",
                adjustment_id,
                {
                    "adjustment_id": adjustment_id,
                    "period": payload.period,
                    "kind": payload.kind,
                    "scope_id": scope["id"],
                    "debit_total_cents": debit_total,
                    "credit_total_cents": credit_total,
                    "line_count": len(lines),
                    "source_count": len(sources),
                    "content_sha256": sha,
                },
            )
            row = conn.execute(
                "SELECT * FROM group_consolidation_adjustments WHERE id=? AND firm_id=?",
                (adjustment_id, actor.firm_id),
            ).fetchone()
            view = self._adjustment_view(conn, row, role, actor, with_detail=True)
            view["idempotent_replay"] = False
            return view

    def list_adjustments(self, actor, group_id, period=None, status=None):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            self._group_row(conn, actor, group_id)
            params = [actor.firm_id, group_id]
            where = ["firm_id=?", "group_id=?"]
            if period:
                where.append("period=?")
                params.append(_period(period))
            if status:
                if status not in ADJUSTMENT_STATUSES:
                    raise AccountingError("调整状态参数无效", 422)
                where.append("status=?")
                params.append(status)
            rows = conn.execute(
                "SELECT * FROM group_consolidation_adjustments WHERE "
                + " AND ".join(where)
                + " ORDER BY created_at DESC, id",
                tuple(params),
            ).fetchall()
            return {
                "adjustments": [
                    self._adjustment_view(conn, row, role, actor, with_detail=False) for row in rows
                ],
                "permissions": self._permissions(role),
            }

    def get_adjustment(self, actor, adjustment_id):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            row = conn.execute(
                "SELECT * FROM group_consolidation_adjustments WHERE id=? AND firm_id=?",
                (adjustment_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("合并调整不存在或无权访问", 404)
            self._group_row(conn, actor, row["group_id"])
            view = self._adjustment_view(conn, row, role, actor, with_detail=True)
            view["permissions"] = self._permissions(role)
            return view

    def review_adjustment(self, actor, adjustment_id, payload: ReviewRequest):
        with self.db.transaction(write=True, actor=actor) as conn:
            self.access.require_manager(conn, actor)
            role = self.access.firm_role(conn, actor)
            row = conn.execute(
                "SELECT * FROM group_consolidation_adjustments WHERE id=? AND firm_id=?",
                (adjustment_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("合并调整不存在或无权访问", 404)
            group = self._group_row(conn, actor, row["group_id"])
            note = (payload.note or "").strip()
            if len(note) < 2:
                raise AccountingError("复核意见须填写至少 2 个字", 422)
            if row["status"] != "draft":
                raise AccountingError("当前调整状态不能复核", 409)
            if payload.expected_version != row["state_version"]:
                raise AccountingError("调整状态版本已变化，请刷新后重试", 409)
            if row["created_by"] == actor.user_id:
                raise AccountingError("合并调整编制人与复核人必须分离", 403)
            new_status = "approved" if payload.decision == "approve" else "rejected"
            now = _now()
            conn.execute(
                "UPDATE group_consolidation_adjustments SET status=?, state_version=state_version+1, "
                "reviewed_by=?, reviewed_at=?, review_note=? WHERE id=? AND firm_id=?",
                (new_status, actor.user_id, now, note, adjustment_id, actor.firm_id),
            )
            self._event(
                conn,
                actor,
                group["id"],
                "adjustment.review",
                adjustment_id,
                {
                    "adjustment_id": adjustment_id,
                    "decision": payload.decision,
                    "status": new_status,
                    "state_version": row["state_version"] + 1,
                },
            )
            updated = conn.execute(
                "SELECT * FROM group_consolidation_adjustments WHERE id=? AND firm_id=?",
                (adjustment_id, actor.firm_id),
            ).fetchone()
            view = self._adjustment_view(conn, updated, role, actor, with_detail=True)
            view["permissions"] = self._permissions(role)
            return view

    # ---------------------------------------------------------------- workpaper
    def _select_formal_report(self, conn, firm_id, company_id, period, company_name):
        rows = conn.execute(
            "SELECT r.*, b.name AS book_name, b.company_id AS book_company_id, "
            "(SELECT ap.standard_kind FROM accounting_policies ap "
            "WHERE ap.company_id=b.company_id AND ap.status='active' "
            "ORDER BY ap.version DESC LIMIT 1) AS policy_standard_kind "
            "FROM report_runs r JOIN books b ON b.id=r.book_id "
            "WHERE b.firm_id=? AND b.company_id=? AND r.period=? AND r.mode='formal' "
            "AND r.status IN ('reviewed', 'published')",
            (firm_id, company_id, period),
        ).fetchall()
        if not rows:
            raise AccountingError(
                f"子公司缺少已复核或已发布的正式报表：{company_name}（{period}）", 409
            )
        groups = {}
        for row in rows:
            groups.setdefault((row["book_id"], row["template_id"]), []).append(row)
        if len(groups) > 1:
            raise AccountingError(f"子公司正式报表不唯一：{company_name}（{period}）", 409)
        chosen = max(next(iter(groups.values())), key=lambda row: (row["version"], row["created_at"]))
        content = _load(chosen["content_json"])
        if not isinstance(content, dict):
            raise AccountingError(f"正式报表内容无法解析：{company_name}（{period}）", 409)
        if _fingerprint(content) != chosen["content_hash"]:
            raise AccountingError(f"正式报表内容摘要不匹配：{company_name}（{period}）", 409)
        bs = content.get("balance_sheet")
        ps = content.get("profit_statement")
        checks = content.get("checks")
        if not isinstance(bs, dict) or not isinstance(ps, dict) or not isinstance(checks, dict):
            raise AccountingError(f"正式报表内容不完整：{company_name}（{period}）", 409)
        assets = int(bs.get("assets", 0))
        liabilities = int(bs.get("liabilities", 0))
        equity = int(bs.get("equity", 0))
        unclosed = int(bs.get("unclosed_profit", 0))
        revenue = int(ps.get("revenue_cents", 0))
        expense = int(ps.get("expense_cents", 0))
        profit = int(ps.get("profit_cents", 0))
        if assets != liabilities + equity + unclosed:
            raise AccountingError(f"单体报表资产负债表不平衡：{company_name}（{period}）", 409)
        if revenue - expense != profit:
            raise AccountingError(f"单体报表利润表不平衡：{company_name}（{period}）", 409)
        if checks.get("balance_sheet_passed") is not True or checks.get("profit_statement_passed") is not True:
            raise AccountingError(f"单体报表校验未通过：{company_name}（{period}）", 409)
        standard_kind = chosen["standard_kind"] or chosen["policy_standard_kind"]
        if standard_kind not in STANDARDS:
            raise AccountingError(f"无法确定子公司报表准则：{company_name}（{period}）", 409)
        return chosen, content, standard_kind

    def _approved_adjustments(self, conn, firm_id, group_id, period):
        rows = conn.execute(
            "SELECT * FROM group_consolidation_adjustments WHERE firm_id=? AND group_id=? "
            "AND period=? AND status='approved' ORDER BY created_at, id",
            (firm_id, group_id, period),
        ).fetchall()
        adjustments = []
        for row in rows:
            line_rows = conn.execute(
                "SELECT * FROM group_consolidation_adjustment_lines WHERE firm_id=? "
                "AND adjustment_id=? ORDER BY line_no",
                (firm_id, row["id"]),
            ).fetchall()
            source_rows = conn.execute(
                "SELECT * FROM group_consolidation_adjustment_sources WHERE firm_id=? "
                "AND adjustment_id=? ORDER BY company_id, voucher_id",
                (firm_id, row["id"]),
            ).fetchall()
            lines = [
                {
                    "line_no": line["line_no"],
                    "statement": line["statement"],
                    "section": line["section"],
                    "line_code": line["line_code"],
                    "line_name": line["line_name"],
                    "debit_cents": line["debit_cents"],
                    "credit_cents": line["credit_cents"],
                    "entity_company_id": line["entity_company_id"],
                }
                for line in line_rows
            ]
            sources = [
                {
                    "company_id": source["company_id"],
                    "voucher_id": source["voucher_id"],
                    "note": source["note"],
                }
                for source in source_rows
            ]
            content = {
                "group_id": row["group_id"],
                "period": row["period"],
                "kind": row["kind"],
                "description": row["description"],
                "basis_type": row["basis_type"],
                "basis_ref": row["basis_ref"],
                "lines": [
                    {
                        "statement": line["statement"],
                        "section": line["section"],
                        "line_code": line["line_code"],
                        "line_name": line["line_name"],
                        "debit_cents": line["debit_cents"],
                        "credit_cents": line["credit_cents"],
                        "entity_company_id": line["entity_company_id"],
                    }
                    for line in lines
                ],
                "sources": sources,
            }
            if _fingerprint(content) != row["content_sha256"]:
                raise AccountingError(f"调整内容摘要不匹配：{row['id']}", 409)
            adjustments.append(
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "description": row["description"],
                    "basis_type": row["basis_type"],
                    "basis_ref": row["basis_ref"],
                    "content_sha256": row["content_sha256"],
                    "state_version": row["state_version"],
                    "created_by": row["created_by"],
                    "created_at": row["created_at"],
                    "reviewed_by": row["reviewed_by"],
                    "reviewed_at": row["reviewed_at"],
                    "review_note": row["review_note"],
                    "lines": lines,
                    "sources": sources,
                }
            )
        return adjustments

    def _build_workpaper_content(self, conn, actor, group, period):
        scope_row = self._active_scope(conn, actor.firm_id, group["id"])
        if not scope_row:
            raise AccountingError("请先设置合并范围（合并范围版本）", 409)
        scope_view = self._scope_view(conn, scope_row)
        adjustments = self._approved_adjustments(conn, actor.firm_id, group["id"], period)
        entity_inputs = []
        needs_mapping = False
        for meta in scope_view["entities"]:
            report, report_content, standard_kind = self._select_formal_report(
                conn, actor.firm_id, meta["company_id"], period, meta["company_name"]
            )
            if standard_kind != group["target_standard"]:
                needs_mapping = True
            entity_inputs.append((meta, report, report_content, standard_kind))
        mapping_row = None
        mapping_map = {}
        if needs_mapping:
            mapping_row = self._active_mapping(conn, actor.firm_id, group["target_standard"])
            if not mapping_row:
                raise AccountingError(
                    f"缺少目标准则为{STANDARD_LABELS[group['target_standard']]}的科目映射，"
                    "请先登记科目映射",
                    409,
                )
            mapping_rows = conn.execute(
                "SELECT * FROM group_consolidation_mapping_lines WHERE firm_id=? AND mapping_id=?",
                (actor.firm_id, mapping_row["id"]),
            ).fetchall()
            mapping_map = {
                (line["source_standard"], line["source_section"], line["source_code"]): line
                for line in mapping_rows
            }

        mapped_names = {}
        identity_names = {}
        entity_views = []
        for meta, report, report_content, standard_kind in entity_inputs:
            company_name = meta["company_name"]
            bs = report_content["balance_sheet"]
            ps = report_content["profit_statement"]
            bs_items = bs.get("items") or []
            ps_items = ps.get("items") or []
            source = {
                "balance_sheet": {
                    "assets_cents": int(bs["assets"]),
                    "liabilities_cents": int(bs["liabilities"]),
                    "equity_cents": int(bs["equity"]),
                    "unclosed_profit_cents": int(bs["unclosed_profit"]),
                    "items": [
                        {
                            "section": item["section"],
                            "account_id": item.get("account_id"),
                            "code": item["code"],
                            "name": item["name"],
                            "amount_cents": int(item["amount_cents"]),
                        }
                        for item in bs_items
                    ],
                },
                "profit_statement": {
                    "revenue_cents": int(ps["revenue_cents"]),
                    "expense_cents": int(ps["expense_cents"]),
                    "profit_cents": int(ps["profit_cents"]),
                    "items": [
                        {
                            "section": item["section"],
                            "account_id": item.get("account_id"),
                            "code": item["code"],
                            "name": item["name"],
                            "amount_cents": int(item["amount_cents"]),
                        }
                        for item in ps_items
                    ],
                },
            }
            uses_mapping = standard_kind != group["target_standard"]
            missing = []
            balance_buckets = {}
            profit_buckets = {}

            def add_item(buckets, statement, item, source_section):
                if uses_mapping:
                    line = mapping_map.get((standard_kind, source_section, item["code"]))
                    if line is None:
                        missing.append(f"{company_name} {source_section} {item['code']} {item['name']}")
                        return
                    target_section = line["target_section"]
                    target_code = line["target_code"]
                    target_name = line["target_name"]
                    multiplier = int(line["sign_multiplier"])
                else:
                    target_section = item["section"]
                    target_code = item["code"]
                    target_name = item["name"]
                    multiplier = 1
                key = (target_section, target_code)
                bucket = buckets.get(key)
                if bucket is None:
                    bucket = {
                        "section": target_section,
                        "code": target_code,
                        "name": target_name,
                        "amount_cents": 0,
                        "mapped": uses_mapping or target_name != item["name"] or target_code != item["code"],
                        "sources": [],
                    }
                    buckets[key] = bucket
                amount = multiplier * int(item["amount_cents"])
                bucket["amount_cents"] += amount
                bucket["sources"].append(
                    {
                        "source_section": source_section,
                        "source_code": item["code"],
                        "source_name": item["name"],
                        "sign_multiplier": multiplier,
                        "amount_cents": amount,
                    }
                )
                if uses_mapping:
                    mapped_names.setdefault(key, target_name)
                else:
                    identity_names.setdefault(key, item["name"])

            for item in bs_items:
                if item["section"] not in BALANCE_SECTIONS:
                    raise AccountingError(
                        f"正式报表资产负债表分区无效：{company_name}（{period}）", 409
                    )
                add_item(balance_buckets, "balance_sheet", item, "balance_sheet")
            for item in ps_items:
                if item["section"] not in PROFIT_SECTIONS:
                    raise AccountingError(
                        f"正式报表利润表分区无效：{company_name}（{period}）", 409
                    )
                add_item(profit_buckets, "profit_statement", item, "profit_statement")
            if missing:
                raise AccountingError("科目映射不完整：" + "、".join(missing), 409)
            mapped_bs_items = _sort_items(list(balance_buckets.values()))
            mapped_ps_items = _sort_items(list(profit_buckets.values()))
            assets = sum(i["amount_cents"] for i in mapped_bs_items if i["section"] == "asset")
            liabilities = sum(i["amount_cents"] for i in mapped_bs_items if i["section"] == "liability")
            equity = sum(i["amount_cents"] for i in mapped_bs_items if i["section"] == "equity")
            revenue = sum(i["amount_cents"] for i in mapped_ps_items if i["section"] == "income")
            expense = sum(i["amount_cents"] for i in mapped_ps_items if i["section"] == "expense")
            profit = revenue - expense
            if assets != liabilities + equity + profit:
                raise AccountingError(
                    f"科目映射后资产负债表不平衡：{company_name}（{period}）", 409
                )
            entity_views.append(
                {
                    "company_id": meta["company_id"],
                    "company_name": company_name,
                    "parent_company_id": meta["parent_company_id"],
                    "ownership_bp": meta["ownership_bp"],
                    "minority_bp": 10000 - meta["ownership_bp"],
                    "standard_kind": standard_kind,
                    "standard_label": STANDARD_LABELS[standard_kind],
                    "book_id": report["book_id"],
                    "book_name": report["book_name"],
                    "report_id": report["id"],
                    "report_version": report["version"],
                    "report_status": report["status"],
                    "report_template_id": report["template_id"],
                    "report_template_version": report["template_version"],
                    "report_content_hash": report["content_hash"],
                    "report_reviewed_by": report["reviewed_by"],
                    "report_reviewed_at": report["reviewed_at"],
                    "mapped": {
                        "balance_sheet": {
                            "assets_cents": assets,
                            "liabilities_cents": liabilities,
                            "equity_cents": equity,
                            "unclosed_profit_cents": profit,
                            "items": mapped_bs_items,
                        },
                        "profit_statement": {
                            "revenue_cents": revenue,
                            "expense_cents": expense,
                            "profit_cents": profit,
                            "items": mapped_ps_items,
                        },
                    },
                    "source": source,
                }
            )

        consolidated = {}
        for entity in entity_views:
            for statement in ("balance_sheet", "profit_statement"):
                for item in entity["mapped"][statement]["items"]:
                    key = (item["section"], item["code"])
                    entry = consolidated.get(key)
                    if entry is None:
                        entry = {
                            "section": item["section"],
                            "code": item["code"],
                            "name": "",
                            "entity_amount_cents": 0,
                            "adjustment_cents": 0,
                        }
                        consolidated[key] = entry
                    entry["entity_amount_cents"] += item["amount_cents"]

        adjustment_names = {}
        attributed_equity = {}
        attributed_profit = {}
        for adjustment in adjustments:
            for line in adjustment["lines"]:
                if line["statement"] == "balance_sheet":
                    if line["section"] == "asset":
                        delta = line["debit_cents"] - line["credit_cents"]
                    else:
                        delta = line["credit_cents"] - line["debit_cents"]
                    profit_delta = 0
                elif line["section"] == "expense":
                    delta = line["debit_cents"] - line["credit_cents"]
                    profit_delta = line["credit_cents"] - line["debit_cents"]
                else:
                    delta = line["credit_cents"] - line["debit_cents"]
                    profit_delta = delta
                key = (line["section"], line["line_code"])
                entry = consolidated.get(key)
                if entry is None:
                    entry = {
                        "section": line["section"],
                        "code": line["line_code"],
                        "name": line["line_name"],
                        "entity_amount_cents": 0,
                        "adjustment_cents": 0,
                    }
                    consolidated[key] = entry
                adjustment_names.setdefault(key, line["line_name"])
                entry["adjustment_cents"] += delta
                entity_id = line["entity_company_id"]
                if entity_id:
                    if line["statement"] == "balance_sheet" and line["section"] == "equity":
                        attributed_equity[entity_id] = attributed_equity.get(entity_id, 0) + delta
                    if line["statement"] == "profit_statement":
                        attributed_profit[entity_id] = (
                            attributed_profit.get(entity_id, 0) + profit_delta
                        )
        for key, entry in consolidated.items():
            entry["name"] = (
                mapped_names.get(key)
                or identity_names.get(key)
                or adjustment_names.get(key)
                or entry["name"]
                or key[1]
            )
            entry["amount_cents"] = entry["entity_amount_cents"] + entry["adjustment_cents"]
        final_items = _sort_items(list(consolidated.values()))
        bs_final = [item for item in final_items if item["section"] in BALANCE_SECTIONS]
        ps_final = [item for item in final_items if item["section"] in PROFIT_SECTIONS]
        assets_total = sum(item["amount_cents"] for item in bs_final if item["section"] == "asset")
        liabilities_total = sum(
            item["amount_cents"] for item in bs_final if item["section"] == "liability"
        )
        equity_total = sum(item["amount_cents"] for item in bs_final if item["section"] == "equity")
        revenue_total = sum(item["amount_cents"] for item in ps_final if item["section"] == "income")
        expense_total = sum(item["amount_cents"] for item in ps_final if item["section"] == "expense")
        profit_total = revenue_total - expense_total
        unclosed_total = (
            sum(entity["mapped"]["profit_statement"]["profit_cents"] for entity in entity_views)
            + sum(
                line["credit_cents"] - line["debit_cents"]
                for adjustment in adjustments
                for line in adjustment["lines"]
                if line["statement"] == "profit_statement"
            )
        )
        checks = {
            "balance_sheet_balanced": assets_total == liabilities_total + equity_total + unclosed_total,
            "profit_statement_balanced": revenue_total - expense_total == profit_total,
            "unclosed_profit_matches_profit": unclosed_total == profit_total,
            "entities_balanced": True,
        }
        checks["all_passed"] = all(
            value for key, value in checks.items() if key != "all_passed"
        )
        if not checks["all_passed"]:
            raise AccountingError("合并底稿勾稽未通过，不能生成底稿", 409)

        minority_interests = []
        for entity in entity_views:
            company_id = entity["company_id"]
            mapped_profit = entity["mapped"]["profit_statement"]["profit_cents"]
            mapped_equity = entity["mapped"]["balance_sheet"]["equity_cents"]
            equity_adjustment = attributed_equity.get(company_id, 0)
            profit_adjustment = attributed_profit.get(company_id, 0)
            adjusted_profit = mapped_profit + profit_adjustment
            adjusted_net_assets = mapped_equity + mapped_profit + equity_adjustment + profit_adjustment
            minority_bp = entity["minority_bp"]
            minority_interests.append(
                {
                    "company_id": company_id,
                    "company_name": entity["company_name"],
                    "ownership_bp": entity["ownership_bp"],
                    "minority_bp": minority_bp,
                    "mapped_net_assets_cents": mapped_equity + mapped_profit,
                    "mapped_profit_cents": mapped_profit,
                    "equity_adjustment_cents": equity_adjustment,
                    "profit_adjustment_cents": profit_adjustment,
                    "adjusted_net_assets_cents": adjusted_net_assets,
                    "adjusted_profit_cents": adjusted_profit,
                    "minority_net_assets_cents": adjusted_net_assets * minority_bp // 10000,
                    "minority_profit_cents": adjusted_profit * minority_bp // 10000,
                }
            )
        minority_totals = {
            "minority_net_assets_cents": sum(
                item["minority_net_assets_cents"] for item in minority_interests
            ),
            "minority_profit_cents": sum(item["minority_profit_cents"] for item in minority_interests),
        }
        content = {
            "group": {
                "id": group["id"],
                "name": group["name"],
                "target_standard": group["target_standard"],
                "target_standard_label": STANDARD_LABELS[group["target_standard"]],
                "reporting_currency": group["reporting_currency"],
            },
            "period": period,
            "scope": {
                "id": scope_view["id"],
                "version": scope_view["version"],
                "content_sha256": scope_view["content_sha256"],
                "note": scope_view["note"],
                "entities": [
                    {
                        "company_id": entity["company_id"],
                        "company_name": entity["company_name"],
                        "parent_company_id": entity["parent_company_id"],
                        "ownership_bp": entity["ownership_bp"],
                        "note": entity["note"],
                    }
                    for entity in scope_view["entities"]
                ],
            },
            "mapping": (
                {
                    "id": mapping_row["id"],
                    "version": mapping_row["version"],
                    "content_sha256": mapping_row["content_sha256"],
                    "target_standard": mapping_row["target_standard"],
                    "note": mapping_row["note"],
                    "line_count": len(mapping_map),
                }
                if mapping_row
                else None
            ),
            "entities": entity_views,
            "adjustments": adjustments,
            "statements": {
                "balance_sheet": {
                    "assets_cents": assets_total,
                    "liabilities_cents": liabilities_total,
                    "equity_cents": equity_total,
                    "unclosed_profit_cents": unclosed_total,
                    "total_liabilities_equity_cents": liabilities_total + equity_total + unclosed_total,
                    "items": bs_final,
                },
                "profit_statement": {
                    "revenue_cents": revenue_total,
                    "expense_cents": expense_total,
                    "profit_cents": profit_total,
                    "items": ps_final,
                },
            },
            "minority_interests": minority_interests,
            "minority_totals": minority_totals,
            "checks": checks,
            "sources": {
                "reports": [
                    {
                        "company_id": entity["company_id"],
                        "book_id": entity["book_id"],
                        "report_id": entity["report_id"],
                        "report_version": entity["report_version"],
                        "report_status": entity["report_status"],
                        "report_content_hash": entity["report_content_hash"],
                    }
                    for entity in entity_views
                ],
                "vouchers": [
                    {
                        "company_id": source["company_id"],
                        "voucher_id": source["voucher_id"],
                        "adjustment_id": adjustment["id"],
                    }
                    for adjustment in adjustments
                    for source in adjustment["sources"]
                ],
            },
            "notes": {
                "boundary": BOUNDARY_NOTE,
                "source": SOURCE_NOTE,
                "accounting_basis": ACCOUNTING_BASIS_NOTE,
                "minority_basis": MINORITY_BASIS_NOTE,
            },
        }
        return content

    def create_workpaper(self, actor, group_id, payload: WorkpaperCreate):
        with self.db.transaction(write=True, actor=actor) as conn:
            role = self._require_prepare(conn, actor)
            group = self._group_row(conn, actor, group_id)
            if group["status"] != "active":
                raise AccountingError("合并主体已归档，不能生成合并底稿", 409)
            note = (payload.note or "").strip()
            if len(note) > 1000:
                raise AccountingError("备注长度不能超过 1000 个字符", 422)
            content = self._build_workpaper_content(conn, actor, group, payload.period)
            sha = _fingerprint(content)
            existing = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE firm_id=? AND group_id=? "
                "AND period=? AND idempotency_key=?",
                (actor.firm_id, group_id, payload.period, payload.idempotency_key),
            ).fetchone()
            if existing:
                if existing["content_sha256"] != sha:
                    raise AccountingError("幂等键已用于不同的合并底稿内容", 409)
                view = self._workpaper_view(conn, existing, role, actor, with_content=True)
                view["idempotent_replay"] = True
                return view
            max_version = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM group_consolidation_workpapers "
                "WHERE firm_id=? AND group_id=? AND period=?",
                (actor.firm_id, group_id, payload.period),
            ).fetchone()["v"]
            version = max_version + 1
            previous = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE firm_id=? AND group_id=? "
                "AND period=? AND status<>'superseded' ORDER BY version DESC LIMIT 1",
                (actor.firm_id, group_id, payload.period),
            ).fetchone()
            now = _now()
            if previous:
                conn.execute(
                    "UPDATE group_consolidation_workpapers SET status='superseded' "
                    "WHERE id=? AND firm_id=?",
                    (previous["id"], actor.firm_id),
                )
            content_json = _dump(content)
            if len(content_json) > 2000000:
                raise AccountingError("合并底稿内容过大，无法保存", 409)
            scope = content["scope"]
            mapping = content["mapping"]
            workpaper_id = uuid4().hex
            conn.execute(
                "INSERT INTO group_consolidation_workpapers "
                "(id,firm_id,group_id,period,version,status,scope_id,scope_version,scope_sha256,"
                "mapping_id,mapping_version,mapping_sha256,content_json,content_sha256,note,"
                "idempotency_key,created_by,created_at,reviewed_by,reviewed_at,review_note,"
                "supersedes_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    workpaper_id,
                    actor.firm_id,
                    group_id,
                    payload.period,
                    version,
                    "draft",
                    scope["id"],
                    scope["version"],
                    scope["content_sha256"],
                    mapping["id"] if mapping else None,
                    mapping["version"] if mapping else None,
                    mapping["content_sha256"] if mapping else None,
                    content_json,
                    sha,
                    note,
                    payload.idempotency_key,
                    actor.user_id,
                    now,
                    None,
                    None,
                    "",
                    previous["id"] if previous else None,
                ),
            )
            self._event(
                conn,
                actor,
                group_id,
                "workpaper.create",
                workpaper_id,
                {
                    "workpaper_id": workpaper_id,
                    "period": payload.period,
                    "version": version,
                    "content_sha256": sha,
                    "scope_id": scope["id"],
                    "scope_version": scope["version"],
                    "mapping_id": mapping["id"] if mapping else None,
                    "mapping_version": mapping["version"] if mapping else None,
                    "assets_cents": content["statements"]["balance_sheet"]["assets_cents"],
                    "liabilities_cents": content["statements"]["balance_sheet"]["liabilities_cents"],
                    "unclosed_profit_cents": content["statements"]["balance_sheet"][
                        "unclosed_profit_cents"
                    ],
                    "profit_cents": content["statements"]["profit_statement"]["profit_cents"],
                    "minority_net_assets_cents": content["minority_totals"][
                        "minority_net_assets_cents"
                    ],
                    "minority_profit_cents": content["minority_totals"]["minority_profit_cents"],
                    "supersedes_id": previous["id"] if previous else None,
                },
            )
            row = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            view = self._workpaper_view(conn, row, role, actor, with_content=True)
            view["idempotent_replay"] = False
            return view

    def list_workpapers(self, actor, group_id, period=None):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            self._group_row(conn, actor, group_id)
            if period:
                rows = conn.execute(
                    "SELECT * FROM group_consolidation_workpapers WHERE firm_id=? AND group_id=? "
                    "AND period=? ORDER BY period DESC, version DESC",
                    (actor.firm_id, group_id, _period(period)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM group_consolidation_workpapers WHERE firm_id=? AND group_id=? "
                    "ORDER BY period DESC, version DESC",
                    (actor.firm_id, group_id),
                ).fetchall()
            return {
                "workpapers": [
                    self._workpaper_view(conn, row, role, actor, with_content=False) for row in rows
                ],
                "permissions": self._permissions(role),
            }

    def get_workpaper(self, actor, workpaper_id):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            row = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("合并底稿不存在或无权访问", 404)
            self._group_row(conn, actor, row["group_id"])
            view = self._workpaper_view(conn, row, role, actor, with_content=True)
            view["permissions"] = self._permissions(role)
            return view

    def review_workpaper(self, actor, workpaper_id, payload: ReviewRequest):
        with self.db.transaction(write=True, actor=actor) as conn:
            self.access.require_manager(conn, actor)
            role = self.access.firm_role(conn, actor)
            row = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("合并底稿不存在或无权访问", 404)
            self._group_row(conn, actor, row["group_id"])
            note = (payload.note or "").strip()
            if len(note) < 2:
                raise AccountingError("复核意见须填写至少 2 个字", 422)
            if row["status"] != "draft":
                raise AccountingError("当前合并底稿状态不能复核", 409)
            if payload.expected_version != row["version"]:
                raise AccountingError("合并底稿版本已变化，请刷新后重试", 409)
            if row["created_by"] == actor.user_id:
                raise AccountingError("合并底稿编制人与复核人必须分离", 403)
            new_status = "reviewed" if payload.decision == "approve" else "rejected"
            now = _now()
            conn.execute(
                "UPDATE group_consolidation_workpapers SET status=?, reviewed_by=?, reviewed_at=?, "
                "review_note=? WHERE id=? AND firm_id=?",
                (new_status, actor.user_id, now, note, workpaper_id, actor.firm_id),
            )
            self._event(
                conn,
                actor,
                row["group_id"],
                "workpaper.review",
                workpaper_id,
                {
                    "workpaper_id": workpaper_id,
                    "period": row["period"],
                    "version": row["version"],
                    "decision": payload.decision,
                    "status": new_status,
                },
            )
            updated = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            view = self._workpaper_view(conn, updated, role, actor, with_content=True)
            view["permissions"] = self._permissions(role)
            return view

    def list_events(self, actor, group_id, limit=100):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            self._group_row(conn, actor, group_id)
            try:
                bounded = max(1, min(int(limit), 500))
            except (TypeError, ValueError):
                bounded = 100
            rows = conn.execute(
                "SELECT * FROM group_consolidation_events WHERE firm_id=? AND group_id=? "
                "ORDER BY created_at, id LIMIT ?",
                (actor.firm_id, group_id, bounded),
            ).fetchall()
            return {
                "events": [
                    {
                        "id": row["id"],
                        "group_id": row["group_id"],
                        "actor_id": row["actor_id"],
                        "action": row["action"],
                        "object_id": row["object_id"],
                        "details": _load(row["details_json"]) or {},
                        "created_at": row["created_at"],
                    }
                    for row in rows
                ],
                "permissions": self._permissions(role),
            }
