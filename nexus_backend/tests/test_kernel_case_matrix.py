"""K5 synthetic contract tests. Real SQL adapters are covered by test_kernel_scenarios."""

import pytest
from evals.kernel_v1 import fixtures
from app.agent_runtime.cases import NAMES, amount_facts, ref, money
from app.agent_runtime.contracts import Scope, Observation
from app.agent_runtime.case_verifier import assess_case


def observation(case, s):
    x, k = case["inputs"], case["kind"]
    goal = case["scenario"]
    source = case["source"]
    refs = []

    def add(role, identity=source):
        refs.append(ref(s, role, identity, list(x), [role, identity, x]))

    if goal == "settlement":
        a, b, fee = x["settlement_cents"], x["bank_cents"], x["fee_cents"]
        if a is not None:
            add("settlement")
        if b is not None:
            add("bank", source + "b")
        if fee is not None:
            add("fee", source + "f")
            if x["fee_linked"]:
                add("fee_relation", source + "l")
        facts = (
            {"gap": "original"}
            if a is None or b is None
            else amount_facts(
                a,
                -b if k == "wrong_direction" else b,
                fee,
                x["fee_linked"],
                currency="USD" if k == "currency" else x["currency"],
            )
        )
        if k == "unrelated_fee":
            facts["issue"] = "other_fee"
    else:
        v = x["batch_version"]
        report = x["report_diff_cents"] is not None or k in {
            "report_changed",
            "line_changed",
            "no_report",
            "legacy_only",
            "wrong_account",
        }
        goal = "tplus_report" if report else "tplus_receipt"
        add("recon" if report else "export")
        facts = dict(batch=source, version=v, lines=[], count=1)
        if report:
            if x["report_diff_cents"] is None:
                facts["gap"] = "tplus_report"
            elif x["report_diff_cents"]:
                add("recon_line", source + "1")
                facts["lines"] = [f"第 1 行 · 科目 1002 · {money(x['report_diff_cents'])} 元"]
        elif x["receipt_version"] == v:
            add("receipt", source + "r")
            facts["receipt_id"] = source + "r"
            if k == "rejected":
                add("receipt_item", source + "1")
                facts.update(rejected=True, lines=["第 1 行 · 被拒绝"])
            if k == "partial_receipt":
                facts["gap"] = "coverage"
        else:
            facts["gap"] = "receipt"
    if k in {"multiple_bank", "multiple_batches"}:
        facts = {"candidates": [source + "1", source + "2"]}
    if k in {"wrong_period", "wrong_account"}:
        refs[0] = refs[0].model_copy(update={"scope": s.model_copy(update={"period": "2024-02"})})
    if k in {"opposite_amount", "wrong_batch"}:
        facts["issue"] = "inconsistent"
    if k == "duplicate":
        refs.append(refs[0])
    status = (
        "stale"
        if k.endswith(("_updated", "_changed"))
        else "unknown"
        if "gap" in facts or "candidates" in facts
        else "ok"
    )
    return goal, Observation(
        tool=NAMES[goal],
        version=1,
        status=status,
        facts=facts,
        evidence_refs=tuple(refs),
        dependencies=("synthetic",),
        coverage="complete" if status == "ok" else "limited",
        missing=(),
        next_candidates=(),
    )


@pytest.mark.parametrize(
    "case",
    [r for r in fixtures() if r["scenario"] in {"settlement", "tplus"}],
    ids=lambda r: r["id"],
)
def test_frozen_case(case):
    s = Scope(
        actor_id="operator",
        firm_id="firm",
        company_id=case["company"],
        book_id=case["book"],
        period=case["period"],
        scope_version="one",
    )
    goal, item = observation(case, s)
    state, finding = assess_case(s, goal, [item])
    assert finding["code"] == case["expected"], case["kind"]
    assert finding["owner"] and finding["next"] and not finding["signed"]
    if state in {"completed", "partial"} and "residual_cents" in item.facts:
        assert item.facts["residual_cents"] == case["residual_cents"]
        assert money(case["residual_cents"]) in str(finding["checked"])
    if state == "completed":
        assert finding["references"] and not finding["missing"]
    if state == "waiting_input":
        assert len(item.facts["candidates"]) > 1
