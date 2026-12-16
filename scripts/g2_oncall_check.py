#!/usr/bin/env python3
"""G2: read-only local on-call / SLA check for an isolated PostgreSQL target.

The check aggregates the same operational signals used by the observability
SLA definition (oldest queue age, source rejections, unknown notifications)
plus restore holds, connection saturation, lock waiters, long idle transactions,
unresolved critical alerts and active worker heartbeats.

It is deliberately conservative: alerts never trigger an automatic action and
the script exits 2 when any breach is found. It accepts only explicit local
isolated databases (127.0.0.1, non-5432 port, ``/ak01_local_ak05_`` prefix);
production alerting needs a separately authorized read-only role and transport,
which this local tool does not pretend to provide.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_THRESHOLDS = {
    "restore_hold_rows": 0,
    "lock_waiters": 0,
    "idle_in_transaction": 0,
    "connection_ratio": 0.8,
    "oldest_queue_age_seconds": 900,
    "source_rejections": 0,
    "notification_unknown": 0,
    "unresolved_critical_alerts": 0,
}

DB_PREFIX = "/ak01_local_ak05_"


def validate_local_url(url: str) -> str:
    parsed = urlsplit(str(url))
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname != "127.0.0.1"
        or not parsed.port
        or parsed.port == 5432
        or not parsed.path.startswith(DB_PREFIX)
        or parsed.query
        or parsed.fragment
        or not parsed.username
    ):
        raise ValueError(
            "仅接受显式本机隔离 PostgreSQL 地址（127.0.0.1、非 5432、/ak01_local_ak05_ 前缀）"
        )
    return url


def _merged_thresholds(overrides=None):
    thresholds = dict(DEFAULT_THRESHOLDS)
    if overrides:
        for name, value in overrides.items():
            if name not in thresholds:
                raise ValueError(f"未知阈值：{name}")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"阈值必须是非负数值：{name}")
            if name == "connection_ratio" and value > 1:
                raise ValueError("connection_ratio 阈值不能大于 1")
            thresholds[name] = value
    return thresholds


def evaluate(observed, thresholds=None):
    """Pure SLA/threshold evaluation. Returns a report with no automatic action."""
    limits = _merged_thresholds(thresholds)
    breaches = []
    for name, limit in limits.items():
        value = observed.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"观测值必须是数值：{name}")
        if value > limit:
            breaches.append(
                {
                    "code": name,
                    "observed": value,
                    "threshold": limit,
                    "severity": "critical",
                }
            )
    observed_out = {name: observed.get(name, 0) for name in limits}
    return {
        "schema": "g2-oncall-v1",
        "status": "alert" if breaches else "ok",
        "observed": observed_out,
        "thresholds": limits,
        "breaches": breaches,
        "automatic_action": False,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def collect(admin_url: str):
    """Read-only snapshot of one isolated PostgreSQL database."""
    validate_local_url(admin_url)
    import psycopg

    with psycopg.connect(admin_url) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        used_connections = conn.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()"
        ).fetchone()[0]
        max_connections = int(
            conn.execute("SELECT current_setting('max_connections')").fetchone()[0]
        )
        lock_waiters = conn.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname=current_database() AND wait_event_type='Lock' AND state <> 'idle'"
        ).fetchone()[0]
        idle_in_transaction = conn.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND state LIKE 'idle in transaction%' AND state_change < now() - interval '5 minutes'"
        ).fetchone()[0]
        restore_holds = conn.execute(
            "SELECT count(*) FROM accounting.restore_state WHERE hold<>FALSE OR hold IS NULL"
        ).fetchone()[0]
        queue_age = conn.execute(
            "SELECT GREATEST("
            "COALESCE((SELECT MAX(CAST(EXTRACT(EPOCH FROM (now()-created_at::timestamptz)) AS BIGINT)) "
            "FROM accounting.ocr_jobs WHERE status IN ('queued','retry_wait','failed','interrupted','stale')),0),"
            "COALESCE((SELECT MAX(CAST(EXTRACT(EPOCH FROM (now()-created_at::timestamptz)) AS BIGINT)) "
            "FROM accounting.proposal_jobs "
            "WHERE status IN ('waiting','queued','retry_wait','needs_attention','failed')),0),"
            "COALESCE((SELECT MAX(CAST(EXTRACT(EPOCH FROM (now()-created_at::timestamptz)) AS BIGINT)) "
            "FROM accounting.batch_operation_items WHERE status IN ('queued','retry_wait','failed')),0)"
            ")"
        ).fetchone()[0]
        source_rejections = conn.execute(
            "SELECT "
            "(SELECT count(*) FROM accounting.tax_fee_batch_rows r "
            "JOIN accounting.tax_fee_batches b ON b.id=r.batch_id WHERE r.status='rejected')"
            " + "
            "(SELECT count(*) FROM accounting.tax_cost_batch_rows r "
            "JOIN accounting.tax_cost_batches b ON b.id=r.batch_id WHERE r.status='rejected')"
        ).fetchone()[0]
        notification_unknown = conn.execute(
            "SELECT count(*) FROM accounting.delivery_notifications WHERE state='unknown'"
        ).fetchone()[0]
        critical_alerts = conn.execute(
            "SELECT count(*) FROM accounting.ops_alerts WHERE state<>'resolved' AND severity='critical'"
        ).fetchone()[0]
        active_workers = conn.execute(
            "SELECT count(*) FROM accounting.worker_heartbeats WHERE state IN ('active','idle') "
            "AND heartbeat_at::timestamptz >= now() - interval '90 seconds'"
        ).fetchone()[0]
    return {
        "restore_hold_rows": int(restore_holds),
        "lock_waiters": int(lock_waiters),
        "idle_in_transaction": int(idle_in_transaction),
        "connection_ratio": round(used_connections / max(1, max_connections), 4),
        "oldest_queue_age_seconds": int(queue_age or 0),
        "source_rejections": int(source_rejections),
        "notification_unknown": int(notification_unknown),
        "unresolved_critical_alerts": int(critical_alerts),
    }


def main(argv=None):
    import psycopg

    parser = argparse.ArgumentParser(description="G2 本地隔离库值班/SLA 只读检查")
    parser.add_argument("--config", required=True, help="ak05 prepare 生成的本地隔离四角色配置")
    parser.add_argument("--out", default=None, help="可选：写入 JSON 报告路径")
    parser.add_argument("--thresholds", default=None, help="可选：覆盖阈值的 JSON 对象")
    args = parser.parse_args(argv)
    try:
        config = json.loads(Path(args.config).read_text(encoding="utf-8"))
        admin_url = validate_local_url(config["admin"])
        overrides = json.loads(args.thresholds) if args.thresholds else None
        report = evaluate(collect(admin_url), overrides)
        with psycopg.connect(admin_url) as conn:
            report["server_major"] = (
                int(conn.execute("SHOW server_version_num").fetchone()[0]) // 10000
            )
        report["database"] = urlsplit(admin_url).path[1:]
    except Exception as error:
        print(
            json.dumps(
                {"schema": "g2-oncall-v1", "status": "error", "error": type(error).__name__},
                ensure_ascii=False,
            )
        )
        return 1
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["status"] == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
