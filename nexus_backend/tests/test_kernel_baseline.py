"""The public engineering set is frozen separately from any future business blind set."""

from collections import Counter
from pathlib import Path

import pytest

from evals.kernel_v1 import CONTROLS, STRATA, fixtures, manifest


def test_frozen_engineering_matrix():
    meta = manifest()
    assert meta["sha256"] == "1bbdd34f42fa3f156e2d555b68736ca1df26999960b83e9cec4579d639fb3ecc"
    assert meta["counts"] == {"dev": 90, "validation": 90, "control": 40}
    assert not meta["blind"] and not meta["pilot_approved"]
    assert meta["limits"]["real_cost_cents"] == 0
    rows = list(fixtures())
    assert len({row["id"] for row in rows}) == len(rows) == 220
    for key in ("company", "book", "source"):
        assert len({r[key] for r in rows if r["scenario"] != "control"}) == 180
    for scenario in ("delivery", "settlement", "tplus"):
        for split in ("dev", "validation"):
            subset = [r for r in rows if r["scenario"] == scenario and r["split"] == split]
            assert Counter(r["group"] for r in subset) == STRATA
            assert all(r["expected"] for r in subset)
    assert Counter(r["group"] for r in rows if r["split"] == "control") == dict.fromkeys(
        CONTROLS, 8
    )


def test_junit_rejects_incomplete_skipped_or_duplicate_suite(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from scripts.kernel_baseline import test_results

    path = tmp_path / "report.xml"
    case = '<testcase classname="test_assistant_routing" name="one"/>'
    path.write_text(f"<testsuite>{case}</testsuite>")
    checks = test_results(path)
    assert not checks["assistant_routing"]["ok"]
    assert not checks["business_investigations"]["ok"]
    path.write_text(f"<testsuite>{case}{case}</testsuite>")
    with pytest.raises(ValueError):
        test_results(path)
    path.write_text(
        '<testsuite><testcase classname="test_assistant_routing" name="two"><skipped/></testcase></testsuite>'
    )
    assert test_results(path)["assistant_routing"]["skipped"] == ["two"]
