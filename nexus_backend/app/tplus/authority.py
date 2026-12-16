"""Read helpers for the company ledger authority display mode.

The default is ``ours`` when no per-company row exists: existing accounting
behaviour is unchanged unless a manager explicitly switches the mode through
the audited switch endpoint. Callers only read the mode to label reports,
delivery packages and exports; the mode never bypasses review or posting.
"""

from __future__ import annotations

from .models import AUTHORITY_LABELS, AUTHORITY_NOTES, TPLUS_CONNECTIVITY_NOTE


def authority_mode(conn, firm_id, company_id) -> str:
    row = conn.execute(
        "SELECT authority FROM ledger_authority_settings WHERE firm_id=? AND company_id=?",
        (firm_id, company_id),
    ).fetchone()
    return row["authority"] if row else "ours"


def authority_summary(conn, firm_id, company_id) -> dict:
    row = conn.execute(
        "SELECT authority, version FROM ledger_authority_settings "
        "WHERE firm_id=? AND company_id=?",
        (firm_id, company_id),
    ).fetchone()
    mode = row["authority"] if row else "ours"
    return {
        "authority": mode,
        "authority_label": AUTHORITY_LABELS[mode],
        "version": int(row["version"]) if row else 0,
        "is_default": row is None,
        "note": AUTHORITY_NOTES[mode],
        "connectivity": "batch_file_no_realtime",
        "realtime_sync": False,
        "boundary_note": TPLUS_CONNECTIVITY_NOTE,
    }
