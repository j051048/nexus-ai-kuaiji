"""F4 出租车试点双轨并跑阶段判定脚本（确定性、只读、无模型、无网络）。

约束：
- 不生成、不虚构任何客户数据、签认或试点结果；输入必须是授权环境中采集的真实证据。
- 未取得客户授权、真实数据、签认阈值或切换/回滚方案时，输出 blocked（退出码 2），不计算达标结论。
- 合成/演示/测试来源的指标一律拒绝（退出码 1），不得冒充真实试点。
- 本脚本只给出“建议”，不修改任何配置、权限、L3 白名单或账务权威；L3 扩大与推广仍需人工审批。

OPT05 口径（v2）：
- 按法人、账套、期间、流程版本与样本唯一标识核算；比率由分子分母重算并与样本台账逐项核对。
- 分母固定包含失败、异常与转人工合格样本；展示自动直通排除原因与数量；无有效分母不得给结论。
- 流程历时（提交→批准）与有效工时分开；有效工时由任务开始/暂停/恢复/完成事件估计，
  排除等待（队列/客户补件/复核/机器）、切换后台/闲置与并行重复计时，缺历史证据留空并阻塞。
- 单月仅作观测，不给出扩大 L3/推广建议；连续双月才进入扩面判定。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "docs" / "pilot" / "templates"
DEFAULT_REGISTER = TEMPLATES / "f4_pilot_inputs_authorization.csv"
DEFAULT_THRESHOLDS = TEMPLATES / "f4_pilot_decision_thresholds.csv"
DEFAULT_METRICS = TEMPLATES / "f4_pilot_metrics.csv"
DEFAULT_SIGNOFFS = TEMPLATES / "f4_pilot_signoffs.csv"
DEFAULT_SCOPE = TEMPLATES / "f4_pilot_scope.csv"
DEFAULT_SAMPLES = TEMPLATES / "f4_pilot_samples.csv"
DEFAULT_WORKTIME = TEMPLATES / "f4_pilot_worktime_events.csv"
DEFAULT_EVIDENCE = TEMPLATES / "f4_pilot_evidence_manifest.csv"

SCHEMA = "f4-taxi-pilot-gate-v2"
CALIBER_VERSION = "2026-12-OPT05-v2"
AS_OF_TZ = timezone(timedelta(hours=8))
EXPECTED_REGISTER_IDS = tuple(f"F4-{index:02d}" for index in range(1, 19))
REQUIRED_SIGNOFF_IDS = ("F4S-01", "F4S-02", "F4S-03")
REQUIRED_THRESHOLD_KEYS = (
    "stp_pilot_min",
    "stp_expand_min",
    "exception_rate_max",
    "human_correction_rejection_max",
    "manual_time_reduction_min",
    "month_close_days_max",
    "unit_cost_max",
    "unauthorized_writes_max",
    "data_diff_cents_max",
)
THRESHOLD_OPERATORS = {
    "stp_pilot_min": ">=",
    "stp_expand_min": ">=",
    "exception_rate_max": "<=",
    "human_correction_rejection_max": "<=",
    "manual_time_reduction_min": ">=",
    "month_close_days_max": "<=",
    "unit_cost_max": "<=",
    "unauthorized_writes_max": "<=",
    "data_diff_cents_max": "<=",
}
RATIO_THRESHOLD_KEYS = {
    "stp_pilot_min",
    "stp_expand_min",
    "exception_rate_max",
    "human_correction_rejection_max",
    "manual_time_reduction_min",
}
INTEGER_THRESHOLD_KEYS = {"unauthorized_writes_max", "data_diff_cents_max"}

ACCEPTED_REGISTER_STATUSES = {"已提供", "已确认", "已签署"}
SIGNED_STATUS = "已签署"
ACK_STATUS = "已签认"
COLLECTED_STATUS = "已采集"
VERIFIED_STATUS = "已核验"
AUTHORIZED_STATUS = "已授权"
REAL_PROVENANCE = "authorized_real"
FORBIDDEN_PROVENANCE = {
    "synthetic",
    "demo",
    "sample",
    "test",
    "合成",
    "演示",
    "示例",
    "测试",
    "虚构",
}
PHASES = {"baseline", "pilot"}
RATIO_METRICS = {
    "straight_through_rate",
    "exception_rate",
    "human_correction_rejection_rate",
}
INTEGER_METRICS = {"unauthorized_writes", "data_diff_cents"}
BASELINE_METRIC = "manual_minutes_per_document"
PILOT_METRICS = (
    "straight_through_rate",
    "exception_rate",
    "manual_minutes_per_document",
    "month_close_days",
    "unit_cost",
    "human_correction_rejection_rate",
    "unauthorized_writes",
    "data_diff_cents",
)
METRIC_LABELS = {
    "straight_through_rate": "自动直通率",
    "exception_rate": "异常率",
    "manual_minutes_per_document": "人工单证有效工时（分钟/单证）",
    "month_close_days": "月结关账工作日",
    "unit_cost": "单位成本（元/单证）",
    "human_correction_rejection_rate": "人工改动/驳回率",
    "unauthorized_writes": "越权写入次数（护栏）",
    "data_diff_cents": "月结后对账差异（分，护栏）",
}
PRIMARY_CHECK_KEYS = {
    "stp_pilot",
    "exception_rate",
    "manual_time_reduction",
    "month_close_days",
    "unit_cost",
    "human_correction_rejection",
}
GUARDRAIL_CHECK_KEYS = {"unauthorized_writes", "data_diff_cents"}
PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
BOOL_TRUE = "是"
BOOL_FALSE = "否"
SOURCE_KINDS = {"system", "manual"}
EFFECTIVE_CATEGORIES = {"offline", "work", "rework", "temp_support", "mandatory_review"}
WAIT_CATEGORIES = (
    "wait_queue",
    "wait_customer",
    "wait_machine",
    "wait_review",
    "idle",
    "background",
)
ALLOWED_CATEGORIES = EFFECTIVE_CATEGORIES | set(WAIT_CATEGORIES)
EVENT_TYPES = {"start", "pause", "resume", "complete"}
MAX_ACTIVE_SECONDS = 7200.0
DEFAULT_AS_OF = date(2026, 12, 16)

REGISTER_COLUMNS = (
    "item_id",
    "category",
    "item",
    "responsible_party",
    "format_requirement",
    "due_relative_to_T",
    "status",
    "evidence_ref",
    "note",
)
THRESHOLD_COLUMNS = (
    "threshold_id",
    "threshold_key",
    "metric",
    "operator",
    "proposed_target",
    "approved_target",
    "approved_by",
    "approved_at",
    "evidence_ref",
    "status",
    "source_basis",
)
METRIC_COLUMNS = (
    "record_id",
    "phase",
    "period",
    "company_id",
    "book_id",
    "process_version",
    "metric",
    "value",
    "numerator",
    "denominator",
    "unit",
    "source_endpoint_or_export",
    "source_ref",
    "evidence_ref",
    "authorization_ref",
    "provenance",
    "collected_by",
    "collected_at",
    "updated_at",
    "status",
    "note",
)
SIGNOFF_COLUMNS = (
    "signoff_id",
    "item",
    "required_signers",
    "gate_required",
    "signed_by",
    "signed_at",
    "evidence_ref",
    "status",
    "note",
)
SCOPE_COLUMNS = (
    "scope_id",
    "phase",
    "period",
    "company_id",
    "company_name",
    "book_id",
    "process_version",
    "authorization_ref",
    "authorized_from",
    "authorized_to",
    "status",
    "evidence_ref",
    "note",
)
SAMPLE_COLUMNS = (
    "sample_id",
    "phase",
    "company_id",
    "book_id",
    "period",
    "process_version",
    "document_type",
    "source_kind",
    "automated_handling",
    "first_pass",
    "formal_completion",
    "exception",
    "manual_change",
    "rejection",
    "straight_through",
    "submitted_at",
    "approved_at",
    "authorization_ref",
    "evidence_ref",
    "provenance",
    "status",
    "note",
)
WORKTIME_COLUMNS = (
    "event_id",
    "sample_id",
    "phase",
    "company_id",
    "book_id",
    "period",
    "process_version",
    "operator_ref",
    "task_ref",
    "event_type",
    "event_time",
    "category",
    "authorization_ref",
    "evidence_ref",
    "provenance",
    "status",
    "note",
)
EVIDENCE_COLUMNS = (
    "evidence_id",
    "evidence_ref",
    "kind",
    "source_system",
    "collected_by",
    "collected_at",
    "sha256",
    "authorization_ref",
    "provenance",
    "independent",
    "status",
    "note",
)
SAMPLE_FLAG_FIELDS = (
    "automated_handling",
    "first_pass",
    "formal_completion",
    "exception",
    "manual_change",
    "rejection",
    "straight_through",
)
EXCLUSION_REASON_LABELS = {
    "manual_source": "人工来源（非系统生成，不计自动直通）",
    "not_automated": "未经系统自动处理",
    "not_first_pass": "非一次通过",
    "not_formal_completion": "未正式完成（已记账凭证未形成）",
    "exception_recorded": "登记异常",
    "manual_change": "人工改动",
    "rejected": "曾被驳回",
}

DECISION_LABELS = {
    "expand_l3_recommended": "建议在人工批准后按白名单小范围扩大 L3 并推进推广（连续两月达标）",
    "rollout_recommended_without_l3": "建议推广但暂不扩大 L3（STP 未达扩 L3 目标或未连续两月达扩面目标）",
    "extend_pilot_recommended": "建议延长试点并整改，不扩大 L3、不推广",
    "single_month_observation_only": "单月观测：不扩大 L3、不推广；需连续第二个月达标后再评估",
    "rollback_recommended": "建议回滚或停止试点并整改（触发硬性护栏）",
}
BASE_POLICY = {
    "model_used": False,
    "deterministic": True,
    "real_data_required": True,
    "auto_config_changes": [],
    "auto_l3_enable": False,
    "auto_permission_changes": [],
    "requires_human_approval": True,
    "caliber_version": CALIBER_VERSION,
}


class SchemaError(Exception):
    """CSV 文件缺失或表头不符合模板。"""


def _read_csv(path: Path, required_columns: tuple[str, ...]) -> list[dict[str, str]]:
    if not path.exists():
        raise SchemaError(f"文件不存在：{path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise SchemaError(f"CSV 缺少表头：{path}")
        missing = [column for column in required_columns if column not in reader.fieldnames]
        if missing:
            raise SchemaError(f"{path.name} 缺少列：{', '.join(missing)}")
        rows: list[dict[str, str]] = []
        for raw in reader:
            clean = {key: (value or "").strip() for key, value in raw.items() if key is not None}
            if any(clean.values()):
                rows.append(clean)
        return rows


def _float_or_none(text: Any) -> float | None:
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _parse_as_of(text: str | date | None) -> date:
    if text is None:
        return DEFAULT_AS_OF
    if isinstance(text, date):
        return text
    parsed = _parse_date(text)
    if parsed is None:
        raise SchemaError(f"as_of 非日期：{text!r}")
    return parsed


def _parse_date(text: str) -> date | None:
    raw = str(text or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ].*)?", raw):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except (TypeError, ValueError):
        return None


def _parse_datetime(text: str) -> datetime | None:
    raw = str(text).strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=AS_OF_TZ)
    return parsed


def _period_index(period: str) -> int:
    year, month = period.split("-")
    return int(year) * 12 + int(month)


def _is_future_period(period: str, as_of: date) -> bool:
    return _period_index(period) > _period_index(f"{as_of.year:04d}-{as_of.month:02d}")


def _next_period(period: str) -> str:
    year, month = int(period[:4]), int(period[5:7])
    if month == 12:
        return f"{year + 1:04d}-01"
    return f"{year:04d}-{month + 1:02d}"


def _period_bounds(period: str) -> tuple[date, date]:
    year, month = int(period[:4]), int(period[5:7])
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        end = date(year, month + 1, 1) - timedelta(days=1)
    return start, end


def _period_from_datetime(value: datetime) -> str:
    local = value.astimezone(AS_OF_TZ)
    return f"{local.year:04d}-{local.month:02d}"


def _validate_register(rows: list[dict[str, str]]) -> list[str]:
    by_id = {row.get("item_id", "").strip(): row for row in rows if row.get("item_id")}
    missing: list[str] = []
    for item_id in EXPECTED_REGISTER_IDS:
        row = by_id.get(item_id)
        if row is None:
            missing.append(item_id)
            continue
        if row.get("status", "") not in ACCEPTED_REGISTER_STATUSES:
            missing.append(item_id)
            continue
        if not row.get("evidence_ref", ""):
            missing.append(item_id)
    return missing


def _validate_signoffs(
    rows: list[dict[str, str]],
    as_of: date | None = None,
) -> tuple[list[str], dict[str, Any]]:
    by_id = {row.get("signoff_id", "").strip(): row for row in rows if row.get("signoff_id")}
    unsigned: list[str] = []
    records: dict[str, Any] = {}
    errors: list[str] = []
    for signoff_id in REQUIRED_SIGNOFF_IDS:
        row = by_id.get(signoff_id)
        if row is None:
            unsigned.append(signoff_id)
            continue
        missing_fields = [
            field for field in ("signed_by", "signed_at", "evidence_ref") if not row.get(field, "")
        ]
        if row.get("status", "") != SIGNED_STATUS or missing_fields:
            unsigned.append(signoff_id)
            continue
        signed_date = _parse_date(row["signed_at"])
        if signed_date is None:
            errors.append(f"签认 {signoff_id} 的 signed_at 非有效 ISO 日期：{row['signed_at']!r}")
            continue
        if as_of is not None and signed_date > as_of:
            errors.append(f"签认 {signoff_id} 的 signed_at 晚于评估基准日 {as_of}：{signed_date}")
            continue
        records[signoff_id] = {
            "signed_by": row["signed_by"],
            "signed_at": row["signed_at"],
            "evidence_ref": row["evidence_ref"],
        }
    if len(records) == len(REQUIRED_SIGNOFF_IDS):
        signers = {rec["signed_by"].strip() for rec in records.values() if rec["signed_by"].strip()}
        if len(signers) < 2:
            errors.append(
                f"必签项 {', '.join(REQUIRED_SIGNOFF_IDS)} 不得全部由同一人（{next(iter(signers), '')}）包办签署，须保持独立多岗签认"
            )
    optional = {
        row.get("signoff_id", ""): row.get("status", "")
        for row in rows
        if row.get("signoff_id") and row.get("gate_required", "") != "是"
    }
    return unsigned, {"gate_signoffs": records, "optional_signoffs": optional, "errors": errors}


def _parse_thresholds(
    rows: list[dict[str, str]],
) -> tuple[dict[str, float], list[str], list[str]]:
    by_key = {row.get("threshold_key", "").strip(): row for row in rows if row.get("threshold_key")}
    values: dict[str, float] = {}
    unsigned: list[str] = []
    errors: list[str] = []
    for key in REQUIRED_THRESHOLD_KEYS:
        row = by_key.get(key)
        if row is None:
            unsigned.append(key)
            continue
        approved = row.get("approved_target", "").strip()
        if (
            row.get("status", "") != ACK_STATUS
            or not approved
            or not row.get("approved_by", "")
            or not row.get("approved_at", "")
            or not row.get("evidence_ref", "")
        ):
            unsigned.append(key)
            continue
        operator = row.get("operator", "").strip()
        if operator != THRESHOLD_OPERATORS[key]:
            errors.append(f"阈值 {key} 操作符应为 {THRESHOLD_OPERATORS[key]}，实际为 {operator!r}")
            continue
        value = _float_or_none(approved)
        if value is None:
            errors.append(f"阈值 {key} 的 approved_target 非数值：{approved!r}")
            continue
        if key in RATIO_THRESHOLD_KEYS and not 0 <= value <= 1:
            errors.append(f"阈值 {key} 应在 0–1 之间：{value}")
            continue
        if key in INTEGER_THRESHOLD_KEYS and (value < 0 or int(value) != value):
            errors.append(f"阈值 {key} 应为非负整数：{value}")
            continue
        if key in {"month_close_days_max", "unit_cost_max"} and value < 0:
            errors.append(f"阈值 {key} 不应为负数：{value}")
            continue
        values[key] = value
    if (
        "stp_pilot_min" in values
        and "stp_expand_min" in values
        and values["stp_pilot_min"] > values["stp_expand_min"]
    ):
        errors.append("stp_pilot_min 不得大于 stp_expand_min")
    return values, unsigned, errors


def _record_evidence_use(
    usage: dict[str, str], evidence_ref: str, owner: str, errors: list[str]
) -> None:
    if not evidence_ref:
        return
    previous = usage.get(evidence_ref)
    if previous is not None and previous != owner:
        errors.append(
            f"同一证据 {evidence_ref} 被重复引用：{previous} 与 {owner}；"
            "同一证据不得重复作为独立证据凑数"
        )
        return
    usage[evidence_ref] = owner


def _parse_evidence(
    rows: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    evidence: dict[str, dict[str, Any]] = {}
    pending: list[str] = []
    errors: list[str] = []
    seen_sha: dict[str, str] = {}
    seen_ids: set[str] = set()
    for index, row in enumerate(rows, start=2):
        evidence_id = row.get("evidence_id", "") or f"row{index}"
        ref = row.get("evidence_ref", "").strip()
        if not ref:
            errors.append(f"证据行 {evidence_id} 缺少 evidence_ref")
            continue
        if evidence_id in seen_ids:
            errors.append(f"证据编号重复：{evidence_id}")
            continue
        seen_ids.add(evidence_id)
        provenance = row.get("provenance", "").strip()
        if provenance in FORBIDDEN_PROVENANCE or provenance.lower() in FORBIDDEN_PROVENANCE:
            errors.append(
                f"证据 {ref} provenance={provenance!r}：合成/演示/测试证据不得作为试点证据"
            )
            continue
        if provenance != REAL_PROVENANCE:
            errors.append(f"证据 {ref} provenance 必须为 {REAL_PROVENANCE}，实际为 {provenance!r}")
            continue
        if row.get("status", "").strip() != VERIFIED_STATUS:
            pending.append(ref)
            continue
        if row.get("independent", "").strip() != BOOL_TRUE:
            errors.append(
                f"证据 {ref} 缺少独立证据标识（independent 必须为“是”）；不得仅手填 authorized_real"
            )
            continue
        required = (
            "kind",
            "source_system",
            "collected_by",
            "collected_at",
            "sha256",
            "authorization_ref",
        )
        missing = [field for field in required if not row.get(field, "").strip()]
        if missing:
            errors.append(f"证据 {ref} 缺少字段：{', '.join(missing)}")
            continue
        sha = row.get("sha256", "").strip().lower()
        if not SHA256_RE.match(sha):
            errors.append(f"证据 {ref} sha256 必须为 64 位小写十六进制")
            continue
        if ref in evidence:
            errors.append(f"证据引用重复：{ref}")
            continue
        if sha in seen_sha and seen_sha[sha] != ref:
            errors.append(
                f"重复证据内容：{ref} 与 {seen_sha[sha]} 的 sha256 相同，不得重复引用同一证据"
            )
            continue
        seen_sha[sha] = ref
        evidence[ref] = {
            "evidence_id": evidence_id,
            "kind": row["kind"],
            "source_system": row["source_system"],
            "collected_by": row["collected_by"],
            "collected_at": row["collected_at"],
            "sha256": sha,
            "authorization_ref": row["authorization_ref"].strip(),
        }
    return evidence, pending, errors


def _parse_scope(
    rows: list[dict[str, str]],
    evidence: dict[str, dict[str, Any]],
    f4_01_ref: str,
    as_of: date,
) -> tuple[dict[tuple[str, str, str, str, str], dict[str, Any]], list[str], list[str]]:
    scopes: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    pending: list[str] = []
    errors: list[str] = []
    for row in rows:
        phase = row.get("phase", "").strip()
        period = row.get("period", "").strip()
        company_id = row.get("company_id", "").strip()
        book_id = row.get("book_id", "").strip()
        process_version = row.get("process_version", "").strip()
        authorization_ref = row.get("authorization_ref", "").strip()
        evidence_ref = row.get("evidence_ref", "").strip()
        label = f"{company_id or '?'}/{book_id or '?'}/{period or '?'}"
        if row.get("status", "").strip() != AUTHORIZED_STATUS or not all(
            (phase, period, company_id, book_id, process_version, authorization_ref, evidence_ref)
        ):
            pending.append(f"scope:{label}")
            continue
        if phase not in PHASES:
            errors.append(f"范围 {label} phase 必须为 baseline 或 pilot：{phase!r}")
            continue
        if not PERIOD_RE.match(period):
            errors.append(f"范围 {label} period 必须为 YYYY-MM：{period!r}")
            continue
        if _is_future_period(period, as_of):
            errors.append(f"范围 {label} 为未来期 {period}，不得作为试点证据")
            continue
        start_date = _parse_date(row.get("authorized_from", ""))
        end_date = _parse_date(row.get("authorized_to", ""))
        if start_date is None or end_date is None or end_date < start_date:
            errors.append(f"范围 {label} 授权起止日期无效")
            continue
        period_start, period_end = _period_bounds(period)
        if period_end < start_date or period_start > end_date:
            errors.append(f"范围 {label} 的期间 {period} 不在授权有效期 {start_date}–{end_date} 内")
            continue
        if f4_01_ref and authorization_ref != f4_01_ref:
            errors.append(
                f"错误授权：范围 {label} 的 authorization_ref={authorization_ref!r} "
                "与 F4-01 授权书证据不一致"
            )
            continue
        if evidence_ref not in evidence:
            errors.append(f"范围 {label} 引用的独立证据 {evidence_ref!r} 未在证据清单核验")
            continue
        if evidence[evidence_ref]["authorization_ref"] != authorization_ref:
            errors.append(f"范围 {label} 的证据授权引用与 authorization_ref 不一致")
            continue
        key = (phase, period, company_id, book_id, process_version)
        if key in scopes:
            errors.append(f"范围重复：{label} phase={phase}")
            continue
        scopes[key] = {
            "company_id": company_id,
            "book_id": book_id,
            "period": period,
            "phase": phase,
            "process_version": process_version,
            "authorization_ref": authorization_ref,
            "evidence_ref": evidence_ref,
        }
    return scopes, pending, errors


def _validate_provenance(
    record_id: str, row: dict[str, str], errors: list[str]
) -> tuple[bool, str, str]:
    provenance = row.get("provenance", "").strip()
    status = row.get("status", "").strip()
    if provenance:
        lowered = provenance.lower()
        if provenance in FORBIDDEN_PROVENANCE or lowered in FORBIDDEN_PROVENANCE:
            errors.append(
                f"记录 {record_id} provenance={provenance!r}：合成/演示/测试数据不得作为试点证据"
            )
            return False, provenance, status
        if provenance != REAL_PROVENANCE:
            errors.append(
                f"记录 {record_id} provenance 必须为 {REAL_PROVENANCE}，实际为 {provenance!r}"
            )
            return False, provenance, status
    return True, provenance, status


def _parse_metrics(
    rows: list[dict[str, str]],
    *,
    scopes: dict[tuple[str, str, str, str, str], dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
    as_of: date,
    usage: dict[str, str],
) -> tuple[dict[tuple[str, str, str, str, str, str], dict[str, Any]], list[str], list[str]]:
    records: dict[tuple[str, str, str, str, str, str], dict[str, Any]] = {}
    pending: list[str] = []
    errors: list[str] = []
    seen_record_ids: set[str] = set()
    for index, row in enumerate(rows, start=2):
        record_id = row.get("record_id", "") or f"row{index}"
        if record_id in seen_record_ids:
            errors.append(f"指标行 record_id 重复：{record_id}")
            continue
        seen_record_ids.add(record_id)
        provenance_ok, provenance, status = _validate_provenance(record_id, row, errors)
        if not provenance_ok:
            continue
        if not provenance or status != COLLECTED_STATUS:
            pending.append(record_id)
            continue
        phase = row.get("phase", "").strip()
        period = row.get("period", "").strip()
        company_id = row.get("company_id", "").strip()
        book_id = row.get("book_id", "").strip()
        process_version = row.get("process_version", "").strip()
        metric = row.get("metric", "").strip()
        if phase not in PHASES:
            errors.append(f"指标行 {record_id} phase 必须为 baseline 或 pilot：{phase!r}")
            continue
        if not PERIOD_RE.match(period):
            errors.append(f"指标行 {record_id} period 必须为 YYYY-MM：{period!r}")
            continue
        if _is_future_period(period, as_of):
            errors.append(f"指标行 {record_id} 为未来期 {period}，不得作为试点证据")
            continue
        if not metric:
            errors.append(f"指标行 {record_id} 缺少 metric")
            continue
        for field, value in (
            ("company_id", company_id),
            ("book_id", book_id),
            ("process_version", process_version),
        ):
            if not value:
                errors.append(f"指标行 {record_id} 缺少 {field}，无法按法人/账套/流程版本核算")
        if not all((company_id, book_id, process_version)):
            continue
        scope_key = (phase, period, company_id, book_id, process_version)
        scope = scopes.get(scope_key)
        if scope is None:
            errors.append(
                f"指标行 {record_id} 的法人/账套/期间/流程版本 "
                f"{company_id}/{book_id}/{period}/{process_version} 不在已授权范围（混合法人/账套或未授权）"
            )
            continue
        authorization_ref = row.get("authorization_ref", "").strip()
        if authorization_ref != scope["authorization_ref"]:
            errors.append(
                f"错误授权：指标行 {record_id} authorization_ref={authorization_ref!r} "
                f"与授权范围不一致（应为 {scope['authorization_ref']!r}）"
            )
            continue
        source_ref = row.get("source_ref", "").strip()
        source_endpoint = row.get("source_endpoint_or_export", "").strip()
        evidence_ref = row.get("evidence_ref", "").strip()
        if not source_ref or not source_endpoint:
            errors.append(
                f"指标行 {record_id} 缺少 source_ref 或 source_endpoint_or_export，证据不可追溯"
            )
            continue
        if not evidence_ref:
            errors.append(f"指标行 {record_id} 缺少 evidence_ref，不得仅手填 authorized_real")
            continue
        evidence_entry = evidence.get(evidence_ref)
        if evidence_entry is None:
            errors.append(
                f"指标行 {record_id} 引用的独立证据 {evidence_ref!r} 未在证据清单核验；"
                "仅手填 authorized_real 无独立证据不得采信"
            )
            continue
        if evidence_entry["authorization_ref"] != authorization_ref:
            errors.append(f"指标行 {record_id} 的证据授权引用与 authorization_ref 不一致")
            continue
        _record_evidence_use(usage, evidence_ref, f"指标行 {record_id}", errors)
        updated_at = row.get("updated_at", "").strip()
        if _parse_datetime(updated_at) is None:
            errors.append(
                f"指标行 {record_id} 缺少或非法的 updated_at（来源更新时间）：{updated_at!r}"
            )
            continue
        if (
            not row.get("collected_by", "").strip()
            or _parse_datetime(row.get("collected_at", "")) is None
        ):
            errors.append(f"指标行 {record_id} 缺少 collected_by 或 collected_at")
            continue
        value = _float_or_none(row.get("value", ""))
        if value is None:
            errors.append(
                f"指标行 {record_id} 的 value 非数值（NaN/Infinity 或空）：{row.get('value', '')!r}"
            )
            continue
        numerator = _float_or_none(row.get("numerator", ""))
        denominator = _float_or_none(row.get("denominator", ""))
        if numerator is None or denominator is None:
            errors.append(
                f"指标行 {record_id} 缺少可核对的分子/分母（分母为空不得计为 0）："
                f"numerator={row.get('numerator', '')!r}, denominator={row.get('denominator', '')!r}"
            )
            continue
        if denominator <= 0 or int(denominator) != denominator:
            errors.append(f"指标行 {record_id} 分母必须为正整数：{denominator}")
            continue
        if numerator < 0:
            errors.append(f"指标行 {record_id} 分子不得为负数：{numerator}")
            continue
        expected = numerator / denominator
        if abs(value - expected) > 0.0001 + 1e-9:
            errors.append(
                f"矛盾输入：指标行 {record_id} {metric} value={value} 与 "
                f"numerator/denominator={numerator}/{denominator}={expected:.6f} 不一致"
            )
            continue
        if metric in RATIO_METRICS and not 0 <= value <= 1:
            errors.append(f"指标行 {record_id} {metric} 应在 0–1 之间：{value}")
            continue
        if metric in RATIO_METRICS and numerator > denominator:
            errors.append(
                f"指标行 {record_id} {metric} 分子不得大于分母：{numerator}>{denominator}"
            )
            continue
        if metric in INTEGER_METRICS and (value < 0 or int(value) != value):
            errors.append(f"指标行 {record_id} {metric} 应为非负整数：{value}")
            continue
        if metric in {"month_close_days", BASELINE_METRIC, "unit_cost"} and value < 0:
            errors.append(f"指标行 {record_id} {metric} 不应为负数：{value}")
            continue
        key = (*scope_key, metric)
        if key in records:
            errors.append(
                f"指标 {phase}/{period}/{company_id}/{book_id}/{metric} 重复："
                f"{records[key]['record_id']} 与 {record_id}"
            )
            continue
        records[key] = {
            "value": value,
            "numerator": numerator,
            "denominator": int(denominator),
            "record_id": record_id,
            "source_ref": source_ref,
            "source_endpoint": source_endpoint,
            "evidence_ref": evidence_ref,
            "authorization_ref": authorization_ref,
            "updated_at": updated_at,
            "unit": row.get("unit", "").strip(),
        }
    return records, pending, errors


def _parse_samples(
    rows: list[dict[str, str]],
    *,
    scopes: dict[tuple[str, str, str, str, str], dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
    as_of: date,
    usage: dict[str, str],
) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    samples: dict[str, dict[str, Any]] = {}
    pending: list[str] = []
    errors: list[str] = []
    for index, row in enumerate(rows, start=2):
        sample_id = row.get("sample_id", "") or f"row{index}"
        provenance_ok, provenance, status = _validate_provenance(sample_id, row, errors)
        if not provenance_ok:
            continue
        if not provenance or status != COLLECTED_STATUS:
            pending.append(sample_id)
            continue
        phase = row.get("phase", "").strip()
        period = row.get("period", "").strip()
        company_id = row.get("company_id", "").strip()
        book_id = row.get("book_id", "").strip()
        process_version = row.get("process_version", "").strip()
        if phase not in PHASES:
            errors.append(f"样本 {sample_id} phase 必须为 baseline 或 pilot：{phase!r}")
            continue
        if not PERIOD_RE.match(period):
            errors.append(f"样本 {sample_id} period 必须为 YYYY-MM：{period!r}")
            continue
        if _is_future_period(period, as_of):
            errors.append(f"样本 {sample_id} 为未来期 {period}，不得作为试点证据")
            continue
        scope = scopes.get((phase, period, company_id, book_id, process_version))
        if scope is None:
            errors.append(
                f"样本 {sample_id} 的法人/账套/期间/流程版本 "
                f"{company_id}/{book_id}/{period}/{process_version} 不在已授权范围（混合法人/账套或未授权）"
            )
            continue
        authorization_ref = row.get("authorization_ref", "").strip()
        if authorization_ref != scope["authorization_ref"]:
            errors.append(
                f"错误授权：样本 {sample_id} authorization_ref={authorization_ref!r} "
                f"与授权范围不一致（应为 {scope['authorization_ref']!r}）"
            )
            continue
        evidence_ref = row.get("evidence_ref", "").strip()
        evidence_entry = evidence.get(evidence_ref) if evidence_ref else None
        if evidence_entry is None:
            errors.append(
                f"样本 {sample_id} 引用的独立证据 {evidence_ref!r} 未在证据清单核验；"
                "仅手填 authorized_real 无独立证据不得采信"
            )
            continue
        if evidence_entry["authorization_ref"] != authorization_ref:
            errors.append(f"样本 {sample_id} 的证据授权引用与 authorization_ref 不一致")
            continue
        _record_evidence_use(usage, evidence_ref, f"样本 {sample_id}", errors)
        source_kind = row.get("source_kind", "").strip()
        if source_kind not in SOURCE_KINDS:
            errors.append(f"样本 {sample_id} source_kind 必须为 system 或 manual：{source_kind!r}")
            continue
        flags: dict[str, str] = {}
        bad_flag = False
        for field in SAMPLE_FLAG_FIELDS:
            flag = row.get(field, "").strip()
            if flag not in {BOOL_TRUE, BOOL_FALSE}:
                errors.append(f"样本 {sample_id} {field} 必须为 是/否：{flag!r}")
                bad_flag = True
            flags[field] = flag
        if bad_flag:
            continue
        if flags["automated_handling"] == BOOL_TRUE and source_kind != "system":
            errors.append(
                f"矛盾输入：样本 {sample_id} 为人工来源（source_kind={source_kind}），"
                "人工全程录入即使零驳回也不得计自动处理/自动直通"
            )
            continue
        if flags["straight_through"] == BOOL_TRUE:
            required_true = (
                source_kind == "system",
                flags["automated_handling"] == BOOL_TRUE,
                flags["first_pass"] == BOOL_TRUE,
                flags["formal_completion"] == BOOL_TRUE,
                flags["exception"] == BOOL_FALSE,
                flags["manual_change"] == BOOL_FALSE,
                flags["rejection"] == BOOL_FALSE,
            )
            if not all(required_true):
                errors.append(
                    f"矛盾输入：样本 {sample_id} straight_through=是 但来源/自动处理/一次通过/正式完成/"
                    "异常/人工改动/驳回事实不满足自动直通口径"
                )
                continue
        if flags["first_pass"] == BOOL_TRUE and (
            flags["formal_completion"] != BOOL_TRUE
            or flags["exception"] == BOOL_TRUE
            or flags["manual_change"] == BOOL_TRUE
            or flags["rejection"] == BOOL_TRUE
        ):
            errors.append(
                f"矛盾输入：样本 {sample_id} first_pass=是 但未正式完成或存在异常/人工改动/驳回"
            )
            continue
        if flags["rejection"] == BOOL_TRUE and flags["formal_completion"] == BOOL_TRUE:
            errors.append(f"矛盾输入：样本 {sample_id} 被驳回却标记 formal_completion=是")
            continue
        if flags["exception"] == BOOL_TRUE and flags["first_pass"] == BOOL_TRUE:
            errors.append(f"矛盾输入：样本 {sample_id} 登记异常却标记 first_pass=是")
            continue
        if flags["manual_change"] == BOOL_TRUE and flags["first_pass"] == BOOL_TRUE:
            errors.append(f"矛盾输入：样本 {sample_id} 人工改动却标记 first_pass=是")
            continue
        submitted_at = _parse_datetime(row.get("submitted_at", ""))
        approved_at = _parse_datetime(row.get("approved_at", ""))
        if submitted_at is None or approved_at is None:
            errors.append(f"样本 {sample_id} 缺少合法的 submitted_at/approved_at")
            continue
        if approved_at < submitted_at:
            errors.append(f"样本 {sample_id} approved_at 早于 submitted_at")
            continue
        if _period_from_datetime(submitted_at) != period:
            errors.append(
                f"样本 {sample_id} 提交时间所属期间 {_period_from_datetime(submitted_at)} "
                f"与 period={period} 不一致"
            )
            continue
        if sample_id in samples:
            errors.append(f"样本唯一标识重复：{sample_id}")
            continue
        samples[sample_id] = {
            "sample_id": sample_id,
            "phase": phase,
            "period": period,
            "company_id": company_id,
            "book_id": book_id,
            "process_version": process_version,
            "document_type": row.get("document_type", "").strip(),
            "source_kind": source_kind,
            **flags,
            "submitted_at": submitted_at,
            "approved_at": approved_at,
            "process_elapsed_seconds": (approved_at - submitted_at).total_seconds(),
            "authorization_ref": authorization_ref,
            "evidence_ref": evidence_ref,
        }
    return samples, pending, errors


def _estimate_task(
    task_label: str,
    events: list[dict[str, Any]],
    errors: list[str],
) -> dict[str, Any] | None:
    sorted_events = sorted(events, key=lambda item: item["event_time"])
    if not sorted_events or sorted_events[0]["event_type"] != "start":
        errors.append(f"工时任务 {task_label} 缺少 start 开始事件")
        return None
    if sorted_events[-1]["event_type"] != "complete":
        errors.append(f"工时任务 {task_label} 缺少 complete 完成事件，有效工时留空")
        return None
    expected_next = {
        "start": {"pause", "complete"},
        "resume": {"pause", "complete"},
        "pause": {"resume", "complete"},
        "complete": set(),
    }
    state = "start"
    for event in sorted_events[1:]:
        event_type = event["event_type"]
        if event_type not in expected_next.get(state, set()):
            errors.append(
                f"工时任务 {task_label} 事件顺序非法：{state} 后出现 {event_type}（{event['event_id']}）"
            )
            return None
        state = event_type
    active_by_category: dict[str, float] = {}
    waiting_by_category: dict[str, float] = {}
    idle_excluded = 0.0
    active_segments: list[tuple[datetime, datetime]] = []
    labor_segments = []
    for current, following in zip(sorted_events, sorted_events[1:]):
        delta = (following["event_time"] - current["event_time"]).total_seconds()
        if delta < 0:
            errors.append(f"工时任务 {task_label} 事件时间倒序：{current['event_id']}")
            return None
        category = current["category"]
        if current["event_type"] in {"start", "resume"}:
            if category not in EFFECTIVE_CATEGORIES:
                errors.append(
                    f"工时任务 {task_label} 的 {current['event_type']} 事件类别必须为有效工作类别"
                    f"（offline/work/rework/temp_support/mandatory_review），实际为 {category!r}"
                )
                return None
        elif current["event_type"] == "pause":
            if category in EFFECTIVE_CATEGORIES:
                errors.append(
                    f"工时任务 {task_label} 的 pause 事件必须标示等待/闲置/后台类别，实际为 {category!r}"
                )
                return None
        if current["event_type"] in {"start", "resume"}:
            if category in EFFECTIVE_CATEGORIES:
                capped = delta
                if capped > MAX_ACTIVE_SECONDS:
                    excess = capped - MAX_ACTIVE_SECONDS
                    idle_excluded += excess
                    waiting_by_category["idle"] = waiting_by_category.get("idle", 0.0) + excess
                    capped = MAX_ACTIVE_SECONDS
                active_by_category[category] = active_by_category.get(category, 0.0) + capped
                if capped > 0:
                    active_segments.append(
                        (current["event_time"], current["event_time"] + timedelta(seconds=capped))
                    )
                    labor_segments.append((*active_segments[-1], category))
        else:
            waiting_by_category[category] = waiting_by_category.get(category, 0.0) + delta
    effective_seconds = sum(active_by_category.values())
    return {
        "effective_seconds": effective_seconds,
        "active_by_category": active_by_category,
        "waiting_by_category": waiting_by_category,
        "idle_excluded_seconds": idle_excluded,
        "active_segments": active_segments,
        "labor_segments": labor_segments,
    }


def _merge_segments(segments: list[tuple[datetime, datetime]]) -> float:
    if not segments:
        return 0.0
    ordered = sorted(segments, key=lambda item: item[0])
    total = 0.0
    current_start, current_end = ordered[0]
    for start, end in ordered[1:]:
        if start <= current_end:
            if end > current_end:
                current_end = end
        else:
            total += (current_end - current_start).total_seconds()
            current_start, current_end = start, end
    total += (current_end - current_start).total_seconds()
    return total


def _parse_worktime(
    rows: list[dict[str, str]],
    *,
    samples: dict[str, dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
    usage: dict[str, str],
) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    tasks: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    pending: list[str] = []
    errors: list[str] = []
    seen_event_ids: set[str] = set()
    for index, row in enumerate(rows, start=2):
        event_id = row.get("event_id", "") or f"row{index}"
        if event_id in seen_event_ids:
            errors.append(f"工时事件 event_id 重复：{event_id}")
            continue
        seen_event_ids.add(event_id)
        provenance_ok, provenance, status = _validate_provenance(event_id, row, errors)
        if not provenance_ok:
            continue
        if not provenance or status != COLLECTED_STATUS:
            pending.append(event_id)
            continue
        sample_id = row.get("sample_id", "").strip()
        sample = samples.get(sample_id)
        if sample is None:
            errors.append(f"工时事件 {event_id} 引用的样本 {sample_id!r} 不存在或未采集")
            continue
        for field in ("phase", "company_id", "book_id", "period", "process_version"):
            if row.get(field, "").strip() != sample[field]:
                errors.append(
                    f"工时事件 {event_id} 的 {field}={row.get(field, '').strip()!r} "
                    f"与样本 {sample_id} 不一致（混合法人/账套或期间不一致）"
                )
                break
        else:
            authorization_ref = row.get("authorization_ref", "").strip()
            if authorization_ref != sample["authorization_ref"]:
                errors.append(
                    f"错误授权：工时事件 {event_id} authorization_ref={authorization_ref!r} 与样本授权不一致"
                )
                continue
            evidence_ref = row.get("evidence_ref", "").strip()
            evidence_entry = evidence.get(evidence_ref) if evidence_ref else None
            if evidence_entry is None or evidence_entry["authorization_ref"] != authorization_ref:
                errors.append(f"工时事件 {event_id} 缺少已核验的独立证据或授权不一致")
                continue
            operator_ref = row.get("operator_ref", "").strip()
            task_ref = row.get("task_ref", "").strip()
            if not operator_ref or not task_ref:
                errors.append(f"工时事件 {event_id} 缺少 operator_ref 或 task_ref")
                continue
            _record_evidence_use(
                usage, evidence_ref, f"工时任务 {sample_id}/{operator_ref}/{task_ref}", errors
            )
            event_type = row.get("event_type", "").strip()
            if event_type not in EVENT_TYPES:
                errors.append(f"工时事件 {event_id} event_type 非法：{event_type!r}")
                continue
            category = row.get("category", "").strip()
            if category not in ALLOWED_CATEGORIES:
                errors.append(f"工时事件 {event_id} category 非法：{category!r}")
                continue
            event_time = _parse_datetime(row.get("event_time", ""))
            if event_time is None:
                errors.append(f"工时事件 {event_id} event_time 非法：{row.get('event_time', '')!r}")
                continue
            task_key = (sample_id, operator_ref, task_ref)
            tasks.setdefault(task_key, []).append(
                {
                    "event_id": event_id,
                    "event_type": event_type,
                    "category": category,
                    "event_time": event_time,
                }
            )
    task_results: dict[tuple[str, str, str], dict[str, Any]] = {}
    for task_key, events in tasks.items():
        task_label = "/".join(task_key)
        result = _estimate_task(task_label, events, errors)
        if result is not None:
            task_results[task_key] = result
    worktime_by_sample: dict[str, dict[str, Any]] = {}
    tasks_by_sample = {}
    for (sid, operator, _task), result in task_results.items():
        tasks_by_sample.setdefault(sid, []).append((operator, result))
    sample_ids_with_tasks = set(tasks_by_sample)
    for sample_id, sample in samples.items():
        tasks_for_sample = tasks_by_sample.get(sample_id, [])
        sample_tasks = [task for _, task in tasks_for_sample]
        if not sample_tasks:
            continue
        all_segments: list[tuple[datetime, datetime]] = []
        effective_sum = 0.0
        active_by_category: dict[str, float] = {}
        waiting_by_category: dict[str, float] = {}
        idle_excluded = 0.0
        for task in sample_tasks:
            effective_sum += task["effective_seconds"]
            all_segments.extend(task["active_segments"])
            for key, seconds in task["active_by_category"].items():
                active_by_category[key] = active_by_category.get(key, 0.0) + seconds
            for key, seconds in task["waiting_by_category"].items():
                waiting_by_category[key] = waiting_by_category.get(key, 0.0) + seconds
            idle_excluded += task["idle_excluded_seconds"]
        union_seconds = _merge_segments(all_segments)
        parallel_overlap = max(0.0, effective_sum - union_seconds)
        worktime_by_sample[sample_id] = {
            "sample_id": sample_id,
            "task_count": len(sample_tasks),
            "labor_segments": [
                (operator, *segment)
                for operator, task in tasks_for_sample
                for segment in task["labor_segments"]
            ],
            "effective_seconds": union_seconds,
            "effective_minutes": union_seconds / 60.0,
            "process_elapsed_seconds": sample["process_elapsed_seconds"],
            "active_by_category": active_by_category,
            "waiting_by_category": waiting_by_category,
            "idle_excluded_seconds": idle_excluded,
            "parallel_overlap_excluded_seconds": parallel_overlap,
        }
    missing_worktime = sorted(set(samples) - sample_ids_with_tasks)
    return worktime_by_sample, pending + [f"worktime:{sid}" for sid in missing_worktime], errors


def _group_label(company_id: str, book_id: str, process_version: str) -> str:
    return f"{company_id}/{book_id}/{process_version}"


def _labor_summary(samples, worktime):
    """One clock per operator across raw documents, separate from F4 per-document elapsed time."""
    by_operator = {}
    raw_seconds = 0.0
    complete = bool(samples)
    for sample in samples:
        row = worktime.get(sample["sample_id"])
        if not row or not row["labor_segments"]:
            complete = False
            continue
        for operator, start, end, category in row["labor_segments"]:
            online, offline = by_operator.setdefault(operator, ([], []))
            (offline if category == "offline" else online).append((start, end))
            raw_seconds += (end - start).total_seconds()
    online_seconds = sum(_merge_segments(online) for online, _ in by_operator.values())
    total = sum(_merge_segments(online + offline) for online, offline in by_operator.values())
    return {
        "raw_count": len(samples),
        "operators": len(by_operator),
        "online_seconds": online_seconds,
        "offline_added_seconds": total - online_seconds,
        "overlap_seconds": max(0, raw_seconds - total),
        "minutes_per_100": round(total * 100 / (60 * len(samples)), 4) if complete else None,
        "complete": complete,
    }


def _sample_stats(
    sample_rows: list[dict[str, Any]],
    worktime_by_sample: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    denominator = len(sample_rows)
    counts = {
        "submitted": denominator,
        "straight_through": 0,
        "automated_handling": 0,
        "first_pass": 0,
        "formal_completion": 0,
        "exception": 0,
        "manual_change": 0,
        "rejection": 0,
    }
    exclusion_reasons: dict[str, int] = {}
    effective_total_seconds = 0.0
    process_elapsed_total_seconds = 0.0
    waiting_totals: dict[str, float] = {}
    idle_excluded_total = 0.0
    parallel_overlap_total = 0.0
    active_totals: dict[str, float] = {}
    for sample in sample_rows:
        for field, key in (
            ("automated_handling", "automated_handling"),
            ("first_pass", "first_pass"),
            ("formal_completion", "formal_completion"),
            ("exception", "exception"),
            ("manual_change", "manual_change"),
            ("rejection", "rejection"),
            ("straight_through", "straight_through"),
        ):
            if sample[field] == BOOL_TRUE:
                counts[key] += 1
        if sample["straight_through"] != BOOL_TRUE:
            reasons = []
            if sample["source_kind"] != "system":
                reasons.append("manual_source")
            if sample["automated_handling"] != BOOL_TRUE:
                reasons.append("not_automated")
            if sample["first_pass"] != BOOL_TRUE:
                reasons.append("not_first_pass")
            if sample["formal_completion"] != BOOL_TRUE:
                reasons.append("not_formal_completion")
            if sample["exception"] == BOOL_TRUE:
                reasons.append("exception_recorded")
            if sample["manual_change"] == BOOL_TRUE:
                reasons.append("manual_change")
            if sample["rejection"] == BOOL_TRUE:
                reasons.append("rejected")
            for reason in reasons:
                exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1
        process_elapsed_total_seconds += sample["process_elapsed_seconds"]
        worktime = worktime_by_sample.get(sample["sample_id"])
        if worktime is None:
            continue
        effective_total_seconds += worktime["effective_seconds"]
        idle_excluded_total += worktime["idle_excluded_seconds"]
        parallel_overlap_total += worktime["parallel_overlap_excluded_seconds"]
        for key, seconds in worktime["waiting_by_category"].items():
            waiting_totals[key] = waiting_totals.get(key, 0.0) + seconds
        for key, seconds in worktime["active_by_category"].items():
            active_totals[key] = active_totals.get(key, 0.0) + seconds
    excluded_documents = denominator - counts["straight_through"]
    human_change_or_rejection = sum(
        1
        for sample in sample_rows
        if sample["manual_change"] == BOOL_TRUE or sample["rejection"] == BOOL_TRUE
    )
    return {
        "denominator": denominator,
        "counts": counts,
        "exclusion_reasons": exclusion_reasons,
        "excluded_documents": excluded_documents,
        "human_change_or_rejection": human_change_or_rejection,
        "effective_total_seconds": effective_total_seconds,
        "effective_total_minutes": effective_total_seconds / 60.0,
        "process_elapsed_total_seconds": process_elapsed_total_seconds,
        "process_elapsed_total_minutes": process_elapsed_total_seconds / 60.0,
        "waiting_seconds_by_category": waiting_totals,
        "active_seconds_by_category": active_totals,
        "idle_excluded_seconds": idle_excluded_total,
        "parallel_overlap_excluded_seconds": parallel_overlap_total,
        "worktime_sample_count": len(
            [s for s in sample_rows if s["sample_id"] in worktime_by_sample]
        ),
    }


def _ratio_check(
    key: str,
    label: str,
    observed: float,
    operator: str,
    threshold: float,
) -> dict[str, Any]:
    passed = observed >= threshold if operator == ">=" else observed <= threshold
    return {
        "key": key,
        "label": label,
        "operator": operator,
        "threshold": threshold,
        "observed": observed,
        "passed": bool(passed),
    }


def _missing_metrics(
    records: dict[tuple[str, str, str, str, str, str], dict[str, Any]],
    pending: list[str],
    *,
    scopes: dict[tuple[str, str, str, str, str], dict[str, Any]],
    samples: dict[str, dict[str, Any]],
    pilot_periods: list[str],
    baseline_period: str | None,
) -> tuple[list[str], list[str]]:
    missing: list[str] = []
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for (phase, period, company_id, book_id, process_version), scope in scopes.items():
        group = groups.setdefault(
            (company_id, book_id, process_version),
            {
                "company_id": company_id,
                "book_id": book_id,
                "process_version": process_version,
                "baseline": None,
                "pilot": set(),
            },
        )
        if phase == "baseline":
            group["baseline"] = period
        elif phase == "pilot":
            group["pilot"].add(period)
    for phase, period, company_id, book_id, process_version, _metric in records:
        group = groups.setdefault(
            (company_id, book_id, process_version),
            {
                "company_id": company_id,
                "book_id": book_id,
                "process_version": process_version,
                "baseline": None,
                "pilot": set(),
            },
        )
        if phase == "baseline":
            group["baseline"] = period
        elif phase == "pilot":
            group["pilot"].add(period)
    if not groups:
        if not any(
            phase == "baseline" and metric == BASELINE_METRIC
            for (phase, _p, _c, _b, _v, metric) in records
        ):
            missing.append(f"baseline:{BASELINE_METRIC}")
        if not pilot_periods:
            missing.append("pilot:periods")
        for period in pilot_periods:
            for metric in PILOT_METRICS:
                if not any(
                    phase == "pilot" and p == period and m == metric
                    for (phase, p, _c, _b, _v, m) in records
                ):
                    missing.append(f"{period}:{metric}")
        missing.extend(f"pending:{record_id}" for record_id in pending)
        return missing, pilot_periods
    single_group = len(groups) == 1
    for group in sorted(
        groups.values(),
        key=lambda item: (item["company_id"], item["book_id"], item["process_version"]),
    ):
        company_id = group["company_id"]
        book_id = group["book_id"]
        process_version = group["process_version"]
        prefix = f"{company_id}/{book_id}/{process_version}"
        baseline = group["baseline"] or baseline_period
        if baseline is None:
            missing.append(
                "baseline:manual_minutes_per_document"
                if single_group
                else f"baseline:{prefix}:manual_minutes_per_document"
            )
        elif (
            "baseline",
            baseline,
            company_id,
            book_id,
            process_version,
            BASELINE_METRIC,
        ) not in records:
            missing.append(
                "baseline:manual_minutes_per_document"
                if single_group
                else f"baseline:{prefix}:manual_minutes_per_document"
            )
        periods = sorted(group["pilot"]) or pilot_periods
        for period in periods:
            for metric in PILOT_METRICS:
                if (period, company_id, book_id, process_version, metric) and (
                    "pilot",
                    period,
                    company_id,
                    book_id,
                    process_version,
                    metric,
                ) not in records:
                    missing.append(
                        f"{period}:{metric}" if single_group else f"{period}:{prefix}:{metric}"
                    )
        sample_groups = {
            (s["phase"], s["period"], s["company_id"], s["book_id"], s["process_version"])
            for s in samples.values()
        }
        if (
            baseline
            and ("baseline", baseline, company_id, book_id, process_version) not in sample_groups
        ):
            missing.append("samples:baseline" if single_group else f"samples:baseline:{prefix}")
        for period in periods:
            if ("pilot", period, company_id, book_id, process_version) not in sample_groups:
                missing.append(
                    f"samples:{period}" if single_group else f"samples:{period}:{prefix}"
                )
    missing.extend(f"pending:{record_id}" for record_id in pending)
    return missing, pilot_periods


def evaluate_pilot(
    register_rows: list[dict[str, str]],
    threshold_rows: list[dict[str, str]],
    metric_rows: list[dict[str, str]],
    signoff_rows: list[dict[str, str]],
    *,
    scope_rows: list[dict[str, str]] | None = None,
    sample_rows: list[dict[str, str]] | None = None,
    worktime_rows: list[dict[str, str]] | None = None,
    evidence_rows: list[dict[str, str]] | None = None,
    as_of: str | date | None = None,
) -> dict[str, Any]:
    """基于给定 CSV 行计算 F4 判定；不写文件、不写库、不调用模型。"""
    as_of_date = _parse_as_of(as_of)
    missing_inputs = _validate_register(register_rows)
    unsigned_signoffs, signoff_info = _validate_signoffs(signoff_rows, as_of=as_of_date)
    thresholds, unsigned_thresholds, threshold_errors = _parse_thresholds(threshold_rows)
    f4_01_ref = next(
        (
            row.get("evidence_ref", "").strip()
            for row in register_rows
            if row.get("item_id", "").strip() == "F4-01"
        ),
        "",
    )
    evidence, pending_evidence, evidence_errors = _parse_evidence(evidence_rows or [])
    scopes, pending_scopes, scope_errors = _parse_scope(
        scope_rows or [], evidence, f4_01_ref, as_of_date
    )
    usage: dict[str, str] = {}
    records, pending_metrics, metric_errors = _parse_metrics(
        metric_rows, scopes=scopes, evidence=evidence, as_of=as_of_date, usage=usage
    )
    samples, pending_samples, sample_errors = _parse_samples(
        sample_rows or [], scopes=scopes, evidence=evidence, as_of=as_of_date, usage=usage
    )
    worktime, pending_worktime, worktime_errors = _parse_worktime(
        worktime_rows or [], samples=samples, evidence=evidence, usage=usage
    )

    all_errors = [
        *signoff_info.get("errors", []),
        *threshold_errors,
        *evidence_errors,
        *scope_errors,
        *metric_errors,
        *sample_errors,
        *worktime_errors,
    ]
    pilot_periods = sorted(
        {period for (phase, period, _c, _b, _v, _m) in records if phase == "pilot"}
        | {period for (phase, period, _c, _b, _v) in scopes if phase == "pilot"}
    )
    baseline_periods = sorted(
        {period for (phase, period, _c, _b, _v, _m) in records if phase == "baseline"}
        | {period for (phase, period, _c, _b, _v) in scopes if phase == "baseline"}
    )
    baseline_period = baseline_periods[0] if len(baseline_periods) == 1 else None
    if len(baseline_periods) > 1:
        all_errors.append(
            f"基线只能有一个期间（试点前一个完整月），当前出现：{', '.join(baseline_periods)}"
        )
    if baseline_period and pilot_periods and baseline_period >= pilot_periods[0]:
        all_errors.append(
            f"基线与试点不得同月或晚于试点：基线 {baseline_period}，试点 {pilot_periods}"
        )
    if len(pilot_periods) > 2:
        all_errors.append(
            f"试点期只能为 1–2 个月，当前为 {len(pilot_periods)} 个月：{pilot_periods}"
        )
    if len(pilot_periods) == 2 and _next_period(pilot_periods[0]) != pilot_periods[1]:
        all_errors.append(
            f"试点期间必须连续：{pilot_periods[0]} 与 {pilot_periods[1]} 不连续，非连续期间不得用于扩面判定"
        )
    if pilot_periods and _is_future_period(pilot_periods[-1], as_of_date):
        all_errors.append(f"试点期为未来期：{pilot_periods[-1]}")

    missing_metrics, pilot_periods = _missing_metrics(
        records,
        [
            *pending_metrics,
            *pending_samples,
            *pending_evidence,
            *pending_scopes,
            *pending_worktime,
        ],
        scopes=scopes,
        samples=samples,
        pilot_periods=pilot_periods,
        baseline_period=baseline_period,
    )

    base: dict[str, Any] = {
        "schema": SCHEMA,
        **BASE_POLICY,
        "blocked_reasons": [],
        "missing_inputs": missing_inputs,
        "unsigned_signoffs": unsigned_signoffs,
        "unsigned_thresholds": unsigned_thresholds,
        "missing_metrics": missing_metrics,
        "pending_metric_rows": pending_metrics,
        "pilot_periods": pilot_periods,
        "baseline_period": baseline_period,
    }
    if all_errors:
        base.update(
            {
                "status": "rejected",
                "decision": None,
                "decision_label": None,
                "errors": all_errors,
                "notes": [
                    "输入证据或签认不符合要求，拒绝计算判定；不得使用合成/演示数据、代签、"
                    "矛盾分子分母、重复证据/样本或篡改口径。"
                ],
            }
        )
        return base

    # Collect a baseline before the first trial, without granting a decision or
    # assuming missing work logs mean zero labor. Never echo individual activity.
    baseline_groups = {}
    for sample in samples.values():
        if sample["phase"] == "baseline":
            key = tuple(
                sample[k]
                for k in ("company_id", "book_id", "process_version", "period", "document_type")
            )
            baseline_groups.setdefault(key, []).append(sample)
    base["baseline_observations"] = [
        {
            "company_id": company,
            "book_id": book,
            "process_version": version,
            "period": month,
            "document_type": kind,
            "labor": _labor_summary(rows, worktime),
        }
        for (company, book, version, month, kind), rows in sorted(baseline_groups.items())
    ]
    blocked_reasons: list[str] = []
    if missing_inputs:
        blocked_reasons.append(
            f"缺少或未确认的客户输入/授权 {len(missing_inputs)} 项：{', '.join(missing_inputs)}"
        )
    if unsigned_signoffs:
        blocked_reasons.append(f"未签署的门禁签署项：{', '.join(unsigned_signoffs)}")
    if unsigned_thresholds:
        blocked_reasons.append(f"未签认的判定阈值：{', '.join(unsigned_thresholds)}")
    if missing_metrics:
        blocked_reasons.append(
            f"缺少已采集且可追溯的真实试点指标/样本/工时证据 {len(missing_metrics)} 项："
            f"{', '.join(missing_metrics[:8])}"
        )

    base["blocked_reasons"] = blocked_reasons
    base["signoffs"] = signoff_info
    if blocked_reasons:
        base.update(
            {
                "status": "blocked",
                "decision": None,
                "decision_label": None,
                "errors": [],
                "notes": [
                    "外部输入（客户授权、真实数据、样本台账、工时证据、签认阈值、切换/回滚方案签字）"
                    "未就绪；阻塞判定，不计算达标结论，不得用合成/演示数据或推定签认替代。"
                ],
            }
        )
        return base

    if not pilot_periods:
        base.update(
            {
                "status": "blocked",
                "decision": None,
                "decision_label": None,
                "errors": [],
                "blocked_reasons": ["缺少试点期间与样本"],
                "notes": ["无试点期间，阻塞判定。"],
            }
        )
        return base

    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for (phase, period, company_id, book_id, process_version), scope in scopes.items():
        group = groups.setdefault(
            (company_id, book_id, process_version),
            {
                "company_id": company_id,
                "book_id": book_id,
                "process_version": process_version,
                "baseline_period": None,
                "pilot_periods": [],
                "authorization_ref": scope["authorization_ref"],
            },
        )
        if phase == "baseline":
            group["baseline_period"] = period
        elif period not in group["pilot_periods"]:
            group["pilot_periods"].append(period)
    for group in groups.values():
        group["pilot_periods"] = sorted(group["pilot_periods"])
    if not groups:
        base.update(
            {
                "status": "blocked",
                "decision": None,
                "decision_label": None,
                "errors": [],
                "blocked_reasons": ["缺少已授权的法人/账套/期间/流程版本范围"],
                "notes": ["无授权范围，阻塞判定。"],
            }
        )
        return base

    reconciliation_errors: list[str] = []
    group_results: list[dict[str, Any]] = []
    baseline_values: list[float] = []
    single_group = len(groups) == 1
    for group_key in sorted(groups):
        group = groups[group_key]
        company_id = group["company_id"]
        book_id = group["book_id"]
        process_version = group["process_version"]
        label = _group_label(company_id, book_id, process_version)
        group_baseline_period = group["baseline_period"] or baseline_period
        if group_baseline_period is None:
            reconciliation_errors.append(f"分组 {label} 缺少基线期间")
            continue
        baseline_record = records.get(
            (
                "baseline",
                group_baseline_period,
                company_id,
                book_id,
                process_version,
                BASELINE_METRIC,
            )
        )
        if baseline_record is None:
            reconciliation_errors.append(f"分组 {label} 缺少基线人工分钟指标")
            continue
        baseline_minutes = baseline_record["value"]
        if baseline_minutes <= 0:
            reconciliation_errors.append(
                f"分组 {label} 基线人工分钟必须大于 0 才能计算人工处理时间下降率"
            )
            continue
        baseline_samples = [
            s
            for s in samples.values()
            if s["phase"] == "baseline"
            and s["period"] == group_baseline_period
            and s["company_id"] == company_id
            and s["book_id"] == book_id
            and s["process_version"] == process_version
        ]
        baseline_stats = _sample_stats(baseline_samples, worktime)
        baseline_labor = _labor_summary(baseline_samples, worktime)
        if baseline_stats["denominator"] == 0:
            reconciliation_errors.append(f"分组 {label} 基线样本分母为空")
            continue
        if baseline_record["denominator"] != baseline_stats["denominator"]:
            reconciliation_errors.append(
                f"矛盾输入：分组 {label} 基线分母 {baseline_record['denominator']} "
                f"与样本台账 {baseline_stats['denominator']} 不一致"
            )
            continue
        if baseline_stats["worktime_sample_count"] != baseline_stats["denominator"]:
            reconciliation_errors.append(f"分组 {label} 基线样本缺少有效工时证据")
            continue
        if abs(baseline_record["numerator"] - baseline_stats["effective_total_minutes"]) > 0.01:
            if (
                abs(baseline_record["numerator"] - baseline_stats["process_elapsed_total_minutes"])
                <= 0.01
            ):
                reconciliation_errors.append(
                    f"矛盾输入：分组 {label} 基线人工分钟等于流程历时（含等待/隔夜），"
                    "流程历时不得计为人工有效工时"
                )
            else:
                reconciliation_errors.append(
                    f"矛盾输入：分组 {label} 基线分子（有效工时分钟）"
                    f"{baseline_record['numerator']} 与工时事件估计 "
                    f"{baseline_stats['effective_total_minutes']:.4f} 不一致"
                )
            continue
        baseline_values.append(baseline_minutes)
        group_period_metrics: dict[str, dict[str, Any]] = {}
        group_period_breakdown: dict[str, dict[str, Any]] = {}
        for period in group["pilot_periods"]:
            pilot_samples = [
                s
                for s in samples.values()
                if s["phase"] == "pilot"
                and s["period"] == period
                and s["company_id"] == company_id
                and s["book_id"] == book_id
                and s["process_version"] == process_version
            ]
            stats = _sample_stats(pilot_samples, worktime)
            denominator = stats["denominator"]
            if denominator == 0:
                reconciliation_errors.append(f"分组 {label} {period} 样本分母为空")
                continue
            if stats["worktime_sample_count"] != denominator:
                reconciliation_errors.append(f"分组 {label} {period} 样本缺少有效工时证据")
                continue
            expected_numbers = {
                "straight_through_rate": stats["counts"]["straight_through"],
                "exception_rate": stats["counts"]["exception"],
                "human_correction_rejection_rate": stats["human_change_or_rejection"],
            }
            period_ok = True
            for metric_name, expected_numerator in expected_numbers.items():
                record = records[
                    ("pilot", period, company_id, book_id, process_version, metric_name)
                ]
                if (
                    record["denominator"] != denominator
                    or record["numerator"] != expected_numerator
                ):
                    reconciliation_errors.append(
                        f"矛盾输入：分组 {label} {period} {metric_name} 指标分子/分母 "
                        f"{record['numerator']}/{record['denominator']} 与样本台账重算 "
                        f"{expected_numerator}/{denominator} 不一致"
                    )
                    period_ok = False
            manual_record = records[
                (
                    "pilot",
                    period,
                    company_id,
                    book_id,
                    process_version,
                    "manual_minutes_per_document",
                )
            ]
            if manual_record["denominator"] != denominator:
                reconciliation_errors.append(
                    f"矛盾输入：分组 {label} {period} 人工分钟分母 {manual_record['denominator']} "
                    f"与样本数 {denominator} 不一致"
                )
                period_ok = False
            if abs(manual_record["numerator"] - stats["effective_total_minutes"]) > 0.01:
                if abs(manual_record["numerator"] - stats["process_elapsed_total_minutes"]) <= 0.01:
                    reconciliation_errors.append(
                        f"矛盾输入：分组 {label} {period} 人工分钟等于流程历时"
                        "（含等待/隔夜），不得将隔夜等待计为人工时间"
                    )
                else:
                    reconciliation_errors.append(
                        f"矛盾输入：分组 {label} {period} 人工分钟分子"
                        f"{manual_record['numerator']} 与工时事件有效工时 "
                        f"{stats['effective_total_minutes']:.4f} 不一致"
                    )
                period_ok = False
            if not period_ok:
                continue
            period_metrics: dict[str, Any] = {}
            for metric_name in PILOT_METRICS:
                record = records[
                    ("pilot", period, company_id, book_id, process_version, metric_name)
                ]
                period_metrics[metric_name] = {
                    "value": record["value"],
                    "numerator": record["numerator"],
                    "denominator": record["denominator"],
                    "period": period,
                    "source": f"{record['source_endpoint']} / {record['source_ref']}",
                    "updated_at": record["updated_at"],
                    "unit": record["unit"],
                }
            manual_minutes = period_metrics["manual_minutes_per_document"]["value"]
            reduction = (baseline_minutes - manual_minutes) / baseline_minutes
            period_metrics["manual_time_reduction_rate"] = {
                "value": round(reduction, 6),
                "numerator": round(baseline_minutes - manual_minutes, 6),
                "denominator": baseline_minutes,
                "period": period,
                "source": "由同口径基线与试点有效工时重算",
                "updated_at": manual_record["updated_at"],
            }
            group_period_metrics[period] = period_metrics
            labor = _labor_summary(pilot_samples, worktime)
            labor["paired_comparison_ready"] = (
                baseline_labor["complete"]
                and labor["complete"]
                and not baseline_labor["overlap_seconds"]
                and not labor["overlap_seconds"]
                and {s["document_type"] for s in pilot_samples}
                == {s["document_type"] for s in baseline_samples}
            )
            group_period_breakdown[period] = {
                "labor": labor,
                "denominator": denominator,
                "counts": stats["counts"],
                "breakdown_rates": {
                    "automated_handling_rate": round(
                        stats["counts"]["automated_handling"] / denominator, 6
                    ),
                    "first_pass_rate": round(stats["counts"]["first_pass"] / denominator, 6),
                    "formal_completion_rate": round(
                        stats["counts"]["formal_completion"] / denominator, 6
                    ),
                    "exception_rate": round(stats["counts"]["exception"] / denominator, 6),
                    "manual_change_rate": round(stats["counts"]["manual_change"] / denominator, 6),
                    "rejection_rate": round(stats["counts"]["rejection"] / denominator, 6),
                    "straight_through_rate": round(
                        stats["counts"]["straight_through"] / denominator, 6
                    ),
                },
                "exclusions": {
                    "excluded_documents": stats["excluded_documents"],
                    "reasons": stats["exclusion_reasons"],
                    "reason_labels": {
                        reason: EXCLUSION_REASON_LABELS.get(reason, reason)
                        for reason in stats["exclusion_reasons"]
                    },
                },
                "process_elapsed_minutes": {
                    "value": round(stats["process_elapsed_total_minutes"], 6),
                    "per_document": round(stats["process_elapsed_total_minutes"] / denominator, 6),
                    "note": "提交到批准的流程历时，含等待与隔夜，不是人工有效工时",
                },
                "effective_work_minutes": {
                    "value": round(stats["effective_total_minutes"], 6),
                    "per_document": round(stats["effective_total_minutes"] / denominator, 6),
                    "active_seconds_by_category": stats["active_seconds_by_category"],
                    "waiting_seconds_by_category": stats["waiting_seconds_by_category"],
                    "idle_excluded_seconds": stats["idle_excluded_seconds"],
                    "parallel_overlap_excluded_seconds": stats["parallel_overlap_excluded_seconds"],
                    "mandatory_review_included": True,
                    "note": "由任务开始/暂停/恢复/完成事件估计，含强制复核；等待/机器/补件/闲置不计入有效工时",
                },
            }
        group_results.append(
            {
                "group": label,
                "company_id": company_id,
                "book_id": book_id,
                "process_version": process_version,
                "baseline_period": group_baseline_period,
                "baseline_labor": baseline_labor,
                "baseline_manual_minutes_per_document": {
                    "value": baseline_minutes,
                    "numerator": baseline_record["numerator"],
                    "denominator": baseline_record["denominator"],
                    "period": group_baseline_period,
                    "source": f"{baseline_record['source_endpoint']} / {baseline_record['source_ref']}",
                    "updated_at": baseline_record["updated_at"],
                },
                "pilot": group_period_metrics,
                "breakdown": group_period_breakdown,
            }
        )

    if reconciliation_errors:
        base.update(
            {
                "status": "rejected",
                "decision": None,
                "decision_label": None,
                "errors": reconciliation_errors,
                "notes": [
                    "指标与样本台账/工时证据存在矛盾（含分母为空、比率与分子分母不一致、"
                    "手工来源计自动直通、隔夜等待计人工时间等），拒绝计算判定。"
                ],
            }
        )
        return base

    # Build checks per group/period.
    checks: list[dict[str, Any]] = []
    per_group_summary: list[dict[str, Any]] = []
    for result in group_results:
        label = result["group"]
        baseline_minutes = result["baseline_manual_minutes_per_document"]["value"]
        for period, metrics in result["pilot"].items():
            if not isinstance(metrics, dict) or "straight_through_rate" not in metrics:
                continue
            stp = metrics["straight_through_rate"]["value"]
            exception_rate = metrics["exception_rate"]["value"]
            manual_minutes = metrics["manual_minutes_per_document"]["value"]
            reduction = metrics["manual_time_reduction_rate"]["value"]
            close_days = metrics["month_close_days"]["value"]
            unit_cost = metrics["unit_cost"]["value"]
            correction_rate = metrics["human_correction_rejection_rate"]["value"]
            unauthorized = metrics["unauthorized_writes"]["value"]
            diff_cents = metrics["data_diff_cents"]["value"]
            group_checks = [
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "stp_pilot", "STP（试点达标）", stp, ">=", thresholds["stp_pilot_min"]
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "stp_expand",
                        "STP（扩大 L3/推广目标）",
                        stp,
                        ">=",
                        thresholds["stp_expand_min"],
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "exception_rate",
                        "异常率",
                        exception_rate,
                        "<=",
                        thresholds["exception_rate_max"],
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "manual_time_reduction",
                        "人工单证有效工时下降率",
                        round(reduction, 6),
                        ">=",
                        thresholds["manual_time_reduction_min"],
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "month_close_days",
                        "月结关账工作日",
                        close_days,
                        "<=",
                        thresholds["month_close_days_max"],
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "unit_cost",
                        "单位成本（元/单证）",
                        unit_cost,
                        "<=",
                        thresholds["unit_cost_max"],
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "human_correction_rejection",
                        "人工改动/驳回率",
                        correction_rate,
                        "<=",
                        thresholds["human_correction_rejection_max"],
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "unauthorized_writes",
                        "越权写入次数（护栏）",
                        unauthorized,
                        "<=",
                        thresholds["unauthorized_writes_max"],
                    ),
                },
                {
                    "group": label,
                    "period": period,
                    **_ratio_check(
                        "data_diff_cents",
                        "月结后对账差异（分，护栏）",
                        diff_cents,
                        "<=",
                        thresholds["data_diff_cents_max"],
                    ),
                },
            ]
            checks.extend(group_checks)
            per_group_summary.append(
                {
                    "group": label,
                    "period": period,
                    "baseline_manual_minutes_per_document": baseline_minutes,
                    "metrics": {
                        "straight_through_rate": stp,
                        "exception_rate": exception_rate,
                        "manual_minutes_per_document": manual_minutes,
                        "manual_time_reduction_rate": round(reduction, 6),
                        "month_close_days": close_days,
                        "unit_cost": unit_cost,
                        "human_correction_rejection_rate": correction_rate,
                        "unauthorized_writes": unauthorized,
                        "data_diff_cents": diff_cents,
                    },
                    "checks": group_checks,
                    "breakdown": result["breakdown"].get(period, {}),
                }
            )

    primary_ok = all(check["passed"] for check in checks if check["key"] in PRIMARY_CHECK_KEYS)
    expand_ok = all(check["passed"] for check in checks if check["key"] == "stp_expand")
    guardrail_failed = any(
        not check["passed"] for check in checks if check["key"] in GUARDRAIL_CHECK_KEYS
    )
    consecutive_two_months = (
        len(pilot_periods) == 2 and _next_period(pilot_periods[0]) == pilot_periods[1]
    )
    if guardrail_failed:
        decision = "rollback_recommended"
    elif not primary_ok:
        decision = "extend_pilot_recommended"
    elif len(pilot_periods) < 2:
        decision = "single_month_observation_only"
    elif expand_ok:
        decision = "expand_l3_recommended"
    else:
        decision = "rollout_recommended_without_l3"

    # Aggregate summary recomputed from base quantities across groups (not averaging ratios).
    aggregate_by_period: dict[str, dict[str, Any]] = {}
    for period in pilot_periods:
        aggregate_by_period[period] = {}
        for metric_name in PILOT_METRICS:
            numerators = 0.0
            denominators = 0
            sources: list[str] = []
            updated: list[str] = []
            for result in group_results:
                record = records[
                    (
                        "pilot",
                        period,
                        result["company_id"],
                        result["book_id"],
                        result["process_version"],
                        metric_name,
                    )
                ]
                numerators += record["numerator"]
                denominators += record["denominator"]
                sources.append(
                    f"{result['group']}:{record['source_endpoint']}/{record['source_ref']}"
                )
                updated.append(record["updated_at"])
            aggregate_by_period[period][metric_name] = {
                "value": numerators / denominators if denominators else None,
                "numerator": numerators,
                "denominator": denominators,
                "period": period,
                "source": "；".join(sources),
                "updated_at": max(updated) if updated else None,
                "caliber_version": CALIBER_VERSION,
            }
        aggregate_manual = aggregate_by_period[period]["manual_minutes_per_document"]["value"]
        aggregate_baseline_numerator = sum(
            r["baseline_manual_minutes_per_document"]["numerator"] for r in group_results
        )
        aggregate_baseline_denominator = sum(
            r["baseline_manual_minutes_per_document"]["denominator"] for r in group_results
        )
        aggregate_baseline = aggregate_baseline_numerator / aggregate_baseline_denominator
        aggregate_by_period[period]["manual_time_reduction_rate"] = {
            "value": round((aggregate_baseline - aggregate_manual) / aggregate_baseline, 6)
            if aggregate_baseline > 0
            else None,
            "period": period,
            "source": "由集团基础量重算",
            "updated_at": max(
                r["baseline_manual_minutes_per_document"]["updated_at"] for r in group_results
            ),
        }

    baseline_summary: Any = (
        baseline_values[0]
        if single_group
        else (
            sum(r["baseline_manual_minutes_per_document"]["numerator"] for r in group_results)
            / sum(r["baseline_manual_minutes_per_document"]["denominator"] for r in group_results)
        )
    )
    legacy_pilot: dict[str, Any] = {}
    for period in pilot_periods:
        legacy_pilot[period] = {
            metric_name: (aggregate_by_period[period][metric_name]["value"])
            for metric_name in [
                *PILOT_METRICS,
                "manual_time_reduction_rate",
            ]
        }

    base.update(
        {
            "status": "evaluated",
            "decision": decision,
            "decision_label": DECISION_LABELS[decision],
            "pilot_periods": pilot_periods,
            "baseline_period": baseline_period,
            "thresholds": thresholds,
            "metrics_summary": {
                "baseline_manual_minutes_per_document": baseline_summary,
                "pilot": legacy_pilot,
                "groups": group_results,
                "aggregate_by_period": aggregate_by_period,
                "note": "单月仅作观测，不给出扩大/推广建议；连续双月才进入扩面判定；"
                "集团汇总按基础量重算，不做比率平均。",
            },
            "checks": checks,
            "checks_passed": {
                "primary": primary_ok,
                "expand_l3_stp": expand_ok,
                "guardrails": not guardrail_failed,
                "consecutive_two_months": consecutive_two_months,
                "single_month_observation_only": len(pilot_periods) < 2,
            },
            "group_summaries": per_group_summary,
            "signoffs": signoff_info,
            "errors": [],
            "notes": [
                "本结果是基于已签认口径、样本台账与工时证据的确定性建议，不自动扩大 L3、"
                "不自动切换账务权威、不修改权限；扩大 L3 仅可按白名单小范围人工审批，"
                "仍默认关闭且仅生成草稿。",
                "流程历时（提交→批准，含等待/隔夜）与有效工时（任务事件估计，含强制复核）"
                "分开报告；单月观测不得直接作为扩大或推广依据。",
                "阶段评审结论与切换/回滚方案仍需按模板由客户与事务所签字。",
            ],
        }
    )
    return base


def rejected_result(errors: list[str]) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        **BASE_POLICY,
        "status": "rejected",
        "decision": None,
        "decision_label": None,
        "errors": errors,
        "blocked_reasons": [],
        "missing_inputs": [],
        "unsigned_signoffs": [],
        "unsigned_thresholds": [],
        "missing_metrics": [],
        "notes": ["输入文件或表头校验失败，拒绝计算判定。"],
    }


def evaluate_files(
    register_path: Path = DEFAULT_REGISTER,
    thresholds_path: Path = DEFAULT_THRESHOLDS,
    metrics_path: Path = DEFAULT_METRICS,
    signoffs_path: Path = DEFAULT_SIGNOFFS,
    *,
    scope_path: Path = DEFAULT_SCOPE,
    samples_path: Path = DEFAULT_SAMPLES,
    worktime_path: Path = DEFAULT_WORKTIME,
    evidence_path: Path = DEFAULT_EVIDENCE,
    as_of: str | date | None = None,
) -> dict[str, Any]:
    try:
        register_rows = _read_csv(Path(register_path), REGISTER_COLUMNS)
        threshold_rows = _read_csv(Path(thresholds_path), THRESHOLD_COLUMNS)
        metric_rows = _read_csv(Path(metrics_path), METRIC_COLUMNS)
        signoff_rows = _read_csv(Path(signoffs_path), SIGNOFF_COLUMNS)
        scope_rows = _read_csv(Path(scope_path), SCOPE_COLUMNS)
        sample_rows = _read_csv(Path(samples_path), SAMPLE_COLUMNS)
        worktime_rows = _read_csv(Path(worktime_path), WORKTIME_COLUMNS)
        evidence_rows = _read_csv(Path(evidence_path), EVIDENCE_COLUMNS)
    except SchemaError as exc:
        return rejected_result([str(exc)])
    return evaluate_pilot(
        register_rows,
        threshold_rows,
        metric_rows,
        signoff_rows,
        scope_rows=scope_rows,
        sample_rows=sample_rows,
        worktime_rows=worktime_rows,
        evidence_rows=evidence_rows,
        as_of=as_of,
    )


def exit_code_for(result: dict[str, Any]) -> int:
    status = result.get("status")
    if status == "evaluated":
        return 0
    if status == "blocked":
        return 2
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="F4 出租车试点双轨并跑阶段判定（只读、确定性）")
    parser.add_argument("--register", type=Path, default=DEFAULT_REGISTER)
    parser.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS)
    parser.add_argument("--metrics", type=Path, default=DEFAULT_METRICS)
    parser.add_argument("--signoffs", type=Path, default=DEFAULT_SIGNOFFS)
    parser.add_argument("--scope", type=Path, default=DEFAULT_SCOPE)
    parser.add_argument("--samples", type=Path, default=DEFAULT_SAMPLES)
    parser.add_argument("--worktime", type=Path, default=DEFAULT_WORKTIME)
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--as-of", type=str, default=None)
    args = parser.parse_args(argv)
    result = evaluate_files(
        args.register,
        args.thresholds,
        args.metrics,
        args.signoffs,
        scope_path=args.scope,
        samples_path=args.samples,
        worktime_path=args.worktime,
        evidence_path=args.evidence,
        as_of=args.as_of,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code_for(result)


if __name__ == "__main__":
    raise SystemExit(main())
