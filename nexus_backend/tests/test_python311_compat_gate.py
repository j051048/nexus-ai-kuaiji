from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]


def _load_gate() -> ModuleType:
    path = ROOT / "scripts" / "check_python311_compat.py"
    spec = importlib.util.spec_from_file_location("check_python311_compat_gate", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_application_has_no_static_class_scope_shadowed_generic_annotations() -> None:
    gate = _load_gate()
    assert gate.scan_tree(ROOT) == []


def test_static_scan_detects_class_scope_shadowed_generic(tmp_path: Path) -> None:
    gate = _load_gate()
    path = tmp_path / "broken.py"
    path.write_text(
        "class Broken:\n"
        "    def list(self):\n"
        "        return []\n"
        "\n"
        "    def values(self) -> list[str]:\n"
        "        return []\n",
        encoding="utf-8",
    )
    findings = gate.scan_file(path, tmp_path)
    assert len(findings) == 1
    assert "class Broken" in findings[0]
    assert "list" in findings[0]


def test_future_annotations_avoids_eager_shadowing_finding(tmp_path: Path) -> None:
    gate = _load_gate()
    path = tmp_path / "guarded.py"
    path.write_text(
        "from __future__ import annotations\n"
        "\n"
        "class Guarded:\n"
        "    def list(self):\n"
        "        return []\n"
        "\n"
        "    def values(self) -> list[str]:\n"
        "        return []\n",
        encoding="utf-8",
    )
    assert gate.scan_file(path, tmp_path) == []


def test_static_scan_ignores_hidden_and_cache_directories(tmp_path: Path) -> None:
    gate = _load_gate()
    app_dir = tmp_path / "nexus_backend" / "app"
    app_dir.mkdir(parents=True)
    (app_dir / "ok.py").write_text("value: int = 1\n", encoding="utf-8")
    for dirname in (".venv", ".vercel", "__pycache__"):
        broken_dir = app_dir / dirname
        broken_dir.mkdir()
        (broken_dir / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    assert gate.scan_tree(tmp_path) == []


def test_module_enumeration_skips_hidden_and_cache_directories(tmp_path: Path) -> None:
    gate = _load_gate()
    base = tmp_path / "services" / "api_gateway"
    base.mkdir(parents=True)
    (base / "main.py").write_text("", encoding="utf-8")
    package = base / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    for dirname in (".venv", ".vercel", "__pycache__"):
        ignored = base / dirname
        ignored.mkdir()
        (ignored / "mod.py").write_text("", encoding="utf-8")
    assert gate._module_names(base, "services.api_gateway") == [
        "services.api_gateway.main",
        "services.api_gateway.pkg",
    ]
