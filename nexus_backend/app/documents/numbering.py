"""Unified document numbers: 记-YYYYMM-序号.

Numbers are allocated inside the same write transaction as the document row,
so a failed insert or a rolled-back transaction never leaves a gap.
"""


def format_document_number(period: str, sequence: int) -> str:
    if len(period) != 7 or period[4] != "-":
        raise ValueError("期间必须是 YYYY-MM")
    if type(sequence) is not int or sequence < 1:
        raise ValueError("单据序号必须是正整数")
    return f"记-{period.replace('-', '')}-{sequence:04d}"


def allocate_document_number(conn, firm_id: str, company_id: str, period: str) -> str:
    row = conn.execute(
        "INSERT INTO document_number_sequences (firm_id, company_id, period, last_number) "
        "VALUES (?, ?, ?, 1) "
        "ON CONFLICT (firm_id, company_id, period) DO UPDATE "
        "SET last_number = document_number_sequences.last_number + 1 "
        "RETURNING last_number",
        (firm_id, company_id, period),
    ).fetchone()
    return format_document_number(period, int(row[0]))
