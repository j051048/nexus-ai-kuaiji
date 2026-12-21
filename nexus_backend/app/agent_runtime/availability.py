"""Short-lived capability signals, independent of a particular operator or run."""

from ..accounting.service import fingerprint

PULSE_MS = 10000
SIGNAL_TTL_MS = 60000
QUEUE_LIMIT_MS = 300000


def scope_key(book, goal):
    return fingerprint(["kernel-consumer-v1", book, goal])


def publish(conn, keys, now):
    # Upsert once per scope per pulse, never per user or per task.
    for key in keys:
        conn.execute(
            "INSERT INTO kernel_consumer_signals(scope_key,at_ms) VALUES(?,?) "
            "ON CONFLICT(scope_key) DO UPDATE SET at_ms=excluded.at_ms "
            "WHERE kernel_consumer_signals.at_ms < excluded.at_ms",
            (key, now),
        )


def ready(db, conn, book, goal, now):
    sql = (
        "SELECT accounting.kernel_last_signal(?)"
        if db.is_postgres
        else "SELECT at_ms FROM kernel_consumer_signals WHERE scope_key=?"
    )
    row = conn.execute(sql, (scope_key(book, goal),)).fetchone()
    return bool(row and row[0] is not None and -PULSE_MS <= now - row[0] < SIGNAL_TTL_MS)


def queue_expired(row, now):
    return (
        row["state"] in {"queued", "verifying", "running"}
        and row["lease_until"] <= now
        and now - max(row["updated_ms"], row["heartbeat"]) >= QUEUE_LIMIT_MS
    )
