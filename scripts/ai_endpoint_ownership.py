"""Audit or resolve trusted AI endpoint ownership (R04).

`audit` is read-only.  SQLite opens the file read-only; PostgreSQL uses a
READ ONLY transaction through an authorized role and fails closed with a
non-zero exit when the role/connection is not available.  `declare` changes
state and therefore needs a write-capable maintenance role; PostgreSQL
declaration is intentionally not implemented here.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "nexus_backend"))

from app.intelligence.endpoint_ownership import (  # noqa: E402
    declare_shared,
    inventory,
    inventory_postgres,
)


def _open_sqlite(path: str, *, write: bool) -> sqlite3.Connection:
    uri = f"file:{Path(path).as_posix()}?mode={'rw' if write else 'ro'}"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _audit(args) -> int:
    if args.db.startswith(("postgres://", "postgresql://")):
        try:
            result = inventory_postgres(args.db)
        except Exception:
            print(
                json.dumps(
                    {
                        "schema": "ai-endpoint-ownership-inventory-v1",
                        "status": "error",
                        "reason": "PostgreSQL inventory failed; check the authorized read-only role and connection",
                    },
                    ensure_ascii=False,
                )
            )
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    conn = _open_sqlite(args.db, write=False)
    try:
        result = inventory(conn)
    except sqlite3.Error as error:
        print(
            json.dumps({"status": "error", "reason": "inventory unavailable"}, ensure_ascii=False)
        )
        print(str(error), file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _declare(args) -> int:
    if args.db.startswith(("postgres://", "postgresql://")):
        print(
            json.dumps(
                {
                    "schema": "ai-endpoint-shared-declaration-v1",
                    "status": "blocked",
                    "reason": "PostgreSQL declaration requires an authorized maintenance role",
                },
                ensure_ascii=False,
            )
        )
        return 2
    conn = _open_sqlite(args.db, write=True)
    try:
        conn.execute("BEGIN IMMEDIATE")
        result = declare_shared(
            conn,
            protocol=args.protocol,
            host=args.host,
            port=args.port,
            path_prefix=args.path_prefix,
            reason=args.reason,
            declared_by=args.declared_by,
        )
        conn.commit()
    except (ValueError, sqlite3.Error) as error:
        conn.rollback()
        print(json.dumps({"status": "error", "reason": str(error)}, ensure_ascii=False))
        return 2
    finally:
        conn.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    audit = sub.add_parser("audit", help="count firm/shared/pending endpoints")
    audit.add_argument("--db", required=True)
    audit.set_defaults(run=_audit)

    declare = sub.add_parser("declare", help="explicitly share one endpoint")
    declare.add_argument("--db", required=True)
    declare.add_argument("--protocol", required=True, choices=("http", "https"))
    declare.add_argument("--host", required=True)
    declare.add_argument("--port", required=True, type=int)
    declare.add_argument("--path-prefix", default="")
    declare.add_argument("--reason", required=True)
    declare.add_argument("--declared-by", required=True)
    declare.set_defaults(run=_declare)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
