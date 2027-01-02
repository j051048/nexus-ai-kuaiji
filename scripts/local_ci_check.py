"""Local CI gate covering the checks that must pass before pushing.

Tiers:
  fast  Python 3.11 compatibility, formatting, lint, typecheck, ruff,
        bandit high severity, migration idempotency, documentation, targeted tests.
  main  fast plus production build, frontend budget, Vercel upload contract,
        e2e harness contract tests, vitest, PostgreSQL SQL hygiene.
  full  main plus the full backend pytest suite used by the CI verify job.

Browser end-to-end suites (npm run test:e2e:core and sharded Playwright runs)
remain separate because they start real servers and take much longer.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIER_ORDER = {"fast": 0, "main": 1, "full": 2}
DEFAULT_TESTS = (
    "nexus_backend/tests/test_python311_compat_gate.py",
    "nexus_backend/tests/test_local_ci_tools.py",
    "nexus_backend/tests/test_pg_sql_hygiene.py",
)
CI_VERIFY_IGNORES = (
    "nexus_backend/tests/test_tax_workpaper_postgres.py",
    "nexus_backend/tests/test_n02_tax_concurrency_postgres.py",
    "nexus_backend/tests/test_n03_notification_postgres.py",
    "nexus_backend/tests/test_n03_worker_postgres.py",
    "nexus_backend/tests/test_next_p0_receipts_postgres.py",
    "nexus_backend/tests/test_next_p1_handoff_postgres.py",
    "nexus_backend/tests/test_next_p2_handoff_postgres.py",
    "nexus_backend/tests/test_task_journey_postgres.py",
)


def _snapshot():
    # Keep developer worktree checks usable before staging. Once any files
    # are staged the prospective commit must match the bytes we tested.
    if __package__:
        from . import check_public_artifacts, release_candidate
    else:
        import check_public_artifacts
        import release_candidate

    check_public_artifacts.check_repository(ROOT)
    git = release_candidate._git
    listing = git(ROOT, "ls-files", "--stage", "-z")
    if git(ROOT, "diff", "--cached", "--name-only", "-z", "HEAD"):
        comparison = release_candidate.index_comparison(ROOT)
        if not comparison["exact"]:
            raise ValueError("index differs from the tested candidate")
    candidate = release_candidate.candidate_fingerprint(ROOT)
    if listing != git(ROOT, "ls-files", "--stage", "-z"):
        raise ValueError("index changed")
    return candidate, listing


def _npm_command() -> str:
    if os.name == "nt":
        return shutil.which("npm.cmd") or "npm.cmd"
    return shutil.which("npm") or "npm"


def _run_capture(command: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _python_version(executable: str) -> str | None:
    result = _run_capture(
        [executable, "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"]
    )
    if result is None or result.returncode != 0:
        return None
    lines = result.stdout.strip().splitlines()
    return lines[-1].strip() if lines else None


def _resolve_python311(explicit: str | None) -> str:
    if explicit:
        path = Path(explicit)
        if path.exists() and _python_version(str(path)) == "3.11":
            return str(path)
        raise RuntimeError(f"--python311 is not a working Python 3.11 interpreter: {explicit}")
    candidates: list[Path] = []
    env_value = os.environ.get("LOCAL_CI_PYTHON311")
    if env_value:
        candidates.append(Path(env_value))
    if sys.version_info[:2] == (3, 11):
        candidates.append(Path(sys.executable))
    on_path = shutil.which("python3.11")
    if on_path:
        candidates.append(Path(on_path))
    py_launcher = shutil.which("py")
    if py_launcher:
        result = _run_capture([py_launcher, "-3.11", "-c", "import sys; print(sys.executable)"])
        if result is not None and result.returncode == 0 and result.stdout.strip():
            candidates.append(Path(result.stdout.strip().splitlines()[-1]))
    uv = shutil.which("uv")
    if uv:
        result = _run_capture([uv, "python", "find", "3.11"])
        if result is not None and result.returncode == 0 and result.stdout.strip():
            candidates.append(Path(result.stdout.strip().splitlines()[-1]))
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen or not candidate.exists():
            continue
        seen.add(key)
        if _python_version(key) == "3.11":
            return key
    raise RuntimeError(
        "Python 3.11 interpreter not found. Install Python 3.11 or pass --python311 "
        "(or set LOCAL_CI_PYTHON311); the eager annotation check must run on 3.11."
    )


def _resolve_project_python(explicit: str | None) -> str:
    if explicit:
        path = Path(explicit)
        if not path.exists():
            raise RuntimeError(f"--python does not exist: {explicit}")
        return str(path)
    env_value = os.environ.get("LOCAL_CI_PYTHON")
    if env_value:
        return env_value
    venv_python = ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_python.exists():
        venv_python = ROOT / ".venv" / "bin" / "python"
    if venv_python.exists():
        return str(venv_python)
    return sys.executable


def _has_bandit(executable: str) -> bool:
    result = _run_capture([executable, "-m", "bandit", "--version"])
    return result is not None and result.returncode == 0


def _resolve_bandit_python(explicit: str | None, project_python: str, python311: str) -> str:
    if explicit:
        if Path(explicit).exists() and _has_bandit(explicit):
            return explicit
        raise RuntimeError(
            f"--bandit-python does not provide bandit (1.7.10): {explicit}. "
            "Install it with Python 3.11/3.12: python -m pip install bandit==1.7.10"
        )
    env_value = os.environ.get("LOCAL_CI_BANDIT_PYTHON")
    for candidate in [env_value, project_python, python311]:
        if candidate and Path(candidate).exists() and _has_bandit(candidate):
            return candidate
    raise RuntimeError(
        "bandit 1.7.10 is not installed in the project or Python 3.11 interpreter. "
        "Install it in a Python 3.11/3.12 environment and pass --bandit-python "
        "(or set LOCAL_CI_BANDIT_PYTHON)."
    )


def build_steps(
    *,
    project_python: str,
    python311: str,
    bandit_python: str,
    npm: str,
    tests: list[str],
) -> list[tuple[str, str, list[str]]]:
    """Return (tier, name, command) triples in execution order."""
    steps: list[tuple[str, str, list[str]]] = []

    def add(tier: str, name: str, command: list[str]) -> None:
        steps.append((tier, name, command))

    add(
        "fast",
        "python311_compat",
        [python311, "scripts/check_python311_compat.py", "--require-python311"],
    )
    add("fast", "format:check", [npm, "run", "format:check"])
    add("fast", "lint", [npm, "run", "lint"])
    add("fast", "typecheck", [npm, "run", "typecheck"])
    add(
        "fast",
        "ruff:check",
        [
            project_python,
            "-m",
            "ruff",
            "check",
            "nexus_backend/app",
            "services/api_gateway",
            "scripts",
        ],
    )
    add(
        "fast",
        "ruff:format-check",
        [
            project_python,
            "-m",
            "ruff",
            "format",
            "--check",
            "nexus_backend/app",
            "services/api_gateway",
            "scripts",
        ],
    )
    add(
        "fast",
        "bandit:high",
        [bandit_python, "-m", "bandit", "-q", "-lll", "-r", "nexus_backend/app"],
    )
    add(
        "fast",
        "migration:idempotency",
        [project_python, "scripts/check_migration_idempotency.py"],
    )
    add("fast", "docs:check", [npm, "run", "docs:check"])
    add(
        "fast",
        "affected:backend-tests",
        [project_python, "-m", "pytest", *tests, "-q", "-p", "no:cacheprovider"],
    )
    add("main", "build", [npm, "run", "build"])
    add("main", "frontend:budget", [npm, "run", "test:frontend-budget"])
    add("main", "vercel:build-contract", [npm, "run", "test:vercel-build"])
    add("main", "e2e:harness-contract", [npm, "run", "test:e2e:gate"])
    add("main", "frontend:unit", [npm, "test"])
    add(
        "main",
        "pg:sql-hygiene",
        [
            project_python,
            "-m",
            "pytest",
            "nexus_backend/tests/test_pg_sql_hygiene.py",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
    )
    add(
        "full",
        "full:backend-tests",
        [
            project_python,
            "-m",
            "pytest",
            "nexus_backend/tests",
            "-q",
            "-p",
            "no:cacheprovider",
            *[f"--ignore={path}" for path in CI_VERIFY_IGNORES],
        ],
    )
    return steps


def _placeholder_steps(tier: str, tests: list[str]) -> list[tuple[str, str, list[str]]]:
    return build_steps(
        project_python="<project-python>",
        python311="<python311>",
        bandit_python="<bandit-python>",
        npm="<npm>",
        tests=tests,
    )


def _select(steps: list[tuple[str, str, list[str]]], tier: str) -> list[tuple[str, str, list[str]]]:
    return [step for step in steps if TIER_ORDER[step[0]] <= TIER_ORDER[tier]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--tier", choices=tuple(TIER_ORDER), default="main")
    parser.add_argument(
        "--python", default=None, help="Project Python interpreter (default: .venv)"
    )
    parser.add_argument(
        "--python311", default=None, help="Python 3.11 interpreter for compatibility gate"
    )
    parser.add_argument(
        "--bandit-python",
        default=None,
        help="Interpreter with bandit==1.7.10 installed (default: auto-detect)",
    )
    parser.add_argument(
        "--tests",
        nargs="+",
        default=None,
        help="Targeted backend test paths (default: quick compatibility/tooling/hygiene tests)",
    )
    parser.add_argument("--list", action="store_true", help="List selected steps and exit")
    args = parser.parse_args(argv)
    tests = list(args.tests) if args.tests else list(DEFAULT_TESTS)
    if args.list:
        for _min_tier, name, command in _select(_placeholder_steps(args.tier, tests), args.tier):
            print(f"{name}: {' '.join(command)}")
        return 0
    try:
        project_python = _resolve_project_python(args.python)
        python311 = _resolve_python311(args.python311)
        bandit_python = _resolve_bandit_python(args.bandit_python, project_python, python311)
    except RuntimeError as exc:
        print(f"local-ci: {exc}", file=sys.stderr)
        return 2
    npm = _npm_command()
    steps = _select(
        build_steps(
            project_python=project_python,
            python311=python311,
            bandit_python=bandit_python,
            npm=npm,
            tests=tests,
        ),
        args.tier,
    )
    if __package__:
        from . import test_storage
    else:
        import test_storage

    print(
        f"local-ci tier={args.tier} python={project_python} python311={python311} "
        f"bandit={bandit_python} npm={npm}",
        flush=True,
    )
    return test_storage.run(
        ROOT,
        "local-ci",
        args.tier == "full",
        lambda folder: _execute(args.tier, steps, folder / "scratch"),
    )


def _execute(tier: str, steps: list[tuple[str, str, list[str]]], scratch: Path) -> int:
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    print(f"Local CI test environment: {scratch.parent}", flush=True)
    try:
        before = _snapshot()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        print("local-ci: private paths, unreadable Git state or index mismatch", file=sys.stderr)
        return 1
    print("local-ci worktree source:", before[0]["source_sha256"], flush=True)
    results: list[tuple[str, bool, float]] = []
    for _min_tier, name, command in steps:
        temp = scratch / str(len(results))
        temp.mkdir()
        for key in ("TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR", "PYTEST_DEBUG_TEMPROOT"):
            env[key] = str(temp)
        print(f"\n=== {name} ===\n$ {' '.join(command)}", flush=True)
        started = time.time()
        try:
            returncode = subprocess.run(command, cwd=ROOT, env=env, check=False).returncode
            passed = returncode == 0
        except OSError as exc:
            print(f"local-ci: could not start step {name}: {exc}", file=sys.stderr)
            passed = False
        elapsed = time.time() - started
        results.append((name, passed, elapsed))
        print(f"=== {name}: {'PASS' if passed else 'FAIL'} ({elapsed:.1f}s) ===", flush=True)
    try:
        unchanged = before == _snapshot()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        unchanged = False
    results.append(("candidate:unchanged", unchanged, 0.0))
    failed = [name for name, passed, _elapsed in results if not passed]
    print(f"\nlocal-ci summary (tier={tier}): {len(results) - len(failed)}/{len(results)} passed")
    for name, passed, elapsed in results:
        print(f"  {'PASS' if passed else 'FAIL'} {name} ({elapsed:.1f}s)")
    if failed:
        print(f"local-ci failures: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
