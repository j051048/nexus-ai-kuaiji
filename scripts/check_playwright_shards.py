"""Check that Playwright's shard lists are a complete, disjoint partition.

This only runs Playwright's test collection (`--list`); it does not execute
browser tests or start their web servers. The generated JSON is useful local CI
evidence because a green shard is not sufficient if its manifest differs from
the unsharded manifest.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _npx_command() -> str:
    return shutil.which("npx.cmd" if os.name == "nt" else "npx") or (
        "npx.cmd" if os.name == "nt" else "npx"
    )


def collect_specs(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten a Playwright JSON report into stable spec records."""
    specs: list[dict[str, Any]] = []

    def visit(suite: dict[str, Any], parent_file: str | None = None) -> None:
        file = suite.get("file") or parent_file
        for spec in suite.get("specs") or []:
            tests = spec.get("tests") or []
            project = ""
            if tests and isinstance(tests[0], dict):
                project = str(tests[0].get("projectName") or tests[0].get("projectId") or "")
            specs.append(
                {
                    "id": spec["id"],
                    "file": spec.get("file") or file,
                    "title": spec["title"],
                    "line": spec.get("line"),
                    "project": project,
                }
            )
        for child in suite.get("suites") or []:
            visit(child, file)

    for suite in report.get("suites") or []:
        visit(suite)
    return specs


def list_manifest_with_counts(
    shards: int, timeout_seconds: int
) -> tuple[dict, list[dict], list[dict], list[int]]:
    """Run the full and sharded lists, retaining per-shard spec counts."""
    npx = _npx_command()

    def run(extra: list[str]) -> dict[str, Any]:
        command = [npx, "playwright", "test", "--list", "--reporter=json", *extra]
        result = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Playwright list failed ({result.returncode}): {' '.join(command)}\n"
                f"{result.stderr[-2000:]}"
            )
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Playwright returned non-JSON list output: {exc}") from exc

    full_report = run([])
    full = collect_specs(full_report)
    rows: list[dict[str, Any]] = []
    counts: list[int] = []
    for index in range(1, shards + 1):
        report = run([f"--shard={index}/{shards}"])
        shard_specs = collect_specs(report)
        counts.append(len(shard_specs))
        rows.extend({"shard": index, **spec} for spec in shard_specs)
    return full_report, full, rows, counts


def summarize(full: list[dict], shard_rows: list[dict], counts: list[int]) -> dict[str, Any]:
    full_ids = {row["id"] for row in full}
    shard_ids = [row["id"] for row in shard_rows]
    shard_set = set(shard_ids)
    repeated = sorted(key for key, count in collections.Counter(shard_ids).items() if count > 1)
    per_shard = [
        {
            "specs": count,
            "files": len({row["file"] for row in shard_rows if row["shard"] == index}),
        }
        for index, count in enumerate(counts, start=1)
    ]
    non_empty = len(full) > 0 and bool(counts) and all(c > 0 for c in counts)
    return {
        "full": {
            "specs": len(full),
            "files": len({row["file"] for row in full}),
        },
        "shards": per_shard,
        "union": {"specs": len(shard_rows), "unique_ids": len(shard_set)},
        "missing_ids": sorted(full_ids - shard_set),
        "extra_ids": sorted(shard_set - full_ids),
        "duplicate_ids": repeated,
        "ok": non_empty
        and not (full_ids - shard_set)
        and not (shard_set - full_ids)
        and not repeated
        and len(full) == len(shard_rows),
    }


def _collect_executed(report: dict[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []

    def visit(suite: dict[str, Any], parent_file: str | None = None) -> None:
        file = suite.get("file") or parent_file
        for spec in suite.get("specs") or []:
            spec_file = spec.get("file") or file
            spec_id = spec["id"]
            spec_title = spec["title"]
            tests = spec.get("tests") or []
            if not tests:
                records.append(
                    {
                        "id": spec_id,
                        "file": spec_file,
                        "title": spec_title,
                        "project": "",
                        "results": [],
                    }
                )
            for test in tests:
                records.append(
                    {
                        "id": spec_id,
                        "file": spec_file,
                        "title": spec_title,
                        "project": test.get("projectName") or test.get("projectId") or "",
                        "results": list(test.get("results") or []),
                    }
                )
        for child in suite.get("suites") or []:
            visit(child, file)

    for suite in report.get("suites") or []:
        visit(suite)
    return records


def verify_execution_reports(
    expected_specs: list[dict[str, Any]],
    shard_reports: list[tuple[int, Path, int]],
    *,
    expected_candidate: str | None = None,
    expected_shards: int | None = None,
) -> dict[str, Any]:
    """Verify real Playwright JSON execution reports against an expected spec set."""
    expected_ids = {row["id"] for row in expected_specs}
    expected_by_shard: dict[int, set[str]] = {}
    expected_project_by_id: dict[str, str] = {}
    for row in expected_specs:
        if "shard" in row and row["shard"] is not None:
            expected_by_shard.setdefault(int(row["shard"]), set()).add(row["id"])
        if "project" in row:
            expected_project_by_id[row["id"]] = str(row["project"] or "")
    total_shards = expected_shards
    if total_shards is None and expected_by_shard:
        total_shards = max(expected_by_shard.keys())
    seen_ids: list[str] = []
    unexecuted: list[dict[str, Any]] = []
    failed_cases: list[dict[str, Any]] = []
    flaky_cases: list[dict[str, Any]] = []
    report_errors: list[str] = []
    candidate_mismatch: list[dict[str, Any]] = []
    passed_count = 0
    skipped_count = 0
    executed_count = 0
    shard_summaries: list[dict[str, Any]] = []
    seen_shard_indices: list[int] = []

    for shard_index, path, exit_code in shard_reports:
        seen_shard_indices.append(shard_index)
        if shard_index < 1:
            report_errors.append(f"invalid shard index {shard_index}")
        if total_shards is not None and shard_index > total_shards:
            report_errors.append(f"shard {shard_index} exceeds expected shard count {total_shards}")
        if exit_code != 0:
            report_errors.append(f"shard {shard_index} exited with code {exit_code}")
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            report_errors.append(f"shard {shard_index} invalid JSON report ({path}): {exc}")
            shard_summaries.append({"shard": shard_index, "exit_code": exit_code, "valid": False})
            continue
        if not isinstance(payload, dict) or "suites" not in payload:
            report_errors.append(f"shard {shard_index} missing suites in report")
            shard_summaries.append({"shard": shard_index, "exit_code": exit_code, "valid": False})
            continue
        if payload.get("errors"):
            report_errors.append(f"shard {shard_index} reported global errors: {payload['errors']}")
        cfg_shard = (payload.get("config") or {}).get("shard")
        if isinstance(cfg_shard, dict):
            actual_cur = cfg_shard.get("current")
            actual_tot = cfg_shard.get("total")
            if actual_cur != shard_index:
                report_errors.append(
                    f"shard {shard_index} metadata mismatch: config.shard.current={actual_cur}"
                )
            if total_shards is not None and actual_tot != total_shards:
                report_errors.append(
                    f"shard {shard_index} metadata mismatch: config.shard.total={actual_tot}, expected={total_shards}"
                )
        if expected_candidate is not None:
            actual_cand = payload.get("candidate")
            if actual_cand != expected_candidate:
                candidate_mismatch.append(
                    {"shard": shard_index, "expected": expected_candidate, "actual": actual_cand}
                )
        items = _collect_executed(payload)
        if not items:
            report_errors.append(f"shard {shard_index} has zero test entries")
        shard_seen_ids: set[str] = set()
        shard_passed = 0
        for rec in items:
            seen_ids.append(rec["id"])
            shard_seen_ids.add(rec["id"])
            if rec["id"] in expected_project_by_id:
                exp_proj = expected_project_by_id[rec["id"]]
                act_proj = str(rec.get("project") or "")
                if act_proj != exp_proj:
                    report_errors.append(
                        f"shard {shard_index} spec {rec['id']} project mismatch: expected={exp_proj!r}, actual={act_proj!r}"
                    )
            results = rec["results"]
            if not results:
                unexecuted.append({"shard": shard_index, "id": rec["id"], "title": rec["title"]})
                continue
            executed_count += 1
            statuses = [r.get("status") for r in results]
            final_status = statuses[-1]
            if final_status == "skipped" or all(s == "skipped" for s in statuses):
                skipped_count += 1
            elif final_status == "passed":
                passed_count += 1
                shard_passed += 1
                if len(results) > 1 and any(s != "passed" for s in statuses[:-1]):
                    first_fail = next((r for r in results[:-1] if r.get("status") != "passed"), {})
                    err_obj = first_fail.get("error") or {}
                    flaky_cases.append(
                        {
                            "shard": shard_index,
                            "id": rec["id"],
                            "file": rec["file"],
                            "title": rec["title"],
                            "attempts": len(results),
                            "first_error": str(
                                err_obj.get("message") or first_fail.get("status") or ""
                            ),
                        }
                    )
            else:
                first_err = (results[0].get("error") or {}).get("message") or final_status
                failed_cases.append(
                    {
                        "shard": shard_index,
                        "id": rec["id"],
                        "file": rec["file"],
                        "title": rec["title"],
                        "status": final_status,
                        "first_error": str(first_err),
                    }
                )
        if expected_by_shard:
            expected_shard_ids = expected_by_shard.get(shard_index, set())
            if shard_seen_ids != expected_shard_ids:
                report_errors.append(
                    f"shard {shard_index} spec ownership mismatch: "
                    f"missing={len(expected_shard_ids - shard_seen_ids)}, "
                    f"unexpected={len(shard_seen_ids - expected_shard_ids)}"
                )
        shard_summaries.append(
            {
                "shard": shard_index,
                "exit_code": exit_code,
                "valid": True,
                "specs": len(items),
                "passed": shard_passed,
            }
        )

    dup_shards = sorted(k for k, c in collections.Counter(seen_shard_indices).items() if c > 1)
    if dup_shards:
        report_errors.append(f"duplicate shard indices supplied: {dup_shards}")
    if total_shards is not None:
        expected_shard_set = set(range(1, total_shards + 1))
        if set(seen_shard_indices) != expected_shard_set:
            report_errors.append(
                f"shard set mismatch: expected={sorted(expected_shard_set)}, actual={sorted(set(seen_shard_indices))}"
            )

    seen_set = set(seen_ids)
    duplicates = sorted(k for k, c in collections.Counter(seen_ids).items() if c > 1)
    missing = sorted(expected_ids - seen_set)
    extra = sorted(seen_set - expected_ids)
    ok = (
        len(expected_ids) > 0
        and bool(shard_reports)
        and not report_errors
        and not candidate_mismatch
        and not missing
        and not extra
        and not duplicates
        and not unexecuted
        and not failed_cases
        and skipped_count == 0
        and executed_count == len(expected_ids)
        and passed_count == len(expected_ids)
    )
    return {
        "ok": ok,
        "expected": len(expected_ids),
        "executed": executed_count,
        "passed": passed_count,
        "failed": len(failed_cases),
        "skipped": skipped_count,
        "flaky": flaky_cases,
        "unexecuted": unexecuted,
        "failed_cases": failed_cases,
        "missing_ids": missing,
        "extra_ids": extra,
        "duplicate_ids": duplicates,
        "candidate_mismatch": candidate_mismatch,
        "errors": report_errors,
        "shards": shard_summaries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, default=4)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--verify-manifest", type=Path, help="已采集的全集 JSON 清单路径")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="分片实跑报告规格：<shard_index>=<json_path>:<exit_code>",
    )
    parser.add_argument("--candidate", type=str, default=None, help="预期候选指纹")
    args = parser.parse_args(argv)
    if args.verify_manifest or args.report:
        if not args.verify_manifest or not args.report:
            parser.error("--verify-manifest 与 --report 须同时提供")
        manifest_data = json.loads(args.verify_manifest.read_text(encoding="utf-8"))
        expected_specs = manifest_data.get("specs") or collect_specs(manifest_data)
        manifest_shards = manifest_data.get("shards")
        expected_shards = (
            len(manifest_shards) if isinstance(manifest_shards, list) and manifest_shards else None
        )
        parsed_reports: list[tuple[int, Path, int]] = []
        for item in args.report:
            idx_part, rest = item.split("=", 1)
            path_part, code_part = rest.rsplit(":", 1)
            parsed_reports.append((int(idx_part), Path(path_part), int(code_part)))
        result = verify_execution_reports(
            expected_specs,
            parsed_reports,
            expected_candidate=args.candidate,
            expected_shards=expected_shards,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        print(
            f"playwright verify: expected={result['expected']}; executed={result['executed']}; "
            f"passed={result['passed']}; failed={result['failed']}; skipped={result['skipped']}; "
            f"flaky={len(result['flaky'])}; ok={result['ok']}"
        )
        return 0 if result["ok"] else 1
    if args.shards < 1:
        parser.error("--shards must be at least 1")
    try:
        _, full, rows, counts = list_manifest_with_counts(args.shards, args.timeout_seconds)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"playwright shard manifest check failed: {exc}", file=sys.stderr)
        return 1
    result = summarize(full, rows, counts)
    result["specs"] = rows if len(rows) == len(full) else full
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        "playwright shards: "
        f"full={result['full']['specs']} specs/{result['full']['files']} files; "
        f"per-shard={[item['specs'] for item in result['shards']]}; "
        f"union={result['union']['specs']}; missing={len(result['missing_ids'])}; "
        f"extra={len(result['extra_ids'])}; duplicates={len(result['duplicate_ids'])}"
    )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
