"""All fixtures are synthetic and scoped to a pytest temporary directory."""

import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from scripts import test_storage as storage

ROOT = Path(__file__).resolve().parents[2]
SEC = 10**9


def _db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE scratch(n)")
    finally:
        db.close()
    return path


def _job(tmp_path, family="offline-pytest", *, full=False, code=0, callback=None):
    runs = []

    def test(folder):
        runs.append(folder)
        _db(folder / "scratch" / "sample.db")
        _db(folder / "pytest" / "case" / "environment.sqlite3")
        _db(folder / "scratch" / "backups" / "source.db")
        _db(folder / "scratch" / "sample.backup.db")
        (folder / "results.xml").write_bytes(b"<testsuite/>")
        (folder / "scratch" / "custom.db").write_bytes(b"opaque")
        if callback:
            callback(folder)
        return code

    assert storage.run(tmp_path, family, full, test) == code
    folder = runs[0]
    assert (folder / "results.xml").read_bytes() == b"<testsuite/>"
    assert (folder / "scratch" / "sample.backup.db").exists()
    assert (folder / "scratch" / "backups" / "source.db").exists()
    assert (folder / "scratch" / "custom.db").read_bytes() == b"opaque"
    return folder


def test_success_preserves_unrelated_repositories_reports_and_unmarked_runs(tmp_path):
    private = _db(tmp_path / "data" / "accounting.db")
    old = _db(tmp_path / "tmp_test/offline-pytest" / ("1" * 32) / "scratch" / "sample.db")
    fr = _db(tmp_path / "tmp_test/FR01" / "environment.sqlite3")
    result = _job(tmp_path)
    assert all(file.is_file() for file in (private, old, fr))
    assert not (result / "scratch" / "sample.db").exists()
    assert not (result / "pytest/case/environment.sqlite3").exists()
    assert storage.sweep(tmp_path, apply=True) == 0


def test_keep_last_three_per_suite_and_failure_boundary(tmp_path, monkeypatch):
    clock = [10**18]
    monkeypatch.setattr(storage.time, "time_ns", lambda: clock[0])
    failed = _job(tmp_path, "local-ci", full=True, code=5)
    runs = []
    for _ in range(4):
        clock[0] += SEC
        runs.append(_job(tmp_path, "local-ci", full=True))
    _job(tmp_path, "opt-acceptance", full=True)
    assert [(d / "scratch/sample.db").exists() for d in runs] == [False, True, True, True]
    clock[0] = 10**18 + 7 * 86400 * SEC - 1
    assert storage.sweep(tmp_path, apply=True) == 0
    clock[0] += 1
    assert storage.sweep(tmp_path) == 2
    assert (failed / "scratch/sample.db").is_file()
    assert storage.sweep(tmp_path, apply=True) == 2
    assert not (failed / "scratch/sample.db").exists()
    assert (failed / "results.xml").exists()


def test_overlap_no_completion_record_until_callback_returns(tmp_path):
    def nested(folder):
        _job(tmp_path)
        assert not (folder / storage.RECORD).exists()
        assert (folder / "scratch/sample.db").exists()

    result = _job(tmp_path, callback=nested)
    assert not (result / "scratch/sample.db").exists()


def test_changed_failed_run_and_unfinished_maintenance_are_preserved(tmp_path, monkeypatch):
    now = storage.time.time_ns()
    changed = _job(tmp_path, code=1)
    busy = _job(tmp_path, code=1)
    (busy / ".test-db.cleaning").touch()
    _db(changed / "pytest/added.db")
    monkeypatch.setattr(storage.time, "time_ns", lambda: now + 8 * 86400 * SEC)
    assert storage.sweep(tmp_path, apply=True) == 0
    assert (changed / "scratch/sample.db").exists()
    assert (busy / "scratch/sample.db").exists()
    (busy / ".test-db.cleaning").unlink()
    assert storage.sweep(tmp_path, apply=True) == 2


def test_hardlink_outside_the_work_area_and_forged_record(tmp_path):
    other = _db(tmp_path / "outside.db")
    first = _job(tmp_path, callback=lambda folder: (folder / "scratch/link.db").hardlink_to(other))
    assert (first / "scratch/link.db").samefile(other)
    failed = _job(tmp_path, code=1)
    record = failed / storage.RECORD
    bad = json.loads(record.read_text())
    bad.update({"id": "../unrelated", "finished": 2})
    record.write_text(json.dumps(bad))
    assert storage.sweep(tmp_path, apply=True) == 0
    assert (failed / "scratch/sample.db").exists()


def test_empty_link_destination_refused(tmp_path, monkeypatch):
    elsewhere = tmp_path / "outside"
    elsewhere.mkdir()
    link = tmp_path / "tmp_test"
    try:
        link.symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        # Simulate the guard on Windows devices without symlink privileges.
        link.mkdir()
        original = storage._plain
        monkeypatch.setattr(storage, "_plain", lambda p, *a: p != link and original(p, *a))
    with pytest.raises(ValueError):
        _job(tmp_path)
    assert list(elsewhere.iterdir()) == []


def test_workflow_error_marks_failure_and_preserves_data(tmp_path):
    paths = []

    def stop(folder):
        paths.append(_db(folder / "pytest" / "failed.db"))
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        storage.run(tmp_path, "ak05-pg-runs", False, stop)
    assert paths[0].is_file()
    assert json.loads((paths[0].parents[1] / storage.RECORD).read_text())["status"] == "failed"


def test_in_use_environment_defers_the_whole_cleanup(tmp_path, monkeypatch):
    def busy(_):
        raise PermissionError("Database in use")

    with monkeypatch.context() as env:
        env.setattr(storage, "_check_idle", busy)
        folder = _job(tmp_path)
        assert (folder / "scratch/sample.db").exists()
        assert (folder / "pytest/case/environment.sqlite3").exists()
    assert storage.sweep(tmp_path, apply=True) == 2


def test_sqlite_idle_check_respects_windows_sharing(tmp_path):
    path = _db(tmp_path / "held.sqlite")
    if sys.platform == "win32":
        with path.open("rb"), pytest.raises(OSError):
            storage._check_idle(path)
    storage._check_idle(path)


def test_full_cli_uses_independent_scratch_and_preserves_reports(tmp_path, monkeypatch):
    from scripts import local_ci_check as ci

    monkeypatch.setattr(ci, "ROOT", tmp_path)
    monkeypatch.setattr(ci, "_snapshot", lambda: [{"source_sha256": "sample"}])
    for attr in ("_resolve_project_python", "_resolve_python311", "_resolve_bandit_python"):
        monkeypatch.setattr(ci, attr, lambda *_: "example")
    monkeypatch.setattr(ci, "build_steps", lambda **kw: [("fast", "unit", ["example"])])
    created = []

    def execute(command, *, cwd, env, check):
        created.append(_db(Path(env["TEMP"]) / "sample.sqlite"))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(ci.subprocess, "run", execute)
    for tier in ["fast", "full", "full", "full", "full"]:
        assert ci.main(["--tier", tier]) == 0
    assert len(set(created)) == 5
    assert [path.exists() for path in created] == [False, False, True, True, True]


def test_space_warning_is_advisory_and_uses_actual_disk(tmp_path, monkeypatch, capsys):
    free = [50 * 1024**3]
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda p: usage._replace(free=free[0]))
    _job(tmp_path)
    assert "below 50 GiB" not in capsys.readouterr().err
    free[0] -= 1
    _job(tmp_path)
    assert "below 50 GiB" in capsys.readouterr().err


def test_offline_runner_on_isolated_copy(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("test_storage.py", "test_accounting_offline.py"):
        shutil.copyfile(ROOT / "scripts" / name, scripts / name)
    (tmp_path / "case.py").write_text(
        "import sqlite3\ndef test_example(tmp_path):\n"
        "    db = sqlite3.connect(tmp_path / 'sample.db')\n"
        "    db.execute('create table sample(id)')\n    db.close()\n",
        encoding="utf-8",
    )
    for full in (False, True):
        args = ["--full-acceptance"] if full else []
        result = subprocess.run(
            [sys.executable, "-B", "scripts/test_accounting_offline.py", "case.py", "-q", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        folder = Path(result.stdout.split("Offline test artifacts: ", 1)[1].splitlines()[0])
        assert (folder / "results.xml").is_file()
        assert bool(list(folder.rglob("sample.db"))) is full


@pytest.mark.parametrize("exit_code", [None, 2])
def test_interrupted_job_is_never_sealed_for_later_collection(tmp_path, monkeypatch, exit_code):
    pending = []

    def interrupt(folder):
        pending.append(_db(folder / "pytest" / "active.db"))
        if exit_code is None:
            raise KeyboardInterrupt
        return exit_code

    if exit_code is None:
        with pytest.raises(KeyboardInterrupt):
            storage.run(tmp_path, "offline-pytest", False, interrupt)
    else:
        assert storage.run(tmp_path, "offline-pytest", False, interrupt) == exit_code
    assert not (pending[0].parents[1] / storage.RECORD).exists()
    now = storage.time.time_ns()
    monkeypatch.setattr(storage.time, "time_ns", lambda: now + 8 * 86400 * SEC)
    assert storage.sweep(tmp_path, apply=True) == 0
    assert pending[0].exists()


def test_unidentified_empty_file_cannot_authorize_sidecar_cleanup(tmp_path):
    def other_files(folder):
        (folder / "scratch" / "unidentified.db").touch()
        (folder / "scratch" / "unidentified.db-wal").write_bytes(b"not a sqlite log")

    complete = _job(tmp_path, callback=other_files)
    assert (complete / "scratch" / "unidentified.db").exists()
    assert (complete / "scratch" / "unidentified.db-wal").read_bytes() == b"not a sqlite log"
