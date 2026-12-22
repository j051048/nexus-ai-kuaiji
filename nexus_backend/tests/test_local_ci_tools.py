from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "local_ci_check.py"


def _run_list(tier: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--list", "--tier", tier],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [line for line in result.stdout.splitlines() if line.strip()]


def test_local_ci_fast_tier_lists_required_checks() -> None:
    names = [line.split(": ", 1)[0] for line in _run_list("fast")]
    assert names[:8] == [
        "python311_compat",
        "format:check",
        "lint",
        "typecheck",
        "ruff:check",
        "ruff:format-check",
        "bandit:high",
        "migration:idempotency",
    ]
    assert "docs:check" in names
    assert "affected:backend-tests" in names
    assert "build" not in names
    assert "full:backend-tests" not in names


def test_local_ci_main_and_full_tiers_add_build_and_full_suite() -> None:
    main_names = [line.split(": ", 1)[0] for line in _run_list("main")]
    assert "build" in main_names
    assert "frontend:budget" in main_names
    assert "frontend:unit" in main_names
    assert "full:backend-tests" not in main_names
    full_lines = _run_list("full")
    assert any(line.startswith("full:backend-tests: ") for line in full_lines)
    full_line = next(line for line in full_lines if line.startswith("full:backend-tests: "))
    assert "--ignore=nexus_backend/tests/test_task_journey_postgres.py" in full_line
