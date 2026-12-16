"""F3 agent evaluation, sampling QA, operations dashboard and audit replay.

Everything in this service is deterministic and fact-based:

- evaluation runs recompute the labeled synthetic baseline decision rules
  (``app.agent.baseline``) over versioned evaluation sets and store the full
  result (confusion matrix, metrics, per-task breakdown, thresholds, checks);
- quality batches redact sensitive fields before storing sample snapshots and
  require an independent reviewer (review permission + not the finding creator);
- quality reports are derived only from agent fact tables (runs, findings,
  reviews, actions, batches, samples, latest evaluation run);
- operations dashboard recomputes success/failure/takeover/cost budget facts;
- audit replay returns a read-only reconstruction of a run (steps, findings,
  reviews, actions, receipts, events, audit trail) with sensitive fields
  redacted.

No model is called, no metrics are fabricated, no customer data is accepted,
and evaluation results never grant permissions or change model governance.
"""

from __future__ import annotations

import hashlib
import json
import uuid

from pydantic import ValidationError

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.queries import page_bounds
from ..accounting.service import now
from ..agent.baseline import confusion_metrics, evaluate_case
from ..agent.models import TASK_TYPES
from .models import (
    EVAL_SOURCES,
    GATE_LABELS,
    GRADE_LABELS,
    PERIOD_TEXT,
    EvalCase,
    EvalRunCreate,
    EvalSetCreate,
    EvalVersionCreate,
    QualityBatchCreate,
    QualityReportCreate,
    SampleReviewRequest,
)
from .redaction import (
    REDACTION_POLICY,
    find_pii_kinds,
    redact_data,
)

EVAL_DEFAULT_THRESHOLDS = {
    "min_accuracy": 0.9,
    "min_recall": 0.9,
    "max_false_block_rate": 0.1,
    "max_false_accept_rate": 0.05,
}
QUALITY_DEFAULT_THRESHOLDS = {
    "min_quality_pass_rate": 0.9,
    "max_low_quality_rate": 0.1,
    "min_synthetic_accuracy": 0.9,
    "min_synthetic_recall": 0.9,
}

EVAL_DEFINITIONS = {
    "positive": "标注正例：确定性规则预期自动通过（自动建议/精确匹配/有据可答/无差异）",
    "negative": "标注反例：确定性规则预期转人工（低置信、异常差异、阻断、拒答、无唯一匹配）",
    "auto": "自动通过/自动建议/精确匹配/有据可答/无差异",
    "manual": "转人工/拒答/拦截",
    "tp": "预期 auto 且规则判定 auto（TP）",
    "fp": "预期 manual 但规则判定 auto（FP，漏拦截）",
    "fn": "预期 auto 但规则判定 manual（FN，误拦截）",
    "tn": "预期 manual 且规则判定 manual（TN）",
    "accuracy": "(TP+TN) ÷ 样本总数；分母为 0 返回 null",
    "recall": "TP ÷ (TP+FN)，合法正例未被转人工/拒答的比例；分母为 0 返回 null",
    "false_block_rate": "FN ÷ (TP+FN)，合法正例被规则错误转人工/拒答的比例（误拦截率，等于 1-recall；不同于事实表人工复核率 manual_review_rate）；分母为 0 返回 null",
    "false_accept_rate": "FP ÷ (FP+TN)，应拦截反例被规则错误自动通过的比例；分母为 0 返回 null",
    "precision": "TP ÷ (TP+FP)；分母为 0 返回 null",
    "threshold_check": {
        "passed": "全部指标满足门槛",
        "failed": "存在指标未达到门槛（低质量被拦截：不得自动放权或扩张 L3）",
        "insufficient_data": "存在分母为 0 的指标，样本不足无法判定，同样不得自动放权",
    },
    "governance": "评测结果仅供参考：不自动授予权限、不自动调整模型治理或 L3 白名单；是否调整由人工评审决定",
    "model": "全部由确定性规则重算，不调用模型，不使用真实客户数据，可重复",
}

QUALITY_DEFINITIONS = {
    "runs.success_rate": "completed ÷ (completed+degraded+failed+taken_over)；分母为 0 返回 null",
    "runs.degraded_rate": "degraded ÷ 终态运行数；分母为 0 返回 null",
    "runs.failure_rate": "failed ÷ 终态运行数；分母为 0 返回 null",
    "runs.takeover_rate": "taken_over ÷ 终态运行数；分母为 0 返回 null",
    "reviews.accuracy": "(acknowledged+corrected) ÷ 已复核发现总数；分母为 0 返回 null",
    "reviews.correction_rate": "corrected ÷ 已复核发现总数；分母为 0 返回 null",
    "reviews.rejection_rate": "rejected ÷ 已复核发现总数；分母为 0 返回 null",
    "actions.confirmation_success_rate": "confirmed ÷ (confirmed+confirm_failed)；分母为 0 返回 null",
    "quality.quality_pass_rate": "grade=good ÷ 已评级样本数；分母为 0 返回 null",
    "quality.low_quality_rate": "(needs_correction+bad) ÷ 已评级样本数；分母为 0 返回 null",
    "quality.grade": "质检评级：good=良好，needs_correction=需修正，bad=不合格；由独立复核人（review 权限且非发现创建人）人工给出",
    "synthetic_eval": "取本期最近一次评测运行（agent_eval_runs），指标来自标注合成用例的确定性重算",
    "cost": "来自 ModelGateway 预算/用量事实（默认 deterministic_only，模型调用被拒绝，cost 为 0）",
    "governance": "报告只读输出；gate_status=failed/insufficient_data 时拦截自动放权/L3 扩张，调整需人工评审，不自动改变模型治理",
    "period": "按 UTC 创建时间（agent_* 事实表 created_at 前缀）与质检批次 period 归属；不使用真实客户数据，所有样本先脱敏后存储",
    "null_when_zero_denominator": "任一比率分母为 0 时 value=null，不冒充 0%",
}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _ratio(numerator, denominator):
    return {
        "value": round(numerator / denominator, 4) if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
        "null_when_zero_denominator": True,
    }


def _threshold_view(thresholds, defaults, payload):
    merged = dict(defaults)
    if payload is not None:
        for key, value in (
            payload.model_dump() if hasattr(payload, "model_dump") else dict(payload)
        ).items():
            if value is not None:
                merged[key] = round(float(value), 4)
    return merged


class AgentEvaluationService:
    """F3 evaluation, sampling QA, quality reports, dashboard and replay."""

    def __init__(self, db, *, orchestrator=None):
        self.db = db
        self.access = AccessControl()
        self.orchestrator = orchestrator

    # ------------------------------------------------------------------ helpers
    def _audit(self, conn, actor, book, action, object_id, details):
        conn.execute(
            """
            INSERT INTO audit_events (
                firm_id, book_id, company_id, user_id, action, object_id, details, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book["firm_id"],
                book["book_id"] if "book_id" in book.keys() else book["id"],
                book["company_id"],
                actor.user_id,
                action,
                object_id,
                _json(details),
                now(),
            ),
        )

    def _clean_period(self, value):
        if value is None or value == "":
            return None
        if not PERIOD_TEXT.match(value):
            raise AccountingError("期间须为 YYYY-MM", 422)
        return value

    def _prepare_cases(self, raw_cases, source):
        if raw_cases:
            originals = list(raw_cases)
        elif source == "synthetic":
            from ..agent.baseline import SYNTHETIC_CASES

            originals = [dict(case) for case in SYNTHETIC_CASES]
        else:
            originals = []
        if not originals:
            raise AccountingError("评测集至少需要 1 条用例", 422)
        prepared = []
        seen = set()
        for index, raw in enumerate(originals):
            if not isinstance(raw, dict):
                raise AccountingError(f"评测用例第 {index + 1} 条必须为 JSON 对象", 422)
            try:
                case = EvalCase.model_validate(raw)
            except ValidationError as error:
                raise AccountingError(
                    f"评测用例第 {index + 1} 条校验失败：{_validation_message(error)}", 422
                ) from error
            if case.id in seen:
                raise AccountingError(f"评测用例 id 重复：{case.id}", 422)
            seen.add(case.id)
            case_dict = case.model_dump()
            if len(_json(case_dict["input"])) > 20000:
                raise AccountingError(
                    f"评测用例 {case.id} 的 input 超过 20000 字符上限", 422
                )
            prepared.append(case_dict)
        if source == "synthetic":
            kinds = find_pii_kinds(prepared)
            if kinds:
                raise AccountingError(
                    "合成评测集包含疑似真实个人信息（"
                    + "、".join(kinds)
                    + "），禁止未授权数据入集；请使用脱敏样例并登记授权来源",
                    422,
                )
            redaction = {
                "applied": False,
                "policy": "none",
                "masked_fields": 0,
                "reason": "合成标注评测集，不含真实客户数据",
            }
        else:
            redacted_cases = []
            masked = 0
            for case in prepared:
                redacted, summary = redact_data(case)
                masked += summary["masked_fields"]
                redacted_cases.append(EvalCase.model_validate(redacted).model_dump())
            prepared = redacted_cases
            redaction = {
                "applied": True,
                "policy": REDACTION_POLICY,
                "masked_fields": masked,
                "authorization_ref_recorded": True,
            }
        return prepared, redaction

    def _set_view(self, conn, row):
        latest = conn.execute(
            "SELECT MAX(version) AS latest_version, COUNT(*) AS version_count "
            "FROM agent_eval_set_versions WHERE set_id=?",
            (row["id"],),
        ).fetchone()
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "name": row["name"],
            "description": row["description"],
            "source": row["source"],
            "source_label": EVAL_SOURCES.get(row["source"], row["source"]),
            "authorization_ref": row["authorization_ref"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "latest_version": latest["latest_version"],
            "version_count": latest["version_count"],
            "synthetic": row["source"] == "synthetic",
            "model_used": False,
            "human_review_required_for_governance": True,
        }

    def _version_view(self, row):
        return {
            "id": row["id"],
            "set_id": row["set_id"],
            "version": row["version"],
            "case_count": row["case_count"],
            "cases": json.loads(row["cases_json"]),
            "cases_sha256": row["cases_sha256"],
            "redaction": json.loads(row["redaction_json"] or "{}"),
            "note": row["note"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "model_used": False,
        }

    def _run_view(self, row):
        result = json.loads(row["result_json"])
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "set_id": row["set_id"],
            "set_version": row["set_version"],
            "set_version_id": row["set_version_id"],
            "status": row["status"],
            "status_label": GATE_LABELS.get(row["status"], row["status"]),
            "case_count": row["case_count"],
            "accuracy": row["accuracy"],
            "recall": row["recall"],
            "false_block_rate": row["false_block_rate"],
            "false_accept_rate": row["false_accept_rate"],
            "confusion_matrix": result.get("confusion_matrix"),
            "thresholds": result.get("thresholds"),
            "checks": result.get("checks"),
            "result_sha256": row["result_sha256"],
            "redaction": json.loads(row["redaction_json"] or "{}"),
            "idempotency_key": row["idempotency_key"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "model_used": False,
            "deterministic": True,
            "real_data": False,
            "human_review_required_for_governance": True,
            "auto_permission_changes": [],
        }

    def _batch_view(self, conn, row):
        grades = {"good": 0, "needs_correction": 0, "bad": 0}
        grade_rows = conn.execute(
            "SELECT grade, COUNT(*) AS total FROM agent_quality_samples "
            "WHERE batch_id=? AND grade IS NOT NULL GROUP BY grade",
            (row["id"],),
        ).fetchall()
        for item in grade_rows:
            if item["grade"] in grades:
                grades[item["grade"]] = item["total"]
        total = conn.execute(
            "SELECT COUNT(*) AS total FROM agent_quality_samples WHERE batch_id=?",
            (row["id"],),
        ).fetchone()["total"]
        graded = sum(grades.values())
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "seed": row["seed"],
            "sample_size": row["sample_size"],
            "sampled_count": row["sampled_count"],
            "population_count": row["population_count"],
            "status": row["status"],
            "status_label": "已完成" if row["status"] == "completed" else "待质检",
            "grade_counts": grades,
            "graded_count": graded,
            "ungraded_count": total - graded,
            "quality_pass_rate": _ratio(grades["good"], graded),
            "low_quality_rate": _ratio(
                grades["needs_correction"] + grades["bad"], graded
            ),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "completed_at": row["completed_at"],
            "model_used": False,
            "redaction": json.loads(row["redaction_json"] or "{}"),
            "human_grading": True,
        }

    def _sample_view(self, row):
        grade = row["grade"]
        return {
            "id": row["id"],
            "batch_id": row["batch_id"],
            "book_id": row["book_id"],
            "finding_id": row["finding_id"],
            "sequence": row["sequence"],
            "snapshot": json.loads(row["snapshot_json"]),
            "snapshot_sha256": _digest(json.loads(row["snapshot_json"])),
            "grade": grade,
            "grade_label": GRADE_LABELS.get(grade, "") if grade else "",
            "note": row["note"],
            "reviewer_id": row["reviewer_id"],
            "reviewed_at": row["reviewed_at"],
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "redaction": json.loads(row["redaction_json"] or "{}"),
        }

    def _report_view(self, row):
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "version": row["version"],
            "status": row["status"],
            "status_label": GATE_LABELS.get(row["status"], row["status"]),
            "report_sha256": row["report_sha256"],
            "idempotency_key": row["idempotency_key"],
            "generated_by": row["generated_by"],
            "generated_at": row["generated_at"],
            "model_used": False,
            "facts_only": True,
            "human_review_required_for_governance": True,
            "auto_permission_changes": [],
            "report": json.loads(row["report_json"]),
        }

    def _gateway_status(self):
        gateway = getattr(self.orchestrator, "model_gateway", None)
        if gateway is None:
            return {
                "mode": "unavailable",
                "enabled": False,
                "model_used": False,
                "within_budget": True,
                "usage": {"calls": 0, "tokens": 0, "cost_micros": 0},
                "budget": None,
            }
        status = gateway.status()
        return {
            "mode": status.get("mode"),
            "enabled": status.get("enabled", False),
            "model_used": False,
            "within_budget": status.get("within_budget", True),
            "usage": status.get("usage", {"calls": 0, "tokens": 0, "cost_micros": 0}),
            "budget": status.get("budget"),
            "provider_configured": status.get("provider_configured", False),
        }

    # --------------------------------------------------------------- evaluation
    def list_eval_sets(self, actor, book_id, *, limit=20, offset=0):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM agent_eval_sets "
                "WHERE firm_id=? AND company_id=? AND book_id=?",
                (book["firm_id"], book["company_id"], book_id),
            ).fetchone()["total"]
            rows = conn.execute(
                "SELECT * FROM agent_eval_sets WHERE firm_id=? AND company_id=? AND book_id=? "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (book["firm_id"], book["company_id"], book_id, limit, offset),
            ).fetchall()
            return {
                "book_id": book_id,
                "eval_sets": [self._set_view(conn, row) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "model_used": False,
            }

    def create_eval_set(self, actor, payload: EvalSetCreate):
        cases, redaction = self._prepare_cases(payload.cases, payload.source)
        request_hash = _digest(
            {
                "book_id": payload.book_id,
                "name": payload.name,
                "description": payload.description,
                "source": payload.source,
                "authorization_ref": payload.authorization_ref,
                "cases": payload.cases,
            }
        )
        cases_json = _json(cases)
        cases_sha = _digest(cases)
        set_id = "aes_" + uuid.uuid4().hex[:24]
        version_id = "aev_" + uuid.uuid4().hex[:24]
        at = now()
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            if payload.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM agent_eval_sets WHERE firm_id=? AND company_id=? "
                    "AND book_id=? AND idempotency_key=?",
                    (
                        book["firm_id"],
                        book["company_id"],
                        payload.book_id,
                        payload.idempotency_key,
                    ),
                ).fetchone()
                if existing is not None:
                    if existing["request_hash"] != request_hash:
                        raise AccountingError(
                            "同一幂等键已用于不同的评测集请求，请更换幂等键", 409
                        )
                    version = conn.execute(
                        "SELECT * FROM agent_eval_set_versions WHERE set_id=? "
                        "ORDER BY version DESC LIMIT 1",
                        (existing["id"],),
                    ).fetchone()
                    return {
                        "eval_set": self._set_view(conn, existing),
                        "version": self._version_view(version),
                        "model_used": False,
                        "idempotent_replay": True,
                    }
            duplicate = conn.execute(
                "SELECT id FROM agent_eval_sets WHERE firm_id=? AND company_id=? "
                "AND book_id=? AND name=?",
                (book["firm_id"], book["company_id"], payload.book_id, payload.name),
            ).fetchone()
            if duplicate is not None:
                raise AccountingError("同名评测集已存在，请更换名称", 409)
            conn.execute(
                """
                INSERT INTO agent_eval_sets (
                    id, firm_id, company_id, book_id, name, description, source,
                    authorization_ref, idempotency_key, request_hash, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    set_id,
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                    payload.name,
                    payload.description,
                    payload.source,
                    payload.authorization_ref,
                    payload.idempotency_key,
                    request_hash,
                    actor.user_id,
                    at,
                ),
            )
            conn.execute(
                """
                INSERT INTO agent_eval_set_versions (
                    id, firm_id, company_id, book_id, set_id, version, case_count,
                    cases_json, cases_sha256, redaction_json, note, idempotency_key,
                    request_hash, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                    set_id,
                    1,
                    len(cases),
                    cases_json,
                    cases_sha,
                    _json(redaction),
                    "",
                    payload.idempotency_key,
                    request_hash,
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.eval.set_create",
                set_id,
                {
                    "name": payload.name,
                    "source": payload.source,
                    "case_count": len(cases),
                    "cases_sha256": cases_sha,
                    "redaction_applied": redaction.get("applied", False),
                    "authorization_ref_recorded": bool(
                        payload.authorization_ref.strip()
                    ),
                    "model_used": False,
                },
            )
            set_row = conn.execute(
                "SELECT * FROM agent_eval_sets WHERE id=?", (set_id,)
            ).fetchone()
            version_row = conn.execute(
                "SELECT * FROM agent_eval_set_versions WHERE id=?", (version_id,)
            ).fetchone()
            return {
                "eval_set": self._set_view(conn, set_row),
                "version": self._version_view(version_row),
                "model_used": False,
                "idempotent_replay": False,
            }

    def get_eval_set(self, actor, set_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM agent_eval_sets WHERE id=?", (set_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("评测集不存在", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            if row["company_id"] != book["company_id"]:
                raise AccountingError("评测集不存在", 404)
            versions = conn.execute(
                "SELECT * FROM agent_eval_set_versions WHERE set_id=? ORDER BY version",
                (set_id,),
            ).fetchall()
            return {
                "eval_set": self._set_view(conn, row),
                "versions": [self._version_view(item) for item in versions],
                "model_used": False,
            }

    def create_eval_version(self, actor, set_id, payload: EvalVersionCreate):
        set_row = None
        with self.db.transaction(actor=actor) as conn:
            set_row = conn.execute(
                "SELECT * FROM agent_eval_sets WHERE id=?", (set_id,)
            ).fetchone()
            if set_row is None:
                raise AccountingError("评测集不存在", 404)
            book = self.access.book(conn, actor, set_row["book_id"], "edit")
            if set_row["company_id"] != book["company_id"]:
                raise AccountingError("评测集不存在", 404)
        cases, redaction = self._prepare_cases(payload.cases, set_row["source"])
        request_hash = _digest(
            {
                "set_id": set_id,
                "cases": payload.cases,
                "note": payload.note,
            }
        )
        cases_json = _json(cases)
        cases_sha = _digest(cases)
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.access.book(conn, actor, set_row["book_id"], "edit")
            set_row = conn.execute(
                "SELECT * FROM agent_eval_sets WHERE id=?", (set_id,)
            ).fetchone()
            if payload.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM agent_eval_set_versions WHERE firm_id=? AND company_id=? "
                    "AND book_id=? AND idempotency_key=?",
                    (
                        book["firm_id"],
                        book["company_id"],
                        set_row["book_id"],
                        payload.idempotency_key,
                    ),
                ).fetchone()
                if existing is not None:
                    if existing["set_id"] != set_id or existing["request_hash"] != request_hash:
                        raise AccountingError(
                            "同一幂等键已用于不同的评测集版本请求，请更换幂等键", 409
                        )
                    return {
                        "version": self._version_view(existing),
                        "model_used": False,
                        "idempotent_replay": True,
                    }
            current = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS latest FROM agent_eval_set_versions "
                "WHERE set_id=?",
                (set_id,),
            ).fetchone()["latest"]
            version = current + 1
            version_id = "aev_" + uuid.uuid4().hex[:24]
            conn.execute(
                """
                INSERT INTO agent_eval_set_versions (
                    id, firm_id, company_id, book_id, set_id, version, case_count,
                    cases_json, cases_sha256, redaction_json, note, idempotency_key,
                    request_hash, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    book["firm_id"],
                    book["company_id"],
                    set_row["book_id"],
                    set_id,
                    version,
                    len(cases),
                    cases_json,
                    cases_sha,
                    _json(redaction),
                    payload.note,
                    payload.idempotency_key,
                    request_hash,
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.eval.set_version",
                set_id,
                {
                    "version": version,
                    "case_count": len(cases),
                    "cases_sha256": cases_sha,
                    "redaction_applied": redaction.get("applied", False),
                    "model_used": False,
                },
            )
            version_row = conn.execute(
                "SELECT * FROM agent_eval_set_versions WHERE id=?", (version_id,)
            ).fetchone()
            return {
                "version": self._version_view(version_row),
                "model_used": False,
                "idempotent_replay": False,
            }

    def _evaluate_cases(self, cases, thresholds):
        evaluated = []
        pairs = []
        task_pairs = {}
        for raw in cases:
            outcome = evaluate_case(raw)
            evaluated.append(outcome)
            pair = (raw.get("expected"), outcome["predicted"])
            pairs.append(pair)
            task_pairs.setdefault(raw.get("task_type"), []).append(pair)
        overall = confusion_metrics(pairs)
        by_task = {}
        for task_type, label in TASK_TYPES.items():
            subset = task_pairs.get(task_type, [])
            metrics = confusion_metrics(subset)
            metrics["task_type"] = task_type
            metrics["task_label"] = label
            metrics["positive_count"] = sum(1 for item, _ in subset if item == "auto")
            metrics["negative_count"] = sum(1 for item, _ in subset if item == "manual")
            by_task[task_type] = metrics
        checks = []

        def add_check(metric_key, metric_value, threshold, rule, label):
            denominator = metric_value["denominator"]
            numerator = metric_value["numerator"]
            value = metric_value["value"]
            if denominator == 0:
                status = "insufficient_data"
            elif rule == "min":
                status = "passed" if value >= threshold else "failed"
            else:
                status = "passed" if value <= threshold else "failed"
            checks.append(
                {
                    "metric": metric_key,
                    "label": label,
                    "value": value,
                    "numerator": numerator,
                    "denominator": denominator,
                    "rule": ">=" if rule == "min" else "<=",
                    "threshold": threshold,
                    "status": status,
                    "status_label": GATE_LABELS[status],
                    "blocked": status == "failed",
                }
            )

        add_check(
            "accuracy", overall["accuracy"], thresholds["min_accuracy"], "min", "准确率"
        )
        add_check("recall", overall["recall"], thresholds["min_recall"], "min", "召回率")
        add_check(
            "false_block_rate",
            overall["false_block_rate"],
            thresholds["max_false_block_rate"],
            "max",
            "误拦截率",
        )
        add_check(
            "false_accept_rate",
            overall["false_accept_rate"],
            thresholds["max_false_accept_rate"],
            "max",
            "误放行率",
        )
        failed = [item for item in checks if item["status"] == "failed"]
        insufficient = [item for item in checks if item["status"] == "insufficient_data"]
        if failed:
            status = "failed"
        elif insufficient:
            status = "insufficient_data"
        else:
            status = "passed"
        result = {
            "case_count": overall["sample_size"],
            "positive_count": sum(1 for item, _ in pairs if item == "auto"),
            "negative_count": sum(1 for item, _ in pairs if item == "manual"),
            "confusion_matrix": overall["confusion_matrix"],
            "metrics": {
                "accuracy": overall["accuracy"],
                "recall": overall["recall"],
                "false_block_rate": overall["false_block_rate"],
                "false_accept_rate": overall["false_accept_rate"],
                "precision": overall["precision"],
            },
            "by_task": by_task,
            "thresholds": thresholds,
            "checks": checks,
            "status": status,
            "status_label": GATE_LABELS[status],
            "definitions": EVAL_DEFINITIONS,
            "cases": evaluated,
            "model_used": False,
            "deterministic": True,
            "reproducible": True,
            "real_data": False,
            "human_review_required_for_governance": True,
            "auto_permission_changes": [],
            "governance_note": (
                "评测结果仅作质量门槛：failed/insufficient_data 时拦截自动放权或 L3 扩张；"
                "不自动授予权限、不自动调整模型治理，是否调整由人工评审决定"
            ),
        }
        return result

    def create_eval_run(self, actor, payload: EvalRunCreate):
        thresholds = _threshold_view(
            EVAL_DEFAULT_THRESHOLDS, EVAL_DEFAULT_THRESHOLDS, payload.thresholds
        )
        request_hash = _digest(
            {
                "book_id": payload.book_id,
                "set_id": payload.set_id,
                "version": payload.version,
                "thresholds": thresholds,
            }
        )
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            set_row = conn.execute(
                "SELECT * FROM agent_eval_sets WHERE id=? AND firm_id=? AND company_id=? "
                "AND book_id=?",
                (
                    payload.set_id,
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                ),
            ).fetchone()
            if set_row is None:
                raise AccountingError("评测集不存在或不属于当前账套", 404)
            if payload.version is not None:
                version_row = conn.execute(
                    "SELECT * FROM agent_eval_set_versions WHERE set_id=? AND version=?",
                    (payload.set_id, payload.version),
                ).fetchone()
            else:
                version_row = conn.execute(
                    "SELECT * FROM agent_eval_set_versions WHERE set_id=? "
                    "ORDER BY version DESC LIMIT 1",
                    (payload.set_id,),
                ).fetchone()
            if version_row is None:
                raise AccountingError("评测集版本不存在", 404)
            cases = json.loads(version_row["cases_json"])
            redaction = json.loads(version_row["redaction_json"] or "{}")
        result = self._evaluate_cases(cases, thresholds)
        result["set_id"] = payload.set_id
        result["set_version"] = version_row["version"]
        result["set_version_id"] = version_row["id"]
        result["cases_sha256"] = version_row["cases_sha256"]
        result["redaction"] = redaction
        result_sha = _digest(result)
        run_id = "aer_" + uuid.uuid4().hex[:24]
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            if payload.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM agent_eval_runs WHERE firm_id=? AND company_id=? "
                    "AND book_id=? AND idempotency_key=?",
                    (
                        book["firm_id"],
                        book["company_id"],
                        payload.book_id,
                        payload.idempotency_key,
                    ),
                ).fetchone()
                if existing is not None:
                    if existing["request_hash"] != request_hash:
                        raise AccountingError(
                            "同一幂等键已用于不同的评测运行请求，请更换幂等键", 409
                        )
                    return {
                        "run": self._run_view(existing),
                        "result": json.loads(existing["result_json"]),
                        "model_used": False,
                        "idempotent_replay": True,
                    }
            conn.execute(
                """
                INSERT INTO agent_eval_runs (
                    id, firm_id, company_id, book_id, set_id, set_version_id, set_version,
                    status, case_count, accuracy, recall, false_block_rate, false_accept_rate,
                    thresholds_json, result_json, result_sha256, redaction_json,
                    idempotency_key, request_hash, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                    payload.set_id,
                    version_row["id"],
                    version_row["version"],
                    result["status"],
                    result["case_count"],
                    result["metrics"]["accuracy"]["value"],
                    result["metrics"]["recall"]["value"],
                    result["metrics"]["false_block_rate"]["value"],
                    result["metrics"]["false_accept_rate"]["value"],
                    _json(thresholds),
                    _json(result),
                    result_sha,
                    _json(redaction),
                    payload.idempotency_key,
                    request_hash,
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.eval.run",
                run_id,
                {
                    "set_id": payload.set_id,
                    "set_version": version_row["version"],
                    "status": result["status"],
                    "case_count": result["case_count"],
                    "accuracy": result["metrics"]["accuracy"]["value"],
                    "recall": result["metrics"]["recall"]["value"],
                    "false_block_rate": result["metrics"]["false_block_rate"]["value"],
                    "false_accept_rate": result["metrics"]["false_accept_rate"]["value"],
                    "thresholds": thresholds,
                    "result_sha256": result_sha,
                    "model_used": False,
                    "auto_permission_changes": [],
                },
            )
            row = conn.execute(
                "SELECT * FROM agent_eval_runs WHERE id=?", (run_id,)
            ).fetchone()
            return {
                "run": self._run_view(row),
                "result": result,
                "model_used": False,
                "idempotent_replay": False,
            }

    def list_eval_runs(self, actor, book_id, *, limit=20, offset=0):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM agent_eval_runs "
                "WHERE firm_id=? AND company_id=? AND book_id=?",
                (book["firm_id"], book["company_id"], book_id),
            ).fetchone()["total"]
            rows = conn.execute(
                "SELECT * FROM agent_eval_runs WHERE firm_id=? AND company_id=? AND book_id=? "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (book["firm_id"], book["company_id"], book_id, limit, offset),
            ).fetchall()
            return {
                "book_id": book_id,
                "runs": [self._run_view(row) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "model_used": False,
            }

    def get_eval_run(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM agent_eval_runs WHERE id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("评测运行不存在", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            if row["company_id"] != book["company_id"]:
                raise AccountingError("评测运行不存在", 404)
            result = json.loads(row["result_json"])
            return {
                "run": self._run_view(row),
                "result": result,
                "definitions": result.get("definitions", EVAL_DEFINITIONS),
                "model_used": False,
            }

    # ------------------------------------------------------------- quality sample
    def create_quality_batch(self, actor, payload: QualityBatchCreate):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
        at = now()
        batch_id = "aqb_" + uuid.uuid4().hex[:24]
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            findings = conn.execute(
                "SELECT id, task_type, rule_id, title, summary, confidence, "
                "confidence_band, action_kind, status, source_type, source_ref, "
                "created_by, created_at FROM agent_findings "
                "WHERE firm_id=? AND company_id=? AND book_id=? "
                "AND substr(created_at, 1, 7)=? ORDER BY created_at, id",
                (
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                    payload.period,
                ),
            ).fetchall()
            if not findings:
                raise AccountingError(
                    "该期间没有可抽样的 Agent 发现，无法建立质检批次", 409
                )

            def rank(row):
                return hashlib.sha256(
                    f"{payload.seed}:{row['id']}".encode("utf-8")
                ).hexdigest()

            ordered = sorted(findings, key=rank)
            chosen = ordered[: payload.sample_size]
            sampled_ids = [row["id"] for row in chosen]
            redacted_snapshots = []
            snapshot_rows = []
            redaction_rows = []
            masked_total = 0
            for row in chosen:
                snapshot = {
                    "finding_id": row["id"],
                    "task_type": row["task_type"],
                    "task_label": TASK_TYPES.get(row["task_type"], row["task_type"]),
                    "rule_id": row["rule_id"],
                    "title": row["title"],
                    "summary": row["summary"],
                    "confidence": row["confidence"],
                    "confidence_band": row["confidence_band"],
                    "action_kind": row["action_kind"],
                    "status": row["status"],
                    "source_type": row["source_type"],
                    "source_ref": row["source_ref"],
                    "created_by": row["created_by"],
                    "created_at": row["created_at"],
                }
                redacted, summary = redact_data(snapshot)
                masked_total += summary["masked_fields"]
                redacted_snapshots.append(redacted)
                snapshot_rows.append(redacted)
                redaction_rows.append(
                    {
                        "applied": True,
                        "policy": REDACTION_POLICY,
                        "masked_fields": summary["masked_fields"],
                    }
                )
            redaction = {
                "applied": True,
                "policy": REDACTION_POLICY,
                "masked_fields": masked_total,
            }
            conn.execute(
                """
                INSERT INTO agent_quality_batches (
                    id, firm_id, company_id, book_id, period, seed, sample_size,
                    sampled_count, population_count, status, redaction_json,
                    created_by, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    batch_id,
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                    payload.period,
                    payload.seed,
                    payload.sample_size,
                    len(chosen),
                    len(findings),
                    "open",
                    _json(redaction),
                    actor.user_id,
                    at,
                ),
            )
            for sequence, (snapshot, sample_redaction) in enumerate(
                zip(snapshot_rows, redaction_rows), 1
            ):
                conn.execute(
                    """
                    INSERT INTO agent_quality_samples (
                        id, firm_id, company_id, book_id, batch_id, finding_id, sequence,
                        snapshot_json, redaction_json, grade, note, reviewer_id,
                        reviewed_at, version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, '', NULL, NULL, 1, ?, ?)
                    """,
                    (
                        "aqs_" + uuid.uuid4().hex[:24],
                        book["firm_id"],
                        book["company_id"],
                        payload.book_id,
                        batch_id,
                        snapshot["finding_id"],
                        sequence,
                        _json(snapshot),
                        _json(sample_redaction),
                        at,
                        at,
                    ),
                )
            self._audit(
                conn,
                actor,
                book,
                "agent.quality.batch_create",
                batch_id,
                {
                    "period": payload.period,
                    "seed": payload.seed,
                    "sample_size": payload.sample_size,
                    "sampled_count": len(chosen),
                    "population_count": len(findings),
                    "redaction_applied": True,
                    "redaction_policy": REDACTION_POLICY,
                    "model_used": False,
                },
            )
            batch_row = conn.execute(
                "SELECT * FROM agent_quality_batches WHERE id=?", (batch_id,)
            ).fetchone()
            samples = conn.execute(
                "SELECT * FROM agent_quality_samples WHERE batch_id=? ORDER BY sequence, id",
                (batch_id,),
            ).fetchall()
            self._audit(
                conn,
                actor,
                book,
                "agent.quality.batch_lookup",
                batch_id,
                {"phase": "create", "sample_ids": sampled_ids[:5]},
            )
            return {
                "batch": self._batch_view(conn, batch_row),
                "samples": [self._sample_view(row) for row in samples],
                "model_used": False,
                "human_grading": True,
            }

    def list_quality_batches(
        self, actor, book_id, *, period=None, limit=20, offset=0
    ):
        page_bounds(limit, offset)
        period = self._clean_period(period)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            where = "firm_id=? AND company_id=? AND book_id=?"
            params = [book["firm_id"], book["company_id"], book_id]
            if period:
                where += " AND period=?"
                params.append(period)
            total = conn.execute(
                f"SELECT COUNT(*) AS total FROM agent_quality_batches WHERE {where}",
                params,
            ).fetchone()["total"]
            rows = conn.execute(
                f"SELECT * FROM agent_quality_batches WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
            return {
                "book_id": book_id,
                "period": period,
                "batches": [self._batch_view(conn, row) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "model_used": False,
            }

    def get_quality_batch(self, actor, batch_id):
        with self.db.transaction(actor=actor) as conn:
            batch = conn.execute(
                "SELECT * FROM agent_quality_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if batch is None:
                raise AccountingError("质检批次不存在", 404)
            book = self.access.book(conn, actor, batch["book_id"], "read")
            if batch["company_id"] != book["company_id"]:
                raise AccountingError("质检批次不存在", 404)
            samples = conn.execute(
                "SELECT * FROM agent_quality_samples WHERE batch_id=? ORDER BY sequence, id",
                (batch_id,),
            ).fetchall()
            return {
                "batch": self._batch_view(conn, batch),
                "samples": [self._sample_view(row) for row in samples],
                "model_used": False,
            }

    def review_quality_sample(self, actor, sample_id, payload: SampleReviewRequest):
        with self.db.transaction(actor=actor) as conn:
            sample = conn.execute(
                "SELECT * FROM agent_quality_samples WHERE id=?", (sample_id,)
            ).fetchone()
            if sample is None:
                raise AccountingError("质检样本不存在", 404)
            book = self.access.book(conn, actor, sample["book_id"], "review")
            batch = conn.execute(
                "SELECT * FROM agent_quality_batches WHERE id=?", (sample["batch_id"],)
            ).fetchone()
            if batch is None or batch["company_id"] != book["company_id"]:
                raise AccountingError("质检样本不存在", 404)
            finding = conn.execute(
                "SELECT id, created_by, task_type FROM agent_findings WHERE id=?",
                (sample["finding_id"],),
            ).fetchone()
            if finding is None:
                raise AccountingError("质检样本对应的发现不存在", 404)
            if finding["created_by"] == actor.user_id:
                raise AccountingError(
                    "本人不能质检自己创建的发现，需独立复核人", 409
                )
            if sample["version"] != payload.expected_version:
                raise AccountingError("质检样本版本已变化，请刷新后重试", 409)
            if sample["grade"] is not None:
                raise AccountingError("该质检样本已评级，不能重复评级", 409)
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            self.access.book(conn, actor, sample["book_id"], "review")
            current = conn.execute(
                "SELECT * FROM agent_quality_samples WHERE id=?", (sample_id,)
            ).fetchone()
            if current is None:
                raise AccountingError("质检样本不存在", 404)
            if current["version"] != payload.expected_version:
                raise AccountingError("质检样本版本已变化，请刷新后重试", 409)
            if current["grade"] is not None:
                raise AccountingError("该质检样本已评级，不能重复评级", 409)
            updated = conn.execute(
                "UPDATE agent_quality_samples SET grade=?, note=?, reviewer_id=?, "
                "reviewed_at=?, version=version+1, updated_at=? "
                "WHERE id=? AND version=? AND grade IS NULL",
                (
                    payload.grade,
                    payload.note,
                    actor.user_id,
                    at,
                    at,
                    sample_id,
                    payload.expected_version,
                ),
            )
            if updated.rowcount != 1:
                raise AccountingError("该质检样本已被其他人评级，请刷新后重试", 409)
            remaining = conn.execute(
                "SELECT COUNT(*) AS total FROM agent_quality_samples "
                "WHERE batch_id=? AND grade IS NULL",
                (current["batch_id"],),
            ).fetchone()["total"]
            if remaining == 0:
                conn.execute(
                    "UPDATE agent_quality_batches SET status='completed', completed_at=? "
                    "WHERE id=? AND status='open'",
                    (at, current["batch_id"]),
                )
            self._audit(
                conn,
                actor,
                book,
                "agent.quality.sample_review",
                sample_id,
                {
                    "batch_id": current["batch_id"],
                    "finding_id": current["finding_id"],
                    "grade": payload.grade,
                    "note": payload.note,
                    "reviewer_id": actor.user_id,
                    "independent": True,
                    "human_review": True,
                    "model_used": False,
                },
            )
            row = conn.execute(
                "SELECT * FROM agent_quality_samples WHERE id=?", (sample_id,)
            ).fetchone()
            batch_row = conn.execute(
                "SELECT * FROM agent_quality_batches WHERE id=?", (current["batch_id"],)
            ).fetchone()
            return {
                "sample": self._sample_view(row),
                "batch": self._batch_view(conn, batch_row),
                "replayed": False,
                "model_used": False,
            }

    # ----------------------------------------------------------- quality reports
    def _raise_zero(self):
        return {"value": None, "numerator": 0, "denominator": 0, "null_when_zero_denominator": True}

    def generate_quality_report(self, actor, payload: QualityReportCreate):
        thresholds = _threshold_view(
            QUALITY_DEFAULT_THRESHOLDS, QUALITY_DEFAULT_THRESHOLDS, payload.thresholds
        )
        request_hash = _digest(
            {
                "book_id": payload.book_id,
                "period": payload.period,
                "thresholds": thresholds,
            }
        )
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
        at = now()
        report_id = "aqr_" + uuid.uuid4().hex[:24]
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            if payload.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM agent_quality_reports WHERE firm_id=? AND company_id=? "
                    "AND book_id=? AND idempotency_key=?",
                    (
                        book["firm_id"],
                        book["company_id"],
                        payload.book_id,
                        payload.idempotency_key,
                    ),
                ).fetchone()
                if existing is not None:
                    if existing["request_hash"] != request_hash:
                        raise AccountingError(
                            "同一幂等键已用于不同的质量报告请求，请更换幂等键", 409
                        )
                    return {
                        "report": self._report_view(existing),
                        "report_body": json.loads(existing["report_json"]),
                        "idempotent_replay": True,
                        "model_used": False,
                    }
            scope = (book["firm_id"], book["company_id"], payload.book_id)
            run_rows = conn.execute(
                "SELECT status, COUNT(*) AS total FROM agent_runs "
                "WHERE firm_id=? AND company_id=? AND book_id=? "
                "AND substr(created_at, 1, 7)=? GROUP BY status",
                scope + (payload.period,),
            ).fetchall()
            run_status = {
                status: 0
                for status in (
                    "running",
                    "completed",
                    "degraded",
                    "failed",
                    "taken_over",
                )
            }
            for row in run_rows:
                run_status[row["status"]] = row["total"]
            terminal = (
                run_status["completed"]
                + run_status["degraded"]
                + run_status["failed"]
                + run_status["taken_over"]
            )
            runs_metrics = {
                "total": sum(run_status.values()),
                "by_status": run_status,
                "terminal": terminal,
                "success_rate": _ratio(run_status["completed"], terminal),
                "degraded_rate": _ratio(run_status["degraded"], terminal),
                "failure_rate": _ratio(run_status["failed"], terminal),
                "takeover_rate": _ratio(run_status["taken_over"], terminal),
            }
            finding_rows = conn.execute(
                "SELECT status, action_kind, COUNT(*) AS total FROM agent_findings "
                "WHERE firm_id=? AND company_id=? AND book_id=? "
                "AND substr(created_at, 1, 7)=? GROUP BY status, action_kind",
                scope + (payload.period,),
            ).fetchall()
            finding_status = {}
            auto_actions = 0
            manual_only = 0
            finding_total = 0
            for row in finding_rows:
                finding_total += row["total"]
                if row["action_kind"]:
                    auto_actions += row["total"]
                else:
                    manual_only += row["total"]
                finding_status[row["status"]] = (
                    finding_status.get(row["status"], 0) + row["total"]
                )
            findings_metrics = {
                "total": finding_total,
                "by_status": finding_status,
                "with_actions": auto_actions,
                "manual_only": manual_only,
            }
            review_rows = conn.execute(
                "SELECT r.decision, COUNT(*) AS total FROM agent_reviews r "
                "JOIN agent_findings f ON f.id = r.finding_id "
                "WHERE f.firm_id=? AND f.company_id=? AND f.book_id=? "
                "AND substr(r.created_at, 1, 7)=? GROUP BY r.decision",
                scope + (payload.period,),
            ).fetchall()
            decision = {"acknowledged": 0, "rejected": 0, "corrected": 0}
            for row in review_rows:
                decision[row["decision"]] = row["total"]
            reviewed = sum(decision.values())
            reviews_metrics = {
                "total": reviewed,
                "by_decision": decision,
                "accuracy": _ratio(
                    decision["acknowledged"] + decision["corrected"], reviewed
                ),
                "correction_rate": _ratio(decision["corrected"], reviewed),
                "rejection_rate": _ratio(decision["rejected"], reviewed),
            }
            action_rows = conn.execute(
                "SELECT status, COUNT(*) AS total FROM agent_actions "
                "WHERE firm_id=? AND company_id=? AND book_id=? "
                "AND substr(created_at, 1, 7)=? GROUP BY status",
                scope + (payload.period,),
            ).fetchall()
            action_status = {
                status: 0
                for status in (
                    "prepared",
                    "confirming",
                    "confirmed",
                    "confirm_failed",
                    "expired",
                )
            }
            for row in action_rows:
                action_status[row["status"]] = row["total"]
            actions_metrics = {
                "total": sum(action_status.values()),
                "by_status": action_status,
                "confirmation_success_rate": _ratio(
                    action_status["confirmed"],
                    action_status["confirmed"] + action_status["confirm_failed"],
                ),
            }
            batch_rows = conn.execute(
                "SELECT * FROM agent_quality_batches WHERE firm_id=? AND company_id=? "
                "AND book_id=? AND period=? ORDER BY created_at, id",
                scope + (payload.period,),
            ).fetchall()
            batch_views = [self._batch_view(conn, row) for row in batch_rows]
            grade_rows = conn.execute(
                "SELECT s.grade, COUNT(*) AS total FROM agent_quality_samples s "
                "JOIN agent_quality_batches b ON b.id = s.batch_id "
                "WHERE b.firm_id=? AND b.company_id=? AND b.book_id=? AND b.period=? "
                "GROUP BY s.grade",
                scope + (payload.period,),
            ).fetchall()
            grade_counts = {"good": 0, "needs_correction": 0, "bad": 0, "ungraded": 0}
            for row in grade_rows:
                key = row["grade"] if row["grade"] in grade_counts else "ungraded"
                grade_counts[key] = row["total"]
            sample_count = sum(grade_counts.values())
            graded = (
                grade_counts["good"]
                + grade_counts["needs_correction"]
                + grade_counts["bad"]
            )
            quality_metrics = {
                "batch_count": len(batch_rows),
                "sample_count": sample_count,
                "graded_count": graded,
                "ungraded_count": sample_count - graded,
                "grade_counts": {
                    "good": grade_counts["good"],
                    "needs_correction": grade_counts["needs_correction"],
                    "bad": grade_counts["bad"],
                },
                "quality_pass_rate": _ratio(grade_counts["good"], graded),
                "low_quality_rate": _ratio(
                    grade_counts["needs_correction"] + grade_counts["bad"], graded
                ),
            }
            latest_eval = conn.execute(
                "SELECT * FROM agent_eval_runs WHERE firm_id=? AND company_id=? "
                "AND book_id=? AND substr(created_at, 1, 7)=? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                scope + (payload.period,),
            ).fetchone()
            if latest_eval is None:
                synthetic_summary = None
                synthetic_accuracy = _ratio(0, 0)
                synthetic_recall = _ratio(0, 0)
            else:
                eval_result = json.loads(latest_eval["result_json"])
                synthetic_accuracy = eval_result["metrics"]["accuracy"]
                synthetic_recall = eval_result["metrics"]["recall"]
                synthetic_summary = {
                    "run_id": latest_eval["id"],
                    "set_id": latest_eval["set_id"],
                    "set_version": latest_eval["set_version"],
                    "case_count": latest_eval["case_count"],
                    "status": latest_eval["status"],
                    "confusion_matrix": eval_result["confusion_matrix"],
                    "accuracy": synthetic_accuracy,
                    "recall": synthetic_recall,
                    "false_block_rate": eval_result["metrics"]["false_block_rate"],
                    "false_accept_rate": eval_result["metrics"]["false_accept_rate"],
                    "result_sha256": latest_eval["result_sha256"],
                }
            checks = []

            def add_quality_check(metric, metric_value, threshold, rule, label):
                denominator = metric_value["denominator"]
                numerator = metric_value["numerator"]
                value = metric_value["value"]
                if denominator == 0:
                    status = "insufficient_data"
                elif rule == "min":
                    status = "passed" if value >= threshold else "failed"
                else:
                    status = "passed" if value <= threshold else "failed"
                checks.append(
                    {
                        "metric": metric,
                        "label": label,
                        "value": value,
                        "numerator": numerator,
                        "denominator": denominator,
                        "rule": ">=" if rule == "min" else "<=",
                        "threshold": threshold,
                        "status": status,
                        "status_label": GATE_LABELS[status],
                        "blocked": status == "failed",
                    }
                )

            add_quality_check(
                "quality_pass_rate",
                quality_metrics["quality_pass_rate"],
                thresholds["min_quality_pass_rate"],
                "min",
                "质检合格率",
            )
            add_quality_check(
                "low_quality_rate",
                quality_metrics["low_quality_rate"],
                thresholds["max_low_quality_rate"],
                "max",
                "低质量率",
            )
            add_quality_check(
                "synthetic_accuracy",
                synthetic_accuracy,
                thresholds["min_synthetic_accuracy"],
                "min",
                "合成评测准确率",
            )
            add_quality_check(
                "synthetic_recall",
                synthetic_recall,
                thresholds["min_synthetic_recall"],
                "min",
                "合成评测召回率",
            )
            failed = [item for item in checks if item["status"] == "failed"]
            insufficient = [
                item for item in checks if item["status"] == "insufficient_data"
            ]
            if failed:
                gate_status = "failed"
            elif insufficient:
                gate_status = "insufficient_data"
            else:
                gate_status = "passed"
            cost = self._gateway_status()
            report_body = {
                "book_id": payload.book_id,
                "period": payload.period,
                "metrics": {
                    "runs": runs_metrics,
                    "findings": findings_metrics,
                    "reviews": reviews_metrics,
                    "actions": actions_metrics,
                    "quality": quality_metrics,
                    "synthetic_eval": synthetic_summary,
                    "cost": cost,
                },
                "batches": batch_views,
                "thresholds": thresholds,
                "checks": checks,
                "gate_status": gate_status,
                "gate_status_label": GATE_LABELS[gate_status],
                "definitions": QUALITY_DEFINITIONS,
                "facts_only": True,
                "model_used": False,
                "auto_permission_changes": [],
                "auto_l3_enabled": False,
                "human_review_required_for_governance": True,
                "governance_note": (
                    "月结/月度质量报告只读事实输出；threshold gate 未通过或样本不足时拦截自动放权/L3 扩张；"
                    "不自动改变模型治理或权限，需人工评审决定"
                ),
                "data_scope": "agent_* facts by UTC created_at month; quality samples by batch period; synthetic eval cases only",
                "redaction_policy": REDACTION_POLICY,
            }
            report_sha = _digest(report_body)
            current_version = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS latest FROM agent_quality_reports "
                "WHERE firm_id=? AND company_id=? AND book_id=? AND period=?",
                scope + (payload.period,),
            ).fetchone()["latest"]
            version = current_version + 1
            conn.execute(
                """
                INSERT INTO agent_quality_reports (
                    id, firm_id, company_id, book_id, period, version, status,
                    thresholds_json, report_json, report_sha256, idempotency_key,
                    request_hash, generated_by, generated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report_id,
                    book["firm_id"],
                    book["company_id"],
                    payload.book_id,
                    payload.period,
                    version,
                    gate_status,
                    _json(thresholds),
                    _json(report_body),
                    report_sha,
                    payload.idempotency_key,
                    request_hash,
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "agent.quality.report_generate",
                report_id,
                {
                    "period": payload.period,
                    "version": version,
                    "gate_status": gate_status,
                    "report_sha256": report_sha,
                    "thresholds": thresholds,
                    "checks": [
                        {"metric": c["metric"], "status": c["status"]}
                        for c in checks
                    ],
                    "auto_permission_changes": [],
                    "model_used": False,
                },
            )
            row = conn.execute(
                "SELECT * FROM agent_quality_reports WHERE id=?", (report_id,)
            ).fetchone()
            return {
                "report": self._report_view(row),
                "report_body": report_body,
                "idempotent_replay": False,
                "model_used": False,
            }

    def list_quality_reports(
        self, actor, book_id, *, period=None, limit=20, offset=0
    ):
        page_bounds(limit, offset)
        period = self._clean_period(period)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            where = "firm_id=? AND company_id=? AND book_id=?"
            params = [book["firm_id"], book["company_id"], book_id]
            if period:
                where += " AND period=?"
                params.append(period)
            total = conn.execute(
                f"SELECT COUNT(*) AS total FROM agent_quality_reports WHERE {where}",
                params,
            ).fetchone()["total"]
            rows = conn.execute(
                f"SELECT * FROM agent_quality_reports WHERE {where} "
                "ORDER BY generated_at DESC, id DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
            return {
                "book_id": book_id,
                "period": period,
                "reports": [self._report_view(row) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "model_used": False,
            }

    def get_quality_report(self, actor, report_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM agent_quality_reports WHERE id=?", (report_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("质量报告不存在", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            if row["company_id"] != book["company_id"]:
                raise AccountingError("质量报告不存在", 404)
            view = self._report_view(row)
            return {
                "report": view,
                "report_body": view["report"],
                "definitions": QUALITY_DEFINITIONS,
                "model_used": False,
            }

    # ------------------------------------------------------------- ops dashboard
    def ops_dashboard(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            scope = (book["firm_id"], book["company_id"], book_id)
            run_rows = conn.execute(
                "SELECT status, COUNT(*) AS total FROM agent_runs "
                "WHERE firm_id=? AND company_id=? AND book_id=? GROUP BY status",
                scope,
            ).fetchall()
            run_status = {
                status: 0
                for status in (
                    "running",
                    "completed",
                    "degraded",
                    "failed",
                    "taken_over",
                )
            }
            for row in run_rows:
                run_status[row["status"]] = row["total"]
            terminal = (
                run_status["completed"]
                + run_status["degraded"]
                + run_status["failed"]
                + run_status["taken_over"]
            )
            finding_rows = conn.execute(
                "SELECT status, action_kind, COUNT(*) AS total FROM agent_findings "
                "WHERE firm_id=? AND company_id=? AND book_id=? GROUP BY status, action_kind",
                scope,
            ).fetchall()
            finding_status = {}
            finding_total = 0
            auto_actions = 0
            manual_only = 0
            for row in finding_rows:
                finding_total += row["total"]
                if row["action_kind"]:
                    auto_actions += row["total"]
                else:
                    manual_only += row["total"]
                finding_status[row["status"]] = (
                    finding_status.get(row["status"], 0) + row["total"]
                )
            action_rows = conn.execute(
                "SELECT status, COUNT(*) AS total FROM agent_actions "
                "WHERE firm_id=? AND company_id=? AND book_id=? GROUP BY status",
                scope,
            ).fetchall()
            action_status = {
                status: 0
                for status in (
                    "prepared",
                    "confirming",
                    "confirmed",
                    "confirm_failed",
                    "expired",
                )
            }
            for row in action_rows:
                action_status[row["status"]] = row["total"]
            review_rows = conn.execute(
                "SELECT r.decision, COUNT(*) AS total FROM agent_reviews r "
                "JOIN agent_findings f ON f.id = r.finding_id "
                "WHERE f.firm_id=? AND f.company_id=? AND f.book_id=? GROUP BY r.decision",
                scope,
            ).fetchall()
            decision = {"acknowledged": 0, "rejected": 0, "corrected": 0}
            for row in review_rows:
                decision[row["decision"]] = row["total"]
            reviewed = sum(decision.values())
            latest_eval = conn.execute(
                "SELECT * FROM agent_eval_runs WHERE firm_id=? AND company_id=? "
                "AND book_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
                scope,
            ).fetchone()
            latest_batch = conn.execute(
                "SELECT * FROM agent_quality_batches WHERE firm_id=? AND company_id=? "
                "AND book_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
                scope,
            ).fetchone()
            latest_report = conn.execute(
                "SELECT * FROM agent_quality_reports WHERE firm_id=? AND company_id=? "
                "AND book_id=? ORDER BY generated_at DESC, version DESC LIMIT 1",
                scope,
            ).fetchone()
            batch_view = (
                self._batch_view(conn, latest_batch) if latest_batch is not None else None
            )
            eval_summary = None
            if latest_eval is not None:
                eval_result = json.loads(latest_eval["result_json"])
                eval_summary = {
                    "run_id": latest_eval["id"],
                    "set_id": latest_eval["set_id"],
                    "set_version": latest_eval["set_version"],
                    "status": latest_eval["status"],
                    "status_label": GATE_LABELS.get(latest_eval["status"], latest_eval["status"]),
                    "case_count": latest_eval["case_count"],
                    "accuracy": eval_result["metrics"]["accuracy"],
                    "recall": eval_result["metrics"]["recall"],
                    "false_block_rate": eval_result["metrics"]["false_block_rate"],
                    "false_accept_rate": eval_result["metrics"]["false_accept_rate"],
                    "confusion_matrix": eval_result["confusion_matrix"],
                    "result_sha256": latest_eval["result_sha256"],
                    "created_at": latest_eval["created_at"],
                }
            report_summary = None
            if latest_report is not None:
                report_summary = {
                    "id": latest_report["id"],
                    "period": latest_report["period"],
                    "version": latest_report["version"],
                    "status": latest_report["status"],
                    "status_label": GATE_LABELS.get(
                        latest_report["status"], latest_report["status"]
                    ),
                    "report_sha256": latest_report["report_sha256"],
                    "generated_at": latest_report["generated_at"],
                }
            return {
                "book_id": book_id,
                "generated_at": now(),
                "runs": {
                    "total": sum(run_status.values()),
                    "by_status": run_status,
                    "terminal": terminal,
                    "success_rate": _ratio(run_status["completed"], terminal),
                    "degraded_rate": _ratio(run_status["degraded"], terminal),
                    "failure_rate": _ratio(run_status["failed"], terminal),
                    "takeover_rate": _ratio(run_status["taken_over"], terminal),
                },
                "findings": {
                    "total": finding_total,
                    "by_status": finding_status,
                    "open": finding_status.get("suggested", 0)
                    + finding_status.get("manual_review", 0),
                    "with_actions": auto_actions,
                    "manual_only": manual_only,
                    "auto_share": _ratio(auto_actions, finding_total),
                },
                "actions": {
                    "total": sum(action_status.values()),
                    "by_status": action_status,
                    "confirmation_success_rate": _ratio(
                        action_status["confirmed"],
                        action_status["confirmed"]
                        + action_status["confirm_failed"],
                    ),
                },
                "reviews": {
                    "total": reviewed,
                    "by_decision": decision,
                    "accuracy": _ratio(
                        decision["acknowledged"] + decision["corrected"], reviewed
                    ),
                    "correction_rate": _ratio(decision["corrected"], reviewed),
                    "rejection_rate": _ratio(decision["rejected"], reviewed),
                },
                "quality_sampling": {
                    "latest_batch": batch_view,
                    "latest_report": report_summary,
                },
                "synthetic_evaluation": eval_summary,
                "cost_budget": self._gateway_status(),
                "definitions": QUALITY_DEFINITIONS,
                "gates": {
                    "quality_gate_required_for_expansion": True,
                    "auto_permission_grant": False,
                    "auto_l3_expansion": False,
                },
                "facts_only": True,
                "model_used": False,
                "automatic_actions": [],
                "auto_l3_enabled": False,
                "auto_permission_changes": [],
            }

    # ------------------------------------------------------------- audit replay
    def replay_run(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (run_id,)
            ).fetchone()
            if run is None:
                raise AccountingError("Agent 运行不存在", 404)
            book = self.access.book(conn, actor, run["book_id"], "read")
            if run["company_id"] != book["company_id"]:
                raise AccountingError("Agent 运行不存在", 404)
            scope = (book["firm_id"], book["company_id"], run["book_id"])
            steps = conn.execute(
                "SELECT * FROM agent_run_steps WHERE run_id=? ORDER BY sequence, id",
                (run_id,),
            ).fetchall()
            finding_rows = conn.execute(
                "SELECT f.* FROM agent_run_findings rf "
                "JOIN agent_findings f ON f.id = rf.finding_id "
                "WHERE rf.run_id=? ORDER BY f.created_at, f.id",
                (run_id,),
            ).fetchall()
            findings = []
            masked_total = 0
            for finding in finding_rows:
                reviews = conn.execute(
                    "SELECT * FROM agent_reviews WHERE finding_id=? ORDER BY created_at, id",
                    (finding["id"],),
                ).fetchall()
                actions = conn.execute(
                    "SELECT * FROM agent_actions WHERE finding_id=? ORDER BY created_at, id",
                    (finding["id"],),
                ).fetchall()
                action_views = []
                for action in actions:
                    receipts = conn.execute(
                        "SELECT * FROM agent_action_receipts WHERE action_id=? "
                        "ORDER BY created_at, id",
                        (action["id"],),
                    ).fetchall()
                    action_views.append(
                        {
                            "id": action["id"],
                            "finding_id": action["finding_id"],
                            "action_kind": action["action_kind"],
                            "status": action["status"],
                            "fingerprint": action["fingerprint"],
                            "preview": json.loads(action["preview_json"]),
                            "expected_suggestion_version": action[
                                "expected_suggestion_version"
                            ],
                            "expires_at": action["expires_at"],
                            "version": action["version"],
                            "result": json.loads(action["result_json"])
                            if action["result_json"]
                            else None,
                            "error": action["error"],
                            "created_by": action["created_by"],
                            "created_at": action["created_at"],
                            "confirmed_by": action["confirmed_by"],
                            "confirmed_at": action["confirmed_at"],
                            "receipts": [
                                {
                                    "id": receipt["id"],
                                    "idempotency_key": receipt["idempotency_key"],
                                    "status": receipt["status"],
                                    "result": json.loads(receipt["result_json"])
                                    if receipt["result_json"]
                                    else None,
                                    "error": receipt["error"],
                                    "actor_id": receipt["actor_id"],
                                    "created_at": receipt["created_at"],
                                }
                                for receipt in receipts
                            ],
                        }
                    )
                raw_finding = {
                    "id": finding["id"],
                    "task_type": finding["task_type"],
                    "dedup_key": finding["dedup_key"],
                    "status": finding["status"],
                    "confidence": finding["confidence"],
                    "confidence_band": finding["confidence_band"],
                    "rule_id": finding["rule_id"],
                    "title": finding["title"],
                    "summary": finding["summary"],
                    "source_type": finding["source_type"],
                    "source_ref": finding["source_ref"],
                    "payload": json.loads(finding["payload_json"]),
                    "evidence": json.loads(finding["evidence_json"]),
                    "action_kind": finding["action_kind"],
                    "requires_confirmation": bool(finding["requires_confirmation"]),
                    "automation_suggestion_id": finding["automation_suggestion_id"],
                    "exception_item_id": finding["exception_item_id"],
                    "result": json.loads(finding["result_json"])
                    if finding["result_json"]
                    else None,
                    "error": finding["error"],
                    "version": finding["version"],
                    "created_by": finding["created_by"],
                    "created_at": finding["created_at"],
                    "updated_at": finding["updated_at"],
                    "reviews": [
                        {
                            "id": review["id"],
                            "decision": review["decision"],
                            "note": review["note"],
                            "correction": json.loads(review["correction_json"] or "{}"),
                            "reviewer_id": review["reviewer_id"],
                            "created_at": review["created_at"],
                        }
                        for review in reviews
                    ],
                    "actions": action_views,
                }
                redacted_finding, finding_meta = redact_data(raw_finding)
                masked_total += finding_meta["masked_fields"]
                findings.append(redacted_finding)
            find_ids = [finding["id"] for finding in finding_rows]
            action_ids = [
                action["id"]
                for finding in findings
                for action in finding["actions"]
            ]
            events = []
            for event in conn.execute(
                "SELECT * FROM agent_events WHERE firm_id=? AND company_id=? AND book_id=? "
                "ORDER BY created_at, rowid",
                scope,
            ).fetchall():
                payload = json.loads(event["payload_json"] or "{}")
                related = event["run_id"] == run_id
                if not related and event["finding_id"] in find_ids:
                    related = True
                if not related and event["action_id"] and event["action_id"] in action_ids:
                    related = True
                if not related:
                    continue
                raw_event = {
                    "id": event["id"],
                    "event_type": event["event_type"],
                    "run_id": event["run_id"],
                    "finding_id": event["finding_id"],
                    "action_id": event["action_id"],
                    "note": event["note"],
                    "payload": payload,
                    "actor_id": event["actor_id"],
                    "created_at": event["created_at"],
                }
                redacted_event, event_meta = redact_data(raw_event)
                masked_total += event_meta["masked_fields"]
                events.append(redacted_event)
            audit_actions = conn.execute(
                "SELECT * FROM audit_events WHERE firm_id=? AND company_id=? AND book_id=? "
                "AND action LIKE 'agent.%' ORDER BY created_at, id",
                scope,
            ).fetchall()
            object_ids = {run_id} | set(find_ids) | {
                action["id"]
                for finding in findings
                for action in finding["actions"]
            } | {
                review["id"]
                for finding in findings
                for review in finding["reviews"]
            }
            audit = []
            for item in audit_actions:
                if item["object_id"] not in object_ids:
                    continue
                details, audit_meta = redact_data(json.loads(item["details"] or "{}"))
                masked_total += audit_meta["masked_fields"]
                audit.append(
                    {
                        "id": item["id"],
                        "action": item["action"],
                        "object_id": item["object_id"],
                        "user_id": item["user_id"],
                        "details": details,
                        "created_at": item["created_at"],
                    }
                )
            request = json.loads(run["request_json"] or "{}")
            request_redacted, request_meta = redact_data(request)
            masked_total += request_meta.get("masked_fields", 0)
            result = json.loads(run["result_json"]) if run["result_json"] else None
            summary = json.loads(run["summary_json"] or "{}")
            result, result_meta = redact_data(result)
            masked_total += result_meta["masked_fields"]
            summary, summary_meta = redact_data(summary)
            masked_total += summary_meta["masked_fields"]
            step_views = []
            for step in steps:
                raw_step = {
                    "id": step["id"],
                    "run_id": step["run_id"],
                    "sequence": step["sequence"],
                    "tool_name": step["tool_name"],
                    "action": step["action"],
                    "step_kind": step["action"],
                    "status": step["status"],
                    "detail": json.loads(step["detail_json"] or "{}"),
                    "payload": json.loads(step["detail_json"] or "{}"),
                    "created_at": step["created_at"],
                }
                redacted_step, step_meta = redact_data(raw_step)
                masked_total += step_meta["masked_fields"]
                step_views.append(redacted_step)
            exception_ids = sorted(
                {
                    finding["exception_item_id"]
                    for finding in findings
                    if finding["exception_item_id"]
                }
            )
            exception_items = []
            if exception_ids:
                placeholders = ",".join("?" for _ in exception_ids)
                for item in conn.execute(
                    f"SELECT id, book_id, source_type, source_id, source_ref, title, "
                    f"category, severity, status, priority, assignee_id, due_at, "
                    f"resolution_code, version FROM exception_pool_items "
                    f"WHERE id IN ({placeholders}) ORDER BY id",
                    exception_ids,
                ).fetchall():
                    raw_item = {
                        "id": item["id"],
                        "book_id": item["book_id"],
                        "source_type": item["source_type"],
                        "source_id": item["source_id"],
                        "source_ref": item["source_ref"],
                        "title": item["title"],
                        "category": item["category"],
                        "severity": item["severity"],
                        "status": item["status"],
                        "priority": item["priority"],
                        "assignee_id": item["assignee_id"],
                        "due_at": item["due_at"],
                        "resolution_code": item["resolution_code"],
                        "version": item["version"],
                    }
                    redacted_item, item_meta = redact_data(raw_item)
                    masked_total += item_meta["masked_fields"]
                    exception_items.append(redacted_item)
            snapshot_sha = _digest(
                {
                    "run_id": run["id"],
                    "steps": [
                        {
                            "sequence": step["sequence"],
                            "action": step["action"],
                            "tool_name": step["tool_name"],
                            "status": step["status"],
                            "detail": step["detail"],
                        }
                        for step in step_views
                    ],
                    "findings": [
                        {
                            "id": finding["id"],
                            "status": finding["status"],
                            "version": finding["version"],
                        }
                        for finding in findings
                    ],
                    "events": [event["id"] for event in events],
                    "audit": [item["id"] for item in audit],
                }
            )
            return {
                "run": {
                    "id": run["id"],
                    "book_id": run["book_id"],
                    "task_type": run["task_type"],
                    "status": run["status"],
                    "request": request_redacted,
                    "summary": summary,
                    "degraded_reason": run["degraded_reason"],
                    "result": result,
                    "created_by": run["created_by"],
                    "created_at": run["created_at"],
                    "finished_at": run["finished_at"],
                    "taken_over_by": run["taken_over_by"],
                    "taken_over_at": run["taken_over_at"],
                    "takeover_reason": run["takeover_reason"],
                },
                "steps": step_views,
                "findings": findings,
                "events": events,
                "audit": audit,
                "exception_items": exception_items,
                "model_gateway": self._gateway_status(),
                "replay_sha256": snapshot_sha,
                "replay_version": "agent-replay-v1",
                "redaction": {
                    "applied": True,
                    "policy": REDACTION_POLICY,
                    "masked_fields": masked_total,
                    "scope": "run request, steps, findings, actions, events, audit, exception items and stored sample snapshots",
                },
                "read_only": True,
                "model_used": False,
                "deterministic": True,
                "auto_permission_changes": [],
            }


def _validation_message(error: ValidationError) -> str:
    parts = []
    for item in error.errors()[:3]:
        location = ".".join(str(piece) for piece in item.get("loc", ()))
        message = item.get("msg", "invalid")
        parts.append(f"{location}: {message}" if location else message)
    return "；".join(parts) or "invalid"
