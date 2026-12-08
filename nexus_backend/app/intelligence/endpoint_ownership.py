"""R04 ownership rules for trusted AI endpoints.

A legacy endpoint row is only attached to a firm when there is one
unambiguous manager membership for its creator.  An explicit declaration is
the only way an endpoint becomes platform-shared; a NULL ``firm_id`` is never
treated as proof of sharing.  Rows whose owner cannot be proven stay
``pending``: hidden from every firm and unusable for new egress.
"""

from __future__ import annotations

from datetime import datetime, timezone

OWNERSHIPS = ("firm", "shared", "pending")
SHARED_DECLARATION_SCHEMA = "ai-endpoint-shared-declaration-v1"
INVENTORY_SCHEMA = "ai-endpoint-ownership-inventory-v1"
PENDING_BLOCK_MESSAGE = "可信端点归属待确认，已阻断外发；请平台管理员完成盘点并显式登记共享后再启用"


def visible_sql(alias: str = "e") -> str:
    """SQL predicate for rows a firm manager may read or select for policy.

    Two ``?`` bind values are required: the acting firm id appears once for the
    original owner and once for the first-come alias created by migration 241.
    """
    return (
        f"({alias}.ownership='shared' "
        f"OR ({alias}.ownership='firm' AND {alias}.firm_id=?) "
        f"OR EXISTS (SELECT 1 FROM ai_endpoint_firm_aliases a "
        f"WHERE a.endpoint_id={alias}.id AND a.firm_id=?))"
    )


def _valid_protocol(protocol: str) -> bool:
    return protocol in {"http", "https"}


def _validate_declaration(protocol, host, port, path_prefix, reason, declared_by):
    if not _valid_protocol(protocol):
        raise ValueError("声明协议必须是 http 或 https")
    if not host or len(host) > 253:
        raise ValueError("声明主机名无效")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("声明端口无效")
    if path_prefix and (not path_prefix.startswith("/") or len(path_prefix) > 200):
        raise ValueError("声明路径前缀无效")
    reason = (reason or "").strip()
    if not 3 <= len(reason) <= 1000:
        raise ValueError("共享声明原因须为 3-1000 个字符")
    declared_by = (declared_by or "").strip()
    if not declared_by:
        raise ValueError("共享声明必须记录操作人")
    return reason, declared_by


def declare_shared(
    conn,
    *,
    protocol,
    host,
    port,
    path_prefix,
    reason,
    declared_by,
    declared_at=None,
):
    """Record an explicit shared declaration and promote matching pending rows.

    The declaration is auditable and idempotent.  Only ``pending`` rows with a
    NULL ``firm_id`` are promoted: an endpoint already proven to belong to a
    firm is never silently turned into a platform-wide endpoint.
    """
    reason, declared_by = _validate_declaration(
        protocol, host, port, path_prefix, reason, declared_by
    )
    path_prefix = path_prefix or ""
    existing = conn.execute(
        "SELECT 1 FROM ai_endpoint_shared_declarations "
        "WHERE protocol=? AND host=? AND port=? AND path_prefix=?",
        (protocol, host, port, path_prefix),
    ).fetchone()
    if existing:
        return {
            "schema": SHARED_DECLARATION_SCHEMA,
            "declaration": "existing",
            "promoted": 0,
        }
    conn.execute(
        "INSERT INTO ai_endpoint_shared_declarations("
        "protocol,host,port,path_prefix,reason,declared_by,declared_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            protocol,
            host,
            port,
            path_prefix,
            reason,
            declared_by,
            declared_at or datetime.now(timezone.utc).isoformat(),
        ),
    )
    cursor = conn.execute(
        "UPDATE ai_trusted_endpoints SET ownership='shared', "
        "ownership_reason='explicit_declaration' "
        "WHERE protocol=? AND host=? AND port=? AND path_prefix=? "
        "AND ownership='pending' AND firm_id IS NULL",
        (protocol, host, port, path_prefix),
    )
    return {
        "schema": SHARED_DECLARATION_SCHEMA,
        "declaration": "created",
        "promoted": cursor.rowcount,
    }


def inventory(conn):
    """Read-only ownership inventory; never includes credentials or policy keys."""
    counts = {"firm": 0, "shared": 0, "pending": 0}
    for row in conn.execute(
        "SELECT ownership,COUNT(*) AS total FROM ai_trusted_endpoints GROUP BY ownership"
    ).fetchall():
        counts[row[0]] = int(row[1])
    try:
        by_reason = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT ownership_reason,COUNT(*) FROM ai_trusted_endpoints "
                "GROUP BY ownership_reason ORDER BY ownership_reason"
            ).fetchall()
        }
    except Exception:
        by_reason = {}
    try:
        pending = [
            {
                "id": row["id"],
                "protocol": row["protocol"],
                "host": row["host"],
                "port": int(row["port"]),
                "path_prefix": row["path_prefix"],
                "created_by": row["created_by"],
                "ownership_reason": row["ownership_reason"],
                "created_at": row["created_at"],
            }
            for row in conn.execute(
                "SELECT id,protocol,host,port,path_prefix,created_by,"
                "ownership_reason,created_at FROM ai_trusted_endpoints "
                "WHERE ownership='pending' ORDER BY created_at,id"
            ).fetchall()
        ]
    except Exception:
        pending = []
    try:
        declarations = [
            {
                "protocol": row["protocol"],
                "host": row["host"],
                "port": int(row["port"]),
                "path_prefix": row["path_prefix"],
                "reason": row["reason"],
                "declared_by": row["declared_by"],
                "declared_at": row["declared_at"],
            }
            for row in conn.execute(
                "SELECT protocol,host,port,path_prefix,reason,declared_by,declared_at "
                "FROM ai_endpoint_shared_declarations ORDER BY declared_at"
            ).fetchall()
        ]
    except Exception:
        declarations = []
    return {
        "schema": INVENTORY_SCHEMA,
        "counts": counts,
        "by_reason": by_reason,
        "pending": pending,
        "declarations": declarations,
    }


def inventory_postgres(dsn, *, connect=None):
    """Read-only inventory against PostgreSQL's accounting schema.

    The caller must supply an authorized, read-only maintenance role.  Errors
    are raised without echoing the DSN so a failed audit cannot leak a
    password; the CLI turns them into a non-zero exit rather than "blocked".
    """
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://") :]
    if connect is None:
        import psycopg

        connect = psycopg.connect
    connection = connect(dsn)
    try:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")
            counts = {"firm": 0, "shared": 0, "pending": 0}
            for row in connection.execute(
                "SELECT ownership,COUNT(*) FROM accounting.ai_trusted_endpoints GROUP BY ownership"
            ).fetchall():
                counts[str(row[0])] = int(row[1])
            by_reason = {
                str(row[0]): int(row[1])
                for row in connection.execute(
                    "SELECT ownership_reason,COUNT(*) FROM accounting.ai_trusted_endpoints "
                    "GROUP BY ownership_reason ORDER BY ownership_reason"
                ).fetchall()
            }
            pending = [
                {
                    "id": row[0],
                    "protocol": row[1],
                    "host": row[2],
                    "port": int(row[3]),
                    "path_prefix": row[4],
                    "created_by": row[5],
                    "ownership_reason": row[6],
                    "created_at": str(row[7]),
                }
                for row in connection.execute(
                    "SELECT id,protocol,host,port,path_prefix,created_by,"
                    "ownership_reason,created_at FROM accounting.ai_trusted_endpoints "
                    "WHERE ownership='pending' ORDER BY created_at,id"
                ).fetchall()
            ]
            declarations = [
                {
                    "protocol": row[0],
                    "host": row[1],
                    "port": int(row[2]),
                    "path_prefix": row[3],
                    "reason": row[4],
                    "declared_by": row[5],
                    "declared_at": str(row[6]),
                }
                for row in connection.execute(
                    "SELECT protocol,host,port,path_prefix,reason,declared_by,declared_at "
                    "FROM accounting.ai_endpoint_shared_declarations ORDER BY declared_at"
                ).fetchall()
            ]
    finally:
        connection.close()
    return {
        "schema": INVENTORY_SCHEMA,
        "database": "postgresql",
        "read_only": True,
        "counts": counts,
        "by_reason": by_reason,
        "pending": pending,
        "declarations": declarations,
    }
