"""F4 出租车试点双轨并跑：输入/授权清单、判定脚本与模板契约测试。

全部夹具均为单元测试用的合成行，不是试点证据，不写入仓库证据文件，不代表客户授权/签认。
"""

from __future__ import annotations

import csv
import importlib.util
import json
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
ISSUE_LOG = TEMPLATES / "f4_pilot_weekly_issue_log.csv"
STAGE_REVIEW = TEMPLATES / "f4_pilot_stage_review_checklist.md"
SWITCH_PLAN = TEMPLATES / "f4_pilot_switch_rollback_plan.md"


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
        row["evidence_ref"] = "TEST-FIXTURE-AUTH"
    signoffs = _read_rows(SIGNOFFS)
    for row in signoffs:
        if row["signoff_id"] in script.REQUIRED_SIGNOFF_IDS:
            row["signed_by"] = "TEST-FIXTURE-SIGNER"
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


def _metric_row(record_id, phase, period, metric, value):
    return {
        "record_id": record_id,
        "phase": phase,
        "period": period,
        "metric": metric,
        "value": str(value),
        "numerator": "",
        "denominator": "",
        "unit": "",
        "source_endpoint_or_export": "TEST-FIXTURE",
        "source_ref": "TEST-FIXTURE-SOURCE",
        "authorization_ref": "TEST-FIXTURE-AUTH",
        "provenance": "authorized_real",
        "collected_by": "TEST-FIXTURE-COLLECTOR",
        "collected_at": "2026-12-16",
        "status": "已采集",
        "note": "单元测试夹具，非试点证据",
    }


def _ready_metrics(
    script,
    *,
    period: str = "2027-01",
    baseline_minutes: float = 10.0,
    stp: float = 0.90,
    exception_rate: float = 0.10,
    manual_minutes: float = 3.0,
    close_days: float = 3.0,
    unit_cost: float = 12.0,
    correction_rate: float = 0.03,
    unauthorized: float = 0.0,
    diff_cents: float = 0.0,
) -> list[dict[str, str]]:
    values = {
        "straight_through_rate": stp,
        "exception_rate": exception_rate,
        "manual_minutes_per_document": manual_minutes,
        "month_close_days": close_days,
        "unit_cost": unit_cost,
        "human_correction_rejection_rate": correction_rate,
        "unauthorized_writes": unauthorized,
        "data_diff_cents": diff_cents,
    }
    rows = [_metric_row("M-000", "baseline", "2026-12", "manual_minutes_per_document", baseline_minutes)]
    for index, name in enumerate(script.PILOT_METRICS, start=1):
        rows.append(_metric_row(f"M-{index:03d}", "pilot", period, name, values[name]))
    return rows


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
    assert all(not row["signed_by"] and not row["signed_at"] and not row["evidence_ref"] for row in signoffs)

    thresholds = _read_rows(THRESHOLDS)
    assert len(thresholds) == 9
    assert {row["status"] for row in thresholds} == {"待签认"}
    assert all(
        not row["approved_target"] and not row["approved_by"] and not row["approved_at"] and not row["evidence_ref"]
        for row in thresholds
    )
    # proposed targets may be planning defaults, but approved_target is never prefilled.
    assert all(row["approved_target"] == "" for row in thresholds)
    assert all(
        not row["proposed_target"] or row["proposed_target"] != row["approved_target"]
        for row in thresholds
    )

    with METRICS.open("r", encoding="utf-8-sig", newline="") as handle:
        metric_rows = list(csv.DictReader(handle))
    assert metric_rows == []
    with ISSUE_LOG.open("r", encoding="utf-8-sig", newline="") as handle:
        issue_rows = list(csv.DictReader(handle))
    assert issue_rows == []

    stage_text = STAGE_REVIEW.read_text(encoding="utf-8")
    switch_text = SWITCH_PLAN.read_text(encoding="utf-8")
    assert "- [x]" not in stage_text
    assert "待填写" in stage_text and "待运行" in stage_text
    assert "待签字" in switch_text and "待填写" in switch_text
    assert "合成" in stage_text and "不得用合成/演示数据" in stage_text


def test_ready_fixture_reaches_expand_l3_recommendation_but_never_auto_changes():
    script = _load_script()
    register, thresholds, signoffs = _ready_inputs(script)
    result = script.evaluate_pilot(register, thresholds, _ready_metrics(script), signoffs)
    assert result["status"] == "evaluated"
    assert result["decision"] == "expand_l3_recommended"
    assert result["blocked_reasons"] == []
    assert all(check["passed"] for check in result["checks"])
    assert result["checks_passed"] == {"primary": True, "expand_l3_stp": True, "guardrails": True}
    assert result["metrics_summary"]["baseline_manual_minutes_per_document"] == 10.0
    assert result["metrics_summary"]["pilot"]["2027-01"]["manual_time_reduction_rate"] == 0.7
    assert result["model_used"] is False
    assert result["auto_l3_enable"] is False
    assert result["auto_config_changes"] == []
    assert result["auto_permission_changes"] == []
    assert result["requires_human_approval"] is True
    assert script.exit_code_for(result) == 0


def test_two_pilot_months_and_other_decision_paths():
    script = _load_script()
    register, thresholds, signoffs = _ready_inputs(script)
    # STP 达到试点达标线但未达扩大 L3/推广目标 -> 仅建议推广不扩大 L3。
    rollout = script.evaluate_pilot(
        register, thresholds, _ready_metrics(script, stp=0.75), signoffs
    )
    assert rollout["decision"] == "rollout_recommended_without_l3"
    assert rollout["checks_passed"]["primary"] is True
    assert rollout["checks_passed"]["expand_l3_stp"] is False

    extended = script.evaluate_pilot(
        register, thresholds, _ready_metrics(script, exception_rate=0.20), signoffs
    )
    assert extended["decision"] == "extend_pilot_recommended"
    assert extended["checks_passed"]["primary"] is False
    assert extended["checks_passed"]["guardrails"] is True

    rollback = script.evaluate_pilot(
        register, thresholds, _ready_metrics(script, unauthorized=1), signoffs
    )
    assert rollback["decision"] == "rollback_recommended"
    assert rollback["checks_passed"]["guardrails"] is False

    first = _ready_metrics(script, period="2027-01")
    second = _ready_metrics(script, period="2027-02", stp=0.86, manual_minutes=2.8)
    baseline = [row for row in first if row["phase"] == "baseline"]
    pilot_first = [row for row in first if row["phase"] == "pilot"]
    pilot_second = [row for row in second if row["phase"] == "pilot"]
    metrics_two = baseline + pilot_first + pilot_second
    result = script.evaluate_pilot(register, thresholds, metrics_two, signoffs)
    assert result["status"] == "evaluated"
    assert result["pilot_periods"] == ["2027-01", "2027-02"]
    assert result["decision"] == "expand_l3_recommended"


def test_synthetic_or_unproven_provenance_is_rejected():
    script = _load_script()
    register, thresholds, signoffs = _ready_inputs(script)
    for provenance in ("synthetic", "demo", "合成", "演示", "unknown_source", "test"):
        metrics = _ready_metrics(script)
        metrics[0]["provenance"] = provenance
        result = script.evaluate_pilot(register, thresholds, metrics, signoffs)
        assert result["status"] == "rejected", provenance
        assert result["decision"] is None
        assert any("provenance" in error for error in result["errors"])
        assert script.exit_code_for(result) == 1

    metrics = _ready_metrics(script)
    metrics[0]["provenance"] = ""
    result = script.evaluate_pilot(register, thresholds, metrics, signoffs)
    assert result["status"] == "blocked"
    assert "pending:M-000" in result["missing_metrics"]


def test_unapproved_thresholds_and_unsigned_inputs_block_instead_of_estimating():
    script = _load_script()
    register, thresholds, signoffs = _ready_inputs(script)
    thresholds[0]["approved_target"] = ""
    thresholds[0]["status"] = "待签认"
    result = script.evaluate_pilot(register, thresholds, _ready_metrics(script), signoffs)
    assert result["status"] == "blocked"
    assert result["decision"] is None
    assert result["unsigned_thresholds"] == ["stp_pilot_min"]

    register[0]["evidence_ref"] = ""
    signoffs[2]["evidence_ref"] = ""
    result = script.evaluate_pilot(register, thresholds, _ready_metrics(script), signoffs)
    assert register[0]["status"] == "已提供"
    assert result["status"] == "blocked"
    assert "F4-01" in result["missing_inputs"]
    assert "F4S-03" in result["unsigned_signoffs"]


def test_missing_or_invalid_metrics_and_thresholds_are_reported():
    script = _load_script()
    register, thresholds, signoffs = _ready_inputs(script)
    metrics = _ready_metrics(script)
    metrics = [row for row in metrics if row["metric"] != "exception_rate" or row["phase"] != "pilot"]
    result = script.evaluate_pilot(register, thresholds, metrics, signoffs)
    assert result["status"] == "blocked"
    assert "2027-01:exception_rate" in result["missing_metrics"]

    bad_ratio = _ready_metrics(script, stp=1.2)
    result = script.evaluate_pilot(register, thresholds, bad_ratio, signoffs)
    assert result["status"] == "rejected"
    assert any("应在 0–1 之间" in error for error in result["errors"])

    duplicate = _ready_metrics(script)
    duplicate.append(dict(duplicate[1]))
    result = script.evaluate_pilot(register, thresholds, duplicate, signoffs)
    assert result["status"] == "rejected"
    assert any("重复" in error for error in result["errors"])

    zero_baseline = _ready_metrics(script, baseline_minutes=0)
    result = script.evaluate_pilot(register, thresholds, zero_baseline, signoffs)
    assert result["status"] == "rejected"
    assert any("基线人工分钟必须大于 0" in error for error in result["errors"])

    three_periods = _ready_metrics(script)
    for period in ("2027-02", "2027-03"):
        for name in script.PILOT_METRICS:
            row = _metric_row(f"X-{period}-{name}", "pilot", period, name, 1.0)
            row["value"] = "0.90" if name == "straight_through_rate" else "3"
            three_periods.append(row)
    result = script.evaluate_pilot(register, thresholds, three_periods, signoffs)
    assert result["status"] == "rejected"
    assert any("1–2 个月" in error for error in result["errors"])

    wrong_operator = [dict(row) for row in thresholds]
    wrong_operator[0]["operator"] = "<="
    result = script.evaluate_pilot(register, wrong_operator, _ready_metrics(script), signoffs)
    assert result["status"] == "rejected"
    assert any("操作符" in error for error in result["errors"])


def test_missing_column_schema_is_rejected(tmp_path: Path):
    script = _load_script()
    bad = tmp_path / "bad_register.csv"
    bad.write_text("item_id,status\nF4-01,待客户输入\n", encoding="utf-8")
    result = script.evaluate_files(
        register_path=bad,
        thresholds_path=THRESHOLDS,
        metrics_path=METRICS,
        signoffs_path=SIGNOFFS,
    )
    assert result["status"] == "rejected"
    assert any("缺少列" in error for error in result["errors"])
    assert script.exit_code_for(result) == 1


def test_cli_runs_with_ready_fixture_files(tmp_path: Path, capsys):
    script = _load_script()
    register, thresholds, signoffs = _ready_inputs(script)
    register_path = tmp_path / "register.csv"
    thresholds_path = tmp_path / "thresholds.csv"
    metrics_path = tmp_path / "metrics.csv"
    signoffs_path = tmp_path / "signoffs.csv"
    _write_rows(register_path, script.REGISTER_COLUMNS, register)
    _write_rows(thresholds_path, script.THRESHOLD_COLUMNS, thresholds)
    _write_rows(metrics_path, script.METRIC_COLUMNS, _ready_metrics(script))
    _write_rows(signoffs_path, script.SIGNOFF_COLUMNS, signoffs)
    exit_code = script.main(
        [
            "--register",
            str(register_path),
            "--thresholds",
            str(thresholds_path),
            "--metrics",
            str(metrics_path),
            "--signoffs",
            str(signoffs_path),
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "evaluated"
    assert payload["decision"] == "expand_l3_recommended"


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
    assert "f4_pilot_inputs_authorization.csv" in doc
    assert "f4_pilot_decision_thresholds.csv" in doc
    assert "f4_pilot_metrics.csv" in doc
    assert "f4_pilot_weekly_issue_log.csv" in doc
    assert "f4_pilot_signoffs.csv" in doc
    assert "f4_pilot_switch_rollback_plan.md" in doc
    assert "f4_pilot_stage_review_checklist.md" in doc
    assert "pending_postgres_apply" in doc
    assert "未伪造客户数据/签认/试点结果" in doc or "不伪造" in doc
    assert "F4_TAXI_PILOT_EVALUATION_20261216.md" in acceptance
    assert "F4 出租车试点" in acceptance
    assert "阻塞" in acceptance
    assert "TEST-FIXTURE" not in doc
    assert "TEST-FIXTURE" not in acceptance
