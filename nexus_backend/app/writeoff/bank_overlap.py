"""Guard the same statement arriving via multiple file formats, within one book.

The unit template has no bank code. Only its exact account + serial can be
compared across formats. Collisions require checking the original and must
never be resolved by amount, by serial alone, or by treating them as matches.
The existing bank-specific key (including bank) remains authoritative.
"""

from ..accounting.domain import AccountingError


def other_statements(conn, book, origin):
    """Read the other two registers once per batch, never per row."""
    keys = set()
    scope = (book["firm_id"], book["company_id"], book["id"])
    if origin != "template":
        keys.update(
            row["external_key"]
            for row in conn.execute(
                "SELECT r.external_key FROM connector_records r JOIN connector_imports i "
                "ON i.id=r.first_import_id AND i.firm_id=r.firm_id AND i.company_id=r.company_id "
                "WHERE r.firm_id=? AND r.company_id=? AND i.book_id=? AND r.channel='bank_statement'",
                scope,
            ).fetchall()
        )
    if origin != "specific":
        keys.update(
            f"{row['our_account']}|{row['serial_no']}"
            for row in conn.execute(
                "SELECT our_account,serial_no FROM writeoff_statement_meta "
                "WHERE firm_id=? AND company_id=? AND book_id=?",
                scope,
            ).fetchall()
        )
    if origin != "wizard":
        keys.update(
            f"{row['bank_account']}|{row['stable_transaction_id']}"
            for row in conn.execute(
                "SELECT bank_account,stable_transaction_id FROM bank_import_keys "
                "WHERE firm_id=? AND company_id=? AND book_id=?",
                scope,
            ).fetchall()
        )
    return keys


def mapped_statements(conn, book, channel):
    return other_statements(conn, book, "specific") if channel == "bank_statement" else set()


def specific_statements(conn, book, channel):
    return (
        other_statements(conn, book, "template") if book and channel == "bank_statement" else set()
    )


def check_mapped(row, keys):
    if keys and f"{row['account_no']}|{row['serial_no']}" in keys:
        raise AccountingError(
            "银行专用格式或中文向导已登记相同账号与流水号，请核对原件及开户行，勿重复导入", 409
        )


def specific_conflict(row, keys):
    if keys and f"{row['our_account']}|{row['serial_no']}" in keys:
        return "单位模板或中文向导已登记相同账号与流水号，请核对原件及开户行，勿重复导入"
    return ""
