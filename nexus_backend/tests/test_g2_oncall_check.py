"""G2 on-call/SLA threshold evaluation and local-target guard (no database needed)."""

import pytest

from scripts.g2_oncall_check import DEFAULT_THRESHOLDS, evaluate, validate_local_url


def clean():
    return {
        "restore_hold_rows": 0,
        "lock_waiters": 0,
        "idle_in_transaction": 0,
        "connection_ratio": 0.25,
        "oldest_queue_age_seconds": 0,
        "source_rejections": 0,
        "notification_unknown": 0,
        "unresolved_critical_alerts": 0,
    }


def test_clean_observations_are_ok_without_automatic_action():
    report = evaluate(clean())
    assert report["schema"] == "g2-oncall-v1"
    assert report["status"] == "ok"
    assert report["breaches"] == []
    assert report["automatic_action"] is False
    assert report["thresholds"] == DEFAULT_THRESHOLDS


def test_restore_hold_and_sla_breaches_are_flagged():
    observed = clean() | {
        "restore_hold_rows": 1,
        "oldest_queue_age_seconds": 901,
        "source_rejections": 2,
        "notification_unknown": 1,
    }
    report = evaluate(observed)
    codes = {item["code"] for item in report["breaches"]}
    assert report["status"] == "alert"
    assert codes == {
        "restore_hold_rows",
        "oldest_queue_age_seconds",
        "source_rejections",
        "notification_unknown",
    }
    assert all(item["severity"] == "critical" for item in report["breaches"])
    assert report["automatic_action"] is False


def test_threshold_boundaries_are_inclusive_ok_and_strictly_greater_alerts():
    observed = clean() | {
        "connection_ratio": 0.8,
        "oldest_queue_age_seconds": 900,
        "lock_waiters": 1,
        "idle_in_transaction": 1,
        "unresolved_critical_alerts": 1,
    }
    report = evaluate(observed)
    codes = {item["code"] for item in report["breaches"]}
    assert "connection_ratio" not in codes
    assert "oldest_queue_age_seconds" not in codes
    assert codes == {"lock_waiters", "idle_in_transaction", "unresolved_critical_alerts"}


def test_threshold_overrides_are_validated():
    report = evaluate(clean() | {"oldest_queue_age_seconds": 61}, {"oldest_queue_age_seconds": 60})
    assert report["status"] == "alert"
    assert report["thresholds"]["oldest_queue_age_seconds"] == 60
    with pytest.raises(ValueError, match="未知阈值"):
        evaluate(clean(), {"no_such_signal": 0})
    with pytest.raises(ValueError, match="非负数值"):
        evaluate(clean(), {"lock_waiters": -1})
    with pytest.raises(ValueError, match="非负数值"):
        evaluate(clean(), {"lock_waiters": True})
    with pytest.raises(ValueError, match="不能大于 1"):
        evaluate(clean(), {"connection_ratio": 1.1})
    with pytest.raises(ValueError, match="观测值必须是数值"):
        evaluate(clean() | {"lock_waiters": "1"})


def test_non_numeric_observations_rejected():
    with pytest.raises(ValueError, match="观测值必须是数值"):
        evaluate(clean() | {"restore_hold_rows": None})


def test_only_explicit_local_isolated_urls_are_accepted():
    good = "postgresql://admin:local@127.0.0.1:25631/ak01_local_ak05_ci_pg16_demo"
    assert validate_local_url(good) == good
    for bad in (
        "postgresql://admin:local@127.0.0.1:5432/ak01_local_ak05_ci_pg16_demo",
        "postgresql://admin:local@db.example.com:25631/ak01_local_ak05_ci_pg16_demo",
        "postgresql://admin:local@127.0.0.1:25631/prod",
        "sqlite:///tmp/accounting.db",
        "postgresql://admin:local@127.0.0.1:25631/ak01_local_ak05_demo?host=x",
    ):
        with pytest.raises(ValueError):
            validate_local_url(bad)
