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
            specs.append(
                {
                    "id": spec["id"],
                    "file": spec.get("file") or file,
                    "title": spec["title"],
                    "line": spec.get("line"),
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
        "ok": not (full_ids - shard_set)
        and not (shard_set - full_ids)
        and not repeated
        and len(full) == len(shard_rows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, default=4)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.shards < 1:
        parser.error("--shards must be at least 1")
    try:
        _, full, rows, counts = list_manifest_with_counts(args.shards, args.timeout_seconds)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"playwright shard manifest check failed: {exc}", file=sys.stderr)
        return 1
    result = summarize(full, rows, counts)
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
