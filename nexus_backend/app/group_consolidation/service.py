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
    PublishRequest,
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
FRESHNESS_CODES = {
    "stale": "WORKPAPER_STALE",
    "legacy": "WORKPAPER_UNFROZEN",
    "superseded": "WORKPAPER_SUPERSEDED",
}
FREEZE_VERSION = 1


class WorkpaperFreshnessError(AccountingError):
    """409 error carrying a machine-readable freshness code for stale workpapers."""

    def __init__(self, detail: str, code: str):
        super().__init__(detail, 409)
        self.code = code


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
            "target_standard_label": STANDARD_LABELS.get(
                row["target_standard"], row["target_standard"]
            ),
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
            "SELECT e.* FROM group_consolidation_scope_entities e "
            "WHERE e.firm_id=? AND e.scope_id=? "
            "ORDER BY e.company_id",
            (scope_row["firm_id"], scope_row["id"]),
        ).fetchall()
        # 不能 JOIN companies：真实 PG 下 companies 受 RLS 约束，无权企业会被
        # 直接过滤掉，导致 entities_restricted 误判为 False。先取全部范围实体，
        # 再按可见名称补名，由 _scope_view_for 统一裁剪。
        names = {}
        for row in rows:
            company = conn.execute(
                "SELECT name FROM companies WHERE id=?", (row["company_id"],)
            ).fetchone()
            names[row["company_id"]] = company["name"] if company is not None else row["company_id"]
        id_to_company = {row["id"]: row["company_id"] for row in rows}
        return [
            {
                "id": row["id"],
                "company_id": row["company_id"],
                "company_name": names[row["company_id"]],
                "parent_company_id": (
                    id_to_company.get(row["parent_company_id"])
                    if row["parent_company_id"]
                    else None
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

    def _company_readable(self, conn, actor, company_id):
        for book_row in conn.execute(
            "SELECT id FROM books WHERE firm_id=? AND company_id=?",
            (actor.firm_id, company_id),
        ).fetchall():
            try:
                self.access.book(conn, actor, book_row["id"], "read")
                return True
            except AccountingError:
                continue
        return False

    def _scope_view_for(self, conn, actor, row):
        view = self._scope_view(conn, row)
        entities = view.get("entities") or []
        readable = [
            item for item in entities if self._company_readable(conn, actor, item.get("company_id"))
        ]
        readable_ids = {item.get("company_id") for item in readable}
        sanitized = []
        for item in readable:
            copy = dict(item)
            if copy.get("parent_company_id") and copy.get("parent_company_id") not in readable_ids:
                copy["parent_company_id"] = None
            sanitized.append(copy)
        view["visible_entity_count"] = len(readable)
        view["entities_restricted"] = len(readable) != len(entities)
        view["entities"] = sanitized
        return view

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
            "target_standard_label": STANDARD_LABELS.get(
                row["target_standard"], row["target_standard"]
            ),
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
                role in FIRM_MANAGERS
                and row["status"] == "draft"
                and row["created_by"] != actor.user_id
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

    def _reversal_for_voucher(self, conn, firm_id, company_id, voucher_id):
        row = conn.execute(
            "SELECT vr.related_voucher_id AS reversal_voucher_id, vr.created_at AS reversal_at, "
            "vr.created_by AS reversal_created_by, v.posted_by AS reversal_posted_by "
            "FROM voucher_relations vr JOIN vouchers v ON v.id=vr.related_voucher_id "
            "WHERE vr.original_voucher_id=? AND vr.kind='reversal' AND v.firm_id=? "
            "AND v.company_id=? ORDER BY vr.created_at DESC, vr.id DESC LIMIT 1",
            (voucher_id, firm_id, company_id),
        ).fetchone()
        if not row:
            return None
        return {
            "voucher_id": voucher_id,
            "company_id": company_id,
            "reversal_voucher_id": row["reversal_voucher_id"],
            "reversal_posted_by": row["reversal_posted_by"],
            "reversal_created_by": row["reversal_created_by"],
            "reversal_at": row["reversal_at"],
        }

    def _ledger_book_digest(self, conn, firm_id, book_id):
        rows = conn.execute(
            "SELECT * FROM vouchers WHERE firm_id=? AND book_id=? "
            "ORDER BY voucher_date, voucher_type, voucher_no, id",
            (firm_id, book_id),
        ).fetchall()
        items = []
        for voucher in rows:
            lines = conn.execute(
                "SELECT line_no, account_id, account_version, code_snapshot, name_snapshot, "
                "debit_cents, credit_cents, aux_json, source_ref FROM voucher_lines "
                "WHERE voucher_id=? ORDER BY line_no",
                (voucher["id"],),
            ).fetchall()
            items.append(
                {
                    "id": voucher["id"],
                    "voucher_type": voucher["voucher_type"],
                    "voucher_no": voucher["voucher_no"],
                    "voucher_date": voucher["voucher_date"],
                    "description": voucher["description"],
                    "source_kind": voucher["source_kind"],
                    "source_id": voucher["source_id"],
                    "source_version": voucher["source_version"],
                    "reversal_of": voucher["reversal_of"],
                    "content_fingerprint": voucher["content_fingerprint"],
                    "posted_by": voucher["posted_by"],
                    "posted_at": voucher["posted_at"],
                    "lines": [
                        {
                            "line_no": line["line_no"],
                            "account_id": line["account_id"],
                            "account_version": line["account_version"],
                            "code_snapshot": line["code_snapshot"],
                            "name_snapshot": line["name_snapshot"],
                            "debit_cents": line["debit_cents"],
                            "credit_cents": line["credit_cents"],
                            "aux_json": line["aux_json"],
                            "source_ref": line["source_ref"],
                        }
                        for line in lines
                    ],
                }
            )
        return _fingerprint(items)

    def _active_firm_companies(self, conn, firm_id):
        rows = conn.execute(
            "SELECT c.id AS company_id, c.name AS company_name FROM firm_clients fc "
            "JOIN companies c ON c.id=fc.company_id "
            "WHERE fc.firm_id=? AND fc.status='active' AND c.status='active' ORDER BY c.id",
            (firm_id,),
        ).fetchall()
        return [
            {"company_id": row["company_id"], "company_name": row["company_name"]} for row in rows
        ]

    def _freshness_context(self, conn, row):
        scope_row = self._active_scope(conn, row["firm_id"], row["group_id"])
        action = {
            "kind": "regenerate_workpaper",
            "method": "POST",
            "path": f"/api/group-consolidation/groups/{row['group_id']}/workpapers",
            "label": "重新生成底稿",
            "steps": [
                "重新生成底稿：按当前合并范围、科目映射、正式报表与已批准调整重新汇总并冻结来源清单",
                "对重新生成的底稿重新执行独立复核",
                "复核通过后按需重新发布",
            ],
        }
        regenerate = {
            "group_id": row["group_id"],
            "period": row["period"],
            "current_scope_version": scope_row["version"] if scope_row else None,
            "request": {"period": row["period"], "note": "重新生成底稿"},
        }
        return scope_row, action, regenerate

    @staticmethod
    def _freshness_result(*, applicable, state, reasons, action, regenerate):
        fresh = bool(applicable and not reasons)
        code = None
        if not fresh:
            if state == "legacy":
                code = FRESHNESS_CODES["legacy"]
            elif state == "superseded":
                code = FRESHNESS_CODES["superseded"]
            else:
                code = FRESHNESS_CODES["stale"]
        return {
            "applicable": applicable,
            "fresh": fresh,
            "state": state,
            "code": code,
            "reasons": reasons,
            "action": action,
            "regenerate": regenerate,
        }

    def _legacy_freshness(self, row, action, regenerate, *, label=None):
        superseded = row["status"] == "superseded"
        default_label = (
            "历史底稿未冻结来源清单（版本升级前生成），不得补造；已由新版本替代，请以最新版本为准"
            if superseded
            else "历史底稿未冻结来源清单（版本升级前生成），不得补造；请重新生成底稿"
        )
        reasons = [
            {
                "code": "legacy_unfrozen" if superseded else "WORKPAPER_UNFROZEN",
                "label": label or default_label,
                "responsible": [],
                "details": {"workpaper_id": row["id"], "version": row["version"]},
            }
        ]
        return self._freshness_result(
            applicable=False,
            state="legacy",
            reasons=reasons,
            action=action,
            regenerate=regenerate,
        )

    def _workpaper_freshness(self, conn, row, accessible_companies=None):
        scope_row, action, regenerate = self._freshness_context(conn, row)
        manifest_raw = row["manifest_json"]
        if manifest_raw is None or row["freeze_version"] is None or row["manifest_sha256"] is None:
            return self._legacy_freshness(row, action, regenerate)
        manifest = _load(manifest_raw)
        if not isinstance(manifest, dict) or _fingerprint(manifest) != row["manifest_sha256"]:
            return self._legacy_freshness(
                row,
                action,
                regenerate,
                label="底稿来源清单缺失或摘要不匹配，不得信任也不得补造；请重新生成底稿",
            )
        if row["status"] == "superseded":
            reasons = [
                {
                    "code": "superseded",
                    "label": "该底稿已被更新版本替代，请以最新版本为准",
                    "responsible": [],
                    "details": {"workpaper_id": row["id"], "version": row["version"]},
                }
            ]
            return self._freshness_result(
                applicable=False,
                state="superseded",
                reasons=reasons,
                action=action,
                regenerate=regenerate,
            )
        reasons = []
        period = manifest.get("period") or row["period"]
        # 1) 合并范围 / 成员 / 持股比例 / 纳入范围
        manifest_scope = manifest.get("scope") or {}
        if scope_row is None:
            reasons.append(
                {
                    "code": "scope_changed",
                    "label": "合并范围已失效（当前无生效合并范围版本）",
                    "responsible": [],
                    "details": {
                        "previous_scope_id": manifest_scope.get("id"),
                        "previous_scope_version": manifest_scope.get("version"),
                        "current_scope_id": None,
                        "current_scope_version": None,
                    },
                }
            )
        elif (
            scope_row["id"] != manifest_scope.get("id")
            or scope_row["version"] != manifest_scope.get("version")
            or scope_row["content_sha256"] != manifest_scope.get("content_sha256")
        ):
            reasons.append(
                {
                    "code": "scope_changed",
                    "label": (
                        f"合并范围已变化（版本 {manifest_scope.get('version')} → {scope_row['version']}）"
                    ),
                    "responsible": (
                        [{"user_id": scope_row["created_by"], "role": "范围版本创建人"}]
                        if scope_row["created_by"]
                        else []
                    ),
                    "details": {
                        "previous_scope_id": manifest_scope.get("id"),
                        "previous_scope_version": manifest_scope.get("version"),
                        "current_scope_id": scope_row["id"],
                        "current_scope_version": scope_row["version"],
                        "previous_scope_sha256": manifest_scope.get("content_sha256"),
                        "current_scope_sha256": scope_row["content_sha256"],
                    },
                }
            )
        # 2) 科目映射
        manifest_mapping = manifest.get("mapping")
        if manifest_mapping:
            target_standard = (manifest.get("group") or {}).get("target_standard")
            current_mapping = (
                self._active_mapping(conn, row["firm_id"], target_standard)
                if target_standard
                else None
            )
            if current_mapping is None:
                reasons.append(
                    {
                        "code": "mapping_changed",
                        "label": "科目映射已失效（当前无生效映射版本）",
                        "responsible": [],
                        "details": {
                            "previous_mapping_id": manifest_mapping.get("id"),
                            "previous_mapping_version": manifest_mapping.get("version"),
                            "current_mapping_id": None,
                            "current_mapping_version": None,
                        },
                    }
                )
            elif (
                current_mapping["id"] != manifest_mapping.get("id")
                or current_mapping["version"] != manifest_mapping.get("version")
                or current_mapping["content_sha256"] != manifest_mapping.get("content_sha256")
            ):
                reasons.append(
                    {
                        "code": "mapping_changed",
                        "label": (
                            f"科目映射已变化（版本 {manifest_mapping.get('version')} → "
                            f"{current_mapping['version']}）"
                        ),
                        "responsible": (
                            [
                                {
                                    "user_id": current_mapping["created_by"],
                                    "role": "映射版本创建人",
                                }
                            ]
                            if current_mapping["created_by"]
                            else []
                        ),
                        "details": {
                            "previous_mapping_id": manifest_mapping.get("id"),
                            "previous_mapping_version": manifest_mapping.get("version"),
                            "current_mapping_id": current_mapping["id"],
                            "current_mapping_version": current_mapping["version"],
                            "previous_mapping_sha256": manifest_mapping.get("content_sha256"),
                            "current_mapping_sha256": current_mapping["content_sha256"],
                        },
                    }
                )
        # 3) 子公司正式报表版本 / 复核
        report_companies = set()
        for entry in manifest.get("reports") or []:
            company_id = entry.get("company_id")
            if accessible_companies is not None and company_id not in accessible_companies:
                continue
            report_companies.add(company_id)
            try:
                report, _report_content, _standard_kind = self._select_formal_report(
                    conn, row["firm_id"], company_id, period, company_id
                )
            except AccountingError as exc:
                reasons.append(
                    {
                        "code": "report_changed",
                        "label": f"子公司正式报表已失效或不唯一：{company_id}",
                        "responsible": [],
                        "details": {
                            "company_id": company_id,
                            "previous_report_id": entry.get("report_id"),
                            "previous_report_version": entry.get("report_version"),
                            "current_report_version": None,
                            "reason": exc.detail,
                        },
                    }
                )
                continue
            if (
                report["id"] != entry.get("report_id")
                or report["version"] != entry.get("report_version")
                or report["content_hash"] != entry.get("report_content_hash")
            ):
                reviewer = report["reviewed_by"] or report["published_by"] or report["created_by"]
                reasons.append(
                    {
                        "code": "report_changed",
                        "label": (
                            f"子公司报表版本已变化：{company_id}"
                            f"（版本 {entry.get('report_version')} → {report['version']}）"
                        ),
                        "responsible": (
                            [{"user_id": reviewer, "role": "报表复核人"}] if reviewer else []
                        ),
                        "details": {
                            "company_id": company_id,
                            "previous_report_id": entry.get("report_id"),
                            "current_report_id": report["id"],
                            "previous_report_version": entry.get("report_version"),
                            "current_report_version": report["version"],
                            "previous_report_content_hash": entry.get("report_content_hash"),
                            "current_report_content_hash": report["content_hash"],
                        },
                    }
                )
        # 4) 抵销 / 调整
        current_adjustments = self._approved_adjustments(
            conn, row["firm_id"], row["group_id"], period
        )
        if scope_row is not None:
            current_included_ids = {
                item["company_id"] for item in self._scope_entities(conn, scope_row)
            }
            current_scope_created_by = scope_row["created_by"]
        else:
            current_included_ids = None
            current_scope_created_by = None
        current_eligible_list, current_excluded_list = self._split_adjustments(
            conn,
            row["firm_id"],
            current_adjustments,
            included_company_ids=current_included_ids,
            scope_created_by=current_scope_created_by,
        )
        current_eligible = {item["id"]: item for item in current_eligible_list}
        current_excluded = {item["id"]: item for item in current_excluded_list}
        manifest_adjustments = {item.get("id"): item for item in manifest.get("adjustments") or []}
        manifest_excluded = {
            item.get("id"): item for item in manifest.get("excluded_adjustments") or []
        }
        if accessible_companies is not None:
            try:
                frozen_content = _load(row["content_json"]) or {}
            except Exception:
                frozen_content = {}
            frozen_allowed_ids = set()
            for bucket in ("adjustments", "excluded_adjustments"):
                for item in frozen_content.get(bucket) or []:
                    try:
                        if self._adjustment_company_ids(item) <= accessible_companies:
                            frozen_allowed_ids.add(item.get("id"))
                    except Exception:
                        continue
            manifest_adjustments = {
                key: value
                for key, value in manifest_adjustments.items()
                if key in frozen_allowed_ids
            }
            manifest_excluded = {
                key: value for key, value in manifest_excluded.items() if key in frozen_allowed_ids
            }
            current_eligible = {
                key: value
                for key, value in current_eligible.items()
                if self._adjustment_company_ids(value) <= accessible_companies
            }
            current_excluded = {
                key: value
                for key, value in current_excluded.items()
                if self._adjustment_company_ids(value) <= accessible_companies
            }
        added = [
            aid
            for aid in current_eligible
            if aid not in manifest_adjustments and aid not in manifest_excluded
        ]
        removed = [
            aid
            for aid in manifest_adjustments
            if aid not in current_eligible and aid not in current_excluded
        ]
        if added or removed:
            responsible = []
            added_details = []
            for aid in added:
                adj = current_eligible[aid]
                added_details.append(
                    {
                        "adjustment_id": aid,
                        "kind": adj["kind"],
                        "description": adj["description"],
                        "content_sha256": adj["content_sha256"],
                        "created_by": adj["created_by"],
                        "reviewed_by": adj["reviewed_by"],
                    }
                )
                if adj["created_by"]:
                    responsible.append({"user_id": adj["created_by"], "role": "调整编制人"})
                if adj["reviewed_by"]:
                    responsible.append({"user_id": adj["reviewed_by"], "role": "调整复核人"})
            removed_details = [
                {
                    "adjustment_id": aid,
                    "kind": (manifest_adjustments.get(aid) or {}).get("kind"),
                    "description": (manifest_adjustments.get(aid) or {}).get("description"),
                    "content_sha256": (manifest_adjustments.get(aid) or {}).get("content_sha256"),
                }
                for aid in removed
            ]
            reasons.append(
                {
                    "code": "adjustment_changed",
                    "label": "已批准合并抵销调整发生变化，原底稿汇总口径已失效",
                    "responsible": responsible,
                    "details": {"added": added_details, "removed": removed_details},
                }
            )
        # 5) 调整来源凭证红冲
        for item in manifest.get("vouchers") or []:
            if (
                accessible_companies is not None
                and item.get("company_id") not in accessible_companies
            ):
                continue
            reversal = self._reversal_for_voucher(
                conn, row["firm_id"], item.get("company_id"), item.get("voucher_id")
            )
            if not reversal:
                continue
            poster = reversal.get("reversal_posted_by") or reversal.get("reversal_created_by")
            reasons.append(
                {
                    "code": "source_voucher_reversed",
                    "label": f"调整来源凭证已红冲：{item.get('voucher_id')}",
                    "responsible": (
                        [{"user_id": poster, "role": "红冲凭证过账人"}] if poster else []
                    ),
                    "details": {
                        "company_id": item.get("company_id"),
                        "voucher_id": item.get("voucher_id"),
                        "adjustment_id": item.get("adjustment_id"),
                        "reversal_voucher_id": reversal["reversal_voucher_id"],
                        "reversal_posted_by": reversal.get("reversal_posted_by"),
                        "reversal_at": reversal.get("reversal_at"),
                    },
                }
            )
        # 6) 合并范围内账簿凭证变化
        for item in manifest.get("ledger_books") or []:
            if (
                accessible_companies is not None
                and item.get("company_id") not in accessible_companies
            ):
                continue
            current_digest = self._ledger_book_digest(conn, row["firm_id"], item.get("book_id"))
            if current_digest == item.get("digest"):
                continue
            latest = conn.execute(
                "SELECT posted_by FROM vouchers WHERE firm_id=? AND book_id=? "
                "ORDER BY posted_at DESC, voucher_date DESC, voucher_no DESC, id DESC LIMIT 1",
                (row["firm_id"], item.get("book_id")),
            ).fetchone()
            reasons.append(
                {
                    "code": "source_voucher_changed",
                    "label": (
                        f"合并范围内账簿凭证已变化："
                        f"{item.get('company_name') or item.get('company_id')}"
                    ),
                    "responsible": (
                        [{"user_id": latest["posted_by"], "role": "凭证过账人"}]
                        if latest and latest["posted_by"]
                        else []
                    ),
                    "details": {
                        "company_id": item.get("company_id"),
                        "book_id": item.get("book_id"),
                        "previous_digest": item.get("digest"),
                        "current_digest": current_digest,
                    },
                }
            )
        state = "fresh" if not reasons else "stale"
        return self._freshness_result(
            applicable=True,
            state=state,
            reasons=reasons,
            action=action,
            regenerate=regenerate,
        )

    def _freshness_error(self, row, freshness, action_label):
        code = freshness.get("code") or FRESHNESS_CODES["stale"]
        labels = "；".join(
            str(item.get("label") or item.get("code")) for item in freshness.get("reasons") or []
        )
        if freshness.get("state") == "legacy":
            detail = (
                f"历史底稿未冻结来源清单，不得补造，不能{action_label}；"
                f"请重新生成底稿后再{action_label}"
            )
        elif freshness.get("state") == "superseded":
            detail = (
                f"该合并底稿已被更新版本替代，不能{action_label}；请以最新版本为准或重新生成底稿"
            )
        else:
            detail = f"合并底稿来源已变化，不能{action_label}；请重新生成底稿：{labels}"
        return WorkpaperFreshnessError(detail, code)

    def _workpaper_content_for_row(self, row):
        content = _load(row["content_json"])
        if not isinstance(content, dict):
            raise AccountingError("合并底稿内容无法解析，请重新生成底稿", 409)
        return content

    def _evidence_readable(self, conn, actor, book_id):
        role = self.access.firm_role(conn, actor)
        if role in FIRM_MANAGERS:
            return True
        try:
            self.access.book(conn, actor, book_id, "read")
        except AccountingError:
            return False
        return True

    @staticmethod
    def _adjustment_company_ids(adjustment):
        companies = set()
        if not isinstance(adjustment, dict):
            return companies
        for source in adjustment.get("sources") or []:
            if isinstance(source, dict) and source.get("company_id"):
                companies.add(source["company_id"])
        for line in adjustment.get("lines") or []:
            if isinstance(line, dict) and line.get("entity_company_id"):
                companies.add(line["entity_company_id"])
        return companies

    def _workpaper_access_profile(self, conn, actor, content):
        """Return readable-company maps for included entities and excluded clients."""
        accessible = {}
        entities = content.get("entities") if isinstance(content, dict) else None
        for entity in entities or []:
            if not isinstance(entity, dict):
                continue
            company_id = entity.get("company_id")
            if not company_id:
                continue
            book_id = entity.get("book_id")
            accessible[company_id] = bool(book_id and self._evidence_readable(conn, actor, book_id))
        excluded_access = {}
        notes = content.get("notes") if isinstance(content, dict) else None
        completeness = notes.get("completeness") if isinstance(notes, dict) else None
        for item in (completeness or {}).get("excluded") or []:
            if not isinstance(item, dict):
                continue
            company_id = item.get("company_id")
            if not company_id or company_id in excluded_access:
                continue
            book_rows = conn.execute(
                "SELECT id FROM books WHERE firm_id=? AND company_id=?",
                (actor.firm_id, company_id),
            ).fetchall()
            excluded_access[company_id] = any(
                self._evidence_readable(conn, actor, book_row["id"]) for book_row in book_rows
            )
        return accessible, excluded_access

    @staticmethod
    def _redacted_completeness(completeness, accessible, excluded_access):
        if not isinstance(completeness, dict):
            return completeness
        result = dict(completeness)
        result["included"] = [
            item
            for item in completeness.get("included") or []
            if isinstance(item, dict) and accessible.get(item.get("company_id"))
        ]
        result["excluded"] = [
            item
            for item in completeness.get("excluded") or []
            if isinstance(item, dict) and excluded_access.get(item.get("company_id"))
        ]
        return result

    def _redact_workpaper_payload(self, conn, actor, content, manifest, freshness, summary):
        accessible, excluded_access = self._workpaper_access_profile(conn, actor, content)
        restricted = [company_id for company_id, ok in accessible.items() if not ok]
        excluded_restricted = [company_id for company_id, ok in excluded_access.items() if not ok]
        if not restricted and not excluded_restricted:
            return content, manifest, freshness, summary, None
        readable = {company_id for company_id, ok in accessible.items() if ok}
        adjustments = content.get("adjustments") or []
        excluded_adjustments = content.get("excluded_adjustments") or []
        allowed_adjustments = [
            item for item in adjustments if self._adjustment_company_ids(item) <= readable
        ]
        allowed_excluded_adjustments = [
            item for item in excluded_adjustments if self._adjustment_company_ids(item) <= readable
        ]
        allowed_adjustment_ids = {
            item.get("id") for item in allowed_adjustments if isinstance(item, dict)
        }
        allowed_excluded_ids = {
            item.get("id") for item in allowed_excluded_adjustments if isinstance(item, dict)
        }
        aggregate_allowed = len(restricted) != 1
        redacted_content = dict(content)
        scope = content.get("scope")
        if isinstance(scope, dict):
            new_scope = dict(scope)
            scope_entities = []
            for item in scope.get("entities") or []:
                if not (isinstance(item, dict) and accessible.get(item.get("company_id"))):
                    continue
                copy = dict(item)
                if copy.get("parent_company_id") and copy.get("parent_company_id") not in readable:
                    copy["parent_company_id"] = None
                scope_entities.append(copy)
            new_scope["entities"] = scope_entities
            redacted_content["scope"] = new_scope
        redacted_content["entities"] = [
            item
            for item in content.get("entities") or []
            if isinstance(item, dict) and accessible.get(item.get("company_id"))
        ]
        redacted_content["adjustments"] = allowed_adjustments
        redacted_content["excluded_adjustments"] = allowed_excluded_adjustments
        redacted_content["minority_interests"] = [
            item
            for item in content.get("minority_interests") or []
            if isinstance(item, dict) and accessible.get(item.get("company_id"))
        ]
        sources = content.get("sources")
        if isinstance(sources, dict):
            new_sources = dict(sources)
            new_sources["reports"] = [
                item
                for item in sources.get("reports") or []
                if isinstance(item, dict) and accessible.get(item.get("company_id"))
            ]
            new_sources["vouchers"] = [
                item
                for item in sources.get("vouchers") or []
                if isinstance(item, dict)
                and accessible.get(item.get("company_id"))
                and (
                    item.get("adjustment_id") is None
                    or item.get("adjustment_id") in allowed_adjustment_ids
                    or item.get("adjustment_id") in allowed_excluded_ids
                )
            ]
            redacted_content["sources"] = new_sources
        notes = content.get("notes")
        if isinstance(notes, dict):
            new_notes = dict(notes)
            if isinstance(notes.get("completeness"), dict):
                new_notes["completeness"] = self._redacted_completeness(
                    notes["completeness"], accessible, excluded_access
                )
            redacted_content["notes"] = new_notes
        redacted_summary = summary
        if not aggregate_allowed:
            hidden_note = {
                "redacted": True,
                "available": False,
                "reason": "存在无权查看的成员企业，汇总数已按权限隐藏，避免反推无权成员金额",
            }
            redacted_content["statements"] = hidden_note
            redacted_content["minority_totals"] = dict(hidden_note)
            redacted_content["checks"] = dict(hidden_note)
            redacted_summary = dict(hidden_note)
        redacted_manifest = manifest
        if isinstance(manifest, dict):
            redacted_manifest = dict(manifest)
            redacted_manifest["reports"] = [
                item
                for item in manifest.get("reports") or []
                if isinstance(item, dict) and accessible.get(item.get("company_id"))
            ]
            redacted_manifest["ledger_books"] = [
                item
                for item in manifest.get("ledger_books") or []
                if isinstance(item, dict) and accessible.get(item.get("company_id"))
            ]
            redacted_manifest["adjustments"] = [
                item
                for item in manifest.get("adjustments") or []
                if isinstance(item, dict) and item.get("id") in allowed_adjustment_ids
            ]
            redacted_manifest["excluded_adjustments"] = [
                item
                for item in manifest.get("excluded_adjustments") or []
                if isinstance(item, dict) and item.get("id") in allowed_excluded_ids
            ]
            redacted_manifest["vouchers"] = [
                item
                for item in manifest.get("vouchers") or []
                if isinstance(item, dict)
                and accessible.get(item.get("company_id"))
                and (
                    item.get("adjustment_id") is None
                    or item.get("adjustment_id") in allowed_adjustment_ids
                    or item.get("adjustment_id") in allowed_excluded_ids
                )
            ]
            if isinstance(manifest.get("completeness"), dict):
                redacted_manifest["completeness"] = self._redacted_completeness(
                    manifest["completeness"], accessible, excluded_access
                )
        redacted_freshness = self._redact_workpaper_freshness(
            freshness,
            accessible,
            allowed_adjustment_ids,
            allowed_excluded_ids,
        )
        notice = (
            "已按当前账号的成员企业账套读取权限裁剪底稿内容与来源清单；"
            "无权查看的成员企业信息不会展示"
        )
        if not aggregate_allowed:
            notice += "；仅剩单一无权成员可反推集团汇总，汇总数已隐藏"
        redaction = {
            "applied": True,
            "readable_entity_count": len(readable),
            "restricted_entity_count": len(restricted),
            "excluded_restricted_count": len(excluded_restricted),
            "aggregate_available": aggregate_allowed,
            "notice": notice,
        }
        return (
            redacted_content,
            redacted_manifest,
            redacted_freshness,
            redacted_summary,
            redaction,
        )

    def _redact_workpaper_freshness(
        self, freshness, accessible, allowed_adjustment_ids, allowed_excluded_ids
    ):
        if not isinstance(freshness, dict):
            return freshness
        reasons = freshness.get("reasons") or []
        redacted_any = False
        new_reasons = []
        allowed_ids = set(allowed_adjustment_ids) | set(allowed_excluded_ids)
        for reason in reasons:
            if not isinstance(reason, dict):
                new_reasons.append(reason)
                continue
            code = reason.get("code")
            details = reason.get("details") or {}
            if code in (
                "legacy_unfrozen",
                "WORKPAPER_UNFROZEN",
                "superseded",
                "scope_changed",
                "mapping_changed",
            ):
                new_reasons.append(reason)
                continue
            if code in ("report_changed", "source_voucher_reversed", "source_voucher_changed"):
                company_id = details.get("company_id")
                if company_id is not None and accessible.get(company_id):
                    new_reasons.append(reason)
                else:
                    redacted_any = True
                    labels = {
                        "report_changed": "部分无权查看的成员企业正式报表来源已变化（已脱敏）",
                        "source_voucher_reversed": "部分无权查看的成员企业来源凭证已红冲（已脱敏）",
                        "source_voucher_changed": "部分无权查看的成员企业来源凭证已变化（已脱敏）",
                    }
                    new_reasons.append(
                        {
                            "code": code,
                            "label": labels[code],
                            "responsible": [],
                            "details": {"redacted": True},
                        }
                    )
                continue
            if code == "adjustment_changed":
                original_added = details.get("added") or []
                original_removed = details.get("removed") or []
                added = [
                    item
                    for item in original_added
                    if isinstance(item, dict) and item.get("adjustment_id") in allowed_ids
                ]
                removed = [
                    item
                    for item in original_removed
                    if isinstance(item, dict) and item.get("adjustment_id") in allowed_ids
                ]
                hidden = len(added) != len(original_added) or len(removed) != len(original_removed)
                if hidden:
                    redacted_any = True
                new_responsible = []
                seen = set()
                for item in added:
                    for key, role_label in (
                        ("created_by", "调整编制人"),
                        ("reviewed_by", "调整复核人"),
                    ):
                        user_id = item.get(key)
                        marker = (user_id, role_label)
                        if user_id and marker not in seen:
                            seen.add(marker)
                            new_responsible.append({"user_id": user_id, "role": role_label})
                new_details = {"added": added, "removed": removed}
                if hidden:
                    new_details["redacted"] = True
                    new_details["hidden_count"] = (
                        len(original_added) - len(added) + len(original_removed) - len(removed)
                    )
                new_reasons.append(
                    {
                        "code": code,
                        "label": (
                            "部分已批准合并抵销调整发生变化，原底稿汇总口径已失效（已按权限裁剪）"
                            if hidden
                            else reason.get("label", "")
                        ),
                        "responsible": new_responsible,
                        "details": new_details,
                    }
                )
                continue
            new_reasons.append(reason)
        if not redacted_any:
            return freshness
        result = dict(freshness)
        result["reasons"] = new_reasons
        result["redacted"] = True
        return result

    def _view_freshness(self, conn, row, accessible_companies):
        """Compute freshness for a redacted view without leaking restricted data."""
        if accessible_companies != set():
            return self._workpaper_freshness(conn, row, accessible_companies)
        return self._workpaper_freshness(conn, row, None)

    def _workpaper_view(self, conn, row, role, actor, with_content=False, redact=False):
        parsed = _load(row["content_json"])
        content = parsed if with_content else None
        summary = self._workpaper_summary(parsed)
        accessible_companies = None
        if redact and isinstance(parsed, dict):
            access_map, _excluded_access = self._workpaper_access_profile(conn, actor, parsed)
            accessible_companies = {
                company_id for company_id, allowed in access_map.items() if allowed
            }
        freshness = self._view_freshness(conn, row, accessible_companies)
        manifest = _load(row["manifest_json"]) if row["manifest_json"] is not None else None
        frozen = bool(
            row["freeze_version"] is not None
            and row["manifest_sha256"] is not None
            and isinstance(manifest, dict)
            and _fingerprint(manifest) == row["manifest_sha256"]
        )
        completeness = None
        if isinstance(parsed, dict):
            notes = parsed.get("notes")
            if isinstance(notes, dict):
                completeness = notes.get("completeness")
        complete = bool(
            frozen and isinstance(completeness, dict) and completeness.get("complete") is True
        )
        if frozen and complete:
            disclaimer = (
                "本底稿覆盖合并范围内全部成员企业，为全集团合并口径（管理口径，不构成法定审计报告）"
            )
            report_label = f"{row['period']} 全集团合并底稿（管理口径）"
        elif frozen:
            disclaimer = (
                "本底稿未覆盖全部成员企业，不代表全集团合并结果"
                "（仅覆盖已纳入合并范围的成员企业；管理口径，不构成法定审计报告）"
            )
            report_label = f"{row['period']} 合并底稿（范围不完整，不代表全集团）"
        else:
            disclaimer = "历史底稿未冻结来源清单，不代表全集团合并结果，不得补造；请重新生成底稿"
            report_label = f"{row['period']} 历史底稿（未冻结来源清单，不代表全集团）"
        redaction = None
        if redact and isinstance(parsed, dict):
            content, manifest, freshness, summary, redaction = self._redact_workpaper_payload(
                conn, actor, parsed, manifest, freshness, summary
            )
        published = bool(row["published_at"] is not None and row["published_by"] is not None)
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
            "frozen": frozen,
            "freeze_version": row["freeze_version"],
            "frozen_at": row["frozen_at"],
            "manifest_sha256": row["manifest_sha256"],
            "freshness": freshness,
            "scope_complete": complete,
            "full_group": complete,
            "disclaimer": disclaimer,
            "report_label": report_label,
            "published": published,
            "published_by": row["published_by"],
            "published_at": row["published_at"],
            "publish_note": row["publish_note"],
            "can_review": (
                role in FIRM_MANAGERS
                and row["status"] == "draft"
                and row["created_by"] != actor.user_id
            ),
        }
        if with_content:
            view["manifest"] = manifest
            view["content"] = content
        if redaction is not None:
            view["redaction"] = redaction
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
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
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
                "active_scope": self._scope_view_for(conn, actor, scope) if scope else None,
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
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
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
                    raise AccountingError(
                        f"企业不存在、未启用或不属于当前事务所：{company_id}", 422
                    )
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
                "scopes": [self._scope_view_for(conn, actor, row) for row in rows],
                "permissions": self._permissions(role),
            }

    # ---------------------------------------------------------------- mappings
    def create_mapping(self, actor, payload: MappingCreate):
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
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
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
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
                if not self._can_read_adjustment(conn, actor, existing, role):
                    raise AccountingError("合并调整不存在或无权访问", 404)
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
            if not self._can_read_adjustment(conn, actor, row, role):
                raise AccountingError("编制调整须有相关账套的明细读取权限", 403)
            view = self._adjustment_view(conn, row, role, actor, with_detail=True)
            view["idempotent_replay"] = False
            return view

    def _can_read_adjustment(self, conn, actor, row, role):
        if role in FIRM_MANAGERS:
            return True
        # All linked sources must be readable, including the exact voucher book.
        sources = conn.execute(
            "SELECT v.book_id FROM group_consolidation_adjustment_sources s "
            "LEFT JOIN vouchers v ON v.id=s.voucher_id AND v.company_id=s.company_id AND v.firm_id=s.firm_id "
            "WHERE s.adjustment_id=? AND s.firm_id=?",
            (row["id"], actor.firm_id),
        ).fetchall()
        if any(
            not item["book_id"] or not self._evidence_readable(conn, actor, item["book_id"])
            for item in sources
        ):
            return False
        entities = conn.execute(
            "SELECT DISTINCT entity_company_id FROM group_consolidation_adjustment_lines "
            "WHERE adjustment_id=? AND firm_id=? AND entity_company_id IS NOT NULL",
            (row["id"], actor.firm_id),
        ).fetchall()
        if not sources and not entities:
            # Unattributed group-wide adjustments require all participating entities.
            scope = self._active_scope(conn, actor.firm_id, row["group_id"])
            if scope is None:
                return False
            entities = [
                {"entity_company_id": e["company_id"]}
                for e in self._scope_view(conn, scope)["entities"]
            ]
            if not entities:
                return False
        for item in entities:
            books = conn.execute(
                "SELECT id FROM books WHERE firm_id=? AND company_id=? AND period=?",
                (actor.firm_id, item["entity_company_id"], row["period"]),
            ).fetchall()
            if not books or not all(self._evidence_readable(conn, actor, b["id"]) for b in books):
                return False
        return True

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
                    self._adjustment_view(conn, row, role, actor, with_detail=False)
                    for row in rows
                    if self._can_read_adjustment(conn, actor, row, role)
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
            if not self._can_read_adjustment(conn, actor, row, role):
                raise AccountingError("合并调整不存在或无权访问", 404)
            view = self._adjustment_view(conn, row, role, actor, with_detail=True)
            view["permissions"] = self._permissions(role)
            return view

    def review_adjustment(self, actor, adjustment_id, payload: ReviewRequest):
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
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
        chosen = max(
            next(iter(groups.values())), key=lambda row: (row["version"], row["created_at"])
        )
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
        if (
            checks.get("balance_sheet_passed") is not True
            or checks.get("profit_statement_passed") is not True
        ):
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

    def _split_adjustments(
        self, conn, firm_id, adjustments, *, included_company_ids=None, scope_created_by=None
    ):
        eligible = []
        excluded = []
        for adjustment in adjustments:
            out_of_scope_companies = []
            if included_company_ids is not None:
                candidates = {source["company_id"] for source in adjustment["sources"]} | {
                    line["entity_company_id"]
                    for line in adjustment["lines"]
                    if line.get("entity_company_id")
                }
                out_of_scope_companies = sorted(
                    company_id
                    for company_id in candidates
                    if company_id not in included_company_ids
                )
            if out_of_scope_companies:
                responsible = []
                if adjustment["created_by"]:
                    responsible.append({"user_id": adjustment["created_by"], "role": "调整编制人"})
                if adjustment["reviewed_by"]:
                    responsible.append({"user_id": adjustment["reviewed_by"], "role": "调整复核人"})
                if scope_created_by:
                    responsible.append({"user_id": scope_created_by, "role": "范围版本创建人"})
                excluded_item = dict(adjustment)
                excluded_item["reason"] = "member_out_of_scope"
                excluded_item["reason_label"] = (
                    "调整涉及已移出合并范围的成员企业，历史调整仅保留留痕，不再纳入本次合并"
                )
                excluded_item["responsible"] = responsible
                excluded_item["out_of_scope_companies"] = out_of_scope_companies
                excluded.append(excluded_item)
                continue
            reversed_sources = []
            for source in adjustment["sources"]:
                reversal = self._reversal_for_voucher(
                    conn, firm_id, source["company_id"], source["voucher_id"]
                )
                if reversal:
                    reversed_sources.append(
                        {
                            "company_id": source["company_id"],
                            "voucher_id": source["voucher_id"],
                            "reversal_voucher_id": reversal["reversal_voucher_id"],
                            "reversal_posted_by": reversal.get("reversal_posted_by"),
                            "reversal_at": reversal.get("reversal_at"),
                        }
                    )
            if not reversed_sources:
                eligible.append(adjustment)
                continue
            responsible = []
            if adjustment["created_by"]:
                responsible.append({"user_id": adjustment["created_by"], "role": "调整编制人"})
            if adjustment["reviewed_by"]:
                responsible.append({"user_id": adjustment["reviewed_by"], "role": "调整复核人"})
            for item in reversed_sources:
                if item.get("reversal_posted_by"):
                    responsible.append(
                        {"user_id": item["reversal_posted_by"], "role": "红冲凭证过账人"}
                    )
            excluded_item = dict(adjustment)
            excluded_item["reason"] = "source_voucher_reversed"
            excluded_item["reason_label"] = "调整来源凭证已红冲，原调整不再作为有效抵销依据"
            excluded_item["responsible"] = responsible
            excluded_item["reversed_sources"] = reversed_sources
            excluded.append(excluded_item)
        return eligible, excluded

    def _completeness(self, conn, firm_id, entities):
        included = [
            {"company_id": entity["company_id"], "company_name": entity["company_name"]}
            for entity in entities
        ]
        included_ids = {item["company_id"] for item in included}
        excluded = [
            item
            for item in self._active_firm_companies(conn, firm_id)
            if item["company_id"] not in included_ids
        ]
        return {
            "complete": len(excluded) == 0,
            "included": included,
            "excluded": excluded,
            "basis": "以事务所当前有效客户（成员企业）为全集；未纳入本合并范围的成员企业需在合并范围中显式说明",
        }

    def _build_workpaper_content(self, conn, actor, group, period):
        scope_row = self._active_scope(conn, actor.firm_id, group["id"])
        if not scope_row:
            raise AccountingError("请先设置合并范围（合并范围版本）", 409)
        scope_view = self._scope_view(conn, scope_row)
        included_company_ids = {meta["company_id"] for meta in scope_view["entities"]}
        adjustments, excluded_adjustments = self._split_adjustments(
            conn,
            actor.firm_id,
            self._approved_adjustments(conn, actor.firm_id, group["id"], period),
            included_company_ids=included_company_ids,
            scope_created_by=scope_row["created_by"],
        )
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
                        missing.append(
                            f"{company_name} {source_section} {item['code']} {item['name']}"
                        )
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
                        "mapped": uses_mapping
                        or target_name != item["name"]
                        or target_code != item["code"],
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
            liabilities = sum(
                i["amount_cents"] for i in mapped_bs_items if i["section"] == "liability"
            )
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
        revenue_total = sum(
            item["amount_cents"] for item in ps_final if item["section"] == "income"
        )
        expense_total = sum(
            item["amount_cents"] for item in ps_final if item["section"] == "expense"
        )
        profit_total = revenue_total - expense_total
        unclosed_total = sum(
            entity["mapped"]["profit_statement"]["profit_cents"] for entity in entity_views
        ) + sum(
            line["credit_cents"] - line["debit_cents"]
            for adjustment in adjustments
            for line in adjustment["lines"]
            if line["statement"] == "profit_statement"
        )
        checks = {
            "balance_sheet_balanced": assets_total
            == liabilities_total + equity_total + unclosed_total,
            "profit_statement_balanced": revenue_total - expense_total == profit_total,
            "unclosed_profit_matches_profit": unclosed_total == profit_total,
            "entities_balanced": True,
        }
        checks["all_passed"] = all(value for key, value in checks.items() if key != "all_passed")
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
            adjusted_net_assets = (
                mapped_equity + mapped_profit + equity_adjustment + profit_adjustment
            )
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
            "minority_profit_cents": sum(
                item["minority_profit_cents"] for item in minority_interests
            ),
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
            "excluded_adjustments": excluded_adjustments,
            "statements": {
                "balance_sheet": {
                    "assets_cents": assets_total,
                    "liabilities_cents": liabilities_total,
                    "equity_cents": equity_total,
                    "unclosed_profit_cents": unclosed_total,
                    "total_liabilities_equity_cents": liabilities_total
                    + equity_total
                    + unclosed_total,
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
                "completeness": self._completeness(conn, actor.firm_id, entity_views),
            },
        }
        return content

    def create_workpaper(self, actor, group_id, payload: WorkpaperCreate):
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
            role = self._require_prepare(conn, actor)
            group = self._group_row(conn, actor, group_id)
            if group["status"] != "active":
                raise AccountingError("合并主体已归档，不能生成合并底稿", 409)
            note = (payload.note or "").strip()
            if len(note) > 1000:
                raise AccountingError("备注长度不能超过 1000 个字符", 422)
            content = self._build_workpaper_content(conn, actor, group, payload.period)
            sha = _fingerprint(content)
            manifest = self._build_workpaper_manifest(conn, actor, group, payload.period, content)
            manifest_json = _dump(manifest)
            manifest_sha = _fingerprint(manifest)
            if len(manifest_json) > 2000000:
                raise AccountingError("合并底稿来源清单过大，无法保存", 409)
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
                "supersedes_id,freeze_version,frozen_at,manifest_json,manifest_sha256,"
                "publish_note,published_by,published_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                    FREEZE_VERSION,
                    now,
                    manifest_json,
                    manifest_sha,
                    "",
                    None,
                    None,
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
                    "liabilities_cents": content["statements"]["balance_sheet"][
                        "liabilities_cents"
                    ],
                    "unclosed_profit_cents": content["statements"]["balance_sheet"][
                        "unclosed_profit_cents"
                    ],
                    "profit_cents": content["statements"]["profit_statement"]["profit_cents"],
                    "minority_net_assets_cents": content["minority_totals"][
                        "minority_net_assets_cents"
                    ],
                    "minority_profit_cents": content["minority_totals"]["minority_profit_cents"],
                    "supersedes_id": previous["id"] if previous else None,
                    "manifest_sha256": manifest_sha,
                    "freeze_version": FREEZE_VERSION,
                },
            )
            row = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            view = self._workpaper_view(conn, row, role, actor, with_content=True)
            view["idempotent_replay"] = False
            return view

    def _build_workpaper_manifest(self, conn, actor, group, period, content):
        scope = content["scope"]
        mapping = content["mapping"]
        reports = []
        ledger_books = []
        for entity in content["entities"]:
            reports.append(
                {
                    "company_id": entity["company_id"],
                    "company_name": entity["company_name"],
                    "book_id": entity["book_id"],
                    "report_id": entity["report_id"],
                    "report_version": entity["report_version"],
                    "report_status": entity["report_status"],
                    "report_content_hash": entity["report_content_hash"],
                    "report_template_id": entity["report_template_id"],
                    "report_template_version": entity["report_template_version"],
                    "report_reviewed_by": entity["report_reviewed_by"],
                    "report_reviewed_at": entity["report_reviewed_at"],
                }
            )
            ledger_books.append(
                {
                    "company_id": entity["company_id"],
                    "company_name": entity["company_name"],
                    "book_id": entity["book_id"],
                    "book_name": entity["book_name"],
                    "digest": self._ledger_book_digest(conn, actor.firm_id, entity["book_id"]),
                }
            )
        adjustments = [
            {
                "id": adjustment["id"],
                "kind": adjustment["kind"],
                "description": adjustment["description"],
                "basis_type": adjustment["basis_type"],
                "basis_ref": adjustment["basis_ref"],
                "content_sha256": adjustment["content_sha256"],
                "created_by": adjustment["created_by"],
                "reviewed_by": adjustment["reviewed_by"],
            }
            for adjustment in content["adjustments"]
        ]
        excluded_adjustments = [
            {
                "id": item["id"],
                "kind": item["kind"],
                "description": item["description"],
                "content_sha256": item["content_sha256"],
                "reason": item.get("reason"),
            }
            for item in content.get("excluded_adjustments") or []
        ]
        vouchers = []
        for adjustment in content["adjustments"]:
            for source in adjustment["sources"]:
                voucher_row = conn.execute(
                    "SELECT content_fingerprint, status FROM vouchers WHERE id=? AND firm_id=? "
                    "AND company_id=?",
                    (source["voucher_id"], actor.firm_id, source["company_id"]),
                ).fetchone()
                vouchers.append(
                    {
                        "company_id": source["company_id"],
                        "voucher_id": source["voucher_id"],
                        "adjustment_id": adjustment["id"],
                        "content_fingerprint": (
                            voucher_row["content_fingerprint"] if voucher_row else None
                        ),
                        "status": voucher_row["status"] if voucher_row else None,
                    }
                )
        return {
            "manifest_version": 1,
            "group": {
                "id": group["id"],
                "name": group["name"],
                "target_standard": group["target_standard"],
                "target_standard_label": STANDARD_LABELS[group["target_standard"]],
                "reporting_currency": group["reporting_currency"],
            },
            "period": period,
            "scope": {
                "id": scope["id"],
                "version": scope["version"],
                "content_sha256": scope["content_sha256"],
            },
            "mapping": (
                {
                    "id": mapping["id"],
                    "version": mapping["version"],
                    "content_sha256": mapping["content_sha256"],
                    "target_standard": mapping["target_standard"],
                }
                if mapping
                else None
            ),
            "reports": reports,
            "adjustments": adjustments,
            "excluded_adjustments": excluded_adjustments,
            "vouchers": vouchers,
            "ledger_books": ledger_books,
            "completeness": content["notes"]["completeness"],
        }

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
                    self._workpaper_view(conn, row, role, actor, with_content=False, redact=True)
                    for row in rows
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
            view = self._workpaper_view(conn, row, role, actor, with_content=True, redact=True)
            view["permissions"] = self._permissions(role)
            return view

    def review_workpaper(self, actor, workpaper_id, payload: ReviewRequest):
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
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
            freshness = self._workpaper_freshness(conn, row)
            if not freshness["applicable"] or not freshness["fresh"]:
                raise self._freshness_error(row, freshness, "复核")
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

    def publish_workpaper(self, actor, workpaper_id, payload: PublishRequest):
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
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
            if len(note) > 1000:
                raise AccountingError("备注长度不能超过 1000 个字符", 422)
            if row["status"] != "reviewed":
                raise AccountingError("合并底稿须完成独立复核后才能发布", 409)
            freshness = self._workpaper_freshness(conn, row)
            if not freshness["applicable"] or not freshness["fresh"]:
                raise self._freshness_error(row, freshness, "发布")
            if payload.expected_version != row["version"]:
                raise AccountingError("合并底稿版本已变化，请刷新后重试", 409)
            if row["published_at"] is not None or row["published_by"] is not None:
                raise AccountingError("合并底稿已发布，不能重复发布", 409)
            now = _now()
            conn.execute(
                "UPDATE group_consolidation_workpapers SET publish_note=?, published_by=?, "
                "published_at=? WHERE id=? AND firm_id=? AND status='reviewed'",
                (note, actor.user_id, now, workpaper_id, actor.firm_id),
            )
            self._event(
                conn,
                actor,
                row["group_id"],
                "workpaper.publish",
                workpaper_id,
                {
                    "workpaper_id": workpaper_id,
                    "period": row["period"],
                    "version": row["version"],
                    "content_sha256": row["content_sha256"],
                    "manifest_sha256": row["manifest_sha256"],
                    "note": note,
                },
            )
            updated = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            view = self._workpaper_view(conn, updated, role, actor, with_content=True)
            view["permissions"] = self._permissions(role)
            return view

    def export_workpaper(self, actor, workpaper_id):
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
            role = self._require_prepare(conn, actor)
            row = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("合并底稿不存在或无权访问", 404)
            self._group_row(conn, actor, row["group_id"])
            parsed = _load(row["content_json"])
            accessible_companies = None
            access_map = {}
            if isinstance(parsed, dict):
                access_map, _excluded_access = self._workpaper_access_profile(conn, actor, parsed)
                accessible_companies = {
                    company_id for company_id, allowed in access_map.items() if allowed
                }
            freshness = self._view_freshness(conn, row, accessible_companies)
            if accessible_companies == set():
                freshness = self._redact_workpaper_freshness(freshness, access_map, set(), set())
            if not freshness["applicable"] or not freshness["fresh"]:
                raise self._freshness_error(row, freshness, "导出")
            if row["published_at"] is None or row["published_by"] is None:
                raise AccountingError("合并底稿尚未发布，不能导出；请先完成复核并发布", 409)
            export_payload = {
                "workpaper_id": row["id"],
                "group_id": row["group_id"],
                "period": row["period"],
                "version": row["version"],
                "content_sha256": row["content_sha256"],
                "manifest_sha256": row["manifest_sha256"],
                "scope_id": row["scope_id"],
                "scope_version": row["scope_version"],
                "mapping_id": row["mapping_id"],
                "mapping_version": row["mapping_version"],
                "published_by": row["published_by"],
                "published_at": row["published_at"],
                "publish_note": row["publish_note"],
            }
            export_sha = _fingerprint(export_payload)
            self._event(
                conn,
                actor,
                row["group_id"],
                "workpaper.export",
                workpaper_id,
                {
                    "workpaper_id": workpaper_id,
                    "version": row["version"],
                    "export_sha256": export_sha,
                    "manifest_sha256": row["manifest_sha256"],
                },
            )
            view = self._workpaper_view(conn, row, role, actor, with_content=True, redact=True)
            view.pop("content", None)
            result = dict(view)
            result.update(export_payload)
            result["export_sha256"] = export_sha
            result["manifest"] = view["manifest"]
            result["permissions"] = self._permissions(role)
            return result

    def get_workpaper_summary(self, actor, workpaper_id):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            row = conn.execute(
                "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
                (workpaper_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("合并底稿不存在或无权访问", 404)
            self._group_row(conn, actor, row["group_id"])
            view = self._workpaper_view(conn, row, role, actor, with_content=False, redact=True)
            result = {
                "id": view["id"],
                "group_id": view["group_id"],
                "period": view["period"],
                "version": view["version"],
                "status": view["status"],
                "summary": view["summary"],
                "freshness": view["freshness"],
                "frozen": view["frozen"],
                "manifest_sha256": view["manifest_sha256"],
                "scope_complete": view["scope_complete"],
                "full_group": view["full_group"],
                "disclaimer": view["disclaimer"],
                "report_label": view["report_label"],
                "published": view["published"],
                "published_by": view["published_by"],
                "published_at": view["published_at"],
                "publish_note": view["publish_note"],
                "reviewed_by": view["reviewed_by"],
                "reviewed_at": view["reviewed_at"],
                "permissions": self._permissions(role),
            }
            if "redaction" in view:
                result["redaction"] = view["redaction"]
            return result

    def _workpaper_accessible_row(self, conn, actor, workpaper_id):
        row = conn.execute(
            "SELECT * FROM group_consolidation_workpapers WHERE id=? AND firm_id=?",
            (workpaper_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("合并底稿不存在或无权访问", 404)
        self._group_row(conn, actor, row["group_id"])
        return row

    def _evidence_entity(self, content, company_id=None, *, report_id=None, voucher_id=None):
        entities = content.get("entities") or []
        if company_id is not None:
            for entity in entities:
                if entity.get("company_id") == company_id:
                    return entity
            raise AccountingError("该成员企业未纳入本合并底稿范围", 404)
        if report_id is not None:
            for entity in entities:
                if entity.get("report_id") == report_id:
                    return entity
            raise AccountingError("该报表不在本合并底稿来源范围内", 404)
        if voucher_id is not None:
            for entity in entities:
                if voucher_id in (entity.get("source_vouchers") or []):
                    return entity
            # 允许通过调整来源凭证关联到成员企业
            for adjustment in content.get("adjustments") or []:
                for source in adjustment.get("sources") or []:
                    if source.get("voucher_id") == voucher_id:
                        for entity in entities:
                            if entity.get("company_id") == source.get("company_id"):
                                return entity
            raise AccountingError("该凭证不在本合并底稿来源范围内", 404)
        raise AccountingError("缺少证据对象标识", 422)

    def get_workpaper_entity(self, actor, workpaper_id, company_id):
        with self.db.transaction(actor=actor) as conn:
            role = self._require_read(conn, actor)
            row = self._workpaper_accessible_row(conn, actor, workpaper_id)
            content = self._workpaper_content_for_row(row)
            entity = self._evidence_entity(content, company_id)
            if not self._evidence_readable(conn, actor, entity["book_id"]):
                raise AccountingError("当前账号无权下钻查看该成员企业明细", 403)
            freshness = self._workpaper_freshness(conn, row)
            return {
                "workpaper_id": row["id"],
                "group_id": row["group_id"],
                "period": row["period"],
                "version": row["version"],
                "company_id": entity["company_id"],
                "company_name": entity["company_name"],
                "parent_company_id": entity["parent_company_id"],
                "ownership_bp": entity["ownership_bp"],
                "minority_bp": entity["minority_bp"],
                "standard_kind": entity["standard_kind"],
                "standard_label": entity["standard_label"],
                "report_id": entity["report_id"],
                "report_version": entity["report_version"],
                "report_status": entity["report_status"],
                "report_content_hash": entity["report_content_hash"],
                "report_reviewed_by": entity["report_reviewed_by"],
                "report_reviewed_at": entity["report_reviewed_at"],
                "mapped": entity["mapped"],
                "source": entity["source"],
                "freshness": freshness,
                "permissions": self._permissions(role),
            }

    def get_workpaper_report_original(self, actor, workpaper_id, report_id):
        with self.db.transaction(actor=actor) as conn:
            self._require_read(conn, actor)
            row = self._workpaper_accessible_row(conn, actor, workpaper_id)
            content = self._workpaper_content_for_row(row)
            entity = self._evidence_entity(content, report_id=report_id)
            if not self._evidence_readable(conn, actor, entity["book_id"]):
                raise AccountingError("当前账号无权下载该成员企业的报表原件", 403)
            report = conn.execute(
                "SELECT * FROM report_runs WHERE id=?",
                (entity["report_id"],),
            ).fetchone()
            if not report:
                raise AccountingError("报表原件不存在", 404)
            report_content = _load(report["content_json"])
            if _fingerprint(report_content) != report["content_hash"]:
                raise AccountingError("报表原件摘要不匹配，不能下载", 409)
            return {
                "workpaper_id": row["id"],
                "report_id": report["id"],
                "company_id": entity["company_id"],
                "company_name": entity["company_name"],
                "book_id": report["book_id"],
                "period": report["period"],
                "template_id": report["template_id"],
                "template_version": report["template_version"],
                "version": report["version"],
                "status": report["status"],
                "content_hash": report["content_hash"],
                "original_sha256": _fingerprint(
                    {
                        "report_id": report["id"],
                        "content_hash": report["content_hash"],
                        "version": report["version"],
                    }
                ),
                "reviewed_by": report["reviewed_by"],
                "reviewed_at": report["reviewed_at"],
                "content": report_content,
            }

    def get_workpaper_voucher_original(self, actor, workpaper_id, voucher_id):
        with self.db.transaction(actor=actor) as conn:
            self._require_read(conn, actor)
            row = self._workpaper_accessible_row(conn, actor, workpaper_id)
            content = self._workpaper_content_for_row(row)
            # 先按底稿来源内容判定凭证所属成员企业及明细权限；真实 PG 下受限
            # 账号因 RLS 无法读到凭证行，若先查库会把越权访问误报为 404。
            entities = content.get("entities") or []
            auth_entity = None
            for entity in entities:
                if voucher_id in (entity.get("source_vouchers") or []):
                    auth_entity = entity
                    break
            if auth_entity is None:
                for adjustment in content.get("adjustments") or []:
                    for source in adjustment.get("sources") or []:
                        if source.get("voucher_id") != voucher_id:
                            continue
                        auth_entity = next(
                            (
                                entity
                                for entity in entities
                                if entity.get("company_id") == source.get("company_id")
                            ),
                            None,
                        )
                        if auth_entity is not None:
                            break
                    if auth_entity is not None:
                        break
            if auth_entity is not None and not self._evidence_readable(
                conn, actor, auth_entity["book_id"]
            ):
                raise AccountingError("当前账号无权下载该成员企业的凭证原件", 403)
            voucher = conn.execute(
                "SELECT * FROM vouchers WHERE id=? AND firm_id=?",
                (voucher_id, actor.firm_id),
            ).fetchone()
            if not voucher:
                if any(
                    not self._evidence_readable(conn, actor, entity["book_id"])
                    for entity in entities
                ):
                    raise AccountingError("当前账号无权下载该成员企业的凭证原件", 403)
                raise AccountingError("凭证原件不存在", 404)
            # 凭证所属公司必须在本底稿合并范围内（按实体或调整来源）
            in_scope = {entity["company_id"] for entity in entities}
            voucher_company = voucher["company_id"]
            if voucher_company not in in_scope:
                raise AccountingError("该凭证不在本合并底稿来源范围内", 404)
            entity = next(item for item in entities if item["company_id"] == voucher_company)
            if not self._evidence_readable(conn, actor, entity["book_id"]):
                raise AccountingError("当前账号无权下载该成员企业的凭证原件", 403)
            lines = conn.execute(
                "SELECT * FROM voucher_lines WHERE voucher_id=? ORDER BY line_no",
                (voucher_id,),
            ).fetchall()
            document = None
            doc_row = None
            if voucher["source_id"]:
                doc_row = conn.execute(
                    "SELECT * FROM accounting_documents WHERE id=? AND firm_id=?",
                    (voucher["source_id"], actor.firm_id),
                ).fetchone()
            if doc_row is None:
                doc_row = conn.execute(
                    "SELECT d.* FROM accounting_document_vouchers l "
                    "JOIN accounting_documents d ON d.id=l.document_id "
                    "WHERE l.voucher_id=? AND l.firm_id=? AND d.firm_id=?",
                    (voucher_id, actor.firm_id, actor.firm_id),
                ).fetchone()
            if doc_row:
                document = {
                    key: doc_row[key]
                    for key in doc_row.keys()
                    if key
                    in (
                        "id",
                        "firm_id",
                        "company_id",
                        "book_id",
                        "status",
                        "version",
                        "document_type",
                        "title",
                        "created_by",
                        "created_at",
                    )
                }
            voucher_view = {
                "id": voucher["id"],
                "firm_id": voucher["firm_id"],
                "company_id": voucher["company_id"],
                "book_id": voucher["book_id"],
                "period": voucher["period"],
                "voucher_type": voucher["voucher_type"],
                "voucher_no": voucher["voucher_no"],
                "voucher_date": voucher["voucher_date"],
                "status": voucher["status"],
                "description": voucher["description"],
                "source_kind": voucher["source_kind"],
                "source_id": voucher["source_id"],
                "reversal_of": voucher["reversal_of"],
                "relation_kind": voucher["relation_kind"],
                "content_fingerprint": voucher["content_fingerprint"],
                "posted_by": voucher["posted_by"],
                "posted_at": voucher["posted_at"],
            }
            line_views = [
                {
                    "line_no": line["line_no"],
                    "account_id": line["account_id"],
                    "account_version": line["account_version"],
                    "code_snapshot": line["code_snapshot"],
                    "name_snapshot": line["name_snapshot"],
                    "debit_cents": line["debit_cents"],
                    "credit_cents": line["credit_cents"],
                    "aux_json": line["aux_json"],
                    "source_ref": line["source_ref"],
                }
                for line in lines
            ]
            original_sha = _fingerprint(
                {
                    "voucher": voucher_view,
                    "lines": line_views,
                }
            )
            return {
                "workpaper_id": row["id"],
                "voucher": voucher_view,
                "lines": line_views,
                "document": document,
                "original_sha256": original_sha,
            }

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
            company_ids = [
                item["company_id"]
                for item in conn.execute(
                    "SELECT DISTINCT e.company_id FROM group_consolidation_scope_entities e "
                    "JOIN group_consolidation_scopes s ON s.id=e.scope_id "
                    "WHERE s.firm_id=? AND s.group_id=?",
                    (actor.firm_id, group_id),
                ).fetchall()
            ]
            readable_companies = {
                company_id
                for company_id in company_ids
                if self._company_readable(conn, actor, company_id)
            }
            restricted_names = {
                row["name"]
                for row in conn.execute(
                    "SELECT c.id, c.name FROM companies c "
                    "JOIN firm_clients fc ON fc.company_id=c.id "
                    "WHERE fc.firm_id=?",
                    (actor.firm_id,),
                ).fetchall()
                if row["id"] in set(company_ids) - readable_companies and row["name"]
            }
            restricted_ids = set(company_ids) - readable_companies

            def redact(value):
                if isinstance(value, dict):
                    if (
                        value.get("company_id")
                        and value.get("company_id") not in readable_companies
                    ):
                        return {"redacted": True}
                    result = {}
                    for key, item in value.items():
                        if key == "company_name":
                            continue
                        result[key] = redact(item)
                    return result
                if isinstance(value, list):
                    return [redact(item) for item in value]
                if isinstance(value, str):
                    for name in restricted_names:
                        if name in value:
                            return "[已按权限隐藏]"
                    if value in restricted_ids:
                        return "[已按权限隐藏]"
                    return value

            return {
                "events": [
                    {
                        "id": row["id"],
                        "group_id": row["group_id"],
                        "actor_id": row["actor_id"],
                        "action": row["action"],
                        "object_id": row["object_id"],
                        "details": redact(_load(row["details_json"]) or {}),
                        "created_at": row["created_at"],
                    }
                    for row in rows
                ],
                "details_redacted": bool(
                    restricted_names or (set(company_ids) - readable_companies)
                ),
                "permissions": self._permissions(role),
            }
