"""Read-only intake. Never treat a missing row as a deletion command."""

from __future__ import annotations

import json
import re

from ..accounting.domain import AccountingError
from ..import_wizard.parser import parse_original_rows
from .original_sheet import WIDTH, header_keys
from .sheet_close import sheet_is_open
from .sheet_vouchers import LABELS, _drafts, _file, sheet_actions, fingerprint


def _records(conn, actor, book, recipe=None):
    return conn.execute(
        "SELECT * FROM fsc_import_envelopes WHERE firm_id=? AND company_id=? AND book_id=? "
        "AND period=? AND source_system='industry_original' AND status IN ('draft','confirmed') "
        "AND (?='' OR source_object=?) ORDER BY created_at DESC,id",
        (actor.firm_id, book["company_id"], book["id"], book["period"], recipe or "", recipe or ""),
    )


def _index(table):
    groups = {line: tuple(group["keys"]) for group in table["groups"] for line in group["lines"]}
    return {
        item["external_id"].casefold(): (
            item["date"],
            item["amount_cents"],
            groups[item["line"]],
            item.get("industry"),
        )
        for item in table["details"]
    }


def _history(service, conn, actor, book, recipe, keys):
    if not service.storage:
        return False
    # Reuse only an independently confirmed header in an accessible period
    # of this ledger. Do not expose historical names, balances or file paths.
    rows = conn.execute(
        "SELECT e.* FROM fsc_import_envelopes e WHERE e.firm_id=? AND e.company_id=? "
        "AND (e.book_id=? OR EXISTS (SELECT 1 FROM ledger_periods x JOIN ledger_periods y "
        "ON x.ledger_id=y.ledger_id WHERE x.book_id=? AND y.book_id=e.book_id)) "
        "AND e.period<=? AND e.source_system='industry_original' AND e.source_object=? "
        "AND e.status='confirmed' AND e.confirmed_by<>e.created_by ORDER BY e.created_at DESC,e.id LIMIT 3",
        (actor.firm_id, book["company_id"], book["id"], book["id"], book["period"], recipe),
    ).fetchall()
    for row in rows:
        try:
            service.access.book(conn, actor, row["book_id"], "edit")
            meta = _file(conn, row)
            if not meta:
                continue
            data = service.storage.read(meta)
            raw = parse_original_rows(meta["filename"], meta["media_type"], data)[0]
            if (
                header_keys([[s.translate(WIDTH).strip() for s in line] for line in raw[:10]])
                == keys
            ):
                return True
        except (AccountingError, OSError):
            continue
    return False


def compare(service, conn, actor, book, table, keys):
    recipe = table["recipe"]
    result = {"kind": "first", "history": False, "matched": None}
    if recipe not in LABELS:
        return result | {"kind": "preview"}
    result["history"] = _history(service, conn, actor, book, recipe, keys)
    incoming = _index(table)
    overlaps = []
    unkeyed = any(re.fullmatch(r"row-\d+", k) for k in incoming)
    for row in _records(conn, actor, book, recipe):
        prior = _index(service.sheet_data(row))
        if row["sha256"] == table["sha256"]:
            return result | {"kind": "duplicate", "matched": row["id"], "unchanged": len(prior)}
        result["kind"] = "additional"
        unkeyed |= any(re.fullmatch(r"row-\d+", k) for k in prior)
        if incoming.keys() & prior.keys():
            overlaps.append((row["id"], prior))
    if len(overlaps) > 1 or (unkeyed and result["kind"] == "additional"):
        return result | {"kind": "ambiguous"}
    if not overlaps:
        return result
    matched, old = overlaps[0]
    common = old.keys() & incoming.keys()
    changed = sorted(k for k in common if old[k] != incoming[k])
    added = sorted(incoming.keys() - old.keys())
    removed = sorted(old.keys() - incoming.keys())
    return result | dict(
        kind="revision" if changed or added or removed else "duplicate",
        matched=matched,
        added=len(added),
        removed=len(removed),
        changed=len(changed),
        unchanged=len(common) - len(changed),
        examples={"added": added[:5], "removed": removed[:5], "changed": changed[:5]},
    )


def continuation(conn, book, row):
    """Allow only unchanged, explicitly governed, previously reviewed account pairs."""
    recipe = row["source_object"]
    if recipe not in {"taxi", "management", "property", "media"}:
        return None
    from ..accounting.decision_history import policy_basis

    basis = policy_basis(conn, book, ["出租车收入" if recipe == "taxi" else LABELS[recipe]])
    if basis["status"] != "current":
        return None
    previous = conn.execute(
        "SELECT e.id,v.detail_json FROM fsc_import_envelopes e JOIN fsc_import_envelope_events v "
        "ON v.envelope_id=e.id AND v.event='sheet.drafts' WHERE e.company_id=? AND e.book_id=? "
        "AND e.source_system='industry_original' AND e.status='confirmed' AND e.source_object=? "
        "AND e.id<>? ORDER BY e.created_at DESC,e.id LIMIT 5",
        (book["company_id"], book["id"], recipe, row["id"]),
    ).fetchall()
    pairs = set()
    for prior in previous:
        detail = prior["detail_json"]
        if isinstance(detail, str):
            detail = json.loads(detail)
        if detail.get("decision_basis") != basis:
            return None
        items = _drafts(conn, book["id"], prior["id"])
        if (
            not items
            or [i["draft_id"] for i in items] != detail["ids"]
            or any(
                i["status"] not in ("approved", "exported") or i["version"] != 2 or i["reversal_id"]
                for i in items
            )
        ):
            return None
        pairs.add((detail["debit"], detail["credit"]))
    if len(pairs) != 1:
        return None
    debit, credit = pairs.pop()
    return {"debit": debit, "credit": credit, "basis": basis}


def guard(actor, row, rule):
    return fingerprint(
        [actor.firm_id, actor.user_id, row["id"], row["fingerprint"], row["confirmed_by"], rule]
    )


def queue(service, conn, actor, book):
    entries = []
    rights = book["permissions"]
    permit = (
        rights["voucher_prepare"]
        and rights["edit"]
        and sheet_is_open(conn, book)
        and service.access.can_prepare(conn, actor, book)
    )
    for row in _records(conn, actor, book):
        recipe = row["source_object"]
        if recipe not in LABELS:
            continue
        table = service.sheet_data(row)
        actions = sheet_actions(conn, actor, book, row, service.access)
        items = actions["vouchers"]
        error = table.get("voucher_blocker")
        waiting = permit and row["status"] == "draft" and actions["has_original"] and not items
        rule = (
            continuation(conn, book, row)
            if (actions["can_prepare"] or waiting) and not error
            else None
        )
        eligible = bool(rule and actions["can_prepare"])
        if error:
            owner, phase = "核算会计", "待核对"
        elif row["status"] == "draft":
            owner, phase = "复核主管", "待确认原表"
        elif not items:
            owner, phase = "核算会计", "待生成草稿"
        elif any(i["reversal_id"] for i in items):
            owner, phase = "核算会计", "请核对冲销"
        elif any(i["status"] not in ("approved", "exported") for i in items):
            owner, phase = "复核主管", "待独立复核"
        elif any(not i["posted_id"] for i in items):
            owner, phase = "复核主管", "待记账"
        else:
            owner, phase = "档案管理", "已记账，核对交接"
        entries.append(
            dict(
                id=row["id"],
                fingerprint=row["fingerprint"],
                recipe=recipe,
                rows=row["row_count"],
                amount=row["total_cents"],
                owner=owner,
                phase=phase,
                problem=error,
                automatic=eligible,
                intent=fingerprint(
                    [actor.firm_id, actor.user_id, row["id"], row["fingerprint"], rule]
                )
                if rule
                else None,
                authorization=guard(actor, row, rule) if eligible else None,
                pair=[rule["debit"], rule["credit"]] if rule else None,
            )
        )
    return entries
