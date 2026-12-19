"""V2-P0-01 versioned customer caliber rules.

A caliber rule records, for one company and subject, which authority source
and unique business key prove a fact, which evidence is required, who prepares
and reviews, what approval boundary applies and which actions are allowed or
forbidden while a period is still pending. Rules are server-side truth: they
are trialed, diffed against the active version, confirmed by another
authorized person and only then activated for an explicit period range.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError

PRESET_SUBJECT = "行业核算模板"
PERIOD_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
FORBIDDEN_KEYS = {"sql", "formula", "script", "command", "eval", "exec"}
EXTERNAL_AUTHORITY_SOURCES = {"tplus_external", "external_tplus"}
CONTENT_FIELDS = (
    "period_from",
    "period_to",
    "authority_source",
    "authority_ref",
    "unique_business_key_json",
    "evidence_required_json",
    "preparer_role",
    "reviewer_role",
    "approval_boundary",
    "pending_allowed_json",
    "pending_forbidden_json",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(value: Any) -> str:
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _json(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return value
    return json.loads(value or "[]")


def _walk(value: Any, path: str = "") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).strip().lower() in FORBIDDEN_KEYS:
                raise AccountingError(f"口径规则不允许可执行配置：{path}{key}", 422)
            _walk(item, f"{path}{key}.")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk(item, f"{path}[{index}].")


class CaliberRuleWrite(BaseModel):
    subject: str = Field(min_length=2, max_length=80)
    period_from: str
    period_to: str
    authority_source: str = Field(min_length=2, max_length=80)
    authority_ref: str = Field(default="", max_length=300)
    unique_business_key: list[str] = Field(min_length=1, max_length=20)
    evidence_required: list[str] = Field(default_factory=list, max_length=20)
    preparer_role: str = Field(min_length=1, max_length=80)
    reviewer_role: str = Field(min_length=1, max_length=80)
    approval_boundary: str = Field(min_length=2, max_length=200)
    pending_allowed: list[str] = Field(default_factory=list, max_length=20)
    pending_forbidden: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("period_from", "period_to")
    @classmethod
    def _valid_period(cls, value: str) -> str:
        if not PERIOD_PATTERN.match(value):
            raise ValueError("期间格式须为 YYYY-MM")
        return value

    @field_validator(
        "unique_business_key",
        "evidence_required",
        "pending_allowed",
        "pending_forbidden",
    )
    @classmethod
    def _clean_list(cls, value: list[str]) -> list[str]:
        cleaned = []
        for item in value:
            text = str(item).strip()
            if not text:
                raise ValueError("列表项不能为空")
            if text not in cleaned:
                cleaned.append(text)
        return cleaned


class CaliberTrialRequest(BaseModel):
    samples: list[dict[str, Any]] = Field(min_length=1, max_length=200)
    baseline: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    note: str = Field(default="", max_length=500)


class CaliberDecision(BaseModel):
    expected_snapshot: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    note: str = Field(default="", max_length=500)


class CaliberBindRequest(BaseModel):
    subject: str = Field(min_length=2, max_length=80)
    period: str | None = None


class CaliberEvaluateRequest(BaseModel):
    subject: str = Field(min_length=2, max_length=80)
    period: str | None = None
    facts: dict[str, Any] = Field(default_factory=dict)


class FscCaliberService:
    def __init__(self, db, access=None):
        self.db = db
        self.access = access or AccessControl()

    # ------------------------------------------------------------- helpers
    def _rule_row(self, conn, actor, rule_id: str) -> dict:
        row = conn.execute("SELECT * FROM fsc_caliber_rules WHERE id=?", (rule_id,)).fetchone()
        if row is None:
            raise AccountingError("口径规则不存在或无权访问", 404)
        self.access.company(conn, actor, row["company_id"])
        return dict(row)

    def _write_rule(self, conn, actor, rule_id: str) -> dict:
        row = conn.execute("SELECT * FROM fsc_caliber_rules WHERE id=?", (rule_id,)).fetchone()
        if row is None:
            raise AccountingError("口径规则不存在或无权访问", 404)
        if row["subject"] == PRESET_SUBJECT:
            self.access.require_manager(conn, actor)
            if row["firm_id"] != actor.firm_id:
                raise AccountingError("无权使用此模板", 404)
            newer = conn.execute(
                "SELECT 1 FROM fsc_caliber_rules WHERE firm_id=? AND company_id=? AND subject=? AND period_from=? AND version>? LIMIT 1",
                (
                    actor.firm_id,
                    row["company_id"],
                    PRESET_SUBJECT,
                    row["period_from"],
                    row["version"],
                ),
            ).fetchone()
            if newer:
                raise AccountingError("存在更新的模板版本，请刷新后再核对", 409)
        self.access.company(conn, actor, row["company_id"], manage=True)
        return dict(row)

    def _rule_scope(self, actor, rule_id: str) -> str:
        """只读预取规则所属企业，供企业级写事务声明写锁范围。"""

        with self.db.transaction(actor=actor) as conn:
            return self._rule_row(conn, actor, rule_id)["company_id"]

    @staticmethod
    def _ensure_company_scope(company_id: str, target: dict, message: str) -> None:
        if target["company_id"] != company_id:
            raise AccountingError(message, 409)

    def _event(self, conn, row, event: str, actor, detail: dict | None = None) -> None:
        conn.execute(
            "INSERT INTO fsc_caliber_events "
            "(id,rule_id,firm_id,company_id,event,actor_id,at,detail_json) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                row["id"],
                row["firm_id"],
                row["company_id"],
                event,
                actor.user_id,
                _now(),
                json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
            ),
        )

    @staticmethod
    def _view(row) -> dict[str, Any]:
        return {
            **{key: row[key] for key in row.keys()},
            "unique_business_key": _json(row["unique_business_key_json"]),
            "evidence_required": _json(row["evidence_required_json"]),
            "pending_allowed": _json(row["pending_allowed_json"]),
            "pending_forbidden": _json(row["pending_forbidden_json"]),
            "trial_result": _json(row["trial_result_json"]) if row["trial_result_json"] else {},
        }

    @staticmethod
    def _content_payload(request: CaliberRuleWrite) -> dict[str, Any]:
        data = request.model_dump()
        return {
            "subject": data["subject"].strip(),
            "period_from": data["period_from"],
            "period_to": data["period_to"],
            "authority_source": data["authority_source"].strip(),
            "authority_ref": data["authority_ref"].strip(),
            "unique_business_key_json": json.dumps(
                data["unique_business_key"], ensure_ascii=False, separators=(",", ":")
            ),
            "evidence_required_json": json.dumps(
                data["evidence_required"], ensure_ascii=False, separators=(",", ":")
            ),
            "preparer_role": data["preparer_role"].strip(),
            "reviewer_role": data["reviewer_role"].strip(),
            "approval_boundary": data["approval_boundary"].strip(),
            "pending_allowed_json": json.dumps(
                data["pending_allowed"], ensure_ascii=False, separators=(",", ":")
            ),
            "pending_forbidden_json": json.dumps(
                data["pending_forbidden"], ensure_ascii=False, separators=(",", ":")
            ),
        }

    def _validate_content(self, content: dict[str, Any]) -> None:
        if content["period_to"] < content["period_from"]:
            raise AccountingError("口径规则有效期末月不能早于起始月", 422)
        if content["preparer_role"] == content["reviewer_role"]:
            raise AccountingError("经办岗与复核岗必须分离，不能由同一岗位兼任", 422)
        overlap = set(_json(content["pending_allowed_json"])) & set(
            _json(content["pending_forbidden_json"])
        )
        if overlap:
            raise AccountingError("同一未决动作不能同时允许和禁止", 422)
        for field in (
            "unique_business_key_json",
            "evidence_required_json",
            "pending_allowed_json",
            "pending_forbidden_json",
        ):
            for item in _json(content[field]):
                if str(item).strip().lower() in FORBIDDEN_KEYS:
                    raise AccountingError(f"规则内容不得包含可执行表达式或脚本字段：{item}", 422)
        if (
            content["authority_source"] in EXTERNAL_AUTHORITY_SOURCES
            and not content["authority_ref"]
        ):
            raise AccountingError("外部 T+ 权威来源必须指定来源引用（如回执或批次口径）", 422)
        _walk(content)

    @staticmethod
    def _diff(before: dict | None, after: dict) -> list[dict[str, Any]]:
        if before is None:
            return [
                {
                    "field": field,
                    "before": None,
                    "after": after[field] if field.endswith("_json") else after[field],
                }
                for field in CONTENT_FIELDS
            ]
        changes = []
        for field in CONTENT_FIELDS:
            old = before[field]
            new = after[field]
            if old != new:
                if field.endswith("_json"):
                    old, new = _json(old), _json(new)
                changes.append({"field": field, "before": old, "after": new})
        return changes

    # --------------------------------------------------------------- create
    def create_draft(self, actor, company_id: str, request: CaliberRuleWrite):
        if request.subject.strip() == PRESET_SUBJECT:
            raise AccountingError("请先从单位管理预览行业模板差异", 409)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            return self.create_in_transaction(conn, actor, company_id, request)

    def create_in_transaction(self, conn, actor, company_id, request):
        content = self._content_payload(request)
        self._validate_content(content)
        self.access.company(conn, actor, company_id, manage=True)
        existing = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM fsc_caliber_rules "
            "WHERE firm_id=? AND company_id=? AND subject=?",
            (actor.firm_id, company_id, content["subject"]),
        ).fetchone()
        version = int(existing["version"]) + 1
        fingerprint = _digest({"company_id": company_id, **content})
        rule_id = f"cal-{uuid4().hex[:16]}"
        stamp = _now()
        conn.execute(
            "INSERT INTO fsc_caliber_rules (id,firm_id,company_id,subject,version,"
            "period_from,period_to,authority_source,authority_ref,unique_business_key_json,"
            "evidence_required_json,preparer_role,reviewer_role,approval_boundary,"
            "pending_allowed_json,pending_forbidden_json,status,fingerprint,"
            "trial_result_json,created_by,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                rule_id,
                actor.firm_id,
                company_id,
                content["subject"],
                version,
                content["period_from"],
                content["period_to"],
                content["authority_source"],
                content["authority_ref"],
                content["unique_business_key_json"],
                content["evidence_required_json"],
                content["preparer_role"],
                content["reviewer_role"],
                content["approval_boundary"],
                content["pending_allowed_json"],
                content["pending_forbidden_json"],
                "draft",
                fingerprint,
                "{}",
                actor.user_id,
                stamp,
            ),
        )
        row = conn.execute("SELECT * FROM fsc_caliber_rules WHERE id=?", (rule_id,)).fetchone()
        self._event(conn, row, "created", actor, {"version": version})
        return self._view(row)

    # ------------------------------------------------------------- lifecycle
    def preview(self, actor, rule_id: str):
        with self.db.transaction(actor=actor) as conn:
            row = self._rule_row(conn, actor, rule_id)
            baseline = conn.execute(
                "SELECT * FROM fsc_caliber_rules WHERE firm_id=? AND company_id=? AND subject=? "
                "AND id<>? AND status='active' ORDER BY version DESC LIMIT 1",
                (row["firm_id"], row["company_id"], row["subject"], rule_id),
            ).fetchone()
            changes = self._diff(dict(baseline) if baseline else None, dict(row))
            overlap = bool(
                baseline
                and baseline["period_from"] <= row["period_to"]
                and baseline["period_to"] >= row["period_from"]
            )
            return {
                "rule": self._view(row),
                "baseline": self._view(baseline) if baseline else None,
                "changes": changes,
                "period_overlap": overlap,
                "writes": False,
                "diff_kind": "与当前生效版本差异预览" if baseline else "首次口径清单预览",
                "note": "预览不写库；须完成试算并经另一授权人确认后才能按有效期启用",
            }

    def trial(self, actor, rule_id: str, request: CaliberTrialRequest):
        company_id = self._rule_scope(actor, rule_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row = self._write_rule(conn, actor, rule_id)
            self._ensure_company_scope(company_id, row, "口径规则所属企业已变化，请刷新后重试")
            if row["status"] not in {"draft", "trialed"}:
                raise AccountingError("只有草稿或已试算口径规则可以试算", 409)
            key_fields = _json(row["unique_business_key_json"])
            required_evidence = _json(row["evidence_required_json"])
            allowed_pending = _json(row["pending_allowed_json"])
            forbidden_pending = _json(row["pending_forbidden_json"])
            results = []
            seen_keys: set[tuple] = set()
            duplicate_count = 0
            for index, sample in enumerate(request.samples):
                issues: list[dict[str, str]] = []
                key = sample.get("business_key")
                if not isinstance(key, dict):
                    key = {}
                missing_key = [field for field in key_fields if not str(key.get(field, "")).strip()]
                if missing_key:
                    issues.append(
                        {
                            "code": "unique_key_missing",
                            "message": "唯一业务键缺失：" + ",".join(missing_key),
                        }
                    )
                key_tuple = tuple(str(key.get(field, "")).strip() for field in key_fields)
                if not missing_key:
                    if key_tuple in seen_keys:
                        duplicate_count += 1
                        issues.append(
                            {
                                "code": "duplicate_business_key",
                                "message": "唯一业务键重复：" + "|".join(key_tuple),
                            }
                        )
                    seen_keys.add(key_tuple)
                source = str(sample.get("authority_source", "")).strip()
                if source != row["authority_source"]:
                    issues.append(
                        {
                            "code": "authority_source_mismatch",
                            "message": f"权威来源 {source or '未填写'} 与口径 {row['authority_source']} 不一致",
                        }
                    )
                evidence = sample.get("evidence")
                if isinstance(evidence, dict):
                    provided = {str(k) for k, v in evidence.items() if v}
                elif isinstance(evidence, list):
                    provided = {str(v) for v in evidence if str(v).strip()}
                else:
                    provided = set()
                missing_evidence = [item for item in required_evidence if item not in provided]
                if missing_evidence:
                    issues.append(
                        {
                            "code": "evidence_missing",
                            "message": "缺少必需证据：" + ",".join(missing_evidence),
                        }
                    )
                preparer = str(sample.get("preparer", "")).strip()
                reviewer = str(sample.get("reviewer", "")).strip()
                if not preparer or not reviewer:
                    issues.append({"code": "role_missing", "message": "经办人或复核人缺失"})
                elif preparer == reviewer:
                    issues.append(
                        {
                            "code": "preparer_reviewer_conflict",
                            "message": "经办人与复核人不能为同一人",
                        }
                    )
                pending_action = str(sample.get("pending_action", "")).strip()
                if pending_action:
                    if pending_action in forbidden_pending:
                        issues.append(
                            {
                                "code": "pending_forbidden",
                                "message": f"未决期间禁止动作：{pending_action}",
                            }
                        )
                    elif pending_action not in allowed_pending:
                        issues.append(
                            {
                                "code": "pending_not_permitted",
                                "message": f"未决期间动作未列入允许清单：{pending_action}",
                            }
                        )
                amount = sample.get("amount_cents")
                if amount is None:
                    issues.append(
                        {
                            "code": "amount_unknown",
                            "message": "金额未知时不得按 0 计入，须补充来源金额",
                        }
                    )
                elif isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
                    issues.append({"code": "amount_invalid", "message": "金额必须为非负整数分"})
                results.append(
                    {
                        "index": index,
                        "business_key": key,
                        "passed": not issues,
                        "issues": issues,
                        "amount_cents": amount
                        if isinstance(amount, int) and not isinstance(amount, bool)
                        else None,
                    }
                )
            passed_count = sum(1 for item in results if item["passed"])
            blockers = len(results) - passed_count
            baseline = conn.execute(
                "SELECT * FROM fsc_caliber_rules WHERE firm_id=? AND company_id=? AND subject=? "
                "AND id<>? AND status='active' ORDER BY version DESC LIMIT 1",
                (row["firm_id"], row["company_id"], row["subject"], rule_id),
            ).fetchone()
            diff = self._diff(dict(baseline) if baseline else None, row)
            trial_result = {
                "sample_count": len(results),
                "passed_count": passed_count,
                "blocked_count": blockers,
                "duplicate_count": duplicate_count,
                "results": results,
                "diff_count": len(diff),
                "diff": diff,
                "baseline_rule_id": baseline["id"] if baseline else None,
                "note": request.note,
            }
            conn.execute(
                "UPDATE fsc_caliber_rules SET status='trialed',trial_result_json=?,"
                "trialed_by=?,trialed_at=? WHERE id=?",
                (
                    json.dumps(trial_result, ensure_ascii=False, sort_keys=True),
                    actor.user_id,
                    _now(),
                    rule_id,
                ),
            )
            self._event(
                conn,
                row,
                "trialed",
                actor,
                {"passed": passed_count, "blocked": blockers, "diff_count": len(diff)},
            )
            updated = conn.execute(
                "SELECT * FROM fsc_caliber_rules WHERE id=?", (rule_id,)
            ).fetchone()
            return {
                "rule": self._view(updated),
                "trial": trial_result,
                "preview": {
                    "changes": diff,
                    "baseline_rule_id": baseline["id"] if baseline else None,
                },
            }

    def _check_preset(self, conn, actor, row, decision):
        if row["subject"] != PRESET_SUBJECT:
            return
        from ..accounting.admin_settings import _preview

        trial = self._view(row)["trial_result"]
        if trial.get("blocked_count") != 0 or not trial.get("passed_count"):
            raise AccountingError("试算仍有异常，不能确认或启用", 409)
        industry = json.loads(row["authority_ref"])["industry"]
        preview = _preview(self.db, conn, actor, row["company_id"], row["period_from"], industry)
        if (
            not decision
            or decision.expected_snapshot != preview["snapshot"]
            or preview["latest"]["settings"] != preview["settings"]
        ):
            raise AccountingError("试算结果或影响范围已变化，请刷新后重新核对", 409)

    def confirm(self, actor, rule_id: str, request: CaliberDecision | None = None):
        company_id = self._rule_scope(actor, rule_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row = self._write_rule(conn, actor, rule_id)
            self._ensure_company_scope(company_id, row, "口径规则所属企业已变化，请刷新后重试")
            if row["status"] != "trialed":
                raise AccountingError("只有已试算的口径规则才能提交另一授权人确认", 409)
            self._check_preset(conn, actor, row, request)
            if actor.user_id in {row["created_by"], row["trialed_by"]}:
                raise AccountingError(
                    "口径规则确认必须由另一名授权人完成，编制人或试算人不得自审", 403
                )
            conn.execute(
                "UPDATE fsc_caliber_rules SET status='confirmed',confirmed_by=?,confirmed_at=? "
                "WHERE id=? AND status='trialed'",
                (actor.user_id, _now(), rule_id),
            )
            self._event(
                conn, row, "confirmed", actor, {"note": (request.note if request else "")[:500]}
            )
            updated = conn.execute(
                "SELECT * FROM fsc_caliber_rules WHERE id=?", (rule_id,)
            ).fetchone()
            return self._view(updated)

    def activate(self, actor, rule_id: str, request: CaliberDecision | None = None):
        company_id = self._rule_scope(actor, rule_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row = self._write_rule(conn, actor, rule_id)
            self._ensure_company_scope(company_id, row, "口径规则所属企业已变化，请刷新后重试")
            if row["status"] != "confirmed":
                raise AccountingError("只有经另一授权人确认的口径规则才能启用", 409)
            self._check_preset(conn, actor, row, request)
            if actor.user_id in {row["created_by"], row["trialed_by"]}:
                raise AccountingError("口径规则启用不能由编制人或试算人完成", 403)
            prior = conn.execute(
                "SELECT * FROM fsc_caliber_rules WHERE firm_id=? AND company_id=? AND subject=? "
                "AND id<>? AND status='active' AND period_from<=? AND period_to>=?",
                (
                    row["firm_id"],
                    row["company_id"],
                    row["subject"],
                    rule_id,
                    row["period_to"],
                    row["period_from"],
                ),
            ).fetchall()
            stamp = _now()
            for old in prior:
                if old["period_from"] < row["period_from"] or old["period_to"] > row["period_to"]:
                    raise AccountingError("新口径仅覆盖旧规则的部分期间，请先核对有效期", 409)
                conn.execute(
                    "UPDATE fsc_caliber_rules SET status='inactive',retired_by=?,retired_at=? "
                    "WHERE id=? AND status='active'",
                    (actor.user_id, stamp, old["id"]),
                )
                self._event(
                    conn,
                    old,
                    "retired",
                    actor,
                    {"retired_by_new_rule": rule_id, "effective_period": row["period_from"]},
                )
            conn.execute(
                "UPDATE fsc_caliber_rules SET status='active',activated_by=?,activated_at=? "
                "WHERE id=? AND status='confirmed'",
                (actor.user_id, stamp, rule_id),
            )
            self._event(
                conn,
                row,
                "activated",
                actor,
                {
                    "period_from": row["period_from"],
                    "period_to": row["period_to"],
                    "retired": [old["id"] for old in prior],
                    "note": (request.note if request else "")[:500],
                },
            )
            retirement = (
                row["subject"] == PRESET_SUBJECT
                and json.loads(row["authority_ref"])["industry"] == "stop"
            )
            if retirement:
                if not prior:
                    raise AccountingError("待停用的模板已发生变化", 409)
                conn.execute(
                    "UPDATE fsc_caliber_rules SET status='inactive',retired_by=?,retired_at=? WHERE id=? AND status='active'",
                    (actor.user_id, stamp, rule_id),
                )
                self._event(conn, row, "deactivated", actor, {"note": "按已批准的停用版本执行"})
            updated = conn.execute(
                "SELECT * FROM fsc_caliber_rules WHERE id=?", (rule_id,)
            ).fetchone()
            return {
                "rule": self._view(updated),
                "retired_rule_ids": [old["id"] for old in prior],
                "effective": not retirement and row["period_from"] <= row["period_to"],
            }

    def deactivate(self, actor, rule_id: str, request: CaliberDecision | None = None):
        company_id = self._rule_scope(actor, rule_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row = self._write_rule(conn, actor, rule_id)
            self._ensure_company_scope(company_id, row, "口径规则所属企业已变化，请刷新后重试")
            if row["status"] != "active":
                raise AccountingError("只有生效中的口径规则才能停用", 409)
            if row["subject"] == PRESET_SUBJECT:
                raise AccountingError("请新建停用版本并由另一人确认", 409)
            conn.execute(
                "UPDATE fsc_caliber_rules SET status='inactive',retired_by=?,retired_at=? "
                "WHERE id=?",
                (actor.user_id, _now(), rule_id),
            )
            self._event(
                conn, row, "deactivated", actor, {"note": (request.note if request else "")[:500]}
            )
            updated = conn.execute(
                "SELECT * FROM fsc_caliber_rules WHERE id=?", (rule_id,)
            ).fetchone()
            return self._view(updated)

    # ----------------------------------------------------------------- queries
    def list(
        self,
        actor,
        company_id: str,
        subject: str | None = None,
        status: str | None = None,
        period: str | None = None,
    ):
        with self.db.transaction(actor=actor) as conn:
            self.access.company(conn, actor, company_id)
            sql = "SELECT * FROM fsc_caliber_rules WHERE firm_id=? AND company_id=?"
            args: list[Any] = [actor.firm_id, company_id]
            if subject:
                sql += " AND subject=?"
                args.append(subject)
            if status:
                sql += " AND status=?"
                args.append(status)
            if period:
                sql += " AND period_from<=? AND period_to>=?"
                args.extend([period, period])
            sql += " ORDER BY subject, version DESC, id"
            rows = conn.execute(sql, args).fetchall()
            return {
                "company_id": company_id,
                "rules": [self._view(row) for row in rows],
                "count": len(rows),
            }

    def get(self, actor, rule_id: str):
        with self.db.transaction(actor=actor) as conn:
            row = self._rule_row(conn, actor, rule_id)
            events = conn.execute(
                "SELECT * FROM fsc_caliber_events WHERE rule_id=? ORDER BY at, id",
                (rule_id,),
            ).fetchall()
            bindings = conn.execute(
                "SELECT COUNT(*) FROM fsc_document_caliber_bindings WHERE rule_id=?",
                (rule_id,),
            ).fetchone()[0]
            return {
                "rule": self._view(row),
                "events": [
                    {
                        **dict(event),
                        "detail": _json(event["detail_json"]),
                    }
                    for event in events
                ],
                "binding_count": int(bindings),
            }

    @staticmethod
    def active_for_period(conn, company_id: str, subject: str, period: str):
        row = conn.execute(
            "SELECT * FROM fsc_caliber_rules WHERE company_id=? AND subject=? "
            "AND status='active' AND period_from<=? AND period_to>=? "
            "ORDER BY version DESC LIMIT 1",
            (company_id, subject, period, period),
        ).fetchone()
        return dict(row) if row else None

    # --------------------------------------------------------------- binding
    def bind_document(self, actor, book_id: str, document_id: str, request: CaliberBindRequest):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            company_id = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            self._ensure_company_scope(company_id, book, "账套所属企业已变化，请刷新后重试")
            document = conn.execute(
                "SELECT id,book_id FROM accounting_documents WHERE id=? AND book_id=?",
                (document_id, book_id),
            ).fetchone()
            if document is None:
                raise AccountingError("单据不存在或不属于当前账套", 404)
            period = book["period"]
            if request.period is not None and request.period != period:
                raise AccountingError("单据绑定期间必须与所属账套一致", 409)
            rule = self.active_for_period(conn, book["company_id"], request.subject, period)
            if rule is None:
                raise AccountingError(
                    f"期间 {period} 事项 {request.subject} 无生效口径规则，单据不得绑定或对外完成",
                    409,
                )
            existing = conn.execute(
                "SELECT * FROM fsc_document_caliber_bindings WHERE document_id=?",
                (document_id,),
            ).fetchone()
            if existing is not None:
                if existing["rule_id"] == rule["id"]:
                    return {
                        "binding": dict(existing),
                        "rule": self._view(rule),
                        "idempotent_replay": True,
                    }
                raise AccountingError("单据已绑定其他历史版本口径规则，历史绑定不可覆盖", 409)
            binding = {
                "document_id": document_id,
                "firm_id": actor.firm_id,
                "company_id": book["company_id"],
                "subject": request.subject,
                "period": period,
                "rule_id": rule["id"],
                "rule_version": int(rule["version"]),
                "rule_fingerprint": rule["fingerprint"],
                "authority_source": rule["authority_source"],
                "bound_by": actor.user_id,
                "bound_at": _now(),
            }
            conn.execute(
                "INSERT INTO fsc_document_caliber_bindings "
                "(document_id,firm_id,company_id,subject,period,rule_id,rule_version,"
                "rule_fingerprint,authority_source,bound_by,bound_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    binding["document_id"],
                    binding["firm_id"],
                    binding["company_id"],
                    binding["subject"],
                    binding["period"],
                    binding["rule_id"],
                    binding["rule_version"],
                    binding["rule_fingerprint"],
                    binding["authority_source"],
                    binding["bound_by"],
                    binding["bound_at"],
                ),
            )
            self._event(
                conn,
                rule,
                "document_bound",
                actor,
                {"document_id": document_id, "period": period},
            )
            return {
                "binding": binding,
                "rule": self._view(rule),
                "idempotent_replay": False,
            }

    def binding(self, actor, book_id: str, document_id: str):
        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, book_id, "read")
            document = conn.execute(
                "SELECT id FROM accounting_documents WHERE id=? AND book_id=?",
                (document_id, book_id),
            ).fetchone()
            if document is None:
                raise AccountingError("单据不存在或不属于当前账套", 404)
            row = conn.execute(
                "SELECT * FROM fsc_document_caliber_bindings WHERE document_id=?",
                (document_id,),
            ).fetchone()
            if row is None:
                raise AccountingError("单据尚未绑定期望口径规则", 404)
            return dict(row)

    # -------------------------------------------------------------- evaluate
    def evaluate(self, actor, company_id: str, request: CaliberEvaluateRequest):
        with self.db.transaction(actor=actor) as conn:
            self.access.company(conn, actor, company_id)
            period = request.period or _now()[:7]
            rule = self.active_for_period(conn, company_id, request.subject, period)
            if rule is None:
                return {
                    "allowed": False,
                    "blocked": True,
                    "code": "no_active_rule",
                    "reason": "无生效口径规则，未知值不得默认为 0，也不得对外标记已完成",
                    "company_id": company_id,
                    "subject": request.subject,
                    "period": period,
                    "amount_cents": None,
                    "rule_id": None,
                    "rule_version": None,
                    "authority_source": "",
                    "issues": [
                        {
                            "code": "no_active_rule",
                            "message": "无生效口径规则，未知值不得默认为 0",
                        }
                    ],
                    "source": "fsc_caliber_rules",
                    "updated_at": None,
                }
            facts = request.facts
            issues: list[dict[str, str]] = []
            key = facts.get("business_key")
            if not isinstance(key, dict):
                key = {}
            for field in _json(rule["unique_business_key_json"]):
                if not str(key.get(field, "")).strip():
                    issues.append(
                        {
                            "code": "unique_key_missing",
                            "message": f"唯一业务键缺少 {field}",
                        }
                    )
            source = str(facts.get("authority_source", "")).strip()
            if source != rule["authority_source"]:
                issues.append(
                    {
                        "code": "authority_source_mismatch",
                        "message": f"权威来源 {source or '未填写'} 与口径 {rule['authority_source']} 不一致",
                    }
                )
            evidence = facts.get("evidence")
            if isinstance(evidence, dict):
                provided = {str(k) for k, v in evidence.items() if v}
            elif isinstance(evidence, list):
                provided = {str(v) for v in evidence if str(v).strip()}
            else:
                provided = set()
            for item in _json(rule["evidence_required_json"]):
                if item not in provided:
                    issues.append({"code": "evidence_missing", "message": f"缺少必需证据：{item}"})
            preparer = str(facts.get("preparer", "")).strip()
            reviewer = str(facts.get("reviewer", "")).strip()
            if not preparer or not reviewer:
                issues.append({"code": "role_missing", "message": "经办人或复核人缺失"})
            elif preparer == reviewer:
                issues.append(
                    {
                        "code": "preparer_reviewer_conflict",
                        "message": "经办人与复核人不能为同一人",
                    }
                )
            pending_action = str(facts.get("pending_action", "")).strip()
            if pending_action:
                if pending_action in _json(rule["pending_forbidden_json"]):
                    issues.append(
                        {
                            "code": "pending_forbidden",
                            "message": f"未决期间禁止动作：{pending_action}",
                        }
                    )
                elif pending_action not in _json(rule["pending_allowed_json"]):
                    issues.append(
                        {
                            "code": "pending_not_permitted",
                            "message": f"未决期间动作未列入允许清单：{pending_action}",
                        }
                    )
            amount = facts.get("amount_cents")
            if amount is None:
                issues.append(
                    {
                        "code": "amount_unknown",
                        "message": "金额未知时不得按 0 计入，须补充来源金额",
                    }
                )
                amount_value = None
            elif isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
                issues.append({"code": "amount_invalid", "message": "金额必须为非负整数分"})
                amount_value = None
            else:
                amount_value = amount
            return {
                "allowed": not issues,
                "blocked": bool(issues),
                "code": "ok" if not issues else issues[0]["code"],
                "reason": "" if not issues else "；".join(item["message"] for item in issues),
                "company_id": company_id,
                "subject": request.subject,
                "period": period,
                "amount_cents": amount_value,
                "rule_id": rule["id"],
                "rule_version": int(rule["version"]),
                "authority_source": rule["authority_source"],
                "authority_ref": rule["authority_ref"],
                "preparer_role": rule["preparer_role"],
                "reviewer_role": rule["reviewer_role"],
                "approval_boundary": rule["approval_boundary"],
                "issues": issues,
                "source": "fsc_caliber_rules",
                "updated_at": rule["activated_at"] or rule["confirmed_at"] or rule["created_at"],
            }

    def evaluate_book(self, actor, book_id: str, request: CaliberEvaluateRequest):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]
            period = request.period or book["period"]
        return self.evaluate(
            actor,
            company_id,
            request.model_copy(update={"period": period}),
        )
