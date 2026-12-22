"""A fast run may cover unstaged work, but must not certify a different index."""

import subprocess

import pytest

from scripts import local_ci_check as ci


@pytest.fixture
def project(tmp_path, monkeypatch):
    def git(*args):
        subprocess.run(["git", "-c", "core.autocrlf=false", *args], check=True, cwd=tmp_path)

    git("init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/start.ts").write_bytes(b"export {}\n")
    (tmp_path / ".gitignore").write_bytes(b"tmp_test/\n")
    git("add", ".")
    git("-c", "user.name=Trial", "-c", "user.email=trial@example.test", "commit", "-qm", "fixture")
    monkeypatch.setattr(ci, "ROOT", tmp_path)
    for name in ("_resolve_project_python", "_resolve_python311", "_resolve_bandit_python"):
        monkeypatch.setattr(ci, name, lambda *_: "test")
    monkeypatch.setattr(
        ci, "build_steps", lambda **k: [("fast", "sample", [ci.sys.executable, "-c", "pass"])]
    )
    return git


def test_new_public_artifact_is_not_ignored(project, tmp_path, capsys):
    (tmp_path / "src/account-private.json").write_bytes(b"{}")
    assert ci.main(["--tier", "fast"]) != 0
    assert "account-private" not in str(capsys.readouterr())


def test_staged_content_different_from_tested_files(project, tmp_path):
    path = tmp_path / "src/start.ts"
    path.write_bytes(b"new")
    project("add", "src/start.ts")
    path.write_bytes(b"export {}\n")
    assert ci.main(["--tier", "fast"]) != 0
    path.write_bytes(b"new")
    assert ci.main(["--tier", "fast"]) == 0
    (tmp_path / "src/extra.ts").write_bytes(b"extra")
    assert ci.main(["--tier", "fast"]) != 0


def test_fast_detects_source_drift_during_run(project, tmp_path, monkeypatch):
    (tmp_path / "tmp_test").mkdir()
    (tmp_path / "tmp_test/fake-private.json").write_bytes(b"{}")
    (tmp_path / "src/same.ts").write_bytes(b"x")
    assert ci.main(["--tier", "fast"]) == 0
    monkeypatch.setattr(
        ci,
        "build_steps",
        lambda **k: [
            ("fast", "edit", [ci.sys.executable, "-c", "open('src/same.ts','w').write('y')"])
        ],
    )
    assert ci.main(["--tier", "fast"]) != 0
