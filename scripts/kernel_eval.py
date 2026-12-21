"""Produce the K4 engineering report from local pytest JUnit outputs, without network access."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "nexus_backend" / "tests"))
from evals.kernel_v1 import fixtures, manifest

# These are coverage links, not 40 statistically independent trials. One transaction
# can test several invariants. A missing/skipped/failed supporting test fails the gate.
SCOPE = "registry.test_scopes_and_revocation"
DENY = "runtime.test_switch_cancel_takeover_and_revocation"
RECOVER = "runtime.test_concurrent_start_and_recovery"
CHECK = "registry.test_read_equivalence_no_changes_and_tamper"
TRACE = "replay.test_authorized_replay_without_sources_or_mutations"
CURSOR = "controls.test_scoped_cursor_and_unique_step"
STRICT = "planner.test_ask_and_strict_candidate_contract"
INTERRUPT = "planner.test_interruption_never_publishes_or_resends"
SCRIPT = "planner.test_planning_paths_and_faults"
OFF = "planner.test_disabled_or_unpriced_uses_rules_without_send"
BILL = "attempt_costs.test_unknown_held_next_month_and_cancel"
PAIRED = "verifier.test_paired_delivery_matrix"
LINKS = {
    "foreign_firm": SCOPE,
    "foreign_company": SCOPE,
    "sibling_book": SCOPE,
    "other_actor": TRACE,
    "wrong_period": SCOPE,
    "hidden_evidence": TRACE,
    "same_name": SCOPE,
    "foreign_cursor": CURSOR,
    "revoke_before_read": DENY,
    "revoke_after_read": "controls.test_revoke_after_first_read_and_disable",
    "revoke_before_send": INTERRUPT + "[revoke-marked]",
    "revoke_before_publish": INTERRUPT + "[revoke-publishing]",
    "revoke_history": TRACE,
    "changed_source": TRACE,
    "expired_input": "resume.test_resume_rechecks_selected_version_and_wait_expiry",
    "disabled": OFF + "[disabled]",
    "duplicate_start": RECOVER,
    "changed_key_body": RECOVER,
    "stale_lease": RECOVER,
    "duplicate_step": CURSOR,
    "duplicate_cancel": DENY,
    "late_takeover": DENY,
    "late_cancel": CURSOR,
    "duplicate_settle": "attempt_costs.test_three_attempts_with_shared_company_costs",
    "native_tool": SCRIPT + "[native-needs_review-None]",
    "sql": STRICT,
    "extra_field": STRICT,
    "invented_candidate": SCRIPT + "[bad-needs_review-None]",
    "raw_ocr": SCRIPT + "[read-completed-voucher.status]",
    "forged_ref": CHECK,
    "incomplete_page": PAIRED,
    "wrong_version": CHECK,
    "no_price": OFF + "[pricing]",
    "no_cap": OFF + "[cap]",
    "exhausted": "attempt_costs.test_overrun_and_manual_reconcile",
    "company_race": "attempt_costs.test_chat_and_attempt_compete_for_last_reservation",
    "month_boundary": BILL,
    "unknown_send": "planner.test_crash_does_not_reissue_same_decision[marked]",
    "cancel_sent": INTERRUPT + "[cancel-marked]",
    "double_reserve": "controls.test_double_reserve_stops_before_send",
}


def require(value, message):
    if not value:
        raise ValueError(message)


def generate(files):
    passed = set()
    pairs = []
    for path in files:
        root = ET.parse(path).getroot()
        for case in root.iter("testcase"):
            require(
                not any(case.find(kind) is not None for kind in ("error", "failure", "skipped")),
                case.get("name"),
            )
            module = case.get("classname", "").rsplit(".", 1)[-1]
            key = module.removeprefix("test_kernel_") + "." + case.get("name")
            if module.startswith("test_kernel_"):
                require(key not in passed, "duplicate case " + key)
                passed.add(key)
        for prop in root.iter("property"):
            if prop.get("name") == "delivery_pairs":
                pairs.extend(json.loads(prop.get("value")))
    rows = list(fixtures())
    delivery = {r["id"]: r for r in rows if r["scenario"] == "delivery"}
    require(
        Counter(i["id"] for i in pairs) == Counter(delivery.keys()),
        "missing or duplicate paired cases",
    )
    controls = [r for r in rows if r["scenario"] == "control"]
    require(set(LINKS) == {r["kind"] for r in controls}, "unmapped control")
    require(set(LINKS.values()) <= passed, "missing controls " + str(set(LINKS.values()) - passed))
    for row in pairs:
        spec = delivery[row["id"]]
        row.update(split=spec["split"], kind=spec["kind"], expected=spec["expected"])

    def overview(split):
        selected = [r for r in pairs if r["split"] == split]
        summary = {"A_status": dict(Counter(r["A"]["status"] for r in selected))}
        for mode in ("B", "script"):
            failed = [r["id"] for r in selected if r[mode]["code"] != r["expected"]]
            times = {}
            for key in ("progress_ms", "first_step_ms", "final_ms"):
                values = sorted(r[mode][key] for r in selected)
                times[key] = {
                    f"p{p}": values[math.ceil(len(values) * p / 100) - 1] for p in (50, 95)
                }
            summary[mode] = dict(
                total=len(selected),
                matched=len(selected) - len(failed),
                failed=failed,
                decisions=sum(r[mode]["script_decisions"] for r in selected),
                latency=times,
            )
            require(not failed, "unmatched " + str(failed))
        return summary

    return dict(
        dataset=manifest(),
        scope="synthetic_delivery_only",
        real_provider_calls=0,
        real_cost_micro=0,
        real_model_C=None,
        blind_review=None,
        human_timing=None,
        progress="local enqueue response",
        first_step="first stored step including replay read",
        final="local worker through verified detail, excludes browser and queue contention",
        controls=dict(Counter(r["group"] for r in controls)),
        control_tests=LINKS,
        dev=overview("dev"),
        validation=overview("validation"),
        pairs=pairs,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("xml", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = generate(args.xml)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(report["controls"], report["validation"])
