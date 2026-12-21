"""Offline K0 evidence. Run from the repository root with the corresponding JUnit XML."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path
from defusedxml import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "nexus_backend"))

from nexus_backend.app.agent.baseline import synthetic_baseline_report  # noqa: E402
from nexus_backend.app.agent.investigation import INVESTIGATION_KIND_TASK  # noqa: E402
from nexus_backend.app.agent.tools import TOOLS  # noqa: E402
from nexus_backend.app.assistant.provider import PROMPT_VERSION  # noqa: E402
from nexus_backend.app.assistant.request_budget import CONTEXT_BUDGET_VERSION, SYSTEM_PROMPT  # noqa: E402
from scripts.assistant_routing_eval import evaluate  # noqa: E402

DATASETS = {"assistant_routing_eval_v1": 21, "assistant_routing_holdout_v3": 10}
PROBES = [
    "本月哪些凭证还没有复核？",
    "帮我查一下本月哪些凭证还没有复核？",
    "为什么不能导出？",
    "现在为什么不能导出？",
]
SUITES = {
    "assistant_routing": 4,
    "assistant_routing_eval": 2,
    "f1f2_agent_orchestrator": 18,
    "opt11_investigation": 11,
    "plt08_full_suite": 32,
    "assistant_investigation": 29,
    "dcp11_investigation": 7,
    "ag04_investigation": 100,
}
PATHS = {
    "why_not_delivered": "test_why_not_delivered_without_preflight_marks_scope_unchecked",
    "revenue_mismatch": "test_unexplained_difference_is_six_sections_and_unconfirmed",
    "number_origin": "test_number_origin_on_a_book_without_vouchers_is_honest",
}
INVESTIGATIONS = {
    "bank_unmatched": "test_bank_opt11_full_chain_preview_confirm_receipt_and_origin",
    **dict.fromkeys(
        ("invoice_exception", "close_blocker", "revenue_anomaly", "tax_missing"),
        "test_opt11_other_kinds_invoice_close_revenue_tax",
    ),
}
SOURCES = (
    "agent/baseline",
    "agent/tools",
    "agent/service",
    "agent/investigation",
    "assistant/answer_store",
    "assistant/paths",
    "assistant/investigation",
    "assistant/routing",
    "assistant/request_budget",
    "assistant/provider",
    "assistant/service",
    "intelligence/provider",
    "automation/rules",
)


def digest(path):
    return hashlib.sha256((ROOT / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def summary(rows, count):
    failures = [r["id"] for r in rows if not r["passed"]]
    ids = [r["id"] for r in rows]
    return {
        "denominator": len(ids),
        "passed": len(ids) - len(failures),
        "failures": failures,
        "ok": len(ids) == len(set(ids)) == count and not failures,
    }


def test_results(xml, suites=SUITES):
    results = {}
    for node in ElementTree.parse(xml).iter("testcase"):
        key = (node.get("classname", "").split(".")[-1], node.attrib["name"])
        if key in results:
            raise ValueError(f"Duplicate test {key}")
        results[key] = next(
            (tag for tag in ("skipped", "failure", "error") if node.find(tag) is not None), "passed"
        )
    checks = {}
    for name, count in suites.items():
        rows = [
            {"id": k[1], "passed": v == "passed"}
            for k, v in results.items()
            if k[0] == f"test_{name}"
        ]
        checks[name] = summary(rows, count)
        checks[name]["skipped"] = [
            k[1] for k, v in results.items() if k[0] == f"test_{name}" and v == "skipped"
        ]
    if suites != SUITES:
        return checks
    for title, suite, mapping in (
        ("fixed_paths", "test_plt08_full_suite", PATHS),
        ("business_investigations", "test_opt11_investigation", INVESTIGATIONS),
    ):
        checks[title] = summary(
            [{"id": k, "passed": results.get((suite, v)) == "passed"} for k, v in mapping.items()],
            len(mapping),
        )
    checks["business_investigations"]["ok"] &= (
        INVESTIGATIONS.keys() == INVESTIGATION_KIND_TASK.keys()
    )
    return checks


def collect(xml, candidate=False):
    base = synthetic_baseline_report()
    checks = {
        base["baseline_id"]: summary(
            [{"id": c["id"], "passed": c["matched"]} for c in base["cases"]], 42
        )
    }
    files = [f"nexus_backend/app/{source}.py" for source in SOURCES]
    files.extend(f"nexus_backend/tests/test_{name}.py" for name in SUITES)
    files.extend(
        ["nexus_backend/tests/evals/plt08_holdout/dataset.json", "nexus_backend/requirements.lock"]
    )
    for name, count in DATASETS.items():
        path = f"docs/{name}.json"
        files.append(path)
        rows = json.loads((ROOT / path).read_text(encoding="utf-8"))["cases"]
        routing = evaluate(rows)
        checks[name] = summary(routing["results"], count)
        checks[name]["splits"] = routing["by_split"]
        checks[name]["critical_write_misses"] = routing["critical_write_misses"]
    cases = [
        {"id": f"probe-{i}", "question": q, "level": "model", "split": "dev"}
        for i, q in enumerate(PROBES, 1)
    ]
    checks["known_read_probes"] = summary(evaluate(cases)["results"], 4)
    if candidate:
        suites = {
            "assistant_routing": 4,
            "assistant_routing_eval": 2,
            "stage15_conversations_api": 3,
            "kernel_baseline": 2,
            "kernel_routing": 72,
        }
        files.extend(f"nexus_backend/tests/test_{name}.py" for name in suites if name not in SUITES)
        files.append("nexus_backend/tests/evals/kernel_v1.py")
        frozen = json.loads((ROOT / "docs/kernel_k0_before.json").read_text(encoding="utf8"))
        checks.update(test_results(xml, suites))
        required = (
            set(SUITES)
            | set(DATASETS)
            | {"fixed_paths", "business_investigations", base["baseline_id"]}
        )
        checks["legacy_baseline"] = summary(
            [{"id": name, "passed": frozen["checks"][name]["ok"]} for name in sorted(required)],
            len(required),
        )
        protected = [
            p for p in frozen["sha256_lf"] if p != "nexus_backend/app/assistant/routing.py"
        ]
        checks["unchanged_files"] = summary(
            [{"id": p, "passed": digest(p) == frozen["sha256_lf"][p]} for p in protected],
            len(protected),
        )
    else:
        checks.update(test_results(xml))
    return {
        "schema": "kernel-candidate-v1" if candidate else "kernel-baseline-v1",
        "base_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "python": platform.python_version(),
        "migration_heads": {
            db: max((ROOT / "nexus_backend/migrations" / db).glob("*.sql")).name
            for db in ("sqlite", "postgres")
        },
        "mode": "offline_synthetic_sqlite",
        "real_model": None,
        "real_provider_calls": 0,
        "prompt": PROMPT_VERSION,
        "prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
        "budget": CONTEXT_BUDGET_VERSION,
        "tools": [t["name"] for t in TOOLS],
        "sha256_lf": {path: digest(path) for path in files},
        "checks": checks,
        "ok": all(c["ok"] for c in checks.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("junit", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--candidate", action="store_true")
    args = parser.parse_args()
    report = collect(args.junit, args.candidate)
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    else:
        print(text)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
