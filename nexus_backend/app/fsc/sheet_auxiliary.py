"""Resolve only explicitly selected grouping columns to this company's active archives."""

import json

from ..accounting.catalog import DIMENSION_NAMES
from ..accounting.domain import AccountingError
from ..opening.foundation import check_aux


# A plate can identify a project only when the maker explicitly selects that
# column and it resolves unambiguously to an existing archive. No fuzzy matches.
FIELDS = {
    "department": ("部门",),
    "counterparty": ("关联方", "客户"),
    "project": ("项目编号", "小区", "车牌号"),
}


def choices(account, dimensions):
    return {
        kind: [field for field in dimensions if field in FIELDS.get(kind, ())]
        for kind in json.loads(account["auxiliary_requirements"])
    }


def _resolve(conn, scope, kind, raw):
    if kind == "department":
        rows = conn.execute(
            "SELECT id,name FROM departments WHERE company_id=? AND name=? LIMIT 2",
            (scope["company_id"], raw),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT e.id,e.name,e.code,e.version,a.id AS alias_id,a.version AS alias_version "
            "FROM company_master_entities e LEFT JOIN company_master_aliases a "
            "ON a.entity_id=e.id AND a.company_id=e.company_id AND a.firm_id=e.firm_id "
            "AND a.kind=e.kind AND a.status='approved' AND a.original=? "
            "WHERE e.firm_id=? AND e.company_id=? AND e.kind=? AND e.active=1 "
            "AND (e.code=? OR e.name=? OR a.id IS NOT NULL) LIMIT 2",
            (raw, scope["firm_id"], scope["company_id"], kind, raw, raw),
        ).fetchall()
    if not raw.strip() or len(rows) != 1:
        issue = "匹配到多个档案" if rows else "未找到有效档案"
        raise AccountingError(
            f"{DIMENSION_NAMES[kind]}辅助核算“{raw}”{issue}，请在本单位辅助档案核对编码或批准的别名",
            409,
        )
    return dict(rows[0])


def resolve_group(conn, scope, account, columns, sources, cache):
    required = choices(account, columns)
    if set(sources) != set(required) or any(
        field not in required[kind] for kind, field in sources.items()
    ):
        raise AccountingError(f"请为科目 {account['code']} 逐项核对辅助核算来源列", 409)
    resolved = {}
    for kind, field in sources.items():
        raw = columns[field]
        key = (kind, raw)
        if key not in cache:
            cache[key] = _resolve(conn, scope, kind, raw)
        resolved[kind] = {
            "field": field,
            "raw": raw,
            "account": account["code"],
            "account_version": account["version"],
            **cache[key],
        }
    return resolved


def values(bindings):
    return {kind: entry["id"] for kind, entry in bindings.items()}


def validate_binding(conn, origin, account, line_values, side, *, refresh=False):
    # A pre-upgrade issuance has no binding. It cannot acquire auxiliary
    # values via generic draft edits or by switching to another account.
    frozen = origin["sheet_aux"].get(side, {})
    if not frozen and not line_values and not json.loads(account["auxiliary_requirements"]):
        return {}
    if not frozen or values(frozen) != line_values:
        raise AccountingError("分录辅助核算与原表制单依据不一致，请核对原表分组", 409)
    columns = {entry["field"]: entry["raw"] for entry in frozen.values()}
    sources = {kind: entry["field"] for kind, entry in frozen.items()}
    current = resolve_group(conn, origin, account, columns, sources, {})
    if values(current) != line_values or any(
        item["account"] != account["code"] for item in frozen.values()
    ):
        raise AccountingError("不能更换原表绑定的辅助档案或科目，请先核查原始映射", 409)
    if not refresh and frozen != current:
        raise AccountingError(
            "辅助档案或科目版本已变化，请由制单人在本月已登记原表核对辅助档案", 409
        )
    # The envelope ID is not a book ID. The PG validator scopes by book
    # while the SQLite equivalent checks firm and company directly.
    check_aux(conn, {**origin, "id": origin["book_id"]}, line_values)
    return current


def latest(conn, envelope, draft_id, issued):
    if not issued:
        return {}, 0
    # Events are immutable. Use a revision within this draft, never a client
    # timestamp or the order of random event IDs.
    last, seq = issued, 0
    for row in conn.execute(
        "SELECT detail_json FROM fsc_import_envelope_events WHERE envelope_id=? AND event=?",
        (envelope, "sheet.aux." + draft_id),
    ).fetchall():
        data = row["detail_json"]
        entry = data if isinstance(data, dict) else json.loads(data)
        if entry["revision"] > seq:
            last, seq = entry["bindings"], entry["revision"]
    return last, seq
