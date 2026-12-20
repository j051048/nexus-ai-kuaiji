"""Read the latest workpaper for each authorized book and recheck its live inputs.

Only a pending flag leaves this module. Bound the number of books in memory
and query each fact family once per group instead of per paper or account.
"""

from dataclasses import dataclass, field

from ..accounting.domain import AccountingError
from .workpaper import TaxWorkpaperService


@dataclass
class _Inputs:
    profile: dict | None = None
    binding: dict | None = None
    accounts: dict = field(default_factory=dict)
    invoices: list = field(default_factory=list)
    vouchers: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    policies: list = field(default_factory=list)


def _inputs(conn, firm, period, reviewed):
    rows = {bid: _Inputs() for bid in reviewed}
    marks = ",".join("?" for _ in rows)
    scope = (firm, *rows)
    for r in conn.execute(
        "SELECT lp.book_id, lp.ledger_id, p.* FROM ledger_periods lp "
        "JOIN tax_profiles p ON p.company_id=lp.company_id AND p.firm_id=lp.firm_id "
        f"WHERE lp.firm_id=? AND lp.book_id IN ({marks}) AND lp.period=? AND p.effective_from<=? "
        "ORDER BY p.effective_from DESC",
        (*scope, period, period),
    ):
        facts = rows[r["book_id"]]
        if facts.profile is None:
            facts.binding = {"ledger_id": r["ledger_id"]}
            facts.profile = TaxWorkpaperService.profile_fields(r)
    profiles = {f.profile["id"] for f in rows.values() if f.profile}
    if profiles:
        pm = ",".join("?" for _ in profiles)
        policies = {pid: [] for pid in profiles}
        for r in conn.execute(
            f"SELECT * FROM tax_policy_items WHERE firm_id=? AND profile_id IN ({pm}) "
            "AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?) "
            "ORDER BY kind,code,effective_from",
            (firm, *profiles, period, period),
        ):
            policies[r["profile_id"]].append(r)
        for facts in rows.values():
            if facts.profile:
                facts.policies = policies[facts.profile["id"]]
    for r in conn.execute(
        "SELECT book_id,id,sha256,rows_json FROM invoice_import_batches "
        f"WHERE firm_id=? AND book_id IN ({marks}) ORDER BY id",
        scope,
    ):
        rows[r["book_id"]].invoices.append(r)
    for r in conn.execute(
        "SELECT lp.book_id AS scoped_book,v.*,a.status AS account_status,a.current_version "
        "FROM ledger_periods lp JOIN ledger_account_versions v ON v.ledger_id=lp.ledger_id "
        "AND v.firm_id=lp.firm_id AND v.company_id=lp.company_id "
        "JOIN ledger_accounts a ON a.id=v.account_id "
        f"WHERE lp.firm_id=? AND lp.book_id IN ({marks}) AND lp.period=?",
        (*scope, period),
    ):
        definition = dict(r)
        facts = rows[definition.pop("scoped_book")]
        facts.accounts[r["account_id"], r["version"]] = definition
    posted = f"WHERE v.firm_id=? AND v.book_id IN ({marks}) AND v.period=? AND v.status='posted' "
    for r in conn.execute(
        "SELECT v.* FROM vouchers v " + posted + "ORDER BY v.id", (*scope, period)
    ):
        rows[r["book_id"]].vouchers.append(dict(r))
    for r in conn.execute(
        "SELECT v.book_id AS scoped_book,l.* FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id "
        + posted
        + "ORDER BY l.voucher_id,l.line_no,l.id",
        (*scope, period),
    ):
        line = dict(r)
        facts = rows[line.pop("scoped_book")]
        facts.lines.append(line)
    return rows


def current_papers(conn, firm, period, books):
    """Map book ID to whether its latest paper needs human work. Missing stays absent."""
    result = {}
    ids = list(books)
    for start in range(0, len(ids), 10):
        group = ids[start : start + 10]
        marks = ",".join("?" for _ in group)
        reviewed = {}
        for row in conn.execute(
            "SELECT w.* FROM tax_workpapers w "
            f"WHERE w.firm_id=? AND w.period=? AND w.book_id IN ({marks}) "
            "AND NOT EXISTS (SELECT 1 FROM tax_workpapers n WHERE n.book_id=w.book_id "
            "AND n.period=w.period AND n.version>w.version)",
            (firm, period, *group),
        ):
            bid = row["book_id"]
            if books[bid] != row["company_id"]:
                raise AccountingError("底稿与所属单位不一致，请重新核对", 409)
            result[bid] = True
            if row["status"] == "reviewed" and row["reviewed_by"] != row["created_by"]:
                reviewed[bid] = row
        if not reviewed:
            continue
        inputs = _inputs(conn, firm, period, reviewed)
        for bid, paper in reviewed.items():
            book = {"id": bid, "period": period, "firm_id": firm, "company_id": books[bid]}
            try:
                TaxWorkpaperService.check_sources(
                    conn, book, paper, inputs[bid].profile, batch=inputs[bid]
                )
            except AccountingError as exc:
                if exc.status != 409:
                    raise
            else:
                result[bid] = False
    return result
