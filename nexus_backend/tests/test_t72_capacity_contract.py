"""Capacity seeders must accept the current real monthly close fixture."""

import ast
from inspect import signature
from pathlib import Path

import pytest


@pytest.mark.parametrize("tool", ["five_entity_mixed", "firm_operations"])
def test_monthly_capacity_seed_signature(tool):
    from test_monthly_delivery_postgres import package_case

    path = Path(__file__).resolve().parents[2] / "tools" / "capacity" / f"{tool}.py"
    calls = [
        node
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "package_case.__wrapped__"
    ]
    assert calls, f"{tool} must seed a real reviewed monthly package"
    for call in calls:
        signature(package_case.__wrapped__).bind(
            *call.args, **{kw.arg: kw.value for kw in call.keywords}
        )
