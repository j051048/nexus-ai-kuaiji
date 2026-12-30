"""Resolve typed source identities, never navigation based on user-entered references."""

import json


def source_locator(conn, source, book_id):
    firm_id, company_id, source_id = source["firm_id"], source["company_id"], source["source_id"]
    scope = (firm_id, company_id, source["item_id"], source_id)
    if source["source_type"] == "automation":
        row = conn.execute(
            "SELECT id, task_type, status, book_id FROM automation_suggestions "
            "WHERE firm_id=? AND company_id=? AND exception_item_id=? AND id=?",
            scope,
        ).fetchone()
        if not row or row["book_id"] != book_id:
            return {"trace_type": "automation", "available": False, "label": "原建议不可用"}
        return {
            "trace_type": "automation",
            "label": "自动核对建议",
            "available": True,
            "book_id": book_id,
            "suggestion_id": row["id"],
            "task_type": row["task_type"],
            "source_ref": source["source_ref"],
            "state": row["status"],
        }

    # Imported issues have historically used the manual source enum. Validate the
    # typed source via its immutable relation, not title, display text or links.
    error = conn.execute(
        "SELECT e.id, e.import_id, e.row_number, e.channel, e.state, i.book_id "
        "FROM connector_errors e JOIN connector_imports i ON i.id=e.import_id "
        "AND i.firm_id=e.firm_id AND i.company_id=e.company_id "
        "WHERE e.firm_id=? AND e.company_id=? AND e.exception_item_id=? AND e.id=?",
        scope,
    ).fetchone()
    if error and error["book_id"] == book_id:
        return {
            "trace_type": "connector_error",
            "label": "导入错误行",
            "available": True,
            "book_id": book_id,
            "channel": error["channel"],
            "error_id": error["id"],
            "import_id": error["import_id"],
            "row_number": int(error["row_number"]),
            "state": error["state"],
        }
    issue = conn.execute(
        "SELECT x.id, x.book_id, x.kind, p.version AS pool_version, x.detail_json, f.id file_id, f.filename "
        "FROM writeoff_exceptions x JOIN writeoff_bank_files f ON f.id=x.source_id "
        "AND f.book_id=x.book_id AND f.company_id=x.company_id AND f.firm_id=x.firm_id "
        "JOIN exception_pool_items p ON p.id=x.pool_item_id AND p.book_id=x.book_id "
        "AND p.firm_id=x.firm_id AND p.company_id=x.company_id "
        "WHERE x.firm_id=? AND x.company_id=? AND x.pool_item_id=? "
        "AND (x.source_id=? OR x.id=?)",
        (*scope, source_id),
    ).fetchone()
    if issue and issue["book_id"] == book_id:
        detail = json.loads(issue["detail_json"])
        return {
            "trace_type": "writeoff",
            "label": "银行核销差异",
            "available": True,
            "book_id": book_id,
            "exception_id": issue["id"],
            "issue_kind": issue["kind"],
            "pool_version": issue["pool_version"],
            "file_id": issue["file_id"],
            "filename": issue["filename"],
            # Dedicated bank importers number data rows starting from 1 (excluding header).
            "data_row": detail.get("row"),
            "receipt_id": detail.get("receipt_id"),
            "line_id": detail.get("line_id"),
            "source_ref": source["source_ref"],
        }
    record = conn.execute(
        "SELECT r.id, r.channel, r.first_import_id, v.row_number, i.book_id "
        "FROM connector_records r JOIN connector_imports i ON i.id=r.first_import_id "
        "AND i.firm_id=r.firm_id AND i.company_id=r.company_id "
        "JOIN connector_import_rows v ON v.id=r.first_row_id AND v.import_id=i.id "
        "WHERE r.firm_id=? AND r.company_id=? AND r.id=?",
        (firm_id, company_id, source_id),
    ).fetchone()
    if record and record["book_id"] == book_id:
        return {
            "trace_type": "connector_record",
            "label": "导入记录",
            "available": True,
            "book_id": book_id,
            "channel": record["channel"],
            "record_id": record["id"],
            "import_id": record["first_import_id"],
            "row_number": int(record["row_number"]),
            "source_ref": source["source_ref"],
        }
    return {
        "trace_type": "manual",
        "available": True,
        "label": "人工登记",
        "source_ref": source["source_ref"],
        "detail": source["detail"],
    }
