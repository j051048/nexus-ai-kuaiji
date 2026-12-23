#!/usr/bin/env python3
"""Fail when a credential looks like it is about to be committed.

The point is not to be clever: a secret scanner earns its keep by being
predictable. Every rule below is a plain regex over text files, and every
exception has to be written down in ``ALLOWLIST`` with a reason.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "dist",
    "build",
    "tmp_test",
    "test-results",
    "playwright-report",
    "coverage",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "artifacts",
    ".codex",
    ".tmp",
}

SKIP_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".tgz",
    ".woff",
    ".woff2",
    ".ttf",
    ".mp4",
    ".sqlite",
    ".db",
}

RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private-key-block",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    (
        "postgres-dsn-with-password",
        re.compile(
            r"postgres(?:ql)?://[^\s:/@\"']+:"
            r"(?!\$\{|\$\(|%\(|<|\{)"
            r"(?!(?:REPLACE|PLACEHOLDER|REDACTED|CHANGEME|EXAMPLE|YOUR_)[A-Z_]*)"
            r"[^\s@\"'{]{6,}@[^\s\"']+"
        ),
    ),
    (
        "hardcoded-secret-assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret"
            r"|password|passwd)\b\s*[:=]\s*[\"']([A-Za-z0-9+/=_\-]{32,})[\"']"
        ),
    ),
)

# path glob -> reason. Anything not listed here must be clean.
ALLOWLIST: tuple[tuple[str, str], ...] = (
    ("nexus_backend/tests/*", "虚构测试夹具，凭据不连真实系统"),
    ("scripts/check_secrets.py", "规则自身的示例字符串"),
    (".github/workflows/*", "工作流里只有 ${{ secrets.* }} 引用"),
    ("docs/**", "文档中的占位与历史记录"),
)


def _allowed(relative: str) -> bool:
    return any(Path(relative).match(pattern) for pattern, _ in ALLOWLIST)


def _ignored_by_git(root: Path, relative: str) -> bool:
    """Ask git directly: would this path ever be committed?"""
    try:
        completed = subprocess.run(
            ["git", "check-ignore", "-q", relative],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return completed.returncode == 0


def _iter_files(root: Path):
    if (root / ".git").exists():
        try:
            tracked = subprocess.run(
                ["git", "ls-files", "-c", "-z"],
                cwd=root,
                capture_output=True,
                check=False,
            )
            untracked = subprocess.run(
                ["git", "ls-files", "-o", "--exclude-standard", "-z"],
                cwd=root,
                capture_output=True,
                check=False,
            )
            if tracked.returncode == 0 and untracked.returncode == 0:
                paths: set[Path] = set()
                # Tracked files are always scanned (even under .tmp) unless binary suffix.
                for entry in tracked.stdout.split(b"\0"):
                    if not entry:
                        continue
                    rel = entry.decode("utf-8", errors="surrogateescape")
                    path = root / rel
                    if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
                        continue
                    paths.add(path)
                untracked_skip = SKIP_DIRS - {".tmp"}
                for entry in untracked.stdout.split(b"\0"):
                    if not entry:
                        continue
                    rel = entry.decode("utf-8", errors="surrogateescape")
                    path = root / rel
                    if not path.is_file():
                        continue
                    if set(path.relative_to(root).parts) & untracked_skip:
                        continue
                    if path.suffix.lower() in SKIP_SUFFIXES:
                        continue
                    paths.add(path)
                for path in sorted(paths):
                    yield path
                return
        except OSError:
            pass
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        parts = set(path.parts)
        if parts & SKIP_DIRS:
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        yield path


def scan(root: Path = ROOT) -> list[tuple[str, int, str]]:
    hits: list[tuple[str, int, str]] = []
    for path in _iter_files(root):
        relative = path.relative_to(root).as_posix()
        if _allowed(relative):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if "pragma: allowlist secret" in line:
                continue
            for rule, pattern in RULES:
                if pattern.search(line):
                    hits.append((relative, number, rule))
                    break
    if not hits:
        return []
    # Only a handful of paths ever match, so asking git per path is cheap; a
    # local .env is not a leak because it can never be committed.
    ignored = {path for path, _, _ in hits if _ignored_by_git(root, path)}
    return [hit for hit in hits if hit[0] not in ignored]


def main() -> int:
    findings = scan()
    for relative, number, rule in findings:
        print(f"{relative}:{number}: {rule}")
    if findings:
        print(
            f"\n{len(findings)} 处疑似凭据。确认是虚构夹具就加 `# pragma: allowlist secret`，"
            "否则请移到环境变量或密钥服务。",
            file=sys.stderr,
        )
        return 1
    print("no secrets found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
