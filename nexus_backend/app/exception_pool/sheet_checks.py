"""Coalesce industry warnings by original. No raw customer fields enter the shared pool."""

from datetime import timedelta

from ..accounting.domain import AccountingError
from ..fsc.imports import FscImportService
from ..fsc.sheet_vouchers import LABELS, _drafts, _file
from .inspection_rules import Check, source_key


def source_sheet(conn, item):
    """Bind a notice to the exact original, never to a label or a different period."""
    code = item["dedup_key"].split(":")[1]
    for row in conn.execute(
        "SELECT e.id,e.source_object,e.fingerprint FROM fsc_import_envelopes e JOIN books b ON b.id=e.book_id "
        "AND b.firm_id=e.firm_id AND b.company_id=e.company_id AND b.period=e.period "
        "WHERE e.firm_id=? AND e.company_id=? AND e.book_id=? AND e.external_id=e.period "
        "AND e.source_system='industry_original' AND e.source_version=1 AND e.status IN ('draft','confirmed')",
        (item["firm_id"], item["company_id"], item["book_id"]),
    ):
        if (
            row["source_object"] in LABELS
            and source_key(code, item["book_id"], row["id"]) == item["dedup_key"]
        ):
            return {
                "recipe": row["source_object"],
                "id": row["id"],
                "fingerprint": row["fingerprint"],
            }
    return None


def _observation(kind, rows, meta, has_file):
    # Information-only sheets always carry a voucher blocker. It is not a risk.
    reasons = []
    flagged = []
    if not has_file:
        reasons.append("未留存原件")
    if kind not in {"taxi_ledger", "utilities"} and meta.get("voucher_blocker"):
        # The blocker is produced by the checked parser, never by an uploaded text column.
        reasons.append(meta["voucher_blocker"])
    for row in rows:
        raw = row["raw"]
        detail = raw.get("industry", {})
        values = detail.get("values", {})
        issues = []
        if kind == "taxi_ledger":
            if values.get("third_party"):
                issues.append("代付须核实")
            if values.get("overpaid"):
                issues.append("实收超过应收")
            if values.get("due") and detail.get("days"):
                issues.append("月末逾期")
        elif kind == "utilities" and values.get("unremitted"):
            issues.append("解缴超过实收净额" if values["unremitted"] < 0 else "仍有待解缴款项")
        elif kind == "media_schedule" and values.get("profit", 0) < 0:
            issues.append("本期毛利为负")
        elif kind == "property_prepaid" and values.get("refund"):
            issues.append("存在退款，须按合同重新核定剩余履约额")
        if issues:
            flagged.append(raw["source_line"])
            reasons += issues
    if not reasons:
        return ""
    note = "、".join(dict.fromkeys(reasons))
    if flagged:
        note += f" · 共 {len(flagged)} 行，首见第 {flagged[0]} 行"
    return note


def sheet_checks(conn, book, day):
    if book["period_status"] != "open" or not book["permissions"]["edit"]:
        return []
    bid = book["id"]
    risk = Check("industry", "原表差异", "核算会计", "到资料导入的原表核对，查本月已登记原表")
    confirm = Check(
        "sheetconfirm", "月末原表待确认", "财务主管", "核实原件与本期合计，由登记人以外的人员确认"
    )
    prepare = Check("sheetprepare", "月末原表待制单", "核算会计", "核对本期金额和科目后生成草稿")
    ending = (day + timedelta(days=1)).strftime("%Y-%m") > book["period"]
    # At most one verified record per recipe/period. Avoid loading all files at once.
    for record in conn.execute(
        "SELECT * FROM fsc_import_envelopes WHERE firm_id=? AND company_id=? AND book_id=? "
        "AND period=? AND external_id=period AND source_system='industry_original' "
        "AND source_version=1 AND status IN ('draft','confirmed') ORDER BY source_object",
        (book["firm_id"], book["company_id"], bid, book["period"]),
    ):
        kind, key = record["source_object"], record["id"]
        if kind not in LABELS:
            continue
        label = LABELS[kind]
        try:
            info, rows, meta = FscImportService.verified_rows(record)
        except AccountingError:
            risk.unexamined = "部分登记内容无法核验，须人工核对原表"
            risk.finding(bid, key, label + " · 登记依据不一致")
            continue
        risk.checked += 1
        has_file = bool(_file(conn, record))
        note = _observation(kind, rows, meta, has_file)
        if note:
            risk.finding(bid, key, f"{label} · {note}")
        if not ending or not has_file:
            continue
        confirm.checked += 1
        if info["status"] == "draft":
            confirm.finding(bid, key, label + " · 尚未独立确认")
            continue
        confirm.verified.add(source_key(confirm.code, bid, key))
        if meta.get("voucher_blocker"):
            continue
        prepare.checked += 1
        if _drafts(conn, bid, key):
            prepare.verified.add(source_key(prepare.code, bid, key))
        else:
            prepare.finding(bid, key, label + " · 已确认，尚未生成草稿")
    return [result for result in (risk, confirm, prepare) if result.checked or result.findings]
