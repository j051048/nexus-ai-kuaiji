import pytest
from scripts.kernel_capacity import decision, properties


def cases():
    return [
        dict(
            width=w,
            runs=100 if w else 0,
            legacy=50,
            mixed=50 if w else 0,
            legacy_by_kind_ms={"ocr": 103, "proposal": 101, "chat": 99},
            legacy_ms=110 if w else 100,
            mixed_ms=90,
            quiet_ms=81,
            p95_ms=80 if w == 2 else 100,
        )
        for w in range(3)
    ]


def test_gate_boundary_does_not_sign_off():
    rows = cases()
    r = decision(rows, 16)
    assert all(r["performance_gates"].values()) and not r["parallel_release"]
    rows[2].update(legacy_ms=110.001, p95_ms=80.001)
    assert decision(rows, 16)["performance_gates"] == dict(
        serial_legacy=True, parallel_legacy=False, speed=False
    )


def test_incomplete_or_skipped_is_not_a_pass(tmp_path):
    rows = cases()
    rows[1]["runs"] = 99
    with pytest.raises(ValueError):
        decision(rows, 16)
    with pytest.raises(ValueError):
        decision(cases(), 600)
    path = tmp_path / "skipped.xml"
    path.write_text(
        '<testsuites><testsuite><testcase name="a"><skipped/></testcase></testsuite></testsuites>',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        properties(path, {"a"})
