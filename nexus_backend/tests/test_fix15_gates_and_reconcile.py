"""FIX15: 浏览器分片门禁反例、F4 试点门禁同人签认/非法日期反例、secrets 未跟踪临时目录反例。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _make_manifest(tmp_path: Path) -> Path:
    specs = [
        {"id": "spec-1", "file": "e2e/a.spec.ts", "title": "用例1", "line": 1, "shard": 1, "project": ""},
        {"id": "spec-2", "file": "e2e/b.spec.ts", "title": "用例2", "line": 1, "shard": 2, "project": ""},
        {"id": "spec-3", "file": "e2e/c.spec.ts", "title": "用例3", "line": 1, "shard": 3, "project": ""},
        {"id": "spec-4", "file": "e2e/d.spec.ts", "title": "用例4", "line": 1, "shard": 4, "project": ""},
    ]
    manifest = {
        "full": {"specs": 4, "files": 4},
        "shards": [{"specs": 1, "files": 1} for _ in range(4)],
        "union": {"specs": 4, "unique_ids": 4},
        "missing_ids": [],
        "extra_ids": [],
        "duplicate_ids": [],
        "ok": True,
        "specs": specs,
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return path


def _write_report(
    path: Path,
    spec_items: list[tuple[str, str, str]],
    *,
    shard_current: int | None = None,
    shard_total: int | None = None,
    project: str = "",
) -> Path:
    suites = [
        {
            "file": file,
            "specs": [
                {
                    "id": sid,
                    "file": file,
                    "title": title,
                    "tests": [{"projectName": project, "results": [{"status": "passed"}]}],
                }
            ],
        }
        for sid, file, title in spec_items
    ]
    payload: dict = {"suites": suites, "errors": []}
    if shard_current is not None and shard_total is not None:
        payload["config"] = {"shard": {"current": shard_current, "total": shard_total}}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _run_verify(manifest: Path, reports: list[tuple[int, Path, int]]) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        str(SCRIPTS / "check_playwright_shards.py"),
        "--verify-manifest",
        str(manifest),
    ]
    for idx, rpath, code in reports:
        cmd.extend(["--report", f"{idx}={rpath}:{code}"])
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)


def test_fix15_playwright_shard_gate_rejects_all_forged_reports(tmp_path: Path):
    """P0-06: 复刻 gate-probes.json 全部 4 组浏览器分片反例，必须全部拒绝，仅匹配 4 分片才通过。"""
    manifest = _make_manifest(tmp_path)
    all_specs = [
        ("spec-1", "e2e/a.spec.ts", "用例1"),
        ("spec-2", "e2e/b.spec.ts", "用例2"),
        ("spec-3", "e2e/c.spec.ts", "用例3"),
        ("spec-4", "e2e/d.spec.ts", "用例4"),
    ]

    # 1) 对照：正常 4 个分片一一对应 -> 必须通过
    good = [
        (i, _write_report(tmp_path / f"good-{i}.json", [all_specs[i - 1]], shard_current=i, shard_total=4), 0)
        for i in range(1, 5)
    ]
    assert _run_verify(manifest, good).returncode == 0

    # 2) 反例 shard_single：仅一份报告包含全部用例 -> 必须拒绝
    single = _write_report(tmp_path / "single.json", all_specs, shard_current=1, shard_total=1)
    assert _run_verify(manifest, [(1, single, 0)]).returncode != 0

    # 3) 反例 shard_repeated：四个分片全部标记为第 1 片 -> 必须拒绝
    repeated = [
        (1, _write_report(tmp_path / f"rep-{i}.json", [all_specs[i - 1]], shard_current=1, shard_total=4), 0)
        for i in range(1, 5)
    ]
    assert _run_verify(manifest, repeated).returncode != 0

    # 4) 反例 shard_wrong_shard：交换分片 1 与分片 2 归属 -> 必须拒绝
    swapped = [
        (1, _write_report(tmp_path / "swap-1.json", [all_specs[1]], shard_current=1, shard_total=4), 0),
        (2, _write_report(tmp_path / "swap-2.json", [all_specs[0]], shard_current=2, shard_total=4), 0),
        (3, _write_report(tmp_path / "swap-3.json", [all_specs[2]], shard_current=3, shard_total=4), 0),
        (4, _write_report(tmp_path / "swap-4.json", [all_specs[3]], shard_current=4, shard_total=4), 0),
    ]
    assert _run_verify(manifest, swapped).returncode != 0

    # 5) 反例 shard_wrong_project：错误浏览器项目及第 99 分片 -> 必须拒绝
    wrong_proj = _write_report(
        tmp_path / "wrong-proj.json",
        all_specs,
        shard_current=99,
        shard_total=99,
        project="firefox",
    )
    assert _run_verify(manifest, [(99, wrong_proj, 0)]).returncode != 0


def test_fix15_f4_pilot_gate_rejects_single_signer_and_invalid_date(tmp_path: Path):
    """P0-06: 复刻 gate-probes.json 中 one_signer 与 invalid_date 两项反例，必须拒绝且不得推荐扩面。"""
    from test_f4_taxi_pilot_kit import _fixture, _load_script

    gate = _load_script()

    # 反例 1：三项必签由同一人包办 -> 必须拒绝
    same_signer = _fixture(gate, pilot_periods=("2026-11", "2026-12"))
    for row in same_signer["signoffs"]:
        if row["signoff_id"] in {"F4S-01", "F4S-02", "F4S-03"}:
            row["signed_by"] = "同一人包办"
    res1 = gate.evaluate_pilot(
        same_signer["register"],
        same_signer["thresholds"],
        same_signer["metrics"],
        same_signer["signoffs"],
        scope_rows=same_signer["scope"],
        sample_rows=same_signer["samples"],
        worktime_rows=same_signer["worktime"],
        evidence_rows=same_signer["evidence"],
        as_of="2026-12-31",
    )
    assert res1["status"] == "rejected"
    assert res1.get("decision") != "expand_l3_recommended"

    # 反例 2：必签日期为无效字符串 -> 必须拒绝
    bad_date = _fixture(gate, pilot_periods=("2026-11", "2026-12"))
    for idx, row in enumerate(bad_date["signoffs"], 1):
        if row["signoff_id"] in {"F4S-01", "F4S-02", "F4S-03"}:
            row["signed_by"] = f"独立签认人-{idx}"
            if row["signoff_id"] == "F4S-02":
                row["signed_at"] = "not-a-valid-date"
    res2 = gate.evaluate_pilot(
        bad_date["register"],
        bad_date["thresholds"],
        bad_date["metrics"],
        bad_date["signoffs"],
        scope_rows=bad_date["scope"],
        sample_rows=bad_date["samples"],
        worktime_rows=bad_date["worktime"],
        evidence_rows=bad_date["evidence"],
        as_of="2026-12-31",
    )
    assert res2["status"] == "rejected"
    assert res2.get("decision") != "expand_l3_recommended"


def test_fix15_check_secrets_catches_untracked_dot_tmp_when_not_gitignored(tmp_path: Path):
    """P1-6: 未被 .gitignore 忽略的未跟踪 .tmp 文件含疑似凭据时，check_secrets 不得静默跳过。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_secrets", SCRIPTS / "check_secrets.py")
    assert spec and spec.loader
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    leak = repo / ".tmp" / "leak.py"
    leak.parent.mkdir(parents=True)
    # 虚构测试凭据，仅用于校验扫描器规则
    leak.write_text('API_KEY = "sk_test_synthetic_0123456789abcdef0123456789abcdef"\n', encoding="utf-8")

    found = list(scanner._iter_files(repo))
    assert leak in found
    findings = scanner.scan(repo)
    assert any(".tmp/leak.py" in item[0].replace("\\", "/") for item in findings)
