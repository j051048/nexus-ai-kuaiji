"""On-demand, ledger-scoped recall from independently reviewed examples.

Never persist copies or import historical amounts into a new period. Existing
draft rules may be strengthened with local evidence through the ordinary editor.
"""

import json
from ..accounting.domain import AccountingError
from ..accounting.queries import inactive_source_sql
from ..accounting.service import fingerprint
from ..fsc.industry_ledger import _books
from .models import RuleDefinition
from .service import canonical_lines, money_to_cents

LIMIT = 300


def _proposal(service, conn, actor, book, samples, rules):
    if (
        len(samples) < 2
        or len(samples) > 100
        or not book["permissions"]["review"]
        or book["period_status"] != "open"
    ):
        return None
    bid = book["id"]
    ids = {p["id"] for p in samples}
    matches = []
    for rule in rules:
        if not ids.intersection(rule["sample_ids"]):
            continue
        definition = RuleDefinition.model_validate(rule["definition"])
        if not all(
            service.matches_in_transaction(conn, actor, bid, definition, p["snapshot"])
            for p in samples
        ):
            continue
        matches.append((rule, definition))
    if len(matches) != 1:
        return None
    rule, definition = matches[0]
    if rule["status"] != "draft" or not set(rule["sample_ids"]) < ids:
        return None
    try:
        if service._rule_conflicts(conn, actor, bid, definition, rule["id"], False):
            return None
        for sample in samples:
            rendered = service._render_sample(conn, actor, bid, definition, sample["snapshot"])
            if rendered["issues"] or canonical_lines(
                service._public_lines(rendered)
            ) != canonical_lines(sample["final"]["lines"]):
                return None
    except AccountingError:
        return None
    return dict(rule=rule, sample_ids=sorted(ids))


def _read(service, conn, actor, bid, term):
    book = service._book(conn, actor, bid)
    books = _books(service.access, conn, actor, book, allow_delegation=False)
    if bid not in books:
        raise AccountingError("仅当前有核算或复核权限的人员可查企业处理经验", 403)
    marks = ",".join("?" for _ in books)
    rows = conn.execute(
        "SELECT x.*,s.fingerprint AS source_hash FROM learning_samples x "
        "JOIN drafts d ON d.id=x.draft_id AND d.book_id=x.book_id AND d.source_id=x.source_id "
        "JOIN sources s ON s.book_id=x.book_id AND s.id=x.source_id "
        "JOIN effective_draft_review_receipts r ON r.draft_id=x.draft_id AND r.book_id=x.book_id "
        "AND r.reviewed_version=x.reviewed_version AND r.reviewer_user_id=x.reviewed_by "
        "AND r.mode='independent' AND r.reviewer_user_id<>r.maker_user_id "
        f"WHERE x.book_id IN ({marks}) AND x.firm_id=? AND x.company_id=? "
        "AND ((d.status='approved' AND d.version=x.approved_version) OR "
        "(d.status='exported' AND d.version=x.approved_version+1)) "
        "AND NOT EXISTS (SELECT 1 FROM vouchers v JOIN vouchers w ON w.reversal_of=v.id "
        "WHERE v.book_id=x.book_id AND v.source_kind='draft' AND v.source_id=x.draft_id) "
        f"AND NOT ({inactive_source_sql(service.db.dialect)}) "
        "AND (?='' OR lower(s.counterparty)=lower(?)) "
        "ORDER BY x.period DESC,x.created_at DESC,x.id LIMIT ?",
        (*books, actor.firm_id, book["company_id"], term, term, LIMIT + 1),
    ).fetchall()
    groups = {}
    truncated = len(rows) > LIMIT
    skips = 0
    for row in rows[:LIMIT]:
        snap = json.loads(row["snapshot_json"])
        final = json.loads(row["final_json"])
        party = snap["payload"].get("counterparty")
        if (
            row["period"] != books[row["book_id"]]
            or not party
            or row["source_hash"] != snap["source"]["fingerprint"]
            or fingerprint(dict(snapshot=snap, final=final, evidence=row["evidence_fingerprint"]))
            != row["sample_fingerprint"]
            or not service._ordinary_sample(conn, row["book_id"], row["id"])
        ):
            skips += 1
            continue
        key = (
            party,
            snap["source_kind"],
            snap["business_type"],
            *(snap["payload"].get(k) for k in ("direction", "category", "payment_status")),
        )
        groups.setdefault(key, []).append(
            dict(
                id=row["id"],
                book_id=row["book_id"],
                period=row["period"],
                corrected=bool(row["corrected"]),
                snapshot=snap,
                final=final,
                version=row["reviewed_version"],
                source=row["evidence_fingerprint"],
            )
        )
    rules = []
    if not truncated and book["permissions"]["review"]:
        rules = [
            service._rule_json(r)
            for r in conn.execute(
                "SELECT r.*,v.definition_json,v.sample_ids_json,v.reason FROM learning_rules r "
                "JOIN learning_rule_versions v ON r.id=v.rule_id AND r.book_id=v.book_id AND r.current_version=v.version "
                "WHERE r.book_id=? AND r.firm_id=? AND r.status!='retired' ORDER BY r.id LIMIT 201",
                (bid, actor.firm_id),
            )
        ]
    result = []
    for (party, kind, business, direction, category, payment), entries in groups.items():

        def signature(sample):
            return sorted(
                (l["account_code"], "借" if debit else "贷")
                for l in sample["final"]["lines"]
                for debit in [money_to_cents(l["debit"]) > 0]
            )

        recent = entries[0]
        accounts = signature(recent)
        conflict = any(signature(e) != accounts for e in entries[1:])
        corrections = [e for e in entries if e["corrected"] and e["book_id"] == bid]
        candidate = (
            None
            if conflict or truncated or len(rules) > 200
            else _proposal(service, conn, actor, book, corrections, rules)
        )
        result.append(
            dict(
                party=party,
                kind=kind,
                business=business,
                direction=direction,
                category=category,
                payment=payment,
                count=len(entries),
                corrections=sum(e["corrected"] for e in entries),
                period=recent["period"],
                summary=recent["final"]["description"],
                accounts=[code for code, _ in accounts],
                lines=[side + " " + code for code, side in accounts],
                conflict=conflict,
                candidate=candidate,
                evidence=[
                    {k: e[k] for k in ("id", "period", "version", "source", "book_id")}
                    for e in entries
                ],
            )
        )
    result.sort(
        key=lambda r: (not r["conflict"], not r["candidate"], -r["corrections"], -r["count"])
    )
    return dict(
        book_id=bid,
        company_id=book["company_id"],
        period=book["period"],
        items=result,
        truncated=truncated,
        excluded=skips,
        limit=LIMIT,
        auto_apply=False,
    )


def recall(service, actor, bid, term):
    with service.db.transaction(actor=actor) as conn:
        value = _read(service, conn, actor, bid, term)
    with service.db.transaction(actor=actor) as conn:
        current = _read(service, conn, actor, bid, term)
        if fingerprint(current) != fingerprint(value):
            raise AccountingError("授权、样例或规则已变化，请重新查询", 409)
    return current
