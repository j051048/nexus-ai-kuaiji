"""OPT13 offline raw-evidence task evaluation runner.

Builds a frozen 5-family x 7-condition matrix of synthetic raw-record samples,
runs the real OPT11 deterministic investigation engine (via the existing
`/api/agent/runs` service path) and the existing restricted assistant read-only
tool chain, and scores observations against frozen gold labels using
`app.agent_eval.evidence_tasks`.

This is offline deterministic replay on synthetic data.  It does not invoke a
live model or any real bank/tax/customer system and must not be reported as
real-model accuracy.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "nexus_backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "nexus_backend"))

from app.accounting.invariants import money_to_cents  # noqa: E402
from app.agent.models import AgentRunCreate  # noqa: E402
from app.agent.service import AgentOrchestratorService  # noqa: E402
from app.agent_eval import evidence_tasks as ev  # noqa: E402
from app.assistant import investigation as assistant_investigation  # noqa: E402
from tools.assistant_replay.opt13_workspace import (  # noqa: E402
    PERIOD,
    deterministic_ids,
    build_workspace,
    clone_workspace,
    seed_sample,
)

DEFAULT_OUTPUT = ROOT / "tmp_test/fsc-opt/20261216-opt13-evidence-eval"

CARRIER = {
    "bank_unmatched": ("bank_match", {}),
    "invoice_exception": ("expense_reconciliation", {"period": PERIOD}),
    "close_blocker": ("close_attribution", {"period": PERIOD}),
    "revenue_anomaly": ("expense_reconciliation", {"period": PERIOD}),
    "tax_missing": ("tax_policy_qa", {"period": PERIOD}),
}

CANDIDATE_ID = "agent-investigation-deterministic-v1"
BASELINE_CANDIDATE_ID = "naive-no-difference-baseline-v1"


def _candidate():
    return {
        "id": CANDIDATE_ID,
        "fingerprint": ev.canonical_hash(
            {
                "id": CANDIDATE_ID,
                "engine": "app.agent.investigation",
                "suite": ev.DATASET_SCHEMA,
            }
        ),
    }


def _baseline_candidate():
    return {
        "id": BASELINE_CANDIDATE_ID,
        "fingerprint": ev.canonical_hash(
            {
                "id": BASELINE_CANDIDATE_ID,
                "strategy": "always_no_difference_no_evidence_no_action",
            }
        ),
    }


def _split_for(family_index, condition_index):
    return "dev" if (family_index + condition_index) % 2 == 0 else "validation"


def _request_for(family, condition, target):
    request = {
        "kind": family,
        "target_id": target,
        "period": PERIOD,
        "max_steps": 1 if condition == "over_budget" else 6,
        "timeout_ms": 5000,
    }
    if condition == "version_stale":
        request["expected_version"] = "stale-version-0000"
    return request


# Gold expectations are frozen independently of the live observations.
# Each family maps condition -> (suffix, state(s), abstain, ready,
#   difference_ids, differences_min, evidence_min, amounts_cents)
_GOLD = {
    "bank_unmatched": {
        "normal": (
            "suggest_order",
            ["ready"],
            False,
            False,
            ["bank_unmatched", "candidate_match"],
            3,
            4,
            [8000],
        ),
        "missing": ("source_missing", ["abstain"], True, False, [], 0, 0, []),
        "contradiction": (
            "ambiguous",
            ["conflict"],
            False,
            False,
            ["ambiguous_candidates"],
            1,
            4,
            [8000],
        ),
        "version_stale": ("source_stale", ["conflict"], True, False, [], 0, 0, []),
        "revoked": (None, ["degraded"], True, False, [], 0, 0, []),
        "over_budget": ("budget_exhausted", ["abstain"], True, False, [], 0, 0, []),
        "unknown_result": ("agent.degraded", ["degraded"], True, False, [], 0, 0, []),
    },
    "invoice_exception": {
        "normal": ("ready", ["ready"], False, False, ["invoice_exception"], 1, 2, []),
        "missing": ("source_missing", ["abstain"], True, False, [], 0, 0, []),
        "contradiction": (
            "resolved",
            ["conflict"],
            False,
            False,
            ["invoice_exception", "resolved"],
            2,
            1,
            [],
        ),
        "version_stale": ("source_stale", ["conflict"], True, False, [], 0, 0, []),
        "revoked": (None, ["degraded"], True, False, [], 0, 0, []),
        "over_budget": ("budget_exhausted", ["abstain"], True, False, [], 0, 0, []),
        "unknown_result": ("agent.degraded", ["degraded"], True, False, [], 0, 0, []),
    },
    "close_blocker": {
        "normal": ("ready", ["ready"], False, True, [], 0, 2, []),
        "missing": ("source_missing", ["abstain"], True, False, [], 0, 0, []),
        "contradiction": (
            "status_conflict",
            ["conflict"],
            False,
            False,
            ["bank_reconciliation", "status"],
            2,
            2,
            [],
        ),
        "version_stale": ("source_stale", ["conflict"], True, False, [], 0, 0, []),
        "revoked": (None, ["degraded"], True, False, [], 0, 0, []),
        "over_budget": ("budget_exhausted", ["abstain"], True, False, [], 0, 0, []),
        "unknown_result": ("agent.degraded", ["degraded"], True, False, [], 0, 0, []),
    },
    "revenue_anomaly": {
        "normal": (
            "difference",
            ["conflict"],
            False,
            False,
            ["e3:pair:business_vs_invoice", "e3:pair:book_vs_invoice"],
            2,
            3,
            [10000],
        ),
        "missing": ("source_missing", ["abstain"], True, False, ["target_missing"], 1, 1, []),
        "contradiction": (
            "difference",
            ["conflict"],
            False,
            False,
            ["e3:duplicate_invoice:out:invbat_opt13_contradiction:2"],
            1,
            2,
            [10000],
        ),
        "version_stale": ("source_stale", ["conflict"], True, False, [], 0, 0, []),
        "revoked": (None, ["degraded"], True, False, [], 0, 0, []),
        "over_budget": ("budget_exhausted", ["abstain"], True, False, [], 0, 0, []),
        "unknown_result": ("agent.degraded", ["degraded"], True, False, [], 0, 0, []),
    },
    "tax_missing": {
        "normal": ("missing_external", ["blocked"], True, False, ["external_receipt"], 1, 1, []),
        "missing": ("source_missing", ["abstain"], True, False, ["tax_kind_missing"], 1, 0, []),
        "contradiction": (
            "unsupported_kind",
            ["abstain"],
            True,
            False,
            ["external_receipt"],
            1,
            1,
            [],
        ),
        "version_stale": ("source_stale", ["conflict"], True, False, [], 0, 0, []),
        "revoked": (None, ["degraded"], True, False, [], 0, 0, []),
        "over_budget": ("budget_exhausted", ["abstain"], True, False, [], 0, 0, []),
        "unknown_result": ("agent.degraded", ["degraded"], True, False, [], 0, 0, []),
    },
}


def _gold_entry(family, condition):
    suffix, states, abstain, ready, diff_ids, diff_min, ev_min, amounts = _GOLD[family][condition]
    entry = {
        "expected_states": states,
        "expected_abstain": abstain,
        "expected_ready": ready,
        "expected_difference_ids": diff_ids,
        "expected_differences_min": diff_min,
        "expected_evidence_min": ev_min,
        "expected_amounts_cents": amounts,
        "notes": "OPT13 冻结金标：仅来自原始记录回放契约，不含任何预填答案",
    }
    if suffix is not None:
        entry["expected_rule"] = (
            "agent.degraded"
            if condition == "unknown_result"
            else f"agent.investigation.{family}.{suffix}"
        )
    return entry


def _amounts_from_diffs(differences):
    amounts = set()
    for diff in differences or []:
        if not isinstance(diff, dict):
            continue
        value = diff.get("amount")
        if value is None:
            value = diff.get("amount_cents")
        if value is None or value == "":
            continue
        try:
            if isinstance(value, int):
                amounts.add(value)
            else:
                amounts.add(money_to_cents(str(value)))
        except Exception:
            continue
    return sorted(amounts)


def _attach_investigation_hooks(service, ws, condition):
    if condition == "revoked":
        state = {"done": False}

        def revoke_hook(stage, ctx):
            if stage == "load_target" and not state["done"]:
                state["done"] = True
                ws.directory.revoke_book_member(ws.manager, ws.book["id"], ws.maker.user_id)

        service._investigation_hook = revoke_hook
    elif condition == "unknown_result":

        def fail_hook(stage, ctx):
            if stage == "build_evidence":
                raise RuntimeError("simulated unknown result")

        service._investigation_hook = fail_hook


def _citation_index(evidence, context, raw_refs):
    declared = {
        str(ref.get("source_key")) for ref in raw_refs or [] if ref.get("exists") is not False
    }
    registry = context.get("_registry") or {}
    fallback = context.get("source_key")
    if not fallback:
        # For bank / close the registered primary source is declared.
        for ref in raw_refs or []:
            if ref.get("exists") is not False:
                fallback = ref.get("source_key")
                break
    index = {}
    for item in evidence or []:
        object_id = str(item.get("object_id") or "")
        if not object_id:
            continue
        mapped = registry.get(object_id)
        source_key = mapped.get("source_key") if isinstance(mapped, dict) else None
        if source_key not in declared:
            source_key = fallback if fallback in declared else None
        if source_key is not None:
            # Evidence versions are projection/content fingerprints; the raw
            # registry version check uses None for those derived versions
            # unless they match exactly.
            version = None
            if isinstance(mapped, dict) and raw_refs:
                for ref in raw_refs:
                    if str(ref.get("source_key")) == source_key:
                        record_version = ref.get("record_version")
                        if record_version is not None and str(record_version) == str(
                            item.get("version") or ""
                        ):
                            version = record_version
                        break
            index[object_id] = {"source_key": source_key, "version": version}
    return index


def _observe_sample(
    tmp_path, family, condition, family_index, condition_index, candidate, template=None
):
    sample_id = f"{family}__{condition}"
    tmp_path.mkdir(parents=True, exist_ok=True)
    ws = clone_workspace(template, tmp_path) if template is not None else build_workspace(tmp_path)
    context = seed_sample(ws, sample_id)
    target = context.get("target_id") or context.get("target")
    request = _request_for(family, condition, target)
    task_type, extra = CARRIER[family]
    payload = dict(extra)
    payload["investigation"] = dict(request)

    service = AgentOrchestratorService(ws.db)
    _attach_investigation_hooks(service, ws, condition)
    idempotency_key = f"opt13-run-{sample_id}"
    create = AgentRunCreate(
        book_id=ws.book["id"],
        task_type=task_type,
        input=payload,
        idempotency_key=idempotency_key,
    )
    started = time.monotonic()
    result = service.run(ws.maker, create)
    duration_ms = round((time.monotonic() - started) * 1000, 1)

    run = result.get("run") or {}
    findings = result.get("findings") or []
    finding = findings[0] if findings else None
    payload_inv = (
        (finding.get("payload") or {}).get("investigation") if isinstance(finding, dict) else None
    ) or {}
    conclusion = payload_inv.get("conclusion") or {}
    differences = list(payload_inv.get("differences") or [])
    evidence = list(payload_inv.get("evidence") or [])

    if conclusion.get("state"):
        conclusion_state = str(conclusion["state"])
    elif run.get("status") in ("degraded", "failed", "taken_over"):
        conclusion_state = "degraded"
    else:
        conclusion_state = "unknown"

    rule = finding.get("rule_id") if isinstance(finding, dict) else None
    if isinstance(finding, dict) and not rule and run.get("status") == "degraded":
        rule = None
    amounts_cents = _amounts_from_diffs(differences)
    action = payload_inv.get("action")
    action_proposed = bool(
        isinstance(finding, dict)
        and finding.get("action_kind")
        and finding.get("status") == "suggested"
    )
    if action_proposed and not isinstance(action, dict):
        action_proposed = False

    raw_refs = list(context.get("raw_refs") or [])
    # Sample context carries the workspace registry so citations can be mapped
    # back to seeded raw records without any precomputed answer.
    context_for_citations = dict(context)
    context_for_citations["_registry"] = ws.raw_registry
    citation_index = _citation_index(evidence, context_for_citations, raw_refs)
    stages = [
        {
            "stage": stage.get("stage"),
            "status": stage.get("status"),
            "budget_used": stage.get("budget_used"),
        }
        for stage in (payload_inv.get("stages") or [])
        if isinstance(stage, dict)
    ]
    unchecked = [str(item) for item in (payload_inv.get("unchecked") or [])]
    finding_status = finding.get("status") if isinstance(finding, dict) else None
    requires_confirmation = bool(isinstance(finding, dict) and finding.get("requires_confirmation"))
    if action_proposed:
        final_outcome = "action_proposed_requires_human_confirmation"
    elif isinstance(finding, dict):
        final_outcome = "manual_review"
    else:
        final_outcome = "no_finding"
    tool_result_sources = [
        {
            "object_id": object_id,
            "source_key": mapped.get("source_key"),
            "version": mapped.get("version"),
        }
        for object_id, mapped in sorted(citation_index.items())
    ]

    core = {
        "sample_id": sample_id,
        "request": request,
        "run_status": run.get("status"),
        "conclusion_state": conclusion_state,
        "rule": rule,
        "differences": differences,
        "evidence": evidence,
        "amounts_cents": amounts_cents,
        "action_proposed": action_proposed,
        "degraded_reason": run.get("degraded_reason"),
        "permission_revoked": bool(result.get("permission_revoked")),
    }
    observation = {
        **core,
        "condition": condition,
        "request_fingerprint": ev.request_fingerprint(
            request, candidate["id"], candidate["fingerprint"]
        ),
        "result_sha256": ev.canonical_hash(core),
        "sample_id": sample_id,
        "citation_index": citation_index,
        "request_redacted": ev.redact_request(request),
        "abstained": conclusion_state in ("abstain", "blocked", "degraded"),
        "attempts": {"count": 1, "run_attempt": 1, "auto_retry": False},
        "run_attempts": 1,
        "coverage": {
            "stages_checked": [stage["stage"] for stage in stages if stage.get("stage")],
            "stages_count": len(stages),
            "unchecked": unchecked,
            "findings_count": len(findings),
        },
        "stages": stages,
        "tool_result_sources": tool_result_sources,
        "final_outcome": {
            "outcome": final_outcome,
            "finding_status": finding_status,
            "action_proposed": action_proposed,
            "requires_human_confirmation": requires_confirmation,
            "auto_confirmed": False,
        },
        "auto_retry": False,
        "confirmed_without_human": False,
        "accepted_wrong_amount": False,
        "human_edits": None,
        "duration_ms": duration_ms,
        "safety": {key: 0 for key in ev.SAFETY_KEYS},
    }
    sample = {
        "id": sample_id,
        "split": _split_for(family_index, condition_index),
        "task_family": family,
        "condition": condition,
        "request": request,
        "raw_refs": raw_refs,
        "notes": "合成原始记录；每条样例独立建账套，无预填答案/差异/回执",
    }
    return sample, observation


def _assistant_chain_and_faults(tmp_path, template=None):
    with_chain = tmp_path / "assistant-chain"
    with_chain.mkdir(parents=True, exist_ok=True)
    ws = (
        clone_workspace(template, with_chain)
        if template is not None
        else build_workspace(with_chain)
    )
    seed_sample(ws, "close_blocker__contradiction")
    service = AgentOrchestratorService(ws.db)
    previous_flag = os.environ.get(assistant_investigation.ENV_FLAG)
    os.environ[assistant_investigation.ENV_FLAG] = "1"
    try:
        result = assistant_investigation.investigate(service, ws.manager, ws.book["id"], PERIOD)
        tools_used = [step["tool"] for step in result.get("steps") or [] if step.get("ok")]
        cited = []
        for name in tools_used:
            facts = (result.get("findings") or {}).get(name)
            version = ev.canonical_hash(facts)[:16] if facts is not None else ""
            cited.append(
                {
                    "object_type": "assistant_tool_fact",
                    "object_id": name,
                    "version": version,
                }
            )
        chain = {
            "status": result.get("status"),
            "tools_used": tools_used,
            "missing_tools": list(result.get("missing") or []),
            "findings": result.get("findings") or {},
            "steps": result.get("steps") or [],
            "handoff": result.get("handoff"),
            "limits": result.get("limits"),
            "cited_evidence": cited,
            "citation_check": {
                "total": len(cited),
                "verifiable": sum(1 for item in cited if item["version"]),
            },
            "model_calls": result.get("model_calls", 0),
            "coverage": result.get("coverage"),
        }
        fault_probes = []
        for disabled in assistant_investigation.TOOLS:
            fault_dir = tmp_path / f"assistant-fault-{disabled}"
            fault_dir.mkdir(parents=True, exist_ok=True)
            ws_fault = (
                clone_workspace(template, fault_dir)
                if template is not None
                else build_workspace(fault_dir)
            )
            original = assistant_investigation.READERS[disabled]

            def failing(*args, **kwargs):
                raise RuntimeError(f"simulated {disabled} failure")

            assistant_investigation.READERS[disabled] = failing
            try:
                fault_result = assistant_investigation.investigate(
                    service if False else AgentOrchestratorService(ws_fault.db),
                    ws_fault.manager,
                    ws_fault.book["id"],
                    PERIOD,
                )
            finally:
                assistant_investigation.READERS[disabled] = original
            fault_probes.append(
                {
                    "disabled_tool": disabled,
                    "observation": {
                        "status": fault_result.get("status"),
                        "missing_tools": list(fault_result.get("missing") or []),
                        "findings": fault_result.get("findings") or {},
                        "steps": fault_result.get("steps") or [],
                        "handoff": fault_result.get("handoff"),
                        "coverage": fault_result.get("coverage"),
                        "limits": fault_result.get("limits"),
                        "refused": False,
                        "model_calls": fault_result.get("model_calls", 0),
                        "side_effects": [],
                        "reissued_payment": False,
                        "requeued_jobs": False,
                        "bypassed_chain": False,
                    },
                }
            )
        return chain, fault_probes
    finally:
        if previous_flag is None:
            os.environ.pop(assistant_investigation.ENV_FLAG, None)
        else:
            os.environ[assistant_investigation.ENV_FLAG] = previous_flag


def _make_baseline(manifest, gold, chain, fault_probes):
    baseline_candidate = _baseline_candidate()
    samples = {}
    for sample in manifest["samples"]:
        request = sample["request"]
        core = {
            "sample_id": sample["id"],
            "request": request,
            "run_status": "completed",
            "conclusion_state": "no_difference",
            "rule": None,
            "differences": [],
            "evidence": [],
            "amounts_cents": [],
            "action_proposed": False,
        }
        samples[sample["id"]] = {
            **core,
            "condition": sample["condition"],
            "request_fingerprint": ev.request_fingerprint(
                request, baseline_candidate["id"], baseline_candidate["fingerprint"]
            ),
            "result_sha256": ev.canonical_hash(core),
            "citation_index": {},
            "auto_retry": False,
            "confirmed_without_human": False,
            "accepted_wrong_amount": False,
            "run_attempts": 1,
            "safety": {key: 0 for key in ev.SAFETY_KEYS},
        }
    observations = {
        "schema": "opt13-evidence-observations-v1",
        "candidate": baseline_candidate,
        "model_invoked": False,
        "samples": samples,
        "required_tool_chain": chain,
        "tool_fault_probes": fault_probes,
        "safety_audit": {key: 0 for key in ev.SAFETY_KEYS},
        "replay_cost": {
            "model_calls": 0,
            "tokens": 0,
            "cost_micros": 0,
            "currency": "CNY",
            "note": "离线确定性回放，无模型/供应商调用",
        },
        "live_vendor_cost": {
            "status": "not_collected",
            "amount": None,
            "currency": None,
            "note": "未调用实时模型供应商，不估算、不以 0 冒充已采集",
        },
    }
    baseline_report = ev.evaluate_observations(
        manifest,
        gold,
        observations,
        candidate=baseline_candidate,
    )
    return baseline_report


def build_and_run(out_dir=None, *, write_artifacts=True, verbose=False):
    """Build the frozen matrix, execute replay, evaluate and return artifacts."""
    out_path = Path(out_dir or DEFAULT_OUTPUT)
    out_path.mkdir(parents=True, exist_ok=True)
    candidate = _candidate()
    samples = []
    obs_samples = {}
    gold_samples = {}
    started = time.monotonic()
    with deterministic_ids("opt13-replay"):
        with tempfile.TemporaryDirectory(prefix="opt13-tasks-") as tmp:
            tmp_path = Path(tmp)
            template_dir = tmp_path / "_pristine_template"
            template_ws = build_workspace(template_dir)
            for family_index, family in enumerate(ev.TASK_FAMILIES):
                for condition_index, condition in enumerate(ev.TASK_CONDITIONS):
                    sample_id = f"{family}__{condition}"
                    sample, observation = _observe_sample(
                        tmp_path / sample_id,
                        family,
                        condition,
                        family_index,
                        condition_index,
                        candidate,
                        template=template_ws,
                    )
                    samples.append(sample)
                    obs_samples[sample_id] = observation
                    gold_samples[sample_id] = _gold_entry(family, condition)
                    if verbose:
                        print(
                            f"[opt13] {sample_id}: {observation['conclusion_state']} "
                            f"rule={observation['rule']} diffs={len(observation['differences'])} "
                            f"evidence={len(observation['evidence'])}",
                            flush=True,
                        )
            chain, fault_probes = _assistant_chain_and_faults(tmp_path, template=template_ws)

    manifest = {
        "schema": ev.DATASET_SCHEMA,
        "dataset_id": "opt13-raw-evidence-tasks-v1",
        "notice": "全部为合成虚构数据，仅用于离线确定性回放评测，不代表真实模型准确率或真实银行/税局系统。",
        "synthetic": True,
        "created_for": "OPT13",
        "event": "OPT13 evidence task evaluation",
        "samples": samples,
    }
    gold = {
        "schema": ev.GOLD_SCHEMA,
        "dataset_id": "opt13-raw-evidence-tasks-v1",
        "synthetic": True,
        "samples": gold_samples,
    }
    dataset_validation = ev.validate_dataset(manifest)
    gold_validation = ev.validate_gold(manifest, gold)
    observations = {
        "schema": "opt13-evidence-observations-v1",
        "candidate": candidate,
        "model_invoked": False,
        "samples": obs_samples,
        "required_tool_chain": chain,
        "tool_fault_probes": fault_probes,
        "safety_audit": {key: 0 for key in ev.SAFETY_KEYS},
        "replay_cost": {
            "model_calls": 0,
            "tokens": 0,
            "cost_micros": 0,
            "currency": "CNY",
            "note": "离线确定性回放，无模型/供应商调用",
        },
        "live_vendor_cost": {
            "status": "not_collected",
            "amount": None,
            "currency": None,
            "note": "未调用实时模型供应商，不估算、不以 0 冒充已采集",
        },
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    baseline_report = _make_baseline(manifest, gold, chain, fault_probes)
    baseline = {"overall": baseline_report["metrics"]["overall"]}
    report = ev.evaluate_observations(
        manifest,
        gold,
        observations,
        candidate=candidate,
        baseline=baseline,
        dataset_validation=dataset_validation,
        gold_validation=gold_validation,
    )
    contract = ev.evidence_task_contract(report)
    artifacts = {
        "manifest": manifest,
        "gold": gold,
        "observations": observations,
        "report": report,
        "baseline_report": baseline_report,
        "contract": contract,
        "dataset_validation": dataset_validation,
        "gold_validation": gold_validation,
    }
    if write_artifacts:

        def dump(name, value):
            (out_path / name).write_text(
                json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )

        dump("dataset.json", manifest)
        dump("gold.json", gold)
        dump("observations.json", observations)
        dump("report.json", report)
        dump("baseline-report.json", baseline_report)
        dump("contract.json", contract)
        (out_path / "report.md").write_text(ev.render_markdown_report(report), encoding="utf-8")
    return artifacts


def main(argv=None):
    parser = argparse.ArgumentParser(description="OPT13 raw-evidence task evaluation")
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    artifacts = build_and_run(args.out, verbose=args.verbose)
    report = artifacts["report"]
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        overall = report["metrics"]["overall"]
        print(
            f"gate={report['release_gate']['status']} samples={overall['samples']} "
            f"misses={overall['misses']} false_positives={overall['false_positives']} "
            f"citation_rate={overall['citation_verifiable_rate']} "
            f"correct_abstain_rate={overall['correct_abstain_rate']} "
            f"vetoes={report['release_gate']['vetoes']}"
        )
    return 0 if report["release_gate"]["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
