"""Check Python 3.11 annotation compatibility for the application.

Python 3.11 evaluates annotations eagerly. If a class defines a member named
like a built-in generic (for example a method named ``list``) and a later
annotation in the same class uses ``list[...]``, class creation raises
``TypeError: 'function' object is not subscriptable``. Python 3.14 defers
annotation evaluation, so local 3.14 test runs do not expose this failure.

The script performs two checks:

* Static: scan class-scope annotations of modules without
  ``from __future__ import annotations`` for shadowed built-in generics.
* Import: import every application module; on Python 3.11 this also evaluates
  annotations, covering cases that are not syntactically obvious.

Exit codes: 0 pass, 1 findings, 2 interpreter/configuration problem.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_TARGETS = (
    ("nexus_backend/app", "app"),
    ("services/api_gateway", "services.api_gateway"),
)
SHADOWABLE_BUILTINS = frozenset({"list", "dict", "set", "tuple", "type", "frozenset"})
NON_APPLICATION_DIRS = frozenset({"__pycache__", "node_modules"})


def _is_non_application_path(path: Path) -> bool:
    return any(part.startswith(".") or part in NON_APPLICATION_DIRS for part in path.parts)


def _is_future_annotations(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            return any(alias.name == "annotations" for alias in node.names)
    return False


def _target_names(target: ast.AST) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for element in target.elts:
            names |= _target_names(element)
        return names
    return set()


def _defined_names(body: list[ast.stmt]) -> set[str]:
    names: set[str] = set()
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.AnnAssign):
            names |= _target_names(node.target)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names |= _target_names(target)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def _signature_annotations(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    annotations: list[ast.AST] = []
    args = node.args
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        if arg.annotation is not None:
            annotations.append(arg.annotation)
    if args.vararg is not None and args.vararg.annotation is not None:
        annotations.append(args.vararg.annotation)
    if args.kwarg is not None and args.kwarg.annotation is not None:
        annotations.append(args.kwarg.annotation)
    if node.returns is not None:
        annotations.append(node.returns)
    return annotations


def _display(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return path.as_posix()


def scan_file(path: Path, root: Path | None = None) -> list[str]:
    """Return class-scope shadowed-generic annotation findings for one file."""
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, UnicodeError) as exc:
        return [f"{_display(path, root)}: unable to parse: {exc}"]
    if _is_future_annotations(tree):
        return []
    findings: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        shadowed = _defined_names(node.body) & SHADOWABLE_BUILTINS
        if not shadowed:
            continue
        annotations: list[ast.AST] = []
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                annotations.extend(_signature_annotations(stmt))
            elif isinstance(stmt, ast.AnnAssign):
                annotations.append(stmt.annotation)
        for annotation in annotations:
            for child in ast.walk(annotation):
                if isinstance(child, ast.Name) and child.id in shadowed:
                    findings.append(
                        f"{_display(path, root)}:{child.lineno} class {node.name} "
                        f"shadows built-in {child.id!r} before annotation use"
                    )
    return findings


def scan_tree(root: Path) -> list[str]:
    findings: list[str] = []
    for relative, _package in SCAN_TARGETS:
        base = root / relative
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if _is_non_application_path(path.relative_to(base)):
                continue
            findings.extend(scan_file(path, root))
    return findings


def _module_names(base: Path, package: str) -> list[str]:
    names: list[str] = []
    for path in sorted(base.rglob("*.py")):
        relative = path.relative_to(base)
        if _is_non_application_path(relative):
            continue
        parts = list(relative.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        names.append(".".join([package, *parts]) if parts else package)
    return names


def import_application(root: Path) -> tuple[int, list[str]]:
    """Import every application module and return count and formatted failures."""
    for entry in (str(root / "nexus_backend"), str(root)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    imported = 0
    failures: list[str] = []
    for relative, package in SCAN_TARGETS:
        base = root / relative
        if not base.exists():
            continue
        for module in _module_names(base, package):
            imported += 1
            try:
                importlib.import_module(module)
            except Exception:  # noqa: BLE001 - collect every import failure for the report
                failures.append(f"{module}:\n{traceback.format_exc(limit=3)}")
    return imported, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--require-python311",
        action="store_true",
        help="fail unless the current interpreter is CPython 3.11",
    )
    parser.add_argument(
        "--static-only",
        action="store_true",
        help="run only the static scan and skip module imports",
    )
    args = parser.parse_args(argv)
    if args.require_python311 and sys.version_info[:2] != (3, 11):
        print(
            f"Python 3.11 is required for the authoritative compatibility gate; "
            f"current interpreter is {sys.version_info.major}.{sys.version_info.minor}.",
            file=sys.stderr,
        )
        return 2
    root = args.root.resolve()
    static_findings = scan_tree(root)
    if static_findings:
        print("Python 3.11 static annotation compatibility findings:")
        for finding in static_findings:
            print(f"  - {finding}")
    else:
        print("Python 3.11 static annotation scan: OK")
    import_failures: list[str] = []
    if not args.static_only:
        imported, import_failures = import_application(root)
        if import_failures:
            print(f"Application import sweep failed ({len(import_failures)} module(s)):")
            for failure in import_failures:
                print(f"  - {failure}")
        else:
            print(
                f"Application import sweep: {imported} module(s) OK "
                f"(Python {sys.version_info.major}.{sys.version_info.minor})"
            )
        if sys.version_info >= (3, 14):
            print(
                "Note: Python 3.14 defers annotation evaluation; run this gate under "
                "Python 3.11 for eager annotation checks."
            )
    return 1 if static_findings or import_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
