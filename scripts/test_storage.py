"""Local test database retention. Only private, sealed test runs are eligible."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time
from uuid import uuid4

FAMILIES = ("offline-pytest", "ak05-pg-runs", "local-ci", "opt-acceptance")
LIMIT = 50 * 1024**3
WEEK = 7 * 86400
KEEP = 3
SCHEMA = "nexus-accounting-test-db-v1"
RECORD = ".test-db.json"
DONE = ".test-db.reclaimed"
PROTECTED = re.compile(
    r"backup|restore|snapshot|archive|report|evidence|artifact|production|"
    r"(?:^|[._/-])(?:bak|prod|dump|live|backups?)(?:$|[._/-])",
    re.I,
)


def _warn(message: str) -> None:
    prefix = "::warning::" if os.getenv("GITHUB_ACTIONS") == "true" else "WARNING: "
    print(prefix + message, file=sys.stderr, flush=True)


def check_space(root: Path) -> None:
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        _warn("Cannot measure accounting test disk space.")
        return
    if free < LIMIT:
        _warn(f"Accounting test disk low: {free / 1024**3:.2f} GiB free, below 50 GiB.")


def _plain(path: Path, directory: bool = True) -> bool:
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    if directory:
        return stat.S_ISDIR(info.st_mode) and path.resolve(strict=True) == path
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _base(root: Path, family: str, create: bool) -> Path | None:
    if family not in FAMILIES:
        raise ValueError("Unsupported test family")
    path = root.resolve(strict=True)
    for part in ("tmp_test", family):
        path /= part
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        elif not path.exists():
            return None
        if not _plain(path):
            raise ValueError("Refusing redirected test directory")
    return path


def _identity(path: Path) -> tuple[int, ...]:
    s = path.lstat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)


def _check_idle(path: Path) -> None:
    # In particular, don't remove a detached WAL while the main DB is open.
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.restype = wintypes.HANDLE
        handle = create(ctypes.c_wchar_p(str(path)), 0x80000000, 0, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _database_files(folder: Path) -> tuple[str, list[tuple[Path, tuple[int, ...]]]]:
    """No paths supplied by the manifest. Identify only the original SQLite file sets."""
    if not _plain(folder):
        raise ValueError("Unexpected test directory")
    selected = []
    fingerprint = sha256()
    stack = [folder / name for name in ("pytest", "scratch") if (folder / name).exists()]
    while stack:
        directory = stack.pop()
        if not _plain(directory):
            raise ValueError("Redirected test data")
        for file in sorted(directory.iterdir()):
            if PROTECTED.search(file.name):
                continue
            if file.is_dir():
                # Pytest creates *current symlinks. Never follow or delete such aliases.
                if _plain(file):
                    stack.append(file)
                continue
            if file.suffix.lower() not in {".db", ".sqlite", ".sqlite3"} or not _plain(file, False):
                continue
            with file.open("rb") as stream:
                if stream.read(16) != b"SQLite format 3\x00":
                    continue
            group = [file.with_name(file.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
            group = [path for path in group if os.path.lexists(path)] + [file]
            if any(not _plain(path, False) for path in group):
                raise ValueError("Unexpected SQLite link")
            for path in group:
                identity = _identity(path)
                key = (str(path.relative_to(folder)), *identity)
                fingerprint.update(json.dumps(key).encode())
                selected.append((path, identity))
    return fingerprint.hexdigest(), selected


def _load(folder: Path) -> dict | None:
    path = folder / RECORD
    if not re.fullmatch("[a-f0-9]{32}", folder.name) or not _plain(folder):
        return None
    if not path.exists() or not _plain(path, False) or path.stat().st_size > 2048:
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(record, dict)
        or record.get("schema") != SCHEMA
        or record.get("id") != folder.name
        or record.get("family") != folder.parent.name
        or record.get("status") not in ("passed", "failed")
        or type(record.get("full")) is not bool
        or type(record.get("finished")) is not int
        or record["finished"] <= 0
        or not re.fullmatch("[0-9a-f]{64}", str(record.get("inventory")))
    ):
        return None
    return record


def _collect(folder: Path, record: dict, apply: bool) -> int:
    # Concurrent sweeps can claim a completed environment only once. A leftover
    # claim after an interruption requires manual review; never steal an active lock.
    claim = folder / ".test-db.cleaning"
    if not _plain(folder) or os.path.lexists(claim):
        return 0
    if apply:
        claim.touch(mode=0o600, exist_ok=False)
    try:
        if _load(folder) != record or os.path.lexists(folder / DONE):
            return 0
        digest, files = _database_files(folder)
        if digest != record["inventory"]:
            _warn(f"Changed test data preserved: {folder.name}")
            return 0
        if apply:
            for file, _ in files:
                _check_idle(file)
            for file, identity in files:
                if (
                    file.resolve(strict=True) != file
                    or not _plain(file, False)
                    or identity != _identity(file)
                ):
                    raise ValueError("Database path changed")
                file.unlink()
            (folder / DONE).touch(mode=0o600, exist_ok=False)
        return len(files)
    finally:
        if apply:
            claim.unlink()


def sweep(root: Path, *, apply: bool = False) -> int:
    """Only sealed environments are considered. Failed runs age from completion."""
    total = 0
    now = time.time_ns()
    for family in FAMILIES:
        try:
            base = _base(root, family, False)
            if base is None:
                continue
            folders = list(base.iterdir())
        except (OSError, ValueError):
            _warn(f"Unsafe or inaccessible test area preserved: {family}")
            continue
        completed = []
        for folder in folders:
            try:
                if not _plain(folder) or os.path.lexists(folder / DONE):
                    continue
                record = _load(folder)
                if record and record["finished"] <= now:
                    completed.append((record["finished"], folder, record))
            except (OSError, ValueError):
                _warn(f"Invalid test record preserved: {family}")
        full = 0
        for finished, folder, record in sorted(completed, reverse=True):
            if record["status"] == "failed":
                if now - finished < WEEK * 10**9:
                    continue
            elif record["full"]:
                full += 1
                if full <= KEEP:
                    continue
            try:
                total += _collect(folder, record, apply)
            except (OSError, ValueError):
                _warn(f"Test environment busy or changed: {folder.name}")
    return total


def run(root: Path, family: str, full: bool, job: Callable[[Path], int]) -> int:
    """A running/interrupted job has no completion record and cannot be swept."""
    check_space(root)
    base = _base(root, family, True)
    if base is None:
        raise ValueError("Missing test area")
    folder = base / uuid4().hex
    folder.mkdir(mode=0o700)
    (folder / "scratch").mkdir(mode=0o700)
    try:
        try:
            result = int(job(folder))
        except Exception:
            _seal(root, folder, family, full, False)
            raise
        # An interrupted pytest process may report exit code 2 instead of
        # propagating KeyboardInterrupt. Never publish either as a finished run.
        if result != 2:
            _seal(root, folder, family, full, result == 0)
        return result
    finally:
        check_space(root)


def _seal(root: Path, folder: Path, family: str, full: bool, passed: bool) -> None:
    try:
        digest, _ = _database_files(folder)
        record = {
            "schema": SCHEMA,
            "id": folder.name,
            "family": family,
            "full": full,
            "status": "passed" if passed else "failed",
            "finished": time.time_ns(),
            "inventory": digest,
        }
        tmp = folder / ".test-db.pending"
        with tmp.open("x", encoding="utf-8") as out:
            json.dump(record, out)
        tmp.replace(folder / RECORD)
        removed = sweep(root, apply=True)
        if removed:
            print(f"Retired {removed} temporary accounting database files.", file=sys.stderr)
    except (OSError, ValueError):
        _warn(f"Test database cleanup deferred: {folder.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Remove eligible test SQLite files")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    check_space(repo)
    removed = sweep(repo, apply=args.apply)
    print(f"{'Removed' if args.apply else 'Eligible'} test database files: {removed}")
