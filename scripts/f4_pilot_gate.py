"""F4 出租车试点双轨并跑阶段判定脚本（确定性、只读、无模型、无网络）。

约束：
- 不生成、不虚构任何客户数据、签认或试点结果；输入必须是授权环境中采集的真实证据。
- 未取得客户授权、真实数据、签认阈值或切换/回滚方案时，输出 blocked（退出码 2），不计算达标结论。
- 合成/演示/测试来源的指标一律拒绝（退出码 1），不得冒充真实试点。
- 本脚本只给出“建议”，不修改任何配置、权限、L3 白名单或账务权威；L3 扩大与推广仍需人工审批。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "docs" / "pilot" / "templates"
DEFAULT_REGISTER = TEMPLATES / "f4_pilot_inputs_authorization.csv"
DEFAULT_THRESHOLDS = TEMPLATES / "f4_pilot_decision_thresholds.csv"
DEFAULT_METRICS = TEMPLATES / "f4_pilot_metrics.csv"
DEFAULT_SIGNOFFS = TEMPLATES / "f4_pilot_signoffs.csv"

SCHEMA = "f4-taxi-pilot-gate-v1"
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
    "metric",
    "value",
    "numerator",
    "denominator",
    "unit",
    "source_endpoint_or_export",
    "source_ref",
    "authorization_ref",
    "provenance",
    "collected_by",
    "collected_at",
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

DECISION_LABELS = {
    "expand_l3_recommended": "建议在人工批准后按白名单小范围扩大 L3 并推进推广",
    "rollout_recommended_without_l3": "建议推广但暂不扩大 L3（STP 未达扩 L3 目标）",
    "extend_pilot_recommended": "建议延长试点并整改，不扩大 L3、不推广",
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
            clean = {
                key: (value or "").strip()
                for key, value in raw.items()
                if key is not None
            }
            if any(clean.values()):
                rows.append(clean)
        return rows


def _float_or_none(text: str) -> float | None:
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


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


def _validate_signoffs(rows: list[dict[str, str]]) -> tuple[list[str], dict[str, Any]]:
    by_id = {row.get("signoff_id", "").strip(): row for row in rows if row.get("signoff_id")}
    unsigned: list[str] = []
    records: dict[str, Any] = {}
    for signoff_id in REQUIRED_SIGNOFF_IDS:
        row = by_id.get(signoff_id)
        if row is None:
            unsigned.append(signoff_id)
            continue
        missing_fields = [
            field
            for field in ("signed_by", "signed_at", "evidence_ref")
            if not row.get(field, "")
        ]
        if row.get("status", "") != SIGNED_STATUS or missing_fields:
            unsigned.append(signoff_id)
            continue
        records[signoff_id] = {
            "signed_by": row["signed_by"],
            "signed_at": row["signed_at"],
            "evidence_ref": row["evidence_ref"],
        }
    optional = {
        row.get("signoff_id", ""): row.get("status", "")
        for row in rows
        if row.get("signoff_id") and row.get("gate_required", "") != "是"
    }
    return unsigned, {"gate_signoffs": records, "optional_signoffs": optional}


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


def _parse_metrics(
    rows: list[dict[str, str]],
) -> tuple[dict[tuple[str, str, str], dict[str, Any]], list[str], list[str]]:
    records: dict[tuple[str, str, str], dict[str, Any]] = {}
    pending: list[str] = []
    errors: list[str] = []
    for index, row in enumerate(rows, start=2):
        record_id = row.get("record_id", "") or f"row{index}"
        provenance = row.get("provenance", "").strip()
        if provenance:
            lowered = provenance.lower()
            if provenance in FORBIDDEN_PROVENANCE or lowered in FORBIDDEN_PROVENANCE:
                errors.append(
                    f"指标行 {record_id} provenance={provenance!r}：合成/演示/测试数据不得作为试点证据"
                )
                continue
            if provenance != REAL_PROVENANCE:
                errors.append(
                    f"指标行 {record_id} provenance 必须为 {REAL_PROVENANCE}，实际为 {provenance!r}"
                )
                continue
        status = row.get("status", "").strip()
        if not provenance or status != COLLECTED_STATUS:
            pending.append(record_id)
            continue
        phase = row.get("phase", "").strip()
        period = row.get("period", "").strip()
        metric = row.get("metric", "").strip()
        if phase not in PHASES:
            errors.append(f"指标行 {record_id} phase 必须为 baseline 或 pilot：{phase!r}")
            continue
        if not PERIOD_RE.match(period):
            errors.append(f"指标行 {record_id} period 必须为 YYYY-MM：{period!r}")
            continue
        if not metric:
            errors.append(f"指标行 {record_id} 缺少 metric")
            continue
        if not row.get("source_ref", "") or not row.get("authorization_ref", ""):
            errors.append(f"指标行 {record_id} 缺少 source_ref 或 authorization_ref，证据不可追溯")
            continue
        value = _float_or_none(row.get("value", ""))
        if value is None:
            errors.append(f"指标行 {record_id} 的 value 非数值：{row.get('value', '')!r}")
            continue
        if metric in RATIO_METRICS and not 0 <= value <= 1:
            errors.append(f"指标行 {record_id} {metric} 应在 0–1 之间：{value}")
            continue
        if metric in INTEGER_METRICS and (value < 0 or int(value) != value):
            errors.append(f"指标行 {record_id} {metric} 应为非负整数：{value}")
            continue
        if metric in {"month_close_days", BASELINE_METRIC, "unit_cost"} and value < 0:
            errors.append(f"指标行 {record_id} {metric} 不应为负数：{value}")
            continue
        key = (phase, period, metric)
        if key in records:
            errors.append(f"指标 {phase}/{period}/{metric} 重复：{records[key]['record_id']} 与 {record_id}")
            continue
        records[key] = {
            "value": value,
            "record_id": record_id,
            "source_ref": row.get("source_ref", ""),
            "authorization_ref": row.get("authorization_ref", ""),
        }
    return records, pending, errors


def _missing_metrics(
    records: dict[tuple[str, str, str], dict[str, Any]],
    pending: list[str],
) -> tuple[list[str], list[str], str | None]:
    baseline_rows = [
        (period, record)
        for (phase, period, metric), record in records.items()
        if phase == "baseline" and metric == BASELINE_METRIC
    ]
    missing: list[str] = []
    if len(baseline_rows) == 0:
        missing.append(f"baseline:{BASELINE_METRIC}")
    pilot_periods = sorted({period for (phase, period, _metric) in records if phase == "pilot"})
    if not pilot_periods:
        missing.append("pilot:periods")
    for period in pilot_periods:
        for metric in PILOT_METRICS:
            if ("pilot", period, metric) not in records:
                missing.append(f"{period}:{metric}")
    if pending:
        missing.extend(f"pending:{record_id}" for record_id in pending)
    return missing, pilot_periods, (baseline_rows[0][0] if len(baseline_rows) == 1 else None)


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


def evaluate_pilot(
    register_rows: list[dict[str, str]],
    threshold_rows: list[dict[str, str]],
    metric_rows: list[dict[str, str]],
    signoff_rows: list[dict[str, str]],
) -> dict[str, Any]:
    """基于给定 CSV 行计算 F4 判定；不写文件、不写库、不调用模型。"""
    missing_inputs = _validate_register(register_rows)
    unsigned_signoffs, signoff_info = _validate_signoffs(signoff_rows)
    thresholds, unsigned_thresholds, threshold_errors = _parse_thresholds(threshold_rows)
    records, pending_metrics, metric_errors = _parse_metrics(metric_rows)
    missing_metrics, pilot_periods, baseline_period = _missing_metrics(records, pending_metrics)

    errors = [*threshold_errors, *metric_errors]
    if len(pilot_periods) > 2:
        errors.append(f"试点期只能为 1–2 个月，当前为 {len(pilot_periods)} 个月：{pilot_periods}")
    baseline_values = [
        record
        for (phase, _period, metric), record in records.items()
        if phase == "baseline" and metric == BASELINE_METRIC
    ]
    if len(baseline_values) > 1:
        errors.append("基线人工分钟只能有一条记录")

    base: dict[str, Any] = {
        "schema": SCHEMA,
        **BASE_POLICY,
        "blocked_reasons": [],
        "missing_inputs": missing_inputs,
        "unsigned_signoffs": unsigned_signoffs,
        "unsigned_thresholds": unsigned_thresholds,
        "missing_metrics": missing_metrics,
        "pending_metric_rows": pending_metrics,
    }
    if errors:
        base.update(
            {
                "status": "rejected",
                "decision": None,
                "decision_label": None,
                "errors": errors,
                "notes": [
                    "输入证据或签认不符合要求，拒绝计算判定；不得使用合成/演示数据、代签或篡改口径。"
                ],
            }
        )
        return base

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
            f"缺少已采集且可追溯的真实试点指标 {len(missing_metrics)} 项：{', '.join(missing_metrics[:8])}"
        )

    base["blocked_reasons"] = blocked_reasons
    base["signoffs"] = signoff_info
    if blocked_reasons:
        base.update(
            {
                "status": "blocked",
                "decision": None,
                "decision_label": None,
                "pilot_periods": pilot_periods,
                "baseline_period": baseline_period,
                "errors": [],
                "notes": [
                    "外部输入（客户授权、真实数据、签认阈值、切换/回滚方案签字）未就绪；"
                    "阻塞判定，不计算达标结论，不得用合成/演示数据或推定签认替代。"
                ],
            }
        )
        return base

    baseline_minutes = baseline_values[0]["value"]
    if baseline_minutes <= 0:
        base.update(
            {
                "status": "rejected",
                "decision": None,
                "decision_label": None,
                "errors": ["基线人工分钟必须大于 0 才能计算人工处理时间下降率"],
                "notes": ["基线无效，拒绝计算判定。"],
            }
        )
        return base

    checks: list[dict[str, Any]] = []
    per_period: dict[str, dict[str, float]] = {}
    for period in pilot_periods:
        def metric(name: str) -> float:
            return records[("pilot", period, name)]["value"]

        stp = metric("straight_through_rate")
        exception_rate = metric("exception_rate")
        manual_minutes = metric("manual_minutes_per_document")
        reduction = (baseline_minutes - manual_minutes) / baseline_minutes
        close_days = metric("month_close_days")
        unit_cost = metric("unit_cost")
        correction_rate = metric("human_correction_rejection_rate")
        unauthorized = metric("unauthorized_writes")
        diff_cents = metric("data_diff_cents")
        per_period[period] = {
            "straight_through_rate": stp,
            "exception_rate": exception_rate,
            "manual_minutes_per_document": manual_minutes,
            "manual_time_reduction_rate": round(reduction, 6),
            "month_close_days": close_days,
            "unit_cost": unit_cost,
            "human_correction_rejection_rate": correction_rate,
            "unauthorized_writes": unauthorized,
            "data_diff_cents": diff_cents,
        }
        checks.extend(
            [
                {
                    "period": period,
                    **_ratio_check(
                        "stp_pilot", "STP（试点达标）", stp, ">=", thresholds["stp_pilot_min"]
                    ),
                },
                {
                    "period": period,
                    **_ratio_check(
                        "stp_expand", "STP（扩大 L3/推广目标）", stp, ">=", thresholds["stp_expand_min"]
                    ),
                },
                {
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
                    "period": period,
                    **_ratio_check(
                        "manual_time_reduction",
                        "人工单证处理时间下降率",
                        round(reduction, 6),
                        ">=",
                        thresholds["manual_time_reduction_min"],
                    ),
                },
                {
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
                    "period": period,
                    **_ratio_check(
                        "human_correction_rejection",
                        "人工修正/驳回率",
                        correction_rate,
                        "<=",
                        thresholds["human_correction_rejection_max"],
                    ),
                },
                {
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
        )

    primary_ok = all(
        check["passed"] for check in checks if check["key"] in PRIMARY_CHECK_KEYS
    )
    expand_ok = all(
        check["passed"] for check in checks if check["key"] == "stp_expand"
    )
    guardrail_failed = any(
        not check["passed"] for check in checks if check["key"] in GUARDRAIL_CHECK_KEYS
    )
    if guardrail_failed:
        decision = "rollback_recommended"
    elif not primary_ok:
        decision = "extend_pilot_recommended"
    elif expand_ok:
        decision = "expand_l3_recommended"
    else:
        decision = "rollout_recommended_without_l3"

    base.update(
        {
            "status": "evaluated",
            "decision": decision,
            "decision_label": DECISION_LABELS[decision],
            "pilot_periods": pilot_periods,
            "baseline_period": baseline_period,
            "thresholds": thresholds,
            "metrics_summary": {
                "baseline_manual_minutes_per_document": baseline_minutes,
                "pilot": per_period,
            },
            "checks": checks,
            "checks_passed": {
                "primary": primary_ok,
                "expand_l3_stp": expand_ok,
                "guardrails": not guardrail_failed,
            },
            "signoffs": signoff_info,
            "errors": [],
            "notes": [
                "本结果是基于已签认口径与真实授权证据的确定性建议，不自动扩大 L3、不自动切换账务权威、"
                "不修改权限；扩大 L3 仅可按白名单小范围人工审批，仍默认关闭且仅生成草稿。",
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
) -> dict[str, Any]:
    try:
        register_rows = _read_csv(Path(register_path), REGISTER_COLUMNS)
        threshold_rows = _read_csv(Path(thresholds_path), THRESHOLD_COLUMNS)
        metric_rows = _read_csv(Path(metrics_path), METRIC_COLUMNS)
        signoff_rows = _read_csv(Path(signoffs_path), SIGNOFF_COLUMNS)
    except SchemaError as exc:
        return rejected_result([str(exc)])
    return evaluate_pilot(register_rows, threshold_rows, metric_rows, signoff_rows)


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
    args = parser.parse_args(argv)
    result = evaluate_files(args.register, args.thresholds, args.metrics, args.signoffs)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code_for(result)


if __name__ == "__main__":
    raise SystemExit(main())
