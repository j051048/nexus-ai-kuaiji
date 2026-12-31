"""Read-only comparison of versions of one authorized draft, never by amount alone."""

from decimal import Decimal
import json

from .access import AccessControl
from .domain import AccountingError


def _data(value):
    return value if isinstance(value, dict) else json.loads(value)


def policy_basis(conn, book, topics=None):
    """A standard and a business rule are separate; neither substitutes for the other."""
    bid, month = book["id"], book["period"]
    policies = conn.execute(
        "SELECT p.id,p.version,p.effective_from,p.effective_to,p.standard_kind,u.name AS reviewer "
        "FROM ledger_periods l JOIN accounting_policies p ON p.ledger_id=l.ledger_id "
        "JOIN users u ON u.id=p.approved_by WHERE l.book_id=? AND p.status='active' "
        "AND p.effective_from<=? AND (p.effective_to IS NULL OR p.effective_to>=?)",
        (bid, month, month),
    ).fetchall()
    rows = conn.execute(
        "SELECT r.subject,r.id,r.version,r.period_from,r.period_to,r.authority_source,r.approval_boundary,"
        "u.name AS reviewer FROM fsc_caliber_rules r JOIN users u ON u.id=r.confirmed_by "
        "WHERE r.firm_id=? AND r.company_id=? AND r.status='active' "
        "AND r.period_from<=? AND r.period_to>=? ORDER BY r.subject,r.version DESC",
        (book["firm_id"], book["company_id"], month, month),
    ).fetchall()
    terms = [dict(r) for r in rows if topics is None or r["subject"] in topics]
    missing = [t for t in topics or () if sum(row["subject"] == t for row in terms) != 1]
    policy = dict(policies[0]) if len(policies) == 1 else None
    return dict(
        scope=bid,
        period=month,
        policy=policy,
        terms=terms,
        missing=missing,
        status="current" if policy and terms and not missing else "pending",
    )


def differences(original, current):
    if len(original) != len(current):
        return ["分录行数"]

    def leg(row):
        return (Decimal(str(row["debit"])), Decimal(str(row["credit"])))

    return [
        label
        for label, key in (
            ("科目", lambda row: row["account_code"]),
            ("金额", leg),
            ("辅助核算", lambda row: row.get("auxiliary_values") or {}),
        )
        if any(key(a) != key(b) for a, b in zip(original, current))
    ]


def snapshot(conn, db, bid, draft_id):
    from .catalog import CatalogService
    from .invariants import cents_to_money

    aux = CatalogService(db).load_auxiliaries_in_transaction(conn, bid, draft_id)
    rows = conn.execute(
        "SELECT d.version,l.ordinal,l.account_code,l.debit_cents,l.credit_cents FROM drafts d "
        "JOIN draft_lines l ON l.draft_id=d.id AND l.book_id=d.book_id "
        "WHERE d.book_id=? AND d.id=? ORDER BY l.ordinal",
        (bid, draft_id),
    ).fetchall()
    if not rows:
        return None
    return {
        "version": rows[0]["version"],
        "lines": [
            dict(
                account_code=r["account_code"],
                debit=cents_to_money(r["debit_cents"]),
                credit=cents_to_money(r["credit_cents"]),
                auxiliary_values=aux.get(r["ordinal"], {}),
            )
            for r in rows
        ],
    }


CHANNELS = {
    "draft.sheet": "sheet",
    "draft.suggest": "rule",
    "draft.template.apply": "rule",
    "draft.company_rule.apply": "rule",
    "draft.update": "manual",
    "intelligence.proposal.apply": "assistant",
}


def history(conn, db, actor, bid, draft_id, version):
    from ..fsc.sheet_vouchers import ORIGIN, _issuance, verify_source

    access = AccessControl()
    book = access.book(conn, actor, bid, "review")
    source = conn.execute(
        "SELECT s.*,d.version AS current_version FROM sources s JOIN drafts d "
        "ON d.book_id=s.book_id AND d.source_id=s.id WHERE s.book_id=? AND d.id=?",
        (bid, draft_id),
    ).fetchone()
    if not source or source["current_version"] != version:
        raise AccountingError("凭证版本已变化，请刷新后重新核对", 409)
    origin = basis = None
    if source["source_kind"] == "business" and ORIGIN.fullmatch(source["external_id"]):
        verify_source(conn, source, draft_id)
        row, details = _issuance(conn, source)
        index = int(ORIGIN.fullmatch(source["external_id"])[2])
        basis = details.get("decision_basis")
        origin = dict(
            envelope_id=row["id"],
            group_index=index,
            lines=details.get("source_lines", {}).get(str(index)),
        )
    current = snapshot(conn, db, bid, draft_id)
    revisions = {}
    for log in conn.execute(
        "SELECT action,details FROM audit_events WHERE firm_id=? AND book_id=? AND object_id=? ORDER BY created_at,id",
        (actor.firm_id, bid, draft_id),
    ):
        channel = CHANNELS.get(log["action"])
        if not channel:
            continue
        data = _data(log["details"])
        item = data.get("decision_snapshot") or data.get("after")
        if not item or not current:
            continue
        key = item["version"]
        # Applying a rule may also emit draft.update at the same version.
        if key in revisions and channel == "manual":
            continue
        revisions[key] = dict(
            channel=channel,
            version=key,
            reason=data.get("reason"),
            rule_version=data.get("rule_version") or data.get("company_rule_version"),
            lines=item["lines"],
            difference=differences(item["lines"], current["lines"]),
        )
    access.book(conn, actor, bid, "review")
    return dict(
        book_id=bid,
        period=book["period"],
        draft_id=draft_id,
        version=version,
        origin=origin,
        basis=basis,
        revisions=[revisions[k] for k in sorted(revisions)],
    )
