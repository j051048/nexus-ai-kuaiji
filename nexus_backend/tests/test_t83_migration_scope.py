"""Migration status must flag both an old installed checksum and an unknown version."""

from scripts.migrate_accounting import classify_migrations


def test_strict_preflight_checks_both_sides():
    actual = {377: "older", 392: "ok", 401: "remote"}
    assert classify_migrations(actual, [(377, "new"), (392, "ok"), (393, "next")]) == [
        (377, "校验不符"),
        (392, "已应用"),
        (393, "缺失"),
        (401, "未知版本"),
    ]
    assert actual == {377: "older", 392: "ok", 401: "remote"}
