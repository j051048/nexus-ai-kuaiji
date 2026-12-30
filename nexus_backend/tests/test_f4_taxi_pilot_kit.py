"""F4 出租车试点双轨并跑：输入/授权清单、判定脚本与模板契约测试（OPT05 v2）。

全部夹具均为单元测试用的合成行（TEST-FIXTURE 前缀，不落盘为授权真实证据），
仅用于验证计算口径与拒绝/阻塞逻辑，不代表客户授权/签认或真实试点结果。
"""

from __future__ import annotations

import copy
import csv
import hashlib
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "f4_pilot_gate.py"
TEMPLATES = ROOT / "docs" / "pilot" / "templates"
F4_DOC = ROOT / "docs" / "F4_TAXI_PILOT_EVALUATION_20261216.md"
F4_KIT = ROOT / "docs" / "pilot" / "F4_TAXI_PILOT_KIT.md"
CURRENT_ACCEPTANCE = ROOT / "docs" / "CURRENT_ACCEPTANCE.md"

REGISTER = TEMPLATES / "f4_pilot_inputs_authorization.csv"
THRESHOLDS = TEMPLATES / "f4_pilot_decision_thresholds.csv"
METRICS = TEMPLATES / "f4_pilot_metrics.csv"
SIGNOFFS = TEMPLATES / "f4_pilot_signoffs.csv"
SCOPE = TEMPLATES / "f4_pilot_scope.csv"
SAMPLES = TEMPLATES / "f4_pilot_samples.csv"
WORKTIME = TEMPLATES / "f4_pilot_worktime_events.csv"
EVIDENCE = TEMPLATES / "f4_pilot_evidence_manifest.csv"
ISSUE_LOG = TEMPLATES / "f4_pilot_weekly_issue_log.csv"
STAGE_REVIEW = TEMPLATES / "f4_pilot_stage_review_checklist.md"
SWITCH_PLAN = TEMPLATES / "f4_pilot_switch_rollback_plan.md"

AUTH = "TEST-FIXTURE-AUTH"
COMPANY = "TEST-CO-01"
BOOK = "TEST-BOOK-01"
PROCESS_VERSION = "PV-TEST-1"
BASELINE_SUBMIT = "2026-10-01T09:00:00+08:00"


def _load_script():
    spec = importlib.util.spec_from_file_location("f4_pilot_gate", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _write_rows(path: Path, fieldnames: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames))
        writer.writeheader()
        writer.writerows(rows)


def _ready_inputs(script):
    register = _read_rows(REGISTER)
    for row in register:
        row["status"] = "已提供"
        row["evidence_ref"] = AUTH
    signoffs = _read_rows(SIGNOFFS)
    for row in signoffs:
        if row["signoff_id"] in script.REQUIRED_SIGNOFF_IDS:
            row["signed_by"] = f"TEST-FIXTURE-SIGNER-{row['signoff_id']}"
            row["signed_at"] = "2026-12-16"
            row["evidence_ref"] = "TEST-FIXTURE-SIGNOFF"
            row["status"] = "已签署"
    thresholds = _read_rows(THRESHOLDS)
    approved = {
        "stp_pilot_min": "0.70",
        "stp_expand_min": "0.85",
        "exception_rate_max": "0.15",
        "human_correction_rejection_max": "0.05",
        "manual_time_reduction_min": "0.60",
        "month_close_days_max": "3",
        "unit_cost_max": "12.00",
        "unauthorized_writes_max": "0",
        "data_diff_cents_max": "0",
    }
    for row in thresholds:
        row["approved_target"] = approved[row["threshold_key"]]
        row["approved_by"] = "TEST-FIXTURE-APPROVER"
        row["approved_at"] = "2026-12-16"
        row["evidence_ref"] = "TEST-FIXTURE-THRESHOLD"
        row["status"] = "已签认"
    return register, thresholds, signoffs


def _add_evidence(evidence_rows: list[dict[str, str]], ref: str) -> None:
    if any(row["evidence_ref"] == ref for row in evidence_rows):
        return
    evidence_rows.append(
        {
            "evidence_id": f"E-{len(evidence_rows) + 1:04d}",
            "evidence_ref": ref,
            "kind": "TEST-FIXTURE-EXPORT",
            "source_system": "TEST-FIXTURE-SYSTEM",
            "collected_by": "TEST-FIXTURE-COLLECTOR",
            "collected_at": "2026-12-16",
            "sha256": hashlib.sha256(ref.encode("utf-8")).hexdigest(),
            "authorization_ref": AUTH,
            "provenance": "authorized_real",
            "independent": "是",
            "status": "已核验",
            "note": "单元测试夹具证据，非真实试点证据",
        }
    )


def _iso(base: datetime, seconds: float) -> str:
    return (base + timedelta(seconds=seconds)).isoformat()


def _add_worktime(
    script,
    worktime_rows: list[dict[str, str]],
    evidence_rows: list[dict[str, str]],
    *,
    sample_id: str,
    phase: str,
    period: str,
    effective_seconds: float,
    baseline: bool,
) -> None:
    evidence_ref = f"EV-WT-{sample_id}"
    _add_evidence(evidence_rows, evidence_ref)
    base = datetime.fromisoformat(f"{period}-01T09:00:00+08:00")
    specs: list[tuple[str, float, str]] = []
    if baseline:
        work1 = effective_seconds * 0.4
        work2 = effective_seconds * 0.3
        work3 = effective_seconds * 0.3
        cursor = 0.0
        specs.append(("start", cursor, "work"))
        cursor += work1
        specs.append(("pause", cursor, "wait_queue"))
        cursor += 120.0
        specs.append(("resume", cursor, "work"))
        cursor += work2
        specs.append(("pause", cursor, "wait_review"))
        cursor += 60.0
        specs.append(("resume", cursor, "mandatory_review"))
        cursor += work3
        specs.append(("complete", cursor, "mandatory_review"))
    else:
        half = effective_seconds / 2.0
        cursor = 0.0
        specs.append(("start", cursor, "work"))
        cursor += half
        specs.append(("pause", cursor, "wait_review"))
        cursor += 60.0
        specs.append(("resume", cursor, "work"))
        cursor += half
        specs.append(("complete", cursor, "work"))
    for index, (event_type, offset, category) in enumerate(specs, start=1):
        worktime_rows.append(
            {
                "event_id": f"W-{sample_id}-{index}",
                "sample_id": sample_id,
                "phase": phase,
                "company_id": COMPANY,
                "book_id": BOOK,
                "period": period,
                "process_version": PROCESS_VERSION,
                "operator_ref": "TEST-OP-01",
                "task_ref": "TASK-1",
                "event_type": event_type,
                "event_time": _iso(base, offset),
                "category": category,
                "authorization_ref": AUTH,
                "evidence_ref": evidence_ref,
                "provenance": "authorized_real",
                "status": "已采集",
                "note": "单元测试夹具工时，非真实试点证据",
            }
        )


def _add_sample(
    script,
    sample_rows: list[dict[str, str]],
    evidence_rows: list[dict[str, str]],
    *,
    sample_id: str,
    phase: str,
    period: str,
    source_kind: str,
    automated_handling: str,
    first_pass: str,
    formal_completion: str,
    exception: str,
    manual_change: str,
    rejection: str,
    straight_through: str,
    effective_seconds: float,
    baseline: bool,
) -> None:
    evidence_ref = f"EV-SAMPLE-{sample_id}"
    _add_evidence(evidence_rows, evidence_ref)
    base = datetime.fromisoformat(f"{period}-01T09:00:00+08:00")
    process_extra = effective_seconds + (180.0 if baseline else 120.0)
    sample_rows.append(
        {
            "sample_id": sample_id,
            "phase": phase,
            "company_id": COMPANY,
            "book_id": BOOK,
            "period": period,
            "process_version": PROCESS_VERSION,
            "document_type": "TEST-FIXTURE-DOC",
            "source_kind": source_kind,
            "automated_handling": automated_handling,
            "first_pass": first_pass,
            "formal_completion": formal_completion,
            "exception": exception,
            "manual_change": manual_change,
            "rejection": rejection,
            "straight_through": straight_through,
            "submitted_at": base.isoformat(),
            "approved_at": _iso(base, process_extra),
            "authorization_ref": AUTH,
            "evidence_ref": evidence_ref,
            "provenance": "authorized_real",
            "status": "已采集",
            "note": "单元测试夹具样本，非真实试点证据",
        }
    )


def _metric_row(
    script,
    evidence_rows: list[dict[str, str]],
    *,
    record_id: str,
    phase: str,
    period: str,
    metric: str,
    value: float,
    numerator: float,
    denominator: int,
) -> dict[str, str]:
    evidence_ref = f"EV-METRIC-{record_id}"
    _add_evidence(evidence_rows, evidence_ref)
    return {
        "record_id": record_id,
        "phase": phase,
        "period": period,
        "company_id": COMPANY,
        "book_id": BOOK,
        "process_version": PROCESS_VERSION,
        "metric": metric,
        "value": str(value),
        "numerator": str(numerator),
        "denominator": str(denominator),
        "unit": "",
        "source_endpoint_or_export": "TEST-FIXTURE-EXPORT",
        "source_ref": f"TEST-FIXTURE-SOURCE-{record_id}",
        "evidence_ref": evidence_ref,
        "authorization_ref": AUTH,
        "provenance": "authorized_real",
        "collected_by": "TEST-FIXTURE-COLLECTOR",
        "collected_at": "2026-12-16",
        "updated_at": "2026-12-16T10:00:00+08:00",
        "status": "已采集",
        "note": "单元测试夹具指标，非真实试点证据",
    }


def _fixture(
    script,
    *,
    pilot_periods: tuple[str, ...] = ("2026-11",),
    baseline_period: str = "2026-10",
    count: int = 20,
    stp_count: int | None = None,
    exception_count: int = 2,
    correction_count: int = 0,
    rejection_count: int = 0,
    manual_count: int = 0,
    baseline_count: int = 20,
    baseline_minutes: float = 10.0,
    manual_minutes: float = 3.0,
    close_days: float = 3.0,
    unit_cost: float = 12.0,
    unauthorized: float = 0.0,
    diff_cents: float = 0.0,
):
    register, thresholds, signoffs = _ready_inputs(script)
    evidence_rows: list[dict[str, str]] = []
    sample_rows: list[dict[str, str]] = []
    worktime_rows: list[dict[str, str]] = []
    metric_rows: list[dict[str, str]] = []
    scope_rows: list[dict[str, str]] = []

    base_scope_ref = "EV-SCOPE-BASELINE"
    _add_evidence(evidence_rows, base_scope_ref)
    scope_rows.append(
        {
            "scope_id": "SC-BASELINE",
            "phase": "baseline",
            "period": baseline_period,
            "company_id": COMPANY,
            "company_name": "TEST-FIXTURE-COMPANY",
            "book_id": BOOK,
            "process_version": PROCESS_VERSION,
            "authorization_ref": AUTH,
            "authorized_from": "2025-01-01",
            "authorized_to": "2027-12-31",
            "status": "已授权",
            "evidence_ref": base_scope_ref,
            "note": "单元测试夹具范围，非真实授权",
        }
    )
    baseline_effective = baseline_minutes * 60.0
    for index in range(1, baseline_count + 1):
        sample_id = f"BASE-{index:03d}"
        _add_sample(
            script,
            sample_rows,
            evidence_rows,
            sample_id=sample_id,
            phase="baseline",
            period=baseline_period,
            source_kind="manual",
            automated_handling="否",
            first_pass="是",
            formal_completion="是",
            exception="否",
            manual_change="否",
            rejection="否",
            straight_through="否",
            effective_seconds=baseline_effective,
            baseline=True,
        )
        _add_worktime(
            script,
            worktime_rows,
            evidence_rows,
            sample_id=sample_id,
            phase="baseline",
            period=baseline_period,
            effective_seconds=baseline_effective,
            baseline=True,
        )
    metric_rows.append(
        _metric_row(
            script,
            evidence_rows,
            record_id="B-MANUAL",
            phase="baseline",
            period=baseline_period,
            metric="manual_minutes_per_document",
            value=baseline_minutes,
            numerator=baseline_minutes * baseline_count,
            denominator=baseline_count,
        )
    )

    for period in pilot_periods:
        scope_ref = f"EV-SCOPE-{period}"
        _add_evidence(evidence_rows, scope_ref)
        scope_rows.append(
            {
                "scope_id": f"SC-{period}",
                "phase": "pilot",
                "period": period,
                "company_id": COMPANY,
                "company_name": "TEST-FIXTURE-COMPANY",
                "book_id": BOOK,
                "process_version": PROCESS_VERSION,
                "authorization_ref": AUTH,
                "authorized_from": "2025-01-01",
                "authorized_to": "2027-12-31",
                "status": "已授权",
                "evidence_ref": scope_ref,
                "note": "单元测试夹具范围，非真实授权",
            }
        )
        remaining = count - exception_count - correction_count - rejection_count - manual_count
        actual_stp = remaining if stp_count is None else stp_count
        filler_manual = (
            count - actual_stp - exception_count - correction_count - rejection_count - manual_count
        )
        if filler_manual < 0:
            raise ValueError("sample counts exceed denominator")
        pilot_effective = manual_minutes * 60.0
        index = 0
        for _ in range(actual_stp):
            index += 1
            sample_id = f"{period}-S{index:03d}"
            _add_sample(
                script,
                sample_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                source_kind="system",
                automated_handling="是",
                first_pass="是",
                formal_completion="是",
                exception="否",
                manual_change="否",
                rejection="否",
                straight_through="是",
                effective_seconds=pilot_effective,
                baseline=False,
            )
            _add_worktime(
                script,
                worktime_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                effective_seconds=pilot_effective,
                baseline=False,
            )
        for _ in range(exception_count):
            index += 1
            sample_id = f"{period}-S{index:03d}"
            _add_sample(
                script,
                sample_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                source_kind="system",
                automated_handling="否",
                first_pass="否",
                formal_completion="否",
                exception="是",
                manual_change="否",
                rejection="否",
                straight_through="否",
                effective_seconds=pilot_effective,
                baseline=False,
            )
            _add_worktime(
                script,
                worktime_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                effective_seconds=pilot_effective,
                baseline=False,
            )
        for _ in range(correction_count):
            index += 1
            sample_id = f"{period}-S{index:03d}"
            _add_sample(
                script,
                sample_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                source_kind="system",
                automated_handling="是",
                first_pass="否",
                formal_completion="是",
                exception="否",
                manual_change="是",
                rejection="否",
                straight_through="否",
                effective_seconds=pilot_effective,
                baseline=False,
            )
            _add_worktime(
                script,
                worktime_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                effective_seconds=pilot_effective,
                baseline=False,
            )
        for _ in range(rejection_count):
            index += 1
            sample_id = f"{period}-S{index:03d}"
            _add_sample(
                script,
                sample_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                source_kind="system",
                automated_handling="是",
                first_pass="否",
                formal_completion="否",
                exception="否",
                manual_change="否",
                rejection="是",
                straight_through="否",
                effective_seconds=pilot_effective,
                baseline=False,
            )
            _add_worktime(
                script,
                worktime_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                effective_seconds=pilot_effective,
                baseline=False,
            )
        # 人工全程、零驳回样本：即使 first_pass=是 也不得计自动处理或自动直通。
        for _ in range(manual_count + filler_manual):
            index += 1
            sample_id = f"{period}-S{index:03d}"
            _add_sample(
                script,
                sample_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                source_kind="manual",
                automated_handling="否",
                first_pass="是",
                formal_completion="是",
                exception="否",
                manual_change="否",
                rejection="否",
                straight_through="否",
                effective_seconds=pilot_effective,
                baseline=False,
            )
            _add_worktime(
                script,
                worktime_rows,
                evidence_rows,
                sample_id=sample_id,
                phase="pilot",
                period=period,
                effective_seconds=pilot_effective,
                baseline=False,
            )
        period_samples = [s for s in sample_rows if s["phase"] == "pilot" and s["period"] == period]
        actual_stp_count = sum(1 for s in period_samples if s["straight_through"] == "是")
        actual_exception_count = sum(1 for s in period_samples if s["exception"] == "是")
        actual_correction_count = sum(
            1 for s in period_samples if s["manual_change"] == "是" or s["rejection"] == "是"
        )
        denominator = len(period_samples)
        metric_rows.extend(
            [
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-STP",
                    phase="pilot",
                    period=period,
                    metric="straight_through_rate",
                    value=actual_stp_count / denominator,
                    numerator=actual_stp_count,
                    denominator=denominator,
                ),
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-EXC",
                    phase="pilot",
                    period=period,
                    metric="exception_rate",
                    value=actual_exception_count / denominator,
                    numerator=actual_exception_count,
                    denominator=denominator,
                ),
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-MANUAL",
                    phase="pilot",
                    period=period,
                    metric="manual_minutes_per_document",
                    value=manual_minutes,
                    numerator=manual_minutes * denominator,
                    denominator=denominator,
                ),
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-CLOSE",
                    phase="pilot",
                    period=period,
                    metric="month_close_days",
                    value=close_days,
                    numerator=close_days,
                    denominator=1,
                ),
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-COST",
                    phase="pilot",
                    period=period,
                    metric="unit_cost",
                    value=unit_cost,
                    numerator=unit_cost * denominator,
                    denominator=denominator,
                ),
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-CORR",
                    phase="pilot",
                    period=period,
                    metric="human_correction_rejection_rate",
                    value=actual_correction_count / denominator,
                    numerator=actual_correction_count,
                    denominator=denominator,
                ),
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-UNAUTH",
                    phase="pilot",
                    period=period,
                    metric="unauthorized_writes",
                    value=unauthorized,
                    numerator=unauthorized,
                    denominator=1,
                ),
                _metric_row(
                    script,
                    evidence_rows,
                    record_id=f"P-{period}-DIFF",
                    phase="pilot",
                    period=period,
                    metric="data_diff_cents",
                    value=diff_cents,
                    numerator=diff_cents,
                    denominator=1,
                ),
            ]
        )
    return {
        "register": register,
        "thresholds": thresholds,
        "signoffs": signoffs,
        "scope": scope_rows,
        "samples": sample_rows,
        "worktime": worktime_rows,
        "evidence": evidence_rows,
        "metrics": metric_rows,
    }


def _evaluate(script, data, **kwargs):
    return script.evaluate_pilot(
        data["register"],
        data["thresholds"],
        data["metrics"],
        data["signoffs"],
        scope_rows=data["scope"],
        sample_rows=data["samples"],
        worktime_rows=data["worktime"],
        evidence_rows=data["evidence"],
        **kwargs,
    )


def _metric(data, period, metric, phase="pilot"):
    for row in data["metrics"]:
        if row["phase"] == phase and row["period"] == period and row["metric"] == metric:
            return row
    raise AssertionError(f"metric not found: {phase}/{period}/{metric}")


def test_blank_templates_are_blocked_and_do_not_fabricate_conclusion(capsys):
    script = _load_script()
    result = script.evaluate_files()
    assert result["status"] == "blocked"
    assert result["decision"] is None
    assert result["decision_label"] is None
    assert result["blocked_reasons"]
    assert result["missing_inputs"] == list(script.EXPECTED_REGISTER_IDS)
    assert result["unsigned_signoffs"] == list(script.REQUIRED_SIGNOFF_IDS)
    assert result["unsigned_thresholds"] == list(script.REQUIRED_THRESHOLD_KEYS)
    assert "baseline:manual_minutes_per_document" in result["missing_metrics"]
    assert "pilot:periods" in result["missing_metrics"]
    assert result["model_used"] is False
    assert result["auto_l3_enable"] is False
    assert result["auto_permission_changes"] == []
    assert result["auto_config_changes"] == []
    assert result["caliber_version"] == script.CALIBER_VERSION
    assert script.exit_code_for(result) == 2

    exit_code = script.main([])
    assert exit_code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "blocked"
    assert payload["decision"] is None


def test_templates_are_empty_todos_without_fabricated_signoffs_or_evidence():
    register = _read_rows(REGISTER)
    assert len(register) == 18
    assert {row["status"] for row in register} == {"待客户输入"}
    assert all(not row["evidence_ref"] for row in register)
    assert [row["item_id"] for row in register] == [f"F4-{i:02d}" for i in range(1, 19)]

    signoffs = _read_rows(SIGNOFFS)
    assert len(signoffs) == 4
    assert {row["status"] for row in signoffs} == {"待签署"}
    assert all(
        not row["signed_by"] and not row["signed_at"] and not row["evidence_ref"]
        for row in signoffs
    )

    thresholds = _read_rows(THRESHOLDS)
    assert len(thresholds) == 9
    assert {row["status"] for row in thresholds} == {"待签认"}
    assert all(
        not row["approved_target"]
        and not row["approved_by"]
        and not row["approved_at"]
        and not row["evidence_ref"]
        for row in thresholds
    )
    assert all(row["approved_target"] == "" for row in thresholds)
    assert all(
        not row["proposed_target"] or row["proposed_target"] != row["approved_target"]
        for row in thresholds
    )

    for path in (METRICS, SCOPE, SAMPLES, WORKTIME, EVIDENCE, ISSUE_LOG):
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert rows == [], path.name
    # 新模板表头包含按法人/账套/期间/流程版本/证据独立核验与更新时间字段。
    metrics_header = METRICS.read_text(encoding="utf-8").splitlines()[0].split(",")
    for column in (
        "company_id",
        "book_id",
        "process_version",
        "numerator",
        "denominator",
        "evidence_ref",
        "updated_at",
    ):
        assert column in metrics_header
    assert "independent" in EVIDENCE.read_text(encoding="utf-8").splitlines()[0]
    assert "straight_through" in SAMPLES.read_text(encoding="utf-8").splitlines()[0]
    assert "category" in WORKTIME.read_text(encoding="utf-8").splitlines()[0]

    stage_text = STAGE_REVIEW.read_text(encoding="utf-8")
    switch_text = SWITCH_PLAN.read_text(encoding="utf-8")
    assert "- [x]" not in stage_text
    assert "待填写" in stage_text and "待运行" in stage_text
    assert "待签字" in switch_text and "待填写" in switch_text
    assert "合成" in stage_text and "不得用合成/演示数据" in stage_text


def test_single_month_ready_fixture_is_observation_only_not_expansion():
    script = _load_script()
    data = _fixture(script)
    result = _evaluate(script, data)
    assert result["status"] == "evaluated", result.get("errors")
    assert result["decision"] == "single_month_observation_only"
    assert result["decision_label"].startswith("单月观测")
    assert result["checks_passed"]["primary"] is True
    assert result["checks_passed"]["guardrails"] is True
    assert result["checks_passed"]["consecutive_two_months"] is False
    assert result["checks_passed"]["single_month_observation_only"] is True
    assert result["baseline_period"] == "2026-10"
    assert result["pilot_periods"] == ["2026-11"]
    assert result["metrics_summary"]["baseline_manual_minutes_per_document"] == 10.0
    assert result["metrics_summary"]["pilot"]["2026-11"]["manual_time_reduction_rate"] == 0.7
    assert result["model_used"] is False
    assert result["auto_l3_enable"] is False
    assert result["auto_config_changes"] == []
    assert result["auto_permission_changes"] == []
    assert result["requires_human_approval"] is True
    assert script.exit_code_for(result) == 0

    group = result["metrics_summary"]["groups"][0]
    assert group["group"] == f"{COMPANY}/{BOOK}/{PROCESS_VERSION}"
    stp_card = group["pilot"]["2026-11"]["straight_through_rate"]
    assert stp_card["numerator"] == 18 and stp_card["denominator"] == 20
    assert stp_card["value"] == 0.9
    assert stp_card["period"] == "2026-11"
    assert stp_card["source"] and stp_card["updated_at"] == "2026-12-16T10:00:00+08:00"
    baseline_card = group["baseline_manual_minutes_per_document"]
    assert baseline_card["numerator"] == 200 and baseline_card["denominator"] == 20
    breakdown = group["breakdown"]["2026-11"]
    assert breakdown["denominator"] == 20
    assert breakdown["counts"]["straight_through"] == 18
    assert breakdown["counts"]["exception"] == 2
    assert breakdown["counts"]["formal_completion"] == 18
    assert breakdown["counts"]["automated_handling"] == 18
    assert breakdown["breakdown_rates"]["straight_through_rate"] == 0.9
    assert breakdown["breakdown_rates"]["first_pass_rate"] == 0.9
    assert breakdown["exclusions"]["excluded_documents"] == 2
    assert breakdown["exclusions"]["reasons"]["exception_recorded"] == 2
    assert breakdown["exclusions"]["reasons"]["not_automated"] == 2
    assert breakdown["exclusions"]["reason_labels"]["exception_recorded"]
    assert breakdown["process_elapsed_minutes"]["per_document"] == 5.0
    assert breakdown["effective_work_minutes"]["per_document"] == 3.0
    assert breakdown["effective_work_minutes"]["mandatory_review_included"] is True
    assert breakdown["effective_work_minutes"]["waiting_seconds_by_category"] == {
        "wait_review": 20 * 60.0
    }
    assert breakdown["effective_work_minutes"]["idle_excluded_seconds"] == 0.0
    assert breakdown["effective_work_minutes"]["parallel_overlap_excluded_seconds"] == 0.0
    aggregate = result["metrics_summary"]["aggregate_by_period"]["2026-11"]
    assert aggregate["manual_minutes_per_document"]["numerator"] == 60.0
    assert aggregate["manual_minutes_per_document"]["denominator"] == 20


def test_two_consecutive_months_expand_l3_and_other_decision_paths():
    script = _load_script()
    data = _fixture(script, pilot_periods=("2026-11", "2026-12"))
    result = _evaluate(script, data)
    assert result["status"] == "evaluated", result.get("errors")
    assert result["pilot_periods"] == ["2026-11", "2026-12"]
    assert result["checks_passed"]["consecutive_two_months"] is True
    assert result["decision"] == "expand_l3_recommended"

    rollout_data = _fixture(
        script,
        pilot_periods=("2026-11", "2026-12"),
        stp_count=15,
    )
    rollout = _evaluate(script, rollout_data)
    assert rollout["status"] == "evaluated", rollout.get("errors")
    assert rollout["decision"] == "rollout_recommended_without_l3"
    assert rollout["checks_passed"]["primary"] is True
    assert rollout["checks_passed"]["expand_l3_stp"] is False

    extended_data = _fixture(
        script,
        pilot_periods=("2026-11", "2026-12"),
        stp_count=15,
        exception_count=4,
    )
    extended = _evaluate(script, extended_data)
    assert extended["status"] == "evaluated", extended.get("errors")
    assert extended["decision"] == "extend_pilot_recommended"
    assert extended["checks_passed"]["primary"] is False
    assert extended["checks_passed"]["guardrails"] is True

    rollback_data = _fixture(
        script,
        pilot_periods=("2026-11", "2026-12"),
        unauthorized=1.0,
    )
    rollback = _evaluate(script, rollback_data)
    assert rollback["status"] == "evaluated", rollback.get("errors")
    assert rollback["decision"] == "rollback_recommended"
    assert rollback["checks_passed"]["guardrails"] is False


def test_denominator_empty_or_zero_is_rejected():
    script = _load_script()
    data = _fixture(script)
    row = _metric(data, "2026-11", "exception_rate")
    row["numerator"] = "0"
    row["denominator"] = ""
    row["value"] = "0.9"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("缺少可核对的分子/分母" in error for error in result["errors"])
    assert result["decision"] is None

    zero = _fixture(script)
    row = _metric(zero, "2026-11", "exception_rate")
    row["numerator"] = "0"
    row["denominator"] = "0"
    row["value"] = "0"
    result = _evaluate(script, zero)
    assert result["status"] == "rejected"
    assert any("分母必须为正整数" in error for error in result["errors"])


def test_ratio_contradiction_90_percent_with_0_of_100_rejected():
    script = _load_script()
    data = _fixture(script)
    row = _metric(data, "2026-11", "straight_through_rate")
    row["value"] = "0.90"
    row["numerator"] = "0"
    row["denominator"] = "100"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert result["decision"] is None
    assert any("矛盾输入" in error and "不一致" in error for error in result["errors"])
    assert script.exit_code_for(result) == 1


def test_baseline_and_pilot_same_month_rejected():
    script = _load_script()
    data = _fixture(script, baseline_period="2026-11", pilot_periods=("2026-11",))
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert result["decision"] is None
    assert any("基线与试点不得同月" in error for error in result["errors"])


def test_duplicate_metric_and_duplicate_sample_rejected():
    script = _load_script()
    data = _fixture(script)
    snapshot = deep_copy(data)
    duplicate = dict(_metric(data, "2026-11", "exception_rate"))
    duplicate["record_id"] = "P-DUP-EXC"
    duplicate["evidence_ref"] = "EV-DUP-METRIC"
    _add_evidence(data["evidence"], "EV-DUP-METRIC")
    data["metrics"].append(duplicate)
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("重复" in error for error in result["errors"])

    data = snapshot
    dup_sample = dict(next(s for s in data["samples"] if s["phase"] == "pilot"))
    data["samples"].append(dup_sample)
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("样本唯一标识重复" in error for error in result["errors"])


def deep_copy(data):
    return copy.deepcopy(data)


def test_mixed_company_book_or_unauthorized_scope_rejected():
    script = _load_script()
    data = _fixture(script)
    row = _metric(data, "2026-11", "straight_through_rate")
    row["company_id"] = "OTHER-CO"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("不在已授权范围" in error and "混合法人" in error for error in result["errors"])

    data = _fixture(script)
    sample = next(s for s in data["samples"] if s["phase"] == "pilot")
    sample["book_id"] = "OTHER-BOOK"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("不在已授权范围" in error for error in result["errors"])

    data = _fixture(script)
    data["scope"][0]["authorization_ref"] = "WRONG-AUTH"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("错误授权" in error for error in result["errors"])


def test_duplicate_evidence_reference_and_manifest_sha_rejected():
    script = _load_script()
    data = _fixture(script)
    first = _metric(data, "2026-11", "straight_through_rate")
    second = _metric(data, "2026-11", "exception_rate")
    second["evidence_ref"] = first["evidence_ref"]
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("被重复引用" in error for error in result["errors"])

    data = _fixture(script)
    ev_rows = data["evidence"]
    source = next(row for row in ev_rows if row["evidence_ref"] == "EV-METRIC-P-2026-11-STP")
    target = next(row for row in ev_rows if row["evidence_ref"] == "EV-METRIC-P-2026-11-EXC")
    target["sha256"] = source["sha256"]
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("重复证据内容" in error for error in result["errors"])


def test_future_period_and_nonconsecutive_periods_rejected():
    script = _load_script()
    future = _fixture(script, pilot_periods=("2099-01",))
    result = _evaluate(script, future)
    assert result["status"] == "rejected"
    assert any("未来期" in error for error in result["errors"])

    gap = _fixture(script, baseline_period="2026-08", pilot_periods=("2026-09", "2026-11"))
    result = _evaluate(script, gap)
    assert result["status"] == "rejected"
    assert any("必须连续" in error or "非连续" in error for error in result["errors"])
    assert result["decision"] is None


def test_nan_infinity_and_unsigned_thresholds():
    script = _load_script()
    data = _fixture(script)
    row = _metric(data, "2026-11", "month_close_days")
    row["value"] = "NaN"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("非数值" in error for error in result["errors"])

    data = _fixture(script)
    threshold = next(row for row in data["thresholds"] if row["threshold_key"] == "stp_pilot_min")
    threshold["approved_target"] = "Infinity"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("非数值" in error for error in result["errors"])

    data = _fixture(script)
    threshold = next(row for row in data["thresholds"] if row["threshold_key"] == "stp_pilot_min")
    threshold["approved_target"] = ""
    threshold["status"] = "待签认"
    result = _evaluate(script, data)
    assert result["status"] == "blocked"
    assert result["decision"] is None
    assert result["unsigned_thresholds"] == ["stp_pilot_min"]
    assert any("未签认的判定阈值" in reason for reason in result["blocked_reasons"])

    data = _fixture(script)
    data["register"][0]["evidence_ref"] = ""
    data["signoffs"][2]["evidence_ref"] = ""
    result = _evaluate(script, data)
    assert result["status"] == "blocked"
    assert "F4-01" in result["missing_inputs"]
    assert "F4S-03" in result["unsigned_signoffs"]


def test_wrong_authorization_and_self_asserted_authorized_real_without_evidence():
    script = _load_script()
    data = _fixture(script)
    row = _metric(data, "2026-11", "straight_through_rate")
    row["authorization_ref"] = "WRONG-AUTH"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("错误授权" in error for error in result["errors"])

    data = _fixture(script)
    sample = next(s for s in data["samples"] if s["phase"] == "pilot")
    sample["authorization_ref"] = "WRONG-AUTH"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("错误授权" in error for error in result["errors"])

    data = _fixture(script)
    row = _metric(data, "2026-11", "exception_rate")
    row["evidence_ref"] = ""
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("缺少 evidence_ref" in error for error in result["errors"])

    data = _fixture(script)
    row = _metric(data, "2026-11", "exception_rate")
    data["evidence"] = [ev for ev in data["evidence"] if ev["evidence_ref"] != row["evidence_ref"]]
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("未在证据清单核验" in error for error in result["errors"])

    data = _fixture(script)
    row = _metric(data, "2026-11", "exception_rate")
    ev = next(ev for ev in data["evidence"] if ev["evidence_ref"] == row["evidence_ref"])
    ev["independent"] = "否"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("独立证据" in error for error in result["errors"])

    data = _fixture(script)
    ev = next(ev for ev in data["evidence"] if ev["evidence_ref"] == "EV-METRIC-P-2026-11-EXC")
    ev["status"] = "待核验"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert result["decision"] is None


def test_manual_full_process_without_rejection_not_counted_as_stp():
    script = _load_script()
    data = _fixture(script, stp_count=17, exception_count=2, manual_count=1)
    result = _evaluate(script, data)
    assert result["status"] == "evaluated", result.get("errors")
    group = result["metrics_summary"]["groups"][0]
    stp_card = group["pilot"]["2026-11"]["straight_through_rate"]
    assert stp_card["numerator"] == 17 and stp_card["denominator"] == 20
    breakdown = group["breakdown"]["2026-11"]
    assert breakdown["counts"]["straight_through"] == 17
    assert breakdown["counts"]["first_pass"] == 18  # 17 自动 + 1 人工零驳回
    assert breakdown["counts"]["automated_handling"] == 17
    assert breakdown["exclusions"]["reasons"]["manual_source"] == 1
    assert breakdown["exclusions"]["reasons"]["not_automated"] == 3

    bad = deep_copy(data)
    manual_sample = next(
        s for s in bad["samples"] if s["phase"] == "pilot" and s["source_kind"] == "manual"
    )
    manual_sample["automated_handling"] = "是"
    result = _evaluate(script, bad)
    assert result["status"] == "rejected"
    assert any("人工全程录入" in error for error in result["errors"])

    bad = deep_copy(data)
    manual_sample = next(
        s for s in bad["samples"] if s["phase"] == "pilot" and s["source_kind"] == "manual"
    )
    manual_sample["straight_through"] = "是"
    result = _evaluate(script, bad)
    assert result["status"] == "rejected"
    assert any("straight_through=是" in error for error in result["errors"])


def test_overnight_wait_not_counted_as_manual_time_and_process_elapsed_separate():
    script = _load_script()
    data = _fixture(script)
    # 让全部试点样本的批准时间跨到次日（流程历时 24h+），有效工时仍为 3 分钟/单证。
    for sample in data["samples"]:
        if sample["phase"] == "pilot":
            submitted = datetime.fromisoformat(sample["submitted_at"])
            sample["approved_at"] = (submitted + timedelta(hours=24)).isoformat()
    result = _evaluate(script, data)
    assert result["status"] == "evaluated", result.get("errors")
    group = result["metrics_summary"]["groups"][0]
    breakdown = group["breakdown"]["2026-11"]
    assert breakdown["process_elapsed_minutes"]["per_document"] == 1440.0
    assert breakdown["effective_work_minutes"]["per_document"] == 3.0
    assert group["pilot"]["2026-11"]["manual_minutes_per_document"]["value"] == 3.0

    bad = deep_copy(data)
    manual_metric = _metric(bad, "2026-11", "manual_minutes_per_document")
    manual_metric["numerator"] = str(1440.0 * 20)
    manual_metric["denominator"] = "20"
    manual_metric["value"] = "1440.0"
    result = _evaluate(script, bad)
    assert result["status"] == "rejected"
    assert any("隔夜等待计为人工时间" in error or "流程历时" in error for error in result["errors"])
    assert result["decision"] is None


def test_synthetic_or_unproven_provenance_is_rejected():
    script = _load_script()
    for provenance in ("synthetic", "demo", "合成", "演示", "unknown_source", "test"):
        data = _fixture(script)
        data["metrics"][0]["provenance"] = provenance
        result = _evaluate(script, data)
        assert result["status"] == "rejected", provenance
        assert result["decision"] is None
        assert any("provenance" in error for error in result["errors"])

    data = _fixture(script)
    data["samples"][0]["provenance"] = "synthetic"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("provenance" in error for error in result["errors"])

    data = _fixture(script)
    data["metrics"][0]["provenance"] = ""
    data["metrics"][0]["status"] = ""
    result = _evaluate(script, data)
    assert result["status"] == "blocked"
    assert any("pending:" in item for item in result["missing_metrics"])


def test_missing_or_invalid_metrics_and_thresholds_are_reported():
    script = _load_script()
    data = _fixture(script)
    data["metrics"] = [
        row
        for row in data["metrics"]
        if not (
            row["phase"] == "pilot"
            and row["period"] == "2026-11"
            and row["metric"] == "exception_rate"
        )
    ]
    result = _evaluate(script, data)
    assert result["status"] == "blocked"
    assert "2026-11:exception_rate" in result["missing_metrics"]

    data = _fixture(script)
    row = _metric(data, "2026-11", "straight_through_rate")
    row["value"] = "1.2"
    row["numerator"] = "24"
    row["denominator"] = "20"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("应在 0–1 之间" in error for error in result["errors"])

    data = _fixture(script)
    row = _metric(data, "2026-10", "manual_minutes_per_document", phase="baseline")
    row["value"] = "0"
    row["numerator"] = "0"
    row["denominator"] = "20"
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("基线人工分钟必须大于 0" in error for error in result["errors"])

    three = _fixture(
        script, baseline_period="2025-10", pilot_periods=("2025-11", "2025-12", "2026-01")
    )
    result = _evaluate(script, three)
    assert result["status"] == "rejected"
    assert any("1–2 个月" in error for error in result["errors"])

    data = _fixture(script)
    threshold = next(row for row in data["thresholds"] if row["threshold_key"] == "stp_pilot_min")
    threshold["operator"] = "<="
    result = _evaluate(script, data)
    assert result["status"] == "rejected"
    assert any("操作符" in error for error in result["errors"])


def test_worktime_events_handle_pause_idle_parallel_and_cross_day():
    script = _load_script()
    data = _fixture(script)
    target = next(s for s in data["samples"] if s["phase"] == "pilot")
    sample_id = target["sample_id"]
    # 为同一样本增加第二个并行任务（临时支援/复核），与任务一重叠 60s，并含切后台 30s。
    ev_ref = "EV-WT-PARALLEL-TASK"
    _add_evidence(data["evidence"], ev_ref)
    base = datetime.fromisoformat("2026-11-01T09:00:00+08:00")
    extra_events = [
        ("start", 0.0, "temp_support"),
        ("pause", 30.0, "background"),
        ("resume", 60.0, "temp_support"),
        ("complete", 90.0, "temp_support"),
    ]
    for i, (event_type, offset, category) in enumerate(extra_events, start=900):
        data["worktime"].append(
            {
                "event_id": f"W-PAR-{i}",
                "sample_id": sample_id,
                "phase": "pilot",
                "company_id": COMPANY,
                "book_id": BOOK,
                "period": "2026-11",
                "process_version": PROCESS_VERSION,
                "operator_ref": "TEST-OP-02",
                "task_ref": "TASK-2",
                "event_type": event_type,
                "event_time": _iso(base, offset),
                "category": category,
                "authorization_ref": AUTH,
                "evidence_ref": ev_ref,
                "provenance": "authorized_real",
                "status": "已采集",
                "note": "并行任务夹具",
            }
        )
    # 任务二有效 60s（0–30 + 60–90），与任务一活动区间（0–90 与 150–240）重叠 60s；
    # 并集仍为 180s，因此单证有效工时保持 3.0 分钟，不重复计时。
    result = _evaluate(script, data)
    assert result["status"] == "evaluated", result.get("errors")
    # 检查事件估计的分项记录：并行任务不重复计时，后台时间另列，等待时间排除。
    evidence, _, _ = script._parse_evidence(data["evidence"])
    scopes, _, _ = script._parse_scope(data["scope"], evidence, AUTH, script.DEFAULT_AS_OF)
    usage: dict[str, str] = {}
    parsed_samples, _, _ = script._parse_samples(
        data["samples"],
        scopes=scopes,
        evidence=evidence,
        as_of=script.DEFAULT_AS_OF,
        usage=usage,
    )
    parsed_worktime, _, errors = script._parse_worktime(
        data["worktime"], samples=parsed_samples, evidence=evidence, usage=usage
    )
    assert errors == []
    wt = parsed_worktime[sample_id]
    assert wt["effective_seconds"] == 180.0
    assert wt["parallel_overlap_excluded_seconds"] == 60.0
    assert wt["waiting_by_category"]["background"] == 30.0
    assert wt["task_count"] == 2


def test_missing_column_schema_is_rejected(tmp_path: Path):
    script = _load_script()
    bad = tmp_path / "bad_register.csv"
    bad.write_text("item_id,status\nF4-01,待客户输入\n", encoding="utf-8")
    result = script.evaluate_files(
        register_path=bad,
        thresholds_path=THRESHOLDS,
        metrics_path=METRICS,
        signoffs_path=SIGNOFFS,
        scope_path=SCOPE,
        samples_path=SAMPLES,
        worktime_path=WORKTIME,
        evidence_path=EVIDENCE,
    )
    assert result["status"] == "rejected"
    assert any("缺少列" in error for error in result["errors"])
    assert script.exit_code_for(result) == 1


def test_cli_runs_with_ready_fixture_files(tmp_path: Path, capsys):
    script = _load_script()
    data = _fixture(script)
    paths = {
        "register": tmp_path / "register.csv",
        "thresholds": tmp_path / "thresholds.csv",
        "metrics": tmp_path / "metrics.csv",
        "signoffs": tmp_path / "signoffs.csv",
        "scope": tmp_path / "scope.csv",
        "samples": tmp_path / "samples.csv",
        "worktime": tmp_path / "worktime.csv",
        "evidence": tmp_path / "evidence.csv",
    }
    _write_rows(paths["register"], script.REGISTER_COLUMNS, data["register"])
    _write_rows(paths["thresholds"], script.THRESHOLD_COLUMNS, data["thresholds"])
    _write_rows(paths["metrics"], script.METRIC_COLUMNS, data["metrics"])
    _write_rows(paths["signoffs"], script.SIGNOFF_COLUMNS, data["signoffs"])
    _write_rows(paths["scope"], script.SCOPE_COLUMNS, data["scope"])
    _write_rows(paths["samples"], script.SAMPLE_COLUMNS, data["samples"])
    _write_rows(paths["worktime"], script.WORKTIME_COLUMNS, data["worktime"])
    _write_rows(paths["evidence"], script.EVIDENCE_COLUMNS, data["evidence"])
    exit_code = script.main(
        [
            "--register",
            str(paths["register"]),
            "--thresholds",
            str(paths["thresholds"]),
            "--metrics",
            str(paths["metrics"]),
            "--signoffs",
            str(paths["signoffs"]),
            "--scope",
            str(paths["scope"]),
            "--samples",
            str(paths["samples"]),
            "--worktime",
            str(paths["worktime"]),
            "--evidence",
            str(paths["evidence"]),
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "evaluated"
    assert payload["decision"] == "single_month_observation_only"


def test_f4_docs_and_acceptance_record_blockers_and_templates():
    doc = F4_DOC.read_text(encoding="utf-8")
    kit = F4_KIT.read_text(encoding="utf-8")
    acceptance = CURRENT_ACCEPTANCE.read_text(encoding="utf-8")
    for text in (doc, kit):
        assert "阻塞" in text
        assert "授权" in text
        assert "F4-01" in text and "F4-18" in text
        assert "待客户输入" in text
        assert "scripts/f4_pilot_gate.py" in text
        assert "不得" in text
        assert "单月观测" in text
        assert "有效工时" in text
    for name in (
        "f4_pilot_inputs_authorization.csv",
        "f4_pilot_decision_thresholds.csv",
        "f4_pilot_metrics.csv",
        "f4_pilot_weekly_issue_log.csv",
        "f4_pilot_signoffs.csv",
        "f4_pilot_switch_rollback_plan.md",
        "f4_pilot_stage_review_checklist.md",
        "f4_pilot_scope.csv",
        "f4_pilot_samples.csv",
        "f4_pilot_worktime_events.csv",
        "f4_pilot_evidence_manifest.csv",
    ):
        assert name in doc, name
        assert name in kit, name
    assert "pending_postgres_apply" in doc
    assert "未伪造客户数据/签认/试点结果" in doc or "不伪造" in doc
    index = (ROOT / "docs" / "DOCUMENTATION_INDEX.md").read_text(encoding="utf-8")
    assert "F4_TAXI_PILOT_EVALUATION_20261216.md" in index
    assert "F4 出租车试点" in doc
    assert "F4 阻塞" in acceptance
    assert "阻塞" in acceptance
    assert "TEST-FIXTURE" not in doc
    assert "TEST-FIXTURE" not in acceptance


def test_r25a_human_minutes_merge_same_person_across_raw_samples():
    script = _load_script()
    data = _fixture(script)
    # The fixture has twenty different samples timed concurrently by one account.
    result = _evaluate(script, data)
    group = result["metrics_summary"]["groups"][0]
    baseline = group["baseline_labor"]
    assert baseline["raw_count"] == 20
    assert baseline["minutes_per_100"] == 50
    assert baseline["overlap_seconds"] == 19 * 600
    current = group["breakdown"]["2026-11"]["labor"]
    assert current["minutes_per_100"] == 15
    assert current["paired_comparison_ready"] is False
    assert "TEST-OP" not in str(current)


def test_r25a_parallel_people_and_offline_overlap():
    script = _load_script()
    base = datetime.fromisoformat("2026-11-01T09:00:00+08:00")
    end = base + timedelta(seconds=60)
    intervals = {"one": {"labor_segments": [
        ("cashier", base, end, "work"), ("cashier", base, end, "offline"),
        ("reviewer", base, end, "mandatory_review"),
    ]}}
    labor = script._labor_summary([{"sample_id": "one"}], intervals)
    assert labor["minutes_per_100"] == 200
    assert labor["offline_added_seconds"] == 0
    assert labor["operators"] == 2
    assert script._labor_summary([{"sample_id": "missing"}], intervals)["minutes_per_100"] is None


def test_r25a_collect_baseline_before_pilot_without_authorizing_expansion():
    script = _load_script()
    data = _fixture(script, pilot_periods=())
    result = _evaluate(script, data)
    assert result["status"] == "blocked"
    assert not result.get("decision")
    assert len(result["baseline_observations"]) == 1
    summary = result["baseline_observations"][0]
    assert summary["period"] == "2026-10"
    assert summary["labor"]["raw_count"] == 20
    assert summary["labor"]["minutes_per_100"] == 50
    assert summary["labor"]["complete"]
    data["worktime"] = []
    result = _evaluate(script, data)
    assert not result["baseline_observations"][0]["labor"]["complete"]
    assert result["baseline_observations"][0]["labor"]["minutes_per_100"] is None
