"""Reconcile full stock statements per account, warehouse and material."""

import json
from datetime import date, timedelta

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError


def inventory_code(code):
    # Supported standard materials, merchandise, in-transit and consumable accounts.
    return code[:4] in {"1401", "1402", "1403", "1405", "1406", "1408", "1411"}


def stock_scope(result):
    return {(r["store"], r["part"], r["unit"]) for r in result["lines"] if r["kind"] == "结存"}


def latest_accounts(events):
    return {e["data"]["file"]["account_id"]: e for e in events}


def validate_scope(events, account, result):
    scope = stock_scope(result)
    for aid, item in latest_accounts(events).items():
        old = stock_scope(item["data"]["result"])
        if aid == account and old - scope:
            raise AccountingError(
                "同一存货科目请整期重导，缺少原仓库、物料或计量单位的期末结存", 409
            )
        if aid != account and old & scope and item["step"] == "approve":
            raise AccountingError("相同仓库、物料已在其他存货科目核对，请检查重复导入", 409)


def gross_gaps(info, gl):
    keys = [
        ("opening", "opening_cents", "期初"),
        ("incoming", "debit_cents", "收入"),
        ("outgoing", "credit_cents", "发出"),
        ("closing", "closing_cents", "结存"),
    ]
    return {
        title: sum(r[field] for r in info["summary"]) - int(gl.get(key, 0))
        for field, key, title in keys
    }


def previous_stock(conn, book, ledger, actor):
    prior_period = (date.fromisoformat(book["period"] + "-01") - timedelta(days=1)).isoformat()[:7]
    base = dict(prior_period=prior_period, accounts={})
    before = conn.execute(
        "SELECT book_id,period FROM ledger_periods WHERE firm_id=? AND company_id=? AND ledger_id=? "
        "AND period<? ORDER BY period DESC LIMIT 1",
        (book["firm_id"], book["company_id"], ledger, book["period"]),
    ).fetchone()
    # An empty RLS result in a continuation book cannot prove initial activation.
    if not before and ledger == "ledger_" + book["id"]:
        return dict(**base, status="initial")
    if not before or before["period"] != prior_period or not actor:
        return dict(**base, status="missing")
    prior_id = before["book_id"]
    try:
        rights = AccessControl().book(conn, actor, prior_id)["permissions"]
    except AccountingError as error:
        if error.status not in (403, 404):
            raise
        return dict(**base, status="missing")
    if not (rights["review"] or rights["edit"]):
        return dict(**base, status="missing")
    records = conn.execute(
        "SELECT step,digest,payload_json FROM periodic_evidence "
        "WHERE book_id=? AND ledger_id=? AND firm_id=? AND company_id=? AND period=? AND stream=? "
        "ORDER BY revision",
        (prior_id, ledger, book["firm_id"], book["company_id"], prior_period, "stock:" + prior_id),
    ).fetchall()
    for r in records:
        data = json.loads(r["payload_json"])
        base["accounts"][data["file"]["account_id"]] = dict(
            step=r["step"], digest=r["digest"], result=data["result"]
        )
    return dict(**base, status="available" if records else "missing")


def continuity(prior, account, info):
    stamp = dict(prior_period=prior["prior_period"])
    if prior["status"] == "initial":
        return dict(**stamp, status="initial"), []
    value = prior["accounts"].get(account)
    if prior["status"] != "available" or not value or value["step"] != "approve":
        return dict(**stamp, status="missing"), [
            "上月仓库结存未核，请补齐连续期间、确认完整收发存文件及访问权限"
        ]
    previous = value["result"]["lines"]

    def key(r):
        return (r["store"], r["part"], r["unit"])

    opening = {key(r): (r["quantity"], r["balance"]) for r in info["lines"] if r["kind"] == "期初"}
    closing = {key(r): (r["quantity"], r["balance"]) for r in previous if r["kind"] == "结存"}
    errors = []
    for item in sorted(set(opening) | set(closing)):
        current = opening.get(item, (0, 0))
        expected = closing.get(item, (0, 0))
        if current != expected:
            errors.append(
                f"{item[0]} · {item[1]}（{item[2]}）上月结存 {expected[0]}、{expected[1]} 分，本月期初 {current[0]}、{current[1]} 分"
            )
    return dict(
        **stamp, status="mismatch" if errors else "matched", digest=value["digest"]
    ), errors[:20]


def stock_pending(conn, book, events, trial, versions, pending, ledger_id, actor):
    from ..documents.month_end import reviewer_active

    ledger = {r["account_id"]: r for r in trial["rows"] if r["is_leaf"]}
    latest = latest_accounts(events)
    summaries = []
    for aid, row in ledger.items():
        if (
            aid not in latest
            and inventory_code(row["code"])
            and any(
                row[k] for k in ("opening_cents", "debit_cents", "credit_cents", "closing_cents")
            )
        ):
            pending.append(f"库存 {row['code']} {row['name']} 缺本期仓库收发存明细")
    prior = previous_stock(conn, book, ledger_id, actor)
    for account, value in prior["accounts"].items():
        if account not in latest and any(
            r["kind"] == "结存" and (r["quantity"] or r["balance"])
            for r in value["result"]["lines"]
        ):
            pending.append("上月仓库仍有结存，请补本月该科目收发存明细")
    if not latest:
        return summaries
    contract = conn.execute(
        "SELECT id FROM fsc_industry_contracts WHERE company_id=? AND firm_id=? AND processor_code='trade_inventory' AND status='active' ORDER BY version DESC LIMIT 1",
        (book["company_id"], book["firm_id"]),
    ).fetchone()
    reviewers = {}
    covered = set()
    for account, item in latest.items():
        versions.append(item["digest"])
        # The trial deliberately omits a zero-balance, zero-movement leaf.
        account_row = conn.execute(
            "SELECT v.code,v.name,a.current_version FROM ledger_accounts a "
            "JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version "
            "JOIN ledger_periods lp ON lp.ledger_id=a.ledger_id "
            "WHERE a.id=? AND lp.book_id=? AND a.status='active' AND v.status='active' AND v.is_leaf=1 "
            "AND v.effective_from<=? AND (v.effective_to IS NULL OR v.effective_to>=?)",
            (account, book["id"], book["period"], book["period"]),
        ).fetchone()
        gl = ledger.get(account, dict(account_row) if account_row else {})
        name = "库存 " + gl.get("code", "科目缺失") + " " + gl.get("name", "")
        info = item["data"]["result"]
        uid = item["actor_id"]
        if uid not in reviewers:
            reviewers[uid] = reviewer_active(conn, book, uid)
        basis, notes = continuity(prior, account, info)
        if info.get("continuity") and info["continuity"] != basis:
            notes.append("上月文件版本或权限已变化，请重新核对期初")
        if basis.get("digest"):
            versions.append(basis["digest"])
        if item["step"] != "approve" or not reviewers[uid]:
            notes.append("待核对或签认失效")
        if (
            not inventory_code(gl.get("code", ""))
            or (contract["id"] if contract else None) != info["contract"]
            or not account_row
            or account_row["current_version"] != info["account_version"]
        ):
            notes.append("存货科目或计价依据变化")
        if covered & stock_scope(info):
            notes.append("仓库、物料重复核对")
        covered.update(stock_scope(info))
        gaps = gross_gaps(info, gl)
        notes.extend(f"{title}与总账相差 {amount} 分" for title, amount in gaps.items() if amount)
        if notes:
            pending.append(name + "：" + "，".join(notes))
        summaries.append(
            dict(
                account_id=account,
                step=item["step"],
                revision=item.get("revision"),
                gaps=gaps if account_row else None,
                eligible=not notes,
                issues=notes,
            )
        )
    return summaries
