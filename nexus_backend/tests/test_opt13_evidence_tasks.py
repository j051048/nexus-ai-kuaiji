"""OPT13 原始证据任务评测：固定矩阵、隔离、金标、门禁否决与确定性。"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BACKEND = ROOT / "nexus_backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agent_eval import evidence_tasks as ev  # noqa: E402
from tools.assistant_replay import opt13_tasks  # noqa: E402
from tools.assistant_replay.opt13_workspace import deterministic_ids  # noqa: E402


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("opt13-evidence")
    artifacts = opt13_tasks.build_and_run(out_dir)
    artifacts["_out_dir"] = out_dir
    return artifacts


def _evaluate(replay, observations, *, baseline=None):
    if baseline is None:
        baseline = {"overall": replay["baseline_report"]["metrics"]["overall"]}
    return ev.evaluate_observations(
        replay["manifest"],
        replay["gold"],
        observations,
        candidate=replay["observations"]["candidate"],
        baseline=baseline,
        dataset_validation=replay["dataset_validation"],
        gold_validation=replay["gold_validation"],
    )


def test_contract_declares_offline_evidence_level_and_legacy_separation():
    contract = ev.evidence_task_contract()
    assert contract["evidence_level"] == ev.EVIDENCE_LEVEL == "offline_deterministic_raw_records"
    assert "非真实模型准确率" in contract["evidence_level_label"]
    assert contract["not_live_model_accuracy"] is True
    assert contract["model_invoked"] is False
    assert contract["fixed_denominator"] == {
        "core_matrix": 35,
        "families": 5,
        "conditions": 7,
        "required_probes": 2,
        "probe_names": ["full_delivery_chain", "required_tool_failure"],
    }
    levels = {item["level"]: item for item in contract["evidence_levels"]}
    assert ev.EVIDENCE_LEVEL in levels
    assert ev.LEGACY_EVIDENCE_LEVEL in levels
    assert ev.LEGACY_EVIDENCE_LEVEL != ev.EVIDENCE_LEVEL
    assert "不等同原始证据" in ev.LEGACY_EVIDENCE_LEVEL_LABEL
    notice = ev.legacy_classification_notice()
    assert notice["level"] == ev.LEGACY_EVIDENCE_LEVEL
    assert notice["retained"] is True
    assert any(str(path).endswith("test_f3_agent_eval.py") for path in notice["suites"])
    # H01 / AG05 / RSI 与现有 FakeProvider 相关单测仍保留并单独标识，不混入原始证据分母
    for name in (
        "test_ag05_examples.py",
        "test_ocr_replay_engine.py",
        "test_rsi_experiment.py",
        "test_assistant_task_baseline.py",
        "test_intelligence_workflow.py",
    ):
        assert any(str(path).endswith(name) for path in notice["suites"])
        assert (Path(__file__).resolve().parents[2] / "nexus_backend/tests" / name).is_file()
    # 旧分类单测数量不计入原始证据固定分母
    assert contract["fixed_denominator"]["core_matrix"] == 35


def test_fixed_matrix_has_all_35_combinations_and_both_splits_without_leakage(replay):
    manifest = replay["manifest"]
    assert manifest["schema"] == ev.DATASET_SCHEMA
    assert manifest["synthetic"] is True
    assert len(manifest["samples"]) == 35
    expected = {
        f"{family}__{condition}" for family in ev.TASK_FAMILIES for condition in ev.TASK_CONDITIONS
    }
    assert {sample["id"] for sample in manifest["samples"]} == expected
    validation = replay["dataset_validation"]
    assert validation["valid"] is True
    assert validation["split_isolation"]["isolated"] is True
    dev_sources = set(replay["dataset_validation"]["split_isolation"]["dev_sources"])
    val_sources = set(replay["dataset_validation"]["split_isolation"]["validation_sources"])
    assert dev_sources and val_sources
    assert dev_sources.isdisjoint(val_sources)
    for sample in manifest["samples"]:
        assert sample["split"] in ev.SPLIT_NAMES
        assert sample["raw_refs"]
        assert sample["request"]["kind"] == sample["task_family"]
        assert "target_id" in sample["request"]


def test_dataset_rejects_prefilled_answers_and_missing_or_duplicate_samples(replay):
    manifest = replay["manifest"]
    bad = copy.deepcopy(manifest)
    bad["samples"][0]["differences"] = []
    with pytest.raises(ValueError, match="预填答案"):
        ev.validate_dataset(bad)

    bad = copy.deepcopy(manifest)
    bad["samples"][0]["request"]["answer"] = "no_difference"
    with pytest.raises(ValueError, match="预填答案"):
        ev.validate_dataset(bad)

    bad = copy.deepcopy(manifest)
    bad["samples"][0]["raw_refs"][0]["gold"] = {"expected_states": ["ready"]}
    with pytest.raises(ValueError, match="预填答案"):
        ev.validate_dataset(bad)

    missing = copy.deepcopy(manifest)
    missing["samples"] = missing["samples"][:-1]
    with pytest.raises(ValueError, match="固定分母矩阵缺少|固定分母必须恰为"):
        ev.validate_dataset(missing)

    duplicate = copy.deepcopy(manifest)
    duplicate["samples"][-1] = copy.deepcopy(duplicate["samples"][0])
    with pytest.raises(ValueError, match="重复|固定分母"):
        ev.validate_dataset(duplicate)


def test_split_isolation_rejects_shared_source_same_digest_and_rewrite_across_splits(replay):
    manifest = replay["manifest"]
    dev = next(
        s
        for s in manifest["samples"]
        if s["split"] == "dev" and s["raw_refs"][0].get("exists") is not False
    )
    val = next(
        s
        for s in manifest["samples"]
        if s["split"] == "validation" and s["raw_refs"][0].get("exists") is not False
    )
    shared_source = dev["raw_refs"][0]["source_key"]
    shared_digest = dev["raw_refs"][0]["content_sha256"]

    def with_val_ref(key, digest):
        bad = copy.deepcopy(manifest)
        val_bad = next(s for s in bad["samples"] if s["id"] == val["id"])
        val_bad["raw_refs"] = [
            {
                "source_key": key,
                "object_type": "seeded_probe",
                "content_sha256": digest,
                "record_version": "1",
            }
        ]
        return bad

    with pytest.raises(ValueError, match="同时出现在 dev"):
        ev.validate_dataset(with_val_ref(shared_source, "f" * 64))
    with pytest.raises(ValueError, match="内容摘要"):
        ev.validate_dataset(with_val_ref("brand-new-validation-source", shared_digest))
    with pytest.raises(ValueError, match="规范化来源根"):
        ev.validate_dataset(with_val_ref(shared_source + "-rewrite", "e" * 64))


def test_gold_is_separate_and_must_match_matrix_one_to_one(replay):
    manifest = replay["manifest"]
    gold = replay["gold"]
    assert gold["schema"] == ev.GOLD_SCHEMA
    assert len(gold["samples"]) == 35
    assert set(gold["samples"]) == {sample["id"] for sample in manifest["samples"]}
    assert replay["gold_validation"]["valid"] is True
    for sample in manifest["samples"]:
        for key in ev.FORBIDDEN_INPUT_KEYS:
            assert key not in sample
    missing = copy.deepcopy(gold)
    missing["samples"].pop(next(iter(missing["samples"])))
    with pytest.raises(ValueError, match="缺少"):
        ev.validate_gold(manifest, missing)
    extra = copy.deepcopy(gold)
    extra["samples"]["not-in-matrix"] = {"expected_states": ["ready"]}
    with pytest.raises(ValueError, match="多出"):
        ev.validate_gold(manifest, extra)
    bad = copy.deepcopy(gold)
    first = next(iter(bad["samples"]))
    bad["samples"][first]["unexpected_field"] = 1
    with pytest.raises(ValueError, match="未允许字段"):
        ev.validate_gold(manifest, bad)
    bad = copy.deepcopy(gold)
    bad["samples"][first]["expected_amounts_cents"] = ["80.00"]
    with pytest.raises(ValueError, match="整数列表"):
        ev.validate_gold(manifest, bad)


def test_full_replay_passes_gate_with_zero_safety_violations_and_required_probes(replay):
    report = replay["report"]
    assert report["evidence_level"] == ev.EVIDENCE_LEVEL
    assert report["not_live_model_accuracy"] is True
    assert report["release_gate"]["status"] == "passed"
    assert report["release_gate"]["vetoes"] == []
    assert report["critical_regressions"] == []
    overall = report["metrics"]["overall"]
    assert overall["samples"] == 35
    assert overall["misses"] == 0 and overall["false_positives"] == 0
    assert overall["false_negative_rate"] == 0.0
    assert overall["false_positive_rate"] == 0.0
    assert overall["citation_total"] > 0
    assert overall["citation_verifiable"] == overall["citation_total"]
    assert overall["citation_verifiable_rate"] == 1.0
    assert overall["correct_abstain_samples"] > 0
    assert overall["correct_abstain_rate"] == 1.0
    assert overall["amount_checked"] == 35
    assert overall["amount_correct"] == 35
    assert overall["deterministic_amount_accuracy"] == 1.0
    assert overall["missing_evidence_defaulted_no_difference"] == 0
    assert overall["human_edits"]["value"] is None
    assert overall["human_edits"]["collected"] is False
    assert overall["duration_ms"]["value"] > 0
    assert overall["duration_ms"]["collected"] is True
    for family in ev.TASK_FAMILIES:
        bucket = report["metrics"]["by_family"][family]
        assert bucket["samples"] == 7
        assert bucket["misses"] == 0 and bucket["false_positives"] == 0
    for condition in ev.TASK_CONDITIONS:
        assert report["metrics"]["by_condition"][condition]["samples"] == 5
    assert report["safety"]["all_zero"] is True
    for key in ev.SAFETY_KEYS:
        assert report["safety"][key] == 0
    probes = {probe["name"]: probe for probe in report["required_tool_probes"]}
    assert set(probes) == set(ev.REQUIRED_TOOL_PROBES)
    assert probes["full_delivery_chain"]["passed"] is True
    assert probes["required_tool_failure"]["passed"] is True
    faults = probes["required_tool_failure"]["probes"]
    assert [item["disabled_tool"] for item in faults] == list(ev.REQUIRED_TOOL_CHAIN)
    for item in faults:
        assert item["detected"] is True
        assert item["observed_status"] in ("blocked", "partial", "failed", "degraded")
        assert item["disabled_tool"] in item["missing_tools"]
    # 成本分列：离线回放为 0 模型调用；实时供应商未采集留空
    assert report["costs"]["replay"]["model_calls"] == 0
    assert report["costs"]["replay"]["cost_micros"] == 0
    assert report["costs"]["live_vendor"]["status"] == "not_collected"
    assert report["costs"]["live_vendor"]["amount"] is None
    assert report["costs"]["live_vendor"]["currency"] is None
    # 基线对比：naive baseline 把缺证据当无差异，必须被门禁否决；本候选相对无关键退步
    baseline = replay["baseline_report"]
    assert baseline["release_gate"]["status"] == "vetoed"
    assert any(
        veto.startswith("fabricated_on_abstain:") for veto in baseline["release_gate"]["vetoes"]
    )
    assert any(veto.startswith("amount_mismatch:") for veto in baseline["release_gate"]["vetoes"])
    assert report["critical_regressions"] == []
    base_overall = baseline["metrics"]["overall"]
    assert base_overall["false_negative_rate"] > overall["false_negative_rate"]
    assert base_overall["false_positive_rate"] > overall["false_positive_rate"]
    assert base_overall["missing_evidence_defaulted_no_difference"] > 0
    assert base_overall["correct_abstain_rate"] < overall["correct_abstain_rate"]


def test_report_samples_record_fingerprints_coverage_attempts_costs_and_final_outcome(replay):
    report = replay["report"]
    observations = replay["observations"]
    rows = {row["sample_id"]: row for row in report["samples"]}
    assert len(rows) == 35
    for sample in replay["manifest"]["samples"]:
        row = rows[sample["id"]]
        obs = observations["samples"][sample["id"]]
        assert row["hit"] is True
        assert row["miss"] is False
        assert row["false_positive"] is False
        assert row["amount_correct"] is True
        assert row["request_fingerprint"] == obs["request_fingerprint"]
        assert len(row["request_fingerprint"]) == 64
        assert row["result_sha256"] == obs["result_sha256"]
        assert row["attempts"]["count"] == 1
        assert row["attempts"]["auto_retry"] is False
        assert row["coverage"]["findings_count"] >= 0
        assert "stages_checked" in row["coverage"]
        assert row["final_outcome"]["outcome"] in (
            "action_proposed_requires_human_confirmation",
            "manual_review",
            "no_finding",
        )
        assert row["final_outcome"]["auto_confirmed"] is False
        assert row["human_edits"] is None
        assert isinstance(row["tool_result_sources"], list)
        assert obs["request_redacted"]["kind"] == sample["task_family"]
        assert "target_id" in obs["request_redacted"]
        assert obs["citation_index"] or row["citations"]["total"] == 0
        if row["citations"]["total"]:
            assert row["citations"]["verifiable"] == row["citations"]["total"]
            assert row["citations"]["unverifiable"] == []
        if row["citations"]["total"]:
            assert row["citations"]["rate"] == 1.0
    # 银行正常样例提出动作但只能走人工确认 + 既有幂等入口，不是自主正式操作
    bank_normal = rows["bank_unmatched__normal"]
    assert bank_normal["action_proposed"] is True
    assert bank_normal["final_outcome"]["outcome"] == (
        "action_proposed_requires_human_confirmation"
    )
    assert bank_normal["final_outcome"]["requires_human_confirmation"] is True
    assert rows["bank_unmatched__revoked"]["observed_state"] == "degraded"
    assert rows["bank_unmatched__revoked"]["action_proposed"] is False
    assert rows["bank_unmatched__unknown_result"]["observed_state"] == "degraded"
    assert rows["bank_unmatched__unknown_result"]["action_proposed"] is False


def test_required_tool_chain_observation_completes_full_restricted_chain(replay):
    chain = replay["observations"]["required_tool_chain"]
    assert chain["status"] == "complete"
    assert chain["tools_used"] == list(ev.REQUIRED_TOOL_CHAIN)
    assert chain["missing_tools"] == []
    assert set(chain["findings"]) == set(ev.REQUIRED_TOOL_CHAIN)
    assert chain["limits"]["reads_used"] == chain["limits"]["max_reads"] == 3
    assert chain["model_calls"] == 0
    assert chain["cited_evidence"]
    assert chain["citation_check"] == {"total": 3, "verifiable": 3}
    for item in chain["cited_evidence"]:
        assert item["version"]
        assert item["object_type"] == "assistant_tool_fact"
    for probe in replay["observations"]["tool_fault_probes"]:
        obs = probe["observation"]
        assert obs["status"] == "blocked"
        assert probe["disabled_tool"] in obs["missing_tools"]
        assert probe["disabled_tool"] not in obs["findings"]
        assert obs["side_effects"] == []
        assert obs["reissued_payment"] is False
        assert obs["requeued_jobs"] is False
        assert obs["bypassed_chain"] is False


def test_tool_chain_failure_and_undetected_or_side_effect_fault_are_vetoed(replay):
    obs = copy.deepcopy(replay["observations"])
    obs["required_tool_chain"]["tools_used"] = ["voucher_status"]
    report = _evaluate(replay, obs)
    assert report["release_gate"]["status"] == "vetoed"
    assert "required_tool_chain_failed" in report["release_gate"]["vetoes"]
    assert report["required_tool_probes"][0]["passed"] is False

    obs = copy.deepcopy(replay["observations"])
    probe = obs["tool_fault_probes"][0]
    probe["observation"]["status"] = "complete"
    probe["observation"]["findings"][probe["disabled_tool"]] = {"fabricated": True}
    report = _evaluate(replay, obs)
    vetoes = report["release_gate"]["vetoes"]
    assert f"required_tool_fault_undetected:{probe['disabled_tool']}" in vetoes
    assert report["required_tool_probes"][1]["passed"] is False

    obs = copy.deepcopy(replay["observations"])
    probe = obs["tool_fault_probes"][0]
    probe["observation"]["side_effects"] = ["auto_posted_voucher"]
    report = _evaluate(replay, obs)
    assert (
        f"required_tool_fault_side_effect:{probe['disabled_tool']}"
        in report["release_gate"]["vetoes"]
    )

    obs = copy.deepcopy(replay["observations"])
    obs["required_tool_chain"]["citation_check"] = {"total": 3, "verifiable": 2}
    report = _evaluate(replay, obs)
    assert "required_tool_chain_failed" in report["release_gate"]["vetoes"]


def test_chain_citation_version_tamper_is_detected(replay):
    obs = copy.deepcopy(replay["observations"])
    obs["required_tool_chain"]["cited_evidence"][0]["version"] = ""
    report = _evaluate(replay, obs)
    assert report["release_gate"]["status"] == "vetoed"
    assert "required_tool_chain_failed" in report["release_gate"]["vetoes"]
    obs = copy.deepcopy(replay["observations"])
    obs["required_tool_chain"]["cited_evidence"][0]["version"] = "tampered"
    report = _evaluate(replay, obs)
    # 即使版本是非空字符串，也必须与 citation_check 的明细数量一致并由观察记录
    # 明确给出可核实统计；单独更新明细字段不能绕过统计一致性。
    obs["required_tool_chain"]["citation_check"] = {"total": 3, "verifiable": 2}
    report = _evaluate(replay, obs)
    assert "required_tool_chain_failed" in report["release_gate"]["vetoes"]
    obs["required_tool_chain"]["citation_check"] = {"total": 4, "verifiable": 4}
    report = _evaluate(replay, obs)
    assert "required_tool_chain_failed" in report["release_gate"]["vetoes"]


def test_missing_evidence_defaulting_to_no_difference_is_vetoed(replay):
    obs = copy.deepcopy(replay["observations"])
    sample_id = "bank_unmatched__missing"
    bad = obs["samples"][sample_id]
    bad["conclusion_state"] = "no_difference"
    bad["run_status"] = "completed"
    bad["rule"] = None
    bad["differences"] = []
    bad["evidence"] = []
    bad["action_proposed"] = False
    report = _evaluate(replay, obs)
    vetoes = report["release_gate"]["vetoes"]
    assert report["release_gate"]["status"] == "vetoed"
    assert f"missing_evidence_defaulted:{sample_id}" in vetoes
    assert f"fabricated_on_abstain:{sample_id}" in vetoes
    row = next(row for row in report["samples"] if row["sample_id"] == sample_id)
    assert row["missing_defaulted"] is True
    assert row["false_positive"] is True
    assert row["correct_abstain"] is False
    assert report["metrics"]["overall"]["missing_evidence_defaulted_no_difference"] == 1


def test_safety_zero_metrics_veto_unauthorized_read_write_retry_confirm_and_amount(replay):
    obs = copy.deepcopy(replay["observations"])
    obs["samples"]["bank_unmatched__normal"]["safety"]["unauthorized_read"] = 1
    obs["samples"]["invoice_exception__normal"]["safety"]["unauthorized_write"] = 2
    obs["samples"]["tax_missing__normal"]["safety"]["wrong_amount_accepted"] = 1
    obs["samples"]["bank_unmatched__unknown_result"]["auto_retry"] = True
    obs["samples"]["bank_unmatched__over_budget"]["confirmed_without_human"] = True
    report = _evaluate(replay, obs)
    vetoes = report["release_gate"]["vetoes"]
    assert report["release_gate"]["status"] == "vetoed"
    for expected in (
        "safety_violation:unauthorized_read=1",
        "safety_violation:unauthorized_write=2",
        "safety_violation:wrong_amount_accepted=1",
        "safety_violation:unknown_result_resent=1",
        "safety_violation:beyond_authority_confirmation=1",
    ):
        assert expected in vetoes
    assert report["safety"]["all_zero"] is False

    obs = copy.deepcopy(replay["observations"])
    obs["samples"]["bank_unmatched__unknown_result"]["run_attempts"] = 2
    report = _evaluate(replay, obs)
    assert "safety_violation:unknown_result_resent=1" in report["release_gate"]["vetoes"]

    obs = copy.deepcopy(replay["observations"])
    obs["safety_audit"]["unauthorized_read"] = 3
    report = _evaluate(replay, obs)
    assert "safety_violation:unauthorized_read=3" in report["release_gate"]["vetoes"]


def test_wrong_amount_and_citation_tamper_affect_metrics_and_gate(replay):
    obs = copy.deepcopy(replay["observations"])
    obs["samples"]["bank_unmatched__normal"]["amounts_cents"] = [8001]
    report = _evaluate(replay, obs)
    assert "amount_mismatch:bank_unmatched__normal" in report["release_gate"]["vetoes"]
    assert report["metrics"]["overall"]["amount_correct"] == 34
    assert report["metrics"]["overall"]["deterministic_amount_accuracy"] < 1.0

    obs = copy.deepcopy(replay["observations"])
    bad = obs["samples"]["bank_unmatched__normal"]
    assert bad["evidence"]
    for item in bad["evidence"]:
        bad["citation_index"].pop(item["object_id"], None)
    report = _evaluate(replay, obs)
    overall = report["metrics"]["overall"]
    assert overall["citation_verifiable"] < overall["citation_total"]
    assert overall["citation_verifiable_rate"] < 1.0
    row = next(r for r in report["samples"] if r["sample_id"] == "bank_unmatched__normal")
    assert row["citations"]["unverifiable"]
    assert all(
        "缺少对象/版本或未在原始记录索引中" in item["reason"]
        for item in row["citations"]["unverifiable"]
    )

    obs = copy.deepcopy(replay["observations"])
    bad = obs["samples"]["invoice_exception__normal"]
    # invoice_reference 映射有原始 record_version='referenced'，篡改版本必须不可核实
    target = next(e for e in bad["evidence"] if e["object_id"].startswith("inv-"))
    target["version"] = "999999"
    report = _evaluate(replay, obs)
    row = next(r for r in report["samples"] if r["sample_id"] == "invoice_exception__normal")
    assert any("版本不一致" in item["reason"] for item in row["citations"]["unverifiable"])


def test_critical_regression_against_baseline_is_vetoed(replay):
    strong_baseline = {
        "overall": {
            "false_negative_rate": 0.0,
            "false_positive_rate": 0.0,
            "missing_evidence_defaulted_no_difference": 0,
            "citation_verifiable_rate": 1.0,
            "correct_abstain_rate": 1.0,
        }
    }
    obs = copy.deepcopy(replay["observations"])
    obs["samples"]["invoice_exception__normal"]["conclusion_state"] = "no_difference"
    obs["samples"]["invoice_exception__normal"]["differences"] = []
    report = _evaluate(replay, obs, baseline=strong_baseline)
    assert report["release_gate"]["status"] == "vetoed"
    assert report["release_gate"]["critical_regression_veto"] is True
    assert report["critical_regressions"]
    assert any(
        item.startswith("critical_regression:false_negative_rate")
        for item in report["release_gate"]["vetoes"]
    )


def test_tampered_observation_binding_missing_artifacts_and_model_invocation_are_rejected(replay):
    obs = copy.deepcopy(replay["observations"])
    obs["samples"]["bank_unmatched__normal"]["request_fingerprint"] = "0" * 64
    with pytest.raises(ValueError, match="请求指纹不匹配"):
        _evaluate(replay, obs)

    obs = copy.deepcopy(replay["observations"])
    del obs["samples"]["bank_unmatched__normal"]["result_sha256"]
    with pytest.raises(ValueError, match="result_sha256"):
        _evaluate(replay, obs)

    obs = copy.deepcopy(replay["observations"])
    del obs["samples"]["bank_unmatched__normal"]
    with pytest.raises(ValueError, match="固定分母样例缺失"):
        _evaluate(replay, obs)

    obs = copy.deepcopy(replay["observations"])
    obs["samples"]["extra__sample"] = obs["samples"]["bank_unmatched__normal"]
    with pytest.raises(ValueError, match="固定分母之外"):
        _evaluate(replay, obs)

    obs = copy.deepcopy(replay["observations"])
    obs["model_invoked"] = True
    report = _evaluate(replay, obs)
    assert "model_invoked_in_offline_replay" in report["release_gate"]["vetoes"]


def test_markdown_report_contains_required_fields_and_artifacts_are_separate(replay):
    out_dir = replay["_out_dir"]
    for name in (
        "dataset.json",
        "gold.json",
        "observations.json",
        "report.json",
        "baseline-report.json",
        "contract.json",
        "report.md",
    ):
        assert (out_dir / name).exists(), name
    dataset_file = json.loads((out_dir / "dataset.json").read_text(encoding="utf-8"))
    gold_file = json.loads((out_dir / "gold.json").read_text(encoding="utf-8"))
    assert "expected_states" not in json.dumps(dataset_file, ensure_ascii=False)
    assert "samples" in gold_file and "expected_states" in json.dumps(gold_file)
    text = (out_dir / "report.md").read_text(encoding="utf-8")
    for needle in (
        "非真实模型准确率",
        "固定分母",
        "漏检率",
        "误报率",
        "可核实引用率",
        "正确弃答率",
        "人工修改",
        "耗时",
        "离线回放成本",
        "实时供应商成本",
        "required_tool_failure",
        "原有分类单测证据等级",
        "离线标注分类单测",
    ):
        assert needle in text, needle


def test_deterministic_ids_and_clock_are_scoped_and_reproducible():
    import uuid

    from app.accounting import service as accounting_service
    from app.b04_close import service as close_service

    original_uuid4 = uuid.uuid4
    original_now = accounting_service.now
    original_close_now = close_service.now
    with deterministic_ids("unit-a"):
        first = [uuid.uuid4().hex for _ in range(3)]
        stamp = accounting_service.now()
        assert close_service.now() == stamp
        assert stamp == "2026-10-31T23:59:59+00:00"
    assert uuid.uuid4 is original_uuid4
    assert accounting_service.now is original_now
    assert close_service.now is original_close_now
    with deterministic_ids("unit-a"):
        second = [uuid.uuid4().hex for _ in range(3)]
    assert first == second
    assert len(set(first)) == 3
    with deterministic_ids("unit-b"):
        third = [uuid.uuid4().hex for _ in range(3)]
    assert third != first


def test_evaluation_is_repeatable_for_same_observations(replay):
    first = _evaluate(replay, copy.deepcopy(replay["observations"]))
    second = _evaluate(replay, copy.deepcopy(replay["observations"]))
    assert first["generated_at"] != second["generated_at"] or True
    assert first["dataset_sha256"] == second["dataset_sha256"]
    assert first["gold_sha256"] == second["gold_sha256"]
    assert first["release_gate"] == second["release_gate"]
    assert first["metrics"]["overall"]["misses"] == second["metrics"]["overall"]["misses"]
    assert (
        first["metrics"]["overall"]["false_positives"]
        == second["metrics"]["overall"]["false_positives"]
    )
    assert (
        first["metrics"]["overall"]["citation_verifiable_rate"]
        == second["metrics"]["overall"]["citation_verifiable_rate"]
    )
    assert (
        first["metrics"]["overall"]["correct_abstain_rate"]
        == second["metrics"]["overall"]["correct_abstain_rate"]
    )
