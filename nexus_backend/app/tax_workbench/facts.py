"""OPT08 税务外部事实统一投影与独立核验。

边界（执行而非仅声明）：
* 只读复用税务底稿、本地申报表、人工回执、印花税底稿/人工登记与银行流水；
  不修改任何底稿、申报表、印花税运行或银行流水状态，不代申报、不代缴款。
* 外部申报/缴款事实只有在「人工登记的外部回执」被「非登记人的独立复核人」
  核验通过后才成立；本地确认（tax_return_runs.status='confirmed'）不等于已申报。
* 核验记录只追加（数据库触发器禁止 UPDATE/DELETE）；更正/撤销通过新增记录并
  指向被替代记录，读取时只认最新有效记录，旧记录永久保留。
* 资金核验必须绑定同一公司/账套/期间、金额一致、未被排除、未被占用且不超应纳
  税额的银行流水；缴款回执需先通过回执核验。
"""

from __future__ import annotations

import json
from uuid import uuid4

from ..accounting.domain import AccountingError
from ..accounting.invariants import cents_to_money
from ..accounting.service import now

KIND_ORDER = ("vat", "surtax", "cit", "stamp_duty")
KIND_LABELS = {
    "vat": "增值税",
    "surtax": "附加税费",
    "cit": "企业所得税预缴",
    "stamp_duty": "印花税",
}
STAGES = (
    ("calculation", "底稿计算"),
    ("review", "底稿独立复核"),
    ("local_return", "本地申报表确认"),
    ("manual_filing", "人工申报登记"),
    ("external_receipt", "外部申报回执核验"),
    ("payment_registration", "缴款回执登记"),
    ("fund_verification", "缴款资金核验"),
)
STAGE_LABELS = dict(STAGES)
STAGE_ORDER = [key for key, _ in STAGES]
TARGET_KIND_LABELS = {
    "filing_receipt": "外部申报回执核验",
    "payment_receipt": "缴款回执核验",
    "payment_fund": "缴款资金核验",
}
DECISIONS = ("verified", "rejected", "revoked")
EXTERNAL_STATE_LABELS = {
    "verified": "外部回执已通过独立核验",
    "unverified": "已登记回执但尚未核验",
    "stale": "已核验回执属于旧版或存在重复编号，需重新登记并核验",
    "rejected": "回执核验未通过",
    "revoked": "回执核验已撤销",
    "missing": "尚无经独立核验的外部回执",
}
FILING_STATE_LABELS = {
    "not_confirmed": "尚未完成本地申报表确认",
    "local_confirmed_only": "仅完成本地确认（不等同于已申报）",
    "external_verified": "外部申报回执已核验",
}
PAID_STATE_LABELS = {
    "not_confirmed": "尚未完成本地申报表确认",
    "not_required": "应纳税额为 0，无需缴款",
    "unpaid": "尚未登记缴款回执",
    "partial": "仅部分缴款登记或核验",
    "paid_unverified": "缴款回执已登记但资金尚未核验",
    "paid_verified": "缴款回执与资金已核验",
}
BOUNDARY = {
    "external_fact_source": "manual_receipt_registration_and_independent_verification",
    "local_confirmation_is_not_filing": True,
    "auto_filing": False,
    "auto_payment": False,
    "auto_adjustment": False,
    "verification_records": "append_only",
    "no_fabricated_receipts": True,
    "statement": (
        "本地确认申报表仅代表本地复核通过，不等同于已向税务机关申报；"
        "外部申报与缴款事实只来自人工登记的外部回执，并经非登记人的独立复核人核验后成立；"
        "核验记录只追加、不修改、不删除；系统不代申报、不代缴款、不自动调账。"
    ),
}


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _loads(value, fallback):
    try:
        parsed = json.loads(value) if value else fallback
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


# ---- payload helpers ---------------------------------------------------


def _payload_id(payload, key, label):
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AccountingError(f"{label}不能为空", 422)
    return value.strip()


def _payload_text(payload, key, label, max_length):
    value = payload.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise AccountingError(f"{label}必须为文本", 422)
    value = value.strip()
    if len(value) > max_length:
        raise AccountingError(f"{label}不能超过 {max_length} 个字", 422)
    return value


def _payload_confirmed(payload):
    value = payload.get("confirmed")
    if value is not True and value is not False:
        raise AccountingError("外部事实核验必须显式确认（confirmed=true）", 422)
    return value


def _payload_decision(payload):
    value = payload.get("decision")
    if value not in DECISIONS:
        raise AccountingError("核验决定只能是 verified、rejected 或 revoked", 422)
    return value


# ---- verification rows -------------------------------------------------


def _effective_rows(rows):
    superseded = {row["supersedes_id"] for row in rows if row["supersedes_id"]}
    return [row for row in rows if row["id"] not in superseded]


def _effective_for(rows):
    live = _effective_rows(rows)
    if not live:
        return None
    return sorted(live, key=lambda row: (row["verified_at"], row["id"]))[-1]


def _effective_groups(rows):
    groups: dict[tuple, list] = {}
    for row in rows:
        groups.setdefault((row["receipt_id"], row["target_kind"]), []).append(row)
    return {key: _effective_for(items) for key, items in groups.items()}


def present_verification(row) -> dict:
    amount = int(row["amount_cents"])
    return {
        "id": row["id"],
        "firm_id": row["firm_id"],
        "company_id": row["company_id"],
        "book_id": row["book_id"],
        "period": row["period"],
        "target_kind": row["target_kind"],
        "target_kind_label": TARGET_KIND_LABELS.get(row["target_kind"], row["target_kind"]),
        "decision": row["decision"],
        "receipt_id": row["receipt_id"],
        "receipt_type": row["receipt_type"],
        "return_id": row["return_id"],
        "return_version_no": int(row["return_version_no"]),
        "return_fingerprint": row["return_fingerprint"],
        "receipt_amount_cents": int(row["receipt_amount_cents"]),
        "amount_cents": amount,
        "amount": cents_to_money(amount),
        "return_total_cents": int(row["return_total_cents"]),
        "bank_line_id": row["bank_line_id"],
        "checks": _loads(row["checks_json"], []),
        "failed": _loads(row["failed_json"], []),
        "note": row["note"],
        "supersedes_id": row["supersedes_id"],
        "verified_by": row["verified_by"],
        "verified_at": row["verified_at"],
    }


def _insert_verification(
    conn,
    actor,
    book,
    receipt,
    ret,
    *,
    target_kind,
    decision,
    checks,
    failed,
    note,
    bank_line_id,
    supersedes_id,
    amount_cents,
):
    row_id = str(uuid4())
    conn.execute(
        "INSERT INTO tax_external_verifications(id,firm_id,company_id,book_id,period,"
        "target_kind,return_id,receipt_id,receipt_type,bank_line_id,return_version_no,"
        "return_fingerprint,receipt_amount_cents,amount_cents,return_total_cents,decision,"
        "checks_json,failed_json,note,supersedes_id,verified_by,verified_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            row_id,
            book["firm_id"],
            book["company_id"],
            book["id"],
            book["period"],
            target_kind,
            ret["id"],
            receipt["id"],
            receipt["receipt_type"],
            bank_line_id,
            int(ret["version_no"]),
            ret["fingerprint"],
            int(receipt["amount_cents"]),
            int(amount_cents),
            int(ret["total_cents"]),
            decision,
            _encode(checks),
            _encode(failed),
            note,
            supersedes_id,
            actor.user_id,
            now(),
        ),
    )
    return row_id


# ---- read-side helpers -------------------------------------------------


def _latest_workpaper(conn, book_id, period):
    return conn.execute(
        "SELECT * FROM tax_workpapers WHERE book_id=? AND period=? ORDER BY version DESC LIMIT 1",
        (book_id, period),
    ).fetchone()


def _latest_return(conn, book_id, period, tax_kind):
    return conn.execute(
        "SELECT * FROM tax_return_runs WHERE book_id=? AND period=? AND tax_kind=? "
        "ORDER BY version_no DESC, id DESC LIMIT 1",
        (book_id, period, tax_kind),
    ).fetchone()


def _duplicate_refs(conn, book_id, period, tax_kind, receipt_type):
    rows = conn.execute(
        "SELECT rc.external_ref AS external_ref FROM tax_filing_receipts rc "
        "JOIN tax_return_runs t ON t.id=rc.return_id "
        "WHERE rc.book_id=? AND rc.period=? AND t.tax_kind=? AND rc.receipt_type=?",
        (book_id, period, tax_kind, receipt_type),
    ).fetchall()
    counts: dict[str, int] = {}
    for row in rows:
        key = (row["external_ref"] or "").strip().upper()
        counts[key] = counts.get(key, 0) + 1
    return {key for key, count in counts.items() if count > 1}


def _verified_payment_receipts(conn, ret, exclude_receipt_id=None):
    duplicate_refs = _duplicate_refs(
        conn, ret["book_id"], ret["period"], ret["tax_kind"], "payment"
    )
    rows = conn.execute(
        "SELECT * FROM tax_external_verifications WHERE return_id=? AND target_kind='payment_receipt'",
        (ret["id"],),
    ).fetchall()
    valid = []
    for (receipt_id, _), row in _effective_groups(rows).items():
        if row is None or row["decision"] != "verified" or receipt_id == exclude_receipt_id:
            continue
        if int(row["return_version_no"]) != int(ret["version_no"]):
            continue
        if row["return_fingerprint"] != ret["fingerprint"]:
            continue
        receipt = conn.execute(
            "SELECT * FROM tax_filing_receipts WHERE id=?", (receipt_id,)
        ).fetchone()
        if receipt is None or receipt["receipt_type"] != "payment":
            continue
        if (receipt["external_ref"] or "").strip().upper() in duplicate_refs:
            continue
        valid.append((row, receipt))
    return valid


def _bank_line_with_book(conn, line_id):
    return conn.execute(
        "SELECT l.*, b.firm_id AS book_firm_id, b.company_id AS book_company_id, "
        "b.period AS book_period FROM bank_statement_lines l "
        "JOIN books b ON b.id=l.book_id WHERE l.id=?",
        (line_id,),
    ).fetchone()


def _bank_line_direction_problem(conn, line):
    """按统一带符号口径校验银行流水真实收支方向。

    银行流水 amount_cents 正数为收入（流入）、负数为支出（流出）。缴款资金证据
    只接受支出方向；若存在写回元数据（writeoff_statement_meta），其方向、带符号
    金额与正数量级必须与流水一致。返回 None 表示可确认是支出（流出），否则返回
    inflow / unknown / inconsistent。任何情况下都不对两方向取绝对值猜测。
    """
    amount = int(line["amount_cents"])
    if amount == 0:
        return "unknown"
    if amount > 0:
        return "inflow"
    meta = conn.execute(
        "SELECT * FROM writeoff_statement_meta WHERE line_id=?", (line["id"],)
    ).fetchone()
    if meta is None:
        return None
    if (
        meta["firm_id"] != line["book_firm_id"]
        or meta["company_id"] != line["book_company_id"]
        or meta["book_id"] != line["book_id"]
        or meta["direction"] != "out"
        or int(meta["signed_cents"]) != amount
        or int(meta["amount_cents"]) != -amount
    ):
        return "inconsistent"
    return None


def _payment_fund_line_problem(conn, line, receipt):
    """写侧与读侧统一口径：方向、金额量级与有效缴款回执必须一致。"""
    problem = _bank_line_direction_problem(conn, line)
    if problem is not None:
        return problem
    if receipt is None or receipt["receipt_type"] != "payment":
        return "receipt_type"
    amount = int(receipt["amount_cents"])
    if amount <= 0 or -int(line["amount_cents"]) != amount:
        return "amount"
    return None


def _verified_payment_funds(conn, ret, valid_receipt_ids):
    rows = conn.execute(
        "SELECT * FROM tax_external_verifications WHERE return_id=? AND target_kind='payment_fund'",
        (ret["id"],),
    ).fetchall()
    valid = []
    for (receipt_id, _), row in _effective_groups(rows).items():
        if row is None or row["decision"] != "verified":
            continue
        if receipt_id not in valid_receipt_ids:
            continue
        if int(row["return_version_no"]) != int(ret["version_no"]):
            continue
        if row["return_fingerprint"] != ret["fingerprint"]:
            continue
        line = _bank_line_with_book(conn, row["bank_line_id"])
        if line is None or line["status"] == "excluded":
            continue
        if line["book_id"] != ret["book_id"] or line["book_period"] != ret["period"]:
            continue
        receipt = conn.execute(
            "SELECT * FROM tax_filing_receipts WHERE id=?", (receipt_id,)
        ).fetchone()
        if _payment_fund_line_problem(conn, line, receipt) is not None:
            continue
        # 余额约束 amount_cents>=0 统一存回执金额量级（正值）；与流水符号/回执不一致的
        # 历史错误核验行保留原记录，但不计入有效累计，避免错误结论继续驱动已缴款口径。
        if int(row["amount_cents"]) <= 0 or int(row["amount_cents"]) != int(
            receipt["amount_cents"]
        ):
            continue
        valid.append((row, line))
    return valid


def _receipt_view(row) -> dict:
    return {
        "id": row["id"],
        "return_id": row["return_id"],
        "return_version_no": int(row["return_version_no"]),
        "return_fingerprint": row["return_fingerprint"],
        "receipt_type": row["receipt_type"],
        "external_ref": row["external_ref"],
        "occurred_at": row["occurred_at"],
        "amount_cents": int(row["amount_cents"]),
        "amount": cents_to_money(int(row["amount_cents"])),
        "note": row["note"],
        "source": row["source"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
    }


def _run_brief(row) -> dict:
    if row is None:
        return None
    return {
        "id": row["id"],
        "tax_kind": row["tax_kind"],
        "version_no": int(row["version_no"]),
        "status": row["status"],
        "fingerprint": row["fingerprint"],
        "total_cents": int(row["total_cents"]),
        "confirmed_by": row["confirmed_by"],
        "confirmed_at": row["confirmed_at"],
        "confirmed_note": row["confirm_note"],
        "template_key": row["template_key"],
        "template_version_no": int(row["template_version_no"]),
        "line_count": int(row["line_count"]),
    }


def _verification_fact(receipt, row) -> dict:
    return {
        "id": row["id"],
        "target_kind": row["target_kind"],
        "decision": row["decision"],
        "verified_by": row["verified_by"],
        "verified_at": row["verified_at"],
        "note": row["note"],
        "amount_cents": int(row["amount_cents"]),
        "receipt_id": receipt["id"],
        "external_ref": receipt["external_ref"],
        "occurred_at": receipt["occurred_at"],
        "return_version_no": int(row["return_version_no"]),
        "return_fingerprint": row["return_fingerprint"],
        "supersedes_id": row["supersedes_id"],
    }


def _stage(key, status, *, evidence_source="", evidence="", reason="", action=None) -> dict:
    item = {
        "key": key,
        "label": STAGE_LABELS[key],
        "status": status,
        "done": status == "done",
        "evidence_source": evidence_source,
        "evidence": evidence,
        "reason": reason,
    }
    if action is not None and status in ("pending", "blocked"):
        item["action"] = action
    return item


def _act(permission, tab, label) -> dict:
    return {"kind": "open_tax_workbench", "permission": permission, "tab": tab, "label": label}


def _evidence(kind, object_id, label, detail="") -> dict:
    return {"type": kind, "id": object_id, "label": label, "detail": detail}


EXTERNAL_REASONS = {
    "verified": "外部申报回执已通过独立复核人核验，回执版本与当前已确认申报表一致",
    "unverified": "已登记外部申报回执，但尚未通过独立复核人核验；登记或本地确认不等同于已申报",
    "stale": "已核验的外部申报回执属于旧版申报表或与其他回执编号重复，需按最新已确认版本重新登记并核验；不能作为已申报事实",
    "rejected": "外部申报回执核验未通过，不能作为已申报事实",
    "revoked": "外部申报回执核验已撤销，不能作为已申报事实",
    "missing": "尚无经独立复核人核验的外部申报回执；本地确认不等同于已申报，不能作为外部申报事实",
}


# ---- projection: vat / surtax -----------------------------------------


def _filing_status(wp, ret, history, filings, receipts, valid, external_state, duplicates):
    """Cross-check the current manual record against independently verified receipts.

    Payment evidence never proves filing. Superseded references are retained for
    audit only, even when their original verification remains in the ledger.
    """
    changed = any(not row["current"] for row in history)
    current_refs = {row["external_ref"] for row in filings}
    outdated = {row["external_ref"] for row in history if not row["current"]}
    if ret is not None and (
        wp is None
        or wp["id"] != ret["workpaper_id"]
        or wp["version"] != ret["workpaper_version"]
        or wp["source_digest"] != ret["workpaper_source_digest"]
        or wp["status"] != "reviewed"
    ):
        return "difference", "底稿已更新，请核对最新底稿和申报表版本"
    if changed and not current_refs:
        return "corrected", "本期申报登记已作废，旧回执不能继续作为申报依据"
    if len(filings) > 1 or any(
        row["amount_check"] == "mismatch"
        or (
            wp is not None
            and (row["workpaper_id"] != wp["id"] or row["workpaper_digest"] != wp["source_digest"])
        )
        for row in filings
    ):
        return "difference", "申报登记存在多个有效版本或与本期底稿不一致，请核对办理记录"
    active = [rc for rc in receipts if rc["external_ref"] not in outdated]
    if any(
        rc["amount_cents"] != ret["total_cents"] or rc["external_ref"].strip().upper() in duplicates
        for rc in active
    ):
        return "difference", "回执金额与申报表不一致或编号重复，请核对回执"
    if len(active) > 1 or (
        active and current_refs and active[0]["external_ref"] not in current_refs
    ):
        return "difference", "申报回执与当前人工登记不能唯一对应，请核对编号"
    if changed and not active:
        return "corrected", "本期申报登记已更正，请补充更正后的回执并独立核验"
    if valid:
        if filings and any(row["verified_by"] == filings[0]["registered_by"] for _, row in valid):
            return "difference", "核验人与申报登记人相同，请交另一位复核人核对"
        return "verified", ""
    if external_state in ("stale", "rejected", "revoked"):
        return "difference", ""
    if filings or active:
        return "registered", ""
    return ("unregistered" if wp is not None or ret is not None else "unexamined"), ""


def _vat_like_fact(conn, book, period, kind, ctx):
    wp = ctx["workpaper"]
    all_returns = ctx["returns"]
    latest_returns = ctx["latest_returns"]
    ret = latest_returns.get(kind)
    all_versions = sorted(
        [row for row in all_returns if row["tax_kind"] == kind],
        key=lambda row: int(row["version_no"]),
    )
    receipts = ctx["receipts_by_return"].get(ret["id"], []) if ret is not None else []
    effective = ctx["effective_grouped"]
    duplicate_filing = ctx["duplicates"][(kind, "filing")]
    duplicate_payment = ctx["duplicates"][(kind, "payment")]

    confirmed = ret is not None and ret["status"] == "confirmed"
    total = int(ret["total_cents"]) if ret is not None else None

    # ---- external filing receipt state ----
    history = [item for item in ctx["filings"] if item["kind"] == kind]
    filing_rows = [item for item in history if item["current"]]
    retired_refs = {item["external_ref"] for item in history if not item["current"]}
    registrars = {item["external_ref"]: item["registered_by"] for item in filing_rows}
    current_filing_receipts = [
        rc
        for rc in receipts
        if rc["receipt_type"] == "filing" and rc["external_ref"] not in retired_refs
    ]
    pairs = []
    for receipt in current_filing_receipts:
        row = effective.get((receipt["id"], "filing_receipt"))
        if row is not None:
            pairs.append((receipt, row))
    valid_filing = []
    for receipt, row in pairs:
        if row["decision"] != "verified" or not confirmed:
            continue
        if row["return_id"] != ret["id"]:
            continue
        if int(row["return_version_no"]) != int(ret["version_no"]):
            continue
        if row["return_fingerprint"] != ret["fingerprint"]:
            continue
        if (receipt["external_ref"] or "").strip().upper() in duplicate_filing:
            continue
        valid_filing.append((receipt, row))
    verified_on_current = [row for _, row in pairs if row["decision"] == "verified"]
    rejected_on_current = [row for _, row in pairs if row["decision"] == "rejected"]
    revoked_on_current = [row for _, row in pairs if row["decision"] == "revoked"]

    old_verified = False
    for row in effective.values():
        if row is None or row["target_kind"] != "filing_receipt":
            continue
        if row["decision"] != "verified":
            continue
        if ctx["verification_return_kind"].get(row["return_id"]) != kind:
            continue
        if (
            ret is None
            or row["return_id"] != ret["id"]
            or int(row["return_version_no"]) != int(ret["version_no"])
            or row["return_fingerprint"] != ret["fingerprint"]
        ):
            old_verified = True
            break

    if confirmed and valid_filing:
        external_state = "verified"
    elif confirmed and verified_on_current:
        external_state = "stale"
    elif rejected_on_current:
        external_state = "rejected"
    elif revoked_on_current:
        external_state = "revoked"
    elif current_filing_receipts:
        external_state = "stale" if old_verified else "unverified"
    elif old_verified:
        external_state = "stale"
    else:
        external_state = "missing"

    external_reason = EXTERNAL_REASONS[external_state]
    if external_state == "unverified" and not confirmed:
        external_reason = (
            "已登记外部申报回执，但最新申报表尚未完成本地确认，且回执尚未通过独立复核人核验；"
            "尚不能作为已申报事实"
        )
    elif external_state == "missing" and not confirmed:
        external_reason = "本期尚无已确认的本地申报表，也尚无经独立复核人核验的外部申报回执"
    elif external_state == "stale" and confirmed and verified_on_current and not valid_filing:
        external_reason = (
            "已核验的外部回执存在重复编号或与最新已确认申报表版本不一致，"
            "需重新登记并核验；不能作为已申报事实"
        )
    # A rejected or withdrawn alternative remains in the audit record, but
    # cannot invalidate an independent, valid replacement receipt.
    inactive = {row["receipt_id"] for row in rejected_on_current + revoked_on_current}
    handling, mismatch = _filing_status(
        wp,
        ret,
        history,
        filing_rows,
        [rc for rc in current_filing_receipts if rc["id"] not in inactive],
        valid_filing,
        external_state,
        duplicate_filing,
    )
    if mismatch:
        valid_filing = []
        if external_state == "verified":
            external_state = "stale"
        external_reason = mismatch
    external_verified = external_state == "verified"
    filing_state = (
        "external_verified"
        if external_verified
        else ("local_confirmed_only" if confirmed else "not_confirmed")
    )
    latest_valid = [_verification_fact(receipt, row) for receipt, row in valid_filing]

    # ---- payments ----
    if confirmed:
        valid_pay = _verified_payment_receipts(conn, ret)
        valid_receipt_ids = {row["receipt_id"] for row, _ in valid_pay}
        funds = _verified_payment_funds(conn, ret, valid_receipt_ids)
    else:
        valid_pay, valid_receipt_ids, funds = [], set(), []
    verified_paid = sum(int(row["amount_cents"]) for row, _ in funds)
    # 只有经独立复核人核验通过的有效缴款回执才计入已登记缴款；
    # 仅由制单人登记但未核验的回执不得提前显示为已缴款登记。
    registered_paid = sum(int(row["amount_cents"]) for row, _ in valid_pay)
    if not confirmed:
        paid_state = "not_confirmed"
    elif total == 0:
        paid_state = "not_required"
    elif verified_paid >= total:
        paid_state = "paid_verified"
    elif registered_paid >= total:
        paid_state = "paid_unverified"
    elif registered_paid > 0:
        paid_state = "partial"
    else:
        paid_state = "unpaid"

    # ---- stages ----
    stages = {}
    wp_digest = ""
    if wp is not None:
        wp_digest = (
            f"底稿 v{wp['version']} 状态 {wp['status']}，增值税测算额 "
            f"{cents_to_money(int(wp['tax_cents']))}，附加税测算额 "
            f"{cents_to_money(int(wp['surtax_cents']))}"
        )
    stages["calculation"] = _stage(
        "calculation",
        "done" if wp is not None else "pending",
        evidence_source=f"tax_workpapers:{wp['id']}" if wp is not None else "",
        evidence=wp_digest,
        reason="" if wp is not None else "尚无税务底稿，请先生成税务底稿",
        action=_act("edit", "workpaper", "生成税务底稿"),
    )
    reviewed_wp = wp is not None and wp["status"] == "reviewed"
    stages["review"] = _stage(
        "review",
        "done" if reviewed_wp else "pending",
        evidence_source=f"tax_workpapers:{wp['id']}" if wp is not None else "",
        evidence=(
            f"底稿 v{wp['version']} 已独立复核，复核人 {wp['reviewed_by']}" if reviewed_wp else ""
        ),
        reason=(
            ""
            if reviewed_wp
            else (
                f"最新税务底稿 v{wp['version']} 尚未独立复核" if wp is not None else "尚无税务底稿"
            )
        ),
        action=_act("review", "workpaper", "独立复核税务底稿"),
    )
    stages["local_return"] = _stage(
        "local_return",
        "done" if confirmed else "pending",
        evidence_source=f"tax_return_runs:{ret['id']}" if ret is not None else "",
        evidence=(
            f"{KIND_LABELS[kind]}申报表 v{ret['version_no']} 已本地确认，确认人 {ret['confirmed_by']}，"
            f"应纳税额 {cents_to_money(total)}"
            if confirmed
            else ""
        ),
        reason=(
            ""
            if confirmed
            else (
                f"最新申报表版本 v{ret['version_no']} 尚未完成本地确认（当前状态 {ret['status']}）"
                if ret is not None
                else "尚未生成申报表"
            )
        ),
        action=(
            _act("review", "return", "独立确认申报表")
            if ret is not None
            else _act("edit", "return", "生成申报表")
        ),
    )
    stages["manual_filing"] = _stage(
        "manual_filing",
        "done" if filing_rows else "pending",
        evidence_source=(
            "tax_filings:" + ",".join(str(item["id"]) for item in filing_rows)
            if filing_rows
            else ""
        ),
        evidence=(
            "人工登记："
            + "、".join(f"{item['external_ref']}（{item['status_label']}）" for item in filing_rows)
            if filing_rows
            else ""
        ),
        reason="" if filing_rows else "尚未完成人工申报登记（系统不代申报、不自动确认申报成功）",
        action=_act("review", "filing", "登记申报结果"),
    )
    stages["external_receipt"] = _stage(
        "external_receipt",
        "done" if external_verified else "pending",
        evidence_source=(
            "tax_external_verifications:" + ",".join(str(row["id"]) for _, row in valid_filing)
            if valid_filing
            else (
                "tax_filing_receipts:" + ",".join(str(rc["id"]) for rc in current_filing_receipts)
                if current_filing_receipts
                else ""
            )
        ),
        evidence=(
            f"外部申报回执已核验："
            + "、".join(
                f"{rc['external_ref']}（核验人 {row['verified_by']}）" for rc, row in valid_filing
            )
            if external_verified
            else ""
        ),
        reason="" if external_verified else external_reason,
        action=(
            _act("review", "receipt", "核验申报回执")
            if current_filing_receipts
            else _act("edit", "receipt", "补充申报回执")
        ),
    )
    payment_receipts = [rc for rc in receipts if rc["receipt_type"] == "payment"]
    if not confirmed:
        pay_status, pay_reason, pay_evidence = (
            "pending",
            "尚未完成本地申报表确认，不能登记缴款完成情况",
            "",
        )
    elif total == 0:
        pay_status, pay_reason, pay_evidence = (
            "not_applicable",
            "应纳税额为 0，无需缴款登记",
            "",
        )
    elif registered_paid >= total:
        pay_status = "done"
        pay_reason = ""
        pay_evidence = f"已登记缴款回执合计 {cents_to_money(registered_paid)}，应纳税额 {cents_to_money(total)}"
    elif registered_paid > 0:
        pay_status = "pending"
        pay_reason = (
            f"已登记缴款回执合计 {cents_to_money(registered_paid)}，"
            f"尚未覆盖应纳税额 {cents_to_money(total)}"
        )
        pay_evidence = ""
    else:
        pay_status = "pending"
        pay_reason = f"应纳税额 {cents_to_money(total)}，尚未登记缴款回执"
        pay_evidence = ""
    stages["payment_registration"] = _stage(
        "payment_registration",
        pay_status,
        evidence_source=(
            "tax_filing_receipts:" + ",".join(str(rc["id"]) for rc in payment_receipts)
            if payment_receipts
            else ""
        ),
        evidence=pay_evidence,
        reason=pay_reason,
        action=_act("edit", "receipt", "登记缴款回执"),
    )
    fund_rows = [row for row, _ in funds]
    if not confirmed:
        fund_status, fund_reason, fund_evidence = (
            "pending",
            "尚未完成本地申报表确认，不能核验缴款资金",
            "",
        )
    elif total == 0:
        fund_status, fund_reason, fund_evidence = (
            "not_applicable",
            "应纳税额为 0，无需缴款资金核验",
            "",
        )
    elif verified_paid >= total:
        fund_status = "done"
        fund_reason = ""
        fund_evidence = (
            f"已核验缴款资金 {cents_to_money(verified_paid)}，应纳税额 {cents_to_money(total)}"
        )
    elif verified_paid > 0:
        fund_status = "pending"
        fund_reason = (
            f"已核验缴款资金 {cents_to_money(verified_paid)}，"
            f"尚未覆盖应纳税额 {cents_to_money(total)}"
        )
        fund_evidence = ""
    else:
        fund_status = "pending"
        fund_reason = f"应纳税额 {cents_to_money(total)}，缴款资金尚未通过独立核验"
        fund_evidence = ""
    stages["fund_verification"] = _stage(
        "fund_verification",
        fund_status,
        evidence_source=(
            "tax_external_verifications:" + ",".join(str(row["id"]) for row in fund_rows)
            if fund_rows
            else ""
        ),
        evidence=fund_evidence,
        reason=fund_reason,
        action=_act("review", "receipt", "核验缴款资金"),
    )

    # ---- pending manual work ----
    pending_manual = []
    if not reviewed_wp:
        pending_manual.append("生成并独立复核税务底稿")
    if not confirmed:
        pending_manual.append("由非编制人确认本地申报表")
    if not external_verified:
        pending_manual.extend(
            [
                "人工在电子税务局完成申报后登记外部申报回执",
                "由独立复核人核验外部申报回执（登记不等于已申报）",
            ]
        )
    if total is not None and total > 0 and verified_paid < total:
        pending_manual.extend(
            [
                "登记缴款回执并核对银行流水",
                "由独立复核人核验缴款回执与缴款资金",
            ]
        )
    # ---- evidence sources ----
    evidence_sources = []
    if wp is not None:
        evidence_sources.append(
            _evidence("tax_workpaper", wp["id"], "税务底稿", f"v{wp['version']} {wp['status']}")
        )
    for version in all_versions:
        evidence_sources.append(
            _evidence(
                "tax_return",
                version["id"],
                f"{KIND_LABELS[kind]}申报表",
                f"v{version['version_no']} {version['status']}",
            )
        )
    for receipt in receipts:
        evidence_sources.append(
            _evidence(
                "tax_filing_receipt",
                receipt["id"],
                f"{'申报' if receipt['receipt_type'] == 'filing' else '缴款'}回执",
                f"{receipt['external_ref']} {cents_to_money(int(receipt['amount_cents']))}",
            )
        )
    for key, row in sorted(
        effective.items(), key=lambda item: (item[1]["verified_at"], item[1]["id"])
    ):
        if row is None or row["receipt_id"] not in ctx["receipt_ids"]:
            continue
        evidence_sources.append(
            _evidence(
                "tax_external_verification",
                row["id"],
                row["target_kind"],
                f"{row['decision']} by {row['verified_by']}",
            )
        )
    for item in filing_rows:
        evidence_sources.append(
            _evidence(
                "tax_filing",
                item["id"],
                "人工申报登记",
                f"{item['external_ref']} {item['status']}",
            )
        )
    # de-duplicate evidence objects while keeping order
    seen = set()
    unique_evidence = []
    for item in evidence_sources:
        marker = (item["type"], item["id"])
        if marker in seen:
            continue
        seen.add(marker)
        unique_evidence.append(item)

    return {
        "kind": kind,
        "handling": handling,
        "label": KIND_LABELS[kind],
        "supported": True,
        "supported_items": [
            "版本化申报表模板、计税依据与本地确认（tax_return_runs）",
            "人工登记/导入的外部申报与缴款回执（tax_filing_receipts）",
            "独立复核人外部事实核验记录（tax_external_verifications，仅追加）",
        ],
        "pending_manual": pending_manual,
        "stages": stages,
        "stage_order": list(STAGE_ORDER),
        "local_confirmed": confirmed,
        "return_id": ret["id"] if ret is not None else None,
        "return_version_no": int(ret["version_no"]) if ret is not None else None,
        "return_status": ret["status"] if ret is not None else None,
        "return_total_cents": total,
        "return_fingerprint": ret["fingerprint"] if ret is not None else "",
        "return": _run_brief(ret),
        "receipts": [
            {
                **_receipt_view(receipt),
                "registered_by": registrars.get(receipt["external_ref"]),
                "superseded": receipt["external_ref"] in retired_refs,
            }
            if receipt["receipt_type"] == "filing"
            else _receipt_view(receipt)
            for receipt in receipts
        ],
        "external_verified": external_verified,
        "external_state": external_state,
        "external_state_label": EXTERNAL_STATE_LABELS[external_state],
        "external_reason": external_reason,
        "filing_state": filing_state,
        "filing_state_label": FILING_STATE_LABELS[filing_state],
        "paid_state": paid_state,
        "paid_state_label": PAID_STATE_LABELS[paid_state],
        "registered_paid_cents": registered_paid,
        "verified_paid_cents": verified_paid,
        "latest_valid": latest_valid,
        "evidence_sources": unique_evidence,
    }


# ---- projection: stamp duty -------------------------------------------


def _stamp_duty_fact(conn, book, period):
    run = conn.execute(
        "SELECT * FROM stamp_duty_runs WHERE book_id=? AND period=? ORDER BY version_no DESC, id DESC LIMIT 1",
        (book["id"], period),
    ).fetchone()
    records = (
        conn.execute(
            "SELECT * FROM stamp_duty_filings WHERE run_id=? ORDER BY created_at, id",
            (run["id"],),
        ).fetchall()
        if run is not None
        else []
    )
    filing_records = [row for row in records if row["record_type"] == "filing"]
    payment_records = [row for row in records if row["record_type"] == "payment"]
    reviewed = run is not None and run["status"] == "reviewed"
    total = int(run["total_cents"]) if run is not None else None
    registered_paid = sum(int(row["amount_cents"]) for row in payment_records)

    stages = {}
    stages["calculation"] = _stage(
        "calculation",
        "done" if run is not None else "pending",
        evidence_source=f"stamp_duty_runs:{run['id']}" if run is not None else "",
        evidence=(
            f"印花税底稿 v{run['version_no']}，合同 {run['contract_count']} 份，"
            f"应纳税额 {cents_to_money(total)}"
            if run is not None
            else ""
        ),
        reason="" if run is not None else "尚无印花税计算底稿（需在印花税模块生成并独立复核）",
        action=_act("edit", "stamp_duty", "生成印花税计算底稿"),
    )
    stages["review"] = _stage(
        "review",
        "done" if reviewed else "pending",
        evidence_source=f"stamp_duty_runs:{run['id']}" if run is not None else "",
        evidence=(
            f"印花税底稿 v{run['version_no']} 已独立复核，复核人 {run['reviewed_by']}"
            if reviewed
            else ""
        ),
        reason=(
            ""
            if reviewed
            else (
                f"最新印花税底稿 v{run['version_no']} 尚未独立复核"
                if run is not None
                else "尚无印花税计算底稿"
            )
        ),
        action=_act("review", "stamp_duty", "独立复核印花税底稿"),
    )
    stages["local_return"] = _stage(
        "local_return",
        "done" if reviewed else "pending",
        evidence_source=f"stamp_duty_runs:{run['id']}" if run is not None else "",
        evidence=(
            f"印花税底稿 v{run['version_no']} 已独立复核（视为本系统本地确认）" if reviewed else ""
        ),
        reason=(
            ""
            if reviewed
            else (
                f"最新印花税底稿 v{run['version_no']} 尚未完成独立复核"
                if run is not None
                else "尚无印花税计算底稿"
            )
        ),
        action=_act("review", "stamp_duty", "独立复核印花税底稿"),
    )
    stages["manual_filing"] = _stage(
        "manual_filing",
        "done" if filing_records else "pending",
        evidence_source=(
            "stamp_duty_filings:" + ",".join(str(row["id"]) for row in filing_records)
            if filing_records
            else ""
        ),
        evidence=(
            "人工登记："
            + "、".join(f"{row['external_ref']}（{row['occurred_on']}）" for row in filing_records)
            if filing_records
            else ""
        ),
        reason="" if filing_records else "尚未人工登记印花税申报回执（系统不代申报）",
        action=_act("edit", "stamp_duty", "人工登记印花税申报回执"),
    )
    stages["external_receipt"] = _stage(
        "external_receipt",
        "pending",
        reason=("印花税外部申报回执尚未接入独立核验，系统仅记录人工登记，不将其标记为已申报事实"),
        action=_act("review", "stamp_duty", "人工核对印花税申报回执原件"),
    )
    if not reviewed:
        pay_status, pay_reason, pay_evidence = (
            "pending",
            "印花税底稿尚未复核，不能登记缴款完成情况",
            "",
        )
    elif total == 0:
        pay_status, pay_reason, pay_evidence = (
            "not_applicable",
            "印花税应纳税额为 0，无需缴款登记",
            "",
        )
    elif registered_paid >= total:
        pay_status = "done"
        pay_reason = ""
        pay_evidence = f"已人工登记缴款回执合计 {cents_to_money(registered_paid)}，应纳税额 {cents_to_money(total)}"
    elif registered_paid > 0:
        pay_status = "pending"
        pay_reason = (
            f"已人工登记缴款回执合计 {cents_to_money(registered_paid)}，"
            f"尚未覆盖应纳税额 {cents_to_money(total)}"
        )
        pay_evidence = ""
    else:
        pay_status = "pending"
        pay_reason = f"印花税应纳税额 {cents_to_money(total)}，尚未人工登记缴款回执"
        pay_evidence = ""
    stages["payment_registration"] = _stage(
        "payment_registration",
        pay_status,
        evidence_source=(
            "stamp_duty_filings:" + ",".join(str(row["id"]) for row in payment_records)
            if payment_records
            else ""
        ),
        evidence=pay_evidence,
        reason=pay_reason,
        action=_act("edit", "stamp_duty", "人工登记印花税缴款回执"),
    )
    stages["fund_verification"] = _stage(
        "fund_verification",
        "pending",
        reason="印花税缴款资金核验尚未接入独立核验，系统不把人工登记当作资金核验",
        action=_act("review", "stamp_duty", "人工核对印花税缴款资金流水"),
    )

    if not reviewed:
        filing_state = "not_confirmed"
    else:
        filing_state = "local_confirmed_only"
    if not reviewed:
        paid_state = "not_confirmed"
    elif total == 0:
        paid_state = "not_required"
    elif registered_paid >= total:
        paid_state = "paid_unverified"
    elif registered_paid > 0:
        paid_state = "partial"
    else:
        paid_state = "unpaid"

    pending_manual = []
    if not reviewed:
        pending_manual.append("生成并独立复核印花税计算底稿")
    pending_manual.extend(
        [
            "人工在电子税务局完成印花税申报后登记申报回执",
            "人工核对印花税申报回执原件（系统未接入独立核验）",
        ]
    )
    if run is not None and total is not None and total > 0 and registered_paid < total:
        pending_manual.extend(
            [
                "人工登记印花税缴款回执",
                "人工核对印花税缴款银行流水（系统未接入资金核验）",
            ]
        )

    evidence_sources = []
    if run is not None:
        evidence_sources.append(
            _evidence(
                "stamp_duty_run",
                run["id"],
                "印花税底稿",
                f"v{run['version_no']} {run['status']}",
            )
        )
    for row in records:
        evidence_sources.append(
            _evidence(
                "stamp_duty_filing",
                row["id"],
                "印花税人工登记",
                f"{row['record_type']} {row['external_ref']}",
            )
        )

    return {
        "kind": "stamp_duty",
        "handling": (
            "difference"
            if len(filing_records) > 1
            or any(row["amount_cents"] != total for row in filing_records)
            else "registered"
            if filing_records
            else "unregistered"
            if run is not None
            else "unexamined"
        ),
        "label": KIND_LABELS["stamp_duty"],
        "supported": False,
        "supported_items": [
            "复用印花税模块的合同、税目映射与已复核计算底稿（stamp_duty_runs）",
            "人工登记的申报/缴款记录（stamp_duty_filings），仅作登记事实不作为已核验外部事实",
        ],
        "pending_manual": pending_manual,
        "stages": stages,
        "stage_order": list(STAGE_ORDER),
        "local_confirmed": reviewed,
        "return_id": None,
        "return_version_no": (int(run["version_no"]) if run is not None else None),
        "return_status": run["status"] if run is not None else None,
        "return_total_cents": total,
        "return_fingerprint": run["fingerprint"] if run is not None else "",
        "return": None,
        "stamp_duty_run": (
            {
                "id": run["id"],
                "version_no": int(run["version_no"]),
                "status": run["status"],
                "fingerprint": run["fingerprint"],
                "total_cents": int(run["total_cents"]),
                "contract_count": int(run["contract_count"]),
                "reviewed_by": run["reviewed_by"],
                "reviewed_at": run["reviewed_at"],
            }
            if run is not None
            else None
        ),
        "receipts": [
            {
                "id": row["id"],
                "record_type": row["record_type"],
                "external_ref": row["external_ref"],
                "occurred_on": row["occurred_on"],
                "amount_cents": int(row["amount_cents"]),
                "amount": cents_to_money(int(row["amount_cents"])),
                "note": row["note"],
                "created_by": row["created_by"],
                "created_at": row["created_at"],
            }
            for row in records
        ],
        "external_verified": False,
        "external_state": "missing",
        "external_state_label": EXTERNAL_STATE_LABELS["missing"],
        "external_reason": (
            "印花税外部申报回执尚未接入独立核验，系统不将人工登记或本地计算称为已申报事实"
        ),
        "filing_state": filing_state,
        "filing_state_label": FILING_STATE_LABELS[filing_state],
        "paid_state": paid_state,
        "paid_state_label": PAID_STATE_LABELS[paid_state],
        "registered_paid_cents": registered_paid,
        "verified_paid_cents": 0,
        "latest_valid": [],
        "evidence_sources": evidence_sources,
    }


# ---- projection: corporate income tax ---------------------------------


def _cit_fact():
    pending = {
        "calculation": (
            "企业所得税预缴依赖本期利润与纳税调整，尚未形成可复核预缴底稿；系统不推算税率或税额",
            "按税法口径人工测算并复核企业所得税预缴",
        ),
        "review": ("企业所得税预缴底稿尚未复核", "独立复核企业所得税预缴底稿"),
        "local_return": (
            "企业所得税预缴申报表未纳入本工作台（仅支持增值税与附加税费的本地申报表）",
            "在电子税务局人工确认企业所得税预缴申报表",
        ),
        "manual_filing": (
            "企业所得税预缴需人工在电子税务局办理，系统不代申报",
            "人工完成企业所得税预缴申报",
        ),
        "external_receipt": (
            "尚无经独立核验的企业所得税预缴外部申报回执（系统未接入独立核验）",
            "人工取得并核对企业所得税预缴外部申报回执",
        ),
        "payment_registration": (
            "尚未人工登记企业所得税预缴缴款回执",
            "人工登记企业所得税预缴缴款回执",
        ),
        "fund_verification": (
            "企业所得税预缴缴款资金核验未纳入本工作台",
            "人工核对企业所得税预缴缴款银行流水",
        ),
    }
    stages = {}
    for key in STAGE_ORDER:
        reason, _ = pending[key]
        stages[key] = _stage(
            key,
            "pending",
            reason=reason,
            action=_act("edit", "accrual", "核对所得税计提") if key == "calculation" else None,
        )
    return {
        "kind": "cit",
        "handling": "unexamined",
        "label": KIND_LABELS["cit"],
        "supported": False,
        "supported_items": [
            "仅可参考已复核税务底稿与财务报表数据（人工测算，不自动计算企业所得税）"
        ],
        "pending_manual": [
            "按税法口径人工测算并复核企业所得税预缴",
            "通过电子税务局人工申报",
            "人工登记外部申报回执与缴款回执并核对银行流水",
        ],
        "stages": stages,
        "stage_order": list(STAGE_ORDER),
        "local_confirmed": False,
        "return_id": None,
        "return_version_no": None,
        "return_status": None,
        "return_total_cents": None,
        "return_fingerprint": "",
        "return": None,
        "receipts": [],
        "external_verified": False,
        "external_state": "missing",
        "external_state_label": EXTERNAL_STATE_LABELS["missing"],
        "external_reason": (
            "企业所得税预缴尚无经独立核验的外部申报回执；系统未接入该税种的申报表与回执核验"
        ),
        "filing_state": "not_confirmed",
        "filing_state_label": FILING_STATE_LABELS["not_confirmed"],
        "paid_state": "not_confirmed",
        "paid_state_label": PAID_STATE_LABELS["not_confirmed"],
        "registered_paid_cents": 0,
        "verified_paid_cents": 0,
        "latest_valid": [],
        "evidence_sources": [],
    }


def _summary(kinds) -> dict:
    external = [kind for kind in ("vat", "surtax") if kinds[kind]["external_verified"]]
    local_only = [
        kind for kind in KIND_ORDER if kinds[kind]["filing_state"] == "local_confirmed_only"
    ]
    not_confirmed = [kind for kind in KIND_ORDER if kinds[kind]["filing_state"] == "not_confirmed"]
    return {
        "external_verified_kinds": external,
        "local_confirmed_only_kinds": local_only,
        "not_confirmed_kinds": not_confirmed,
        "vat_external_verified": kinds["vat"]["external_verified"],
        "surtax_external_verified": kinds["surtax"]["external_verified"],
        "external_filing_verified": (
            kinds["vat"]["external_verified"] and kinds["surtax"]["external_verified"]
        ),
        "pending_manual_kinds": [kind for kind in KIND_ORDER if kinds[kind]["pending_manual"]],
        "supported_kinds": ["vat", "surtax"],
        "auto_filing": False,
        "auto_payment": False,
    }


def project(conn, book, period) -> dict:
    """统一税务事实投影：读多表只读汇总，不写库、不改变任何权威状态。"""
    from ..tax.filings import filing_history

    workpaper = _latest_workpaper(conn, book["id"], period)
    returns = conn.execute(
        "SELECT * FROM tax_return_runs WHERE book_id=? AND period=? ORDER BY tax_kind, version_no, id",
        (book["id"], period),
    ).fetchall()
    latest_returns = {"vat": None, "surtax": None}
    for row in returns:
        latest_returns[row["tax_kind"]] = row
    receipts = conn.execute(
        "SELECT * FROM tax_filing_receipts WHERE book_id=? AND period=? ORDER BY created_at, id",
        (book["id"], period),
    ).fetchall()
    receipts_by_return: dict[str, list] = {}
    for row in receipts:
        receipts_by_return.setdefault(row["return_id"], []).append(row)
    verifications = conn.execute(
        "SELECT * FROM tax_external_verifications WHERE book_id=? AND period=? "
        "ORDER BY verified_at, id",
        (book["id"], period),
    ).fetchall()
    effective_grouped = _effective_groups(verifications)
    return_kind = {row["id"]: row["tax_kind"] for row in returns}
    duplicates = {
        (kind, rtype): _duplicate_refs(conn, book["id"], period, kind, rtype)
        for kind in ("vat", "surtax")
        for rtype in ("filing", "payment")
    }
    ctx = {
        "workpaper": workpaper,
        "returns": returns,
        "latest_returns": latest_returns,
        "receipts_by_return": receipts_by_return,
        "receipt_ids": {row["id"] for row in receipts},
        "effective_grouped": effective_grouped,
        "verification_return_kind": return_kind,
        "duplicates": duplicates,
        "filings": filing_history(conn, book["id"], period),
    }
    kinds = {
        "vat": _vat_like_fact(conn, book, period, "vat", ctx),
        "surtax": _vat_like_fact(conn, book, period, "surtax", ctx),
        "cit": _cit_fact(),
        "stamp_duty": _stamp_duty_fact(conn, book, period),
    }
    return {
        "book_id": book["id"],
        "company_id": book["company_id"],
        "period": period,
        "as_of": now(),
        "boundary": dict(BOUNDARY),
        "auto_filing": False,
        "auto_payment": False,
        "stages": [{"key": key, "label": label} for key, label in STAGES],
        "kinds": kinds,
        "summary": _summary(kinds),
    }


def verified_filing_fact(conn, book_id, period, tax_kind="vat") -> dict:
    """仅当外部申报回执经独立核验有效时，才给出已申报销项口径。"""
    if tax_kind not in ("vat", "surtax"):
        raise AccountingError("仅支持增值税与附加税费的申报口径", 422)
    book = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    base = {
        "available": False,
        "reason": None,
        "tax_kind": tax_kind,
        "amount_cents": None,
        "amount": None,
        "run": None,
        "latest_any": None,
        "line_sources": {},
        "external_verified": False,
        "external_state": "missing",
        "local_confirmation": None,
        "verification": None,
        "filing_receipt": None,
    }
    if book is None:
        base["reason"] = "账套不存在"
        return base
    facts = project(conn, book, period)
    fact = facts["kinds"][tax_kind]
    latest_any = _latest_return(conn, book_id, period, tax_kind)
    base["latest_any"] = _run_brief(latest_any)
    base["external_state"] = fact["external_state"]
    base["external_verified"] = fact["external_verified"]
    if latest_any is None:
        base["reason"] = (
            f"本期没有已确认的{KIND_LABELS[tax_kind]}申报表版本；系统不代申报，"
            "需先完成本地复核确认并取得经核验的外部申报回执"
        )
        return base
    if latest_any["status"] != "confirmed":
        base["reason"] = (
            f"最新{KIND_LABELS[tax_kind]}申报表版本 v{latest_any['version_no']} 尚未完成本地确认；"
            "本地确认不等同于已申报，不能作为申报口径"
        )
        return base
    base["local_confirmation"] = {
        "return_id": latest_any["id"],
        "version_no": int(latest_any["version_no"]),
        "fingerprint": latest_any["fingerprint"],
        "confirmed_by": latest_any["confirmed_by"],
        "confirmed_at": latest_any["confirmed_at"],
        "confirm_note": latest_any["confirm_note"],
        "total_cents": int(latest_any["total_cents"]),
    }
    run_brief = _run_brief(latest_any)
    if not fact["external_verified"]:
        base["reason"] = {
            "missing": (
                f"{KIND_LABELS[tax_kind]}申报表仅完成本地确认，尚无经独立核验的外部申报回执；"
                "本地确认不等同于已申报，不能作为申报口径"
            ),
            "unverified": (
                "已登记外部申报回执但尚未通过独立复核人核验；登记不等于已核验，不能作为已申报事实"
            ),
            "stale": (
                "已核验的外部回执属于旧版申报表或与其他回执编号重复，"
                "需按最新已确认版本重新登记并核验；不能作为已申报事实"
            ),
            "rejected": "外部申报回执核验未通过，不能作为已申报事实",
            "revoked": "外部申报回执核验已撤销，不能作为已申报事实",
        }[fact["external_state"]]
        return base
    lines = _loads(latest_any["lines_json"], [])
    values = [
        int(line.get("amount_cents", 0))
        for line in lines
        if isinstance(line, dict) and line.get("source") == "output_net"
    ]
    line_sources = {}
    for line in lines:
        if isinstance(line, dict) and isinstance(line.get("source"), str):
            line_sources[line["source"]] = line_sources.get(line["source"], 0) + int(
                line.get("amount_cents", 0)
            )
    base["line_sources"] = line_sources
    base["verification"] = fact["latest_valid"][0] if fact["latest_valid"] else None
    if not values:
        base["reason"] = (
            f"已确认的{KIND_LABELS[tax_kind]}申报表中没有 output_net（销项净额）口径行次，无法比对"
        )
        return base
    amount_cents = sum(values)
    base["available"] = True
    base["amount_cents"] = amount_cents
    base["amount"] = cents_to_money(amount_cents)
    base["run"] = run_brief
    base["filing_receipt"] = {
        "id": fact["latest_valid"][0]["receipt_id"],
        "external_ref": fact["latest_valid"][0]["external_ref"],
        "occurred_at": fact["latest_valid"][0]["occurred_at"],
        "verified_by": fact["latest_valid"][0]["verified_by"],
        "verified_at": fact["latest_valid"][0]["verified_at"],
        "verification_id": fact["latest_valid"][0]["id"],
    }
    return base


# ---- verification commands --------------------------------------------


def _require_independent(confirmed, actor, receipt, label):
    if not confirmed:
        raise AccountingError(f"外部事实{label}必须显式确认（confirmed=true）", 422)
    if receipt["created_by"] == actor.user_id:
        raise AccountingError(f"回执登记人不能{label}自己登记的外部回执", 403)


def _verified_rows_for(conn, receipt_id, target_kind):
    rows = conn.execute(
        "SELECT * FROM tax_external_verifications WHERE receipt_id=? AND target_kind=?",
        (receipt_id, target_kind),
    ).fetchall()
    return rows


def _receipt_checks(conn, receipt, ret, target_kind, duplicate_refs):
    checks = []

    def add(code, label, passed, detail=""):
        checks.append({"code": code, "label": label, "passed": bool(passed), "detail": detail})

    add(
        "receipt_scope",
        "回执归属当前公司、账套与期间",
        receipt["book_id"] == ret["book_id"]
        and receipt["company_id"] == ret["company_id"]
        and receipt["period"] == ret["period"]
        and receipt["tax_kind"] == ret["tax_kind"],
        f"{receipt['company_id']}/{receipt['book_id']}/{receipt['period']}/{receipt['tax_kind']}",
    )
    add(
        "return_confirmed",
        "申报表已完成本地确认",
        ret["status"] == "confirmed",
        f"当前状态 {ret['status']}",
    )
    expected_type = "filing" if target_kind == "filing_receipt" else "payment"
    add(
        "receipt_type",
        "回执类型与核验目标一致",
        receipt["receipt_type"] == expected_type,
        f"回执类型 {receipt['receipt_type']}，核验目标 {TARGET_KIND_LABELS[target_kind]}",
    )
    add(
        "receipt_version",
        "回执版本与当前申报表版本一致",
        receipt["return_version_no"] == int(ret["version_no"])
        and receipt["return_fingerprint"] == ret["fingerprint"],
        f"回执版本 v{receipt['return_version_no']}，当前版本 v{ret['version_no']}",
    )
    ref_key = (receipt["external_ref"] or "").strip().upper()
    add(
        "no_duplicate_ref",
        "回执编号在本期同税种同类型中唯一",
        ref_key not in duplicate_refs,
        f"回执编号 {receipt['external_ref']}",
    )
    total = int(ret["total_cents"])
    amount = int(receipt["amount_cents"])
    if target_kind == "filing_receipt":
        add(
            "amount",
            "申报回执金额与已确认申报表应纳税额一致",
            amount == total,
            f"回执 {cents_to_money(amount)}，申报表 {cents_to_money(total)}",
        )
    else:
        valid = _verified_payment_receipts(conn, ret, exclude_receipt_id=receipt["id"])
        existing_sum = sum(int(row["amount_cents"]) for row, _ in valid)
        # 其他已登记（含待核验）的缴款回执若已覆盖应纳税额，不得再核验新的缴款回执。
        registered_rows = conn.execute(
            "SELECT amount_cents FROM tax_filing_receipts WHERE return_id=? AND receipt_type='payment' AND id<>?",
            (ret["id"], receipt["id"]),
        ).fetchall()
        registered_others = sum(int(row["amount_cents"]) for row in registered_rows)
        if total == 0:
            passed = amount == 0
            detail = (
                "零税额申报表缴款回执金额为 0"
                if passed
                else f"零税额申报表无需缴款，缴款回执金额 {cents_to_money(amount)} 与 0.00 不一致"
            )
            add("amount", "零税额申报表缴款回执金额为 0", passed, detail)
        else:
            passed = amount > 0 and registered_others < total and existing_sum + amount <= total
            detail = (
                f"已核验缴款回执合计 {cents_to_money(existing_sum)}，其他已登记 {cents_to_money(registered_others)}，"
                f"本次 {cents_to_money(amount)}，"
                f"应纳税额 {cents_to_money(total)}"
            )
            add("amount", "缴款回执合计不超过应纳税额", passed, detail)
    return checks


def _failed_checks(checks):
    return [item for item in checks if not item["passed"]]


def _fail_detail(failed):
    return "；".join(f"{item['label']}（{item['detail']}）" for item in failed)


def roster_verifier(conn, book, actor):
    """Do not turn a management account into a substitute verifier on staffed books."""
    assigned = conn.execute(
        "SELECT 1 FROM book_duty_roles WHERE firm_id=? AND book_id=? LIMIT 1",
        (actor.firm_id, book["id"]),
    ).fetchone()
    if not assigned:
        return True
    return bool(
        conn.execute(
            "SELECT 1 FROM effective_book_access a JOIN memberships m ON m.firm_id=a.firm_id "
            "AND m.user_id=a.user_id WHERE a.firm_id=? AND a.book_id=? AND a.user_id=? "
            "AND m.role='reviewer' AND a.role='reviewer'",
            (actor.firm_id, book["id"], actor.user_id),
        ).fetchone()
    )


def verify_receipt(service, actor, payload) -> dict:
    """核验外部申报/缴款回执（仅独立复核人；只追加记录）。"""
    if not isinstance(payload, dict):
        raise AccountingError("请求内容不合法", 422)
    book_id = _payload_id(payload, "book_id", "账套")
    receipt_id = _payload_id(payload, "receipt_id", "回执")
    decision = _payload_decision(payload)
    confirmed = _payload_confirmed(payload)
    note = _payload_text(payload, "note", "核验说明", 500)
    if decision == "revoked" and len(note) < 3:
        raise AccountingError("撤销核验必须填写原因（至少 3 个字）", 422)

    scoped = service._scope(actor, book_id, "review")
    with service.db.transaction(
        write=True, actor=actor, company_id=scoped["company_id"], write_scope="company"
    ) as conn:
        book = service.access.book(conn, actor, book_id, "review", allow_delegation=False)
        if not roster_verifier(conn, book, actor):
            raise AccountingError("本账套已分岗，请另行安排独立核验人，管理员不能代办", 403)
        receipt = conn.execute(
            "SELECT * FROM tax_filing_receipts WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
            (receipt_id, book["id"], actor.firm_id, book["company_id"]),
        ).fetchone()
        if receipt is None:
            raise AccountingError("回执不存在或不属于当前账套", 404)
        ret = conn.execute(
            "SELECT * FROM tax_return_runs WHERE id=?", (receipt["return_id"],)
        ).fetchone()
        if ret is None:
            raise AccountingError("回执对应的申报表不存在", 404)
        target_kind = "filing_receipt" if receipt["receipt_type"] == "filing" else "payment_receipt"
        existing = _effective_for(_verified_rows_for(conn, receipt_id, target_kind))
        latest = _latest_return(conn, book["id"], book["period"], receipt["tax_kind"])

        if decision in {"verified", "rejected"} and target_kind == "filing_receipt":
            from ..tax.filings import filing_history

            history = [
                row
                for row in filing_history(conn, book["id"], book["period"])
                if row["kind"] == receipt["tax_kind"]
            ]
            current = [row for row in history if row["current"]]
            if any(
                row["registered_by"] == actor.user_id
                and row["external_ref"] == receipt["external_ref"]
                for row in current
            ):
                raise AccountingError("人工申报登记人不能核验同一回执，请交另一位复核人", 403)
            if any(
                row["external_ref"] == receipt["external_ref"] and not row["current"]
                for row in history
            ):
                raise AccountingError("申报登记已更正或作废，请核对最新回执", 409)

        if decision == "verified":
            _require_independent(confirmed, actor, receipt, "核验")
            if ret["status"] != "confirmed":
                raise AccountingError("申报表尚未完成本地确认，不能核验外部回执", 409)
            if (
                latest is None
                or latest["id"] != ret["id"]
                or receipt["return_version_no"] != int(ret["version_no"])
                or receipt["return_fingerprint"] != ret["fingerprint"]
            ):
                raise AccountingError(
                    "回执属于旧版申报表；请按最新已确认版本重新登记并核验外部回执", 409
                )
            if existing is not None and existing["decision"] == "verified":
                raise AccountingError("该回执已通过核验，无需重复核验；如需更正请先撤销核验", 409)
            duplicate_refs = _duplicate_refs(
                conn, book["id"], book["period"], receipt["tax_kind"], receipt["receipt_type"]
            )
            checks = _receipt_checks(conn, receipt, ret, target_kind, duplicate_refs)
            failed = _failed_checks(checks)
            if failed:
                raise AccountingError(
                    f"外部回执核验未通过：{_fail_detail(failed)}；请核对后重新登记或补充证据", 409
                )
            if target_kind == "filing_receipt":
                _, conflict = _filing_status(
                    _latest_workpaper(conn, book["id"], book["period"]),
                    ret,
                    history,
                    current,
                    [receipt],
                    [],
                    "unverified",
                    duplicate_refs,
                )
                if conflict:
                    raise AccountingError(conflict, 409)
            row_id = _insert_verification(
                conn,
                actor,
                book,
                receipt,
                ret,
                target_kind=target_kind,
                decision="verified",
                checks=checks,
                failed=[],
                note=note,
                bank_line_id=None,
                supersedes_id=existing["id"] if existing is not None else None,
                amount_cents=int(receipt["amount_cents"]),
            )
            action = "tax.receipt.verify"
        elif decision == "rejected":
            _require_independent(confirmed, actor, receipt, "核验")
            if existing is not None and existing["decision"] == "verified":
                raise AccountingError("已核验通过的回执需先撤销核验后才能改判", 409)
            if existing is not None and existing["decision"] == "rejected":
                raise AccountingError("该回执已记录核验未通过，无需重复记录", 409)
            duplicate_refs = _duplicate_refs(
                conn, book["id"], book["period"], receipt["tax_kind"], receipt["receipt_type"]
            )
            checks = _receipt_checks(conn, receipt, ret, target_kind, duplicate_refs)
            failed = _failed_checks(checks)
            row_id = _insert_verification(
                conn,
                actor,
                book,
                receipt,
                ret,
                target_kind=target_kind,
                decision="rejected",
                checks=checks,
                failed=failed,
                note=note,
                bank_line_id=None,
                supersedes_id=existing["id"] if existing is not None else None,
                amount_cents=int(receipt["amount_cents"]),
            )
            action = "tax.receipt.verify"
        else:
            if existing is None or existing["decision"] != "verified":
                raise AccountingError("仅已核验通过的回执可以撤销核验", 409)
            row_id = _insert_verification(
                conn,
                actor,
                book,
                receipt,
                ret,
                target_kind=target_kind,
                decision="revoked",
                checks=_loads(existing["checks_json"], []),
                failed=[],
                note=note,
                bank_line_id=None,
                supersedes_id=existing["id"],
                amount_cents=int(existing["amount_cents"]),
            )
            action = "tax.receipt.revoke"
        service._audit(
            conn,
            actor,
            book,
            action,
            receipt["id"],
            {
                "verification_id": row_id,
                "decision": decision,
                "target_kind": target_kind,
                "supersedes_id": existing["id"] if existing is not None else None,
            },
        )
        row = conn.execute(
            "SELECT * FROM tax_external_verifications WHERE id=?", (row_id,)
        ).fetchone()
    return {"verification": present_verification(row), "facts": service.get_facts(actor, book_id)}


def verify_fund(service, actor, payload) -> dict:
    """核验缴款资金：必须绑定同公司、同期间、金额一致、未占用且未超额的银行流水。"""
    if not isinstance(payload, dict):
        raise AccountingError("请求内容不合法", 422)
    book_id = _payload_id(payload, "book_id", "账套")
    receipt_id = _payload_id(payload, "receipt_id", "缴款回执")
    bank_line_id = _payload_id(payload, "bank_line_id", "银行流水")
    decision = _payload_decision(payload)
    confirmed = _payload_confirmed(payload)
    note = _payload_text(payload, "note", "核验说明", 500)
    if decision == "revoked" and len(note) < 3:
        raise AccountingError("撤销核验必须填写原因（至少 3 个字）", 422)

    scoped = service._scope(actor, book_id, "review")
    with service.db.transaction(
        write=True, actor=actor, company_id=scoped["company_id"], write_scope="company"
    ) as conn:
        book = service.access.book(conn, actor, book_id, "review", allow_delegation=False)
        if not roster_verifier(conn, book, actor):
            raise AccountingError("本账套已分岗，请另行安排独立核验人，管理员不能代办", 403)
        receipt = conn.execute(
            "SELECT * FROM tax_filing_receipts WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
            (receipt_id, book["id"], actor.firm_id, book["company_id"]),
        ).fetchone()
        if receipt is None:
            raise AccountingError("缴款回执不存在或不属于当前账套", 404)
        if receipt["receipt_type"] != "payment":
            raise AccountingError("资金核验仅适用于缴款回执", 422)
        ret = conn.execute(
            "SELECT * FROM tax_return_runs WHERE id=?", (receipt["return_id"],)
        ).fetchone()
        if ret is None:
            raise AccountingError("回执对应的申报表不存在", 404)
        line = _bank_line_with_book(conn, bank_line_id)
        if line is None:
            raise AccountingError("银行流水不存在或无权访问", 404)
        existing = _effective_for(_verified_rows_for(conn, receipt_id, "payment_fund"))
        latest = _latest_return(conn, book["id"], book["period"], receipt["tax_kind"])

        if decision in ("verified", "rejected"):
            _require_independent(confirmed, actor, receipt, "核验")
            if ret["status"] != "confirmed":
                raise AccountingError("申报表尚未完成本地确认，不能核验缴款资金", 409)
            if (
                latest is None
                or latest["id"] != ret["id"]
                or receipt["return_version_no"] != int(ret["version_no"])
                or receipt["return_fingerprint"] != ret["fingerprint"]
            ):
                raise AccountingError(
                    "缴款回执属于旧版申报表；请按最新已确认版本重新登记并核验", 409
                )
            receipt_verification = _effective_for(
                _verified_rows_for(conn, receipt_id, "payment_receipt")
            )
            if (
                receipt_verification is None
                or receipt_verification["decision"] != "verified"
                or receipt_verification["return_id"] != ret["id"]
                or int(receipt_verification["return_version_no"]) != int(ret["version_no"])
                or receipt_verification["return_fingerprint"] != ret["fingerprint"]
            ):
                raise AccountingError("缴款回执尚未通过独立复核人核验，不能核验缴款资金", 409)

        if decision == "verified":
            if existing is not None and existing["decision"] == "verified":
                raise AccountingError(
                    "该缴款回执已通过资金核验，无需重复核验；如需更正请先撤销核验", 409
                )
            fund_checks(conn, book, receipt, ret, line, existing)
            total = int(ret["total_cents"])
            if -int(line["amount_cents"]) > total:
                raise AccountingError("银行流水金额超过应纳税额，不能用于核验", 409)
            row_id = _insert_verification(
                conn,
                actor,
                book,
                receipt,
                ret,
                target_kind="payment_fund",
                decision="verified",
                checks=fund_checks_payload(line, receipt, total),
                failed=[],
                note=note,
                bank_line_id=line["id"],
                supersedes_id=existing["id"] if existing is not None else None,
                amount_cents=-int(line["amount_cents"]),
            )
            action = "tax.fund.verify"
        elif decision == "rejected":
            if existing is not None and existing["decision"] == "verified":
                raise AccountingError("已核验通过的资金流水需先撤销核验后才能改判", 409)
            if existing is not None and existing["decision"] == "rejected":
                raise AccountingError("该缴款回执已记录资金核验未通过，无需重复记录", 409)
            row_id = _insert_verification(
                conn,
                actor,
                book,
                receipt,
                ret,
                target_kind="payment_fund",
                decision="rejected",
                checks=fund_checks_payload(line, receipt, int(ret["total_cents"])),
                failed=[],
                note=note,
                bank_line_id=line["id"],
                supersedes_id=existing["id"] if existing is not None else None,
                amount_cents=abs(int(line["amount_cents"])),
            )
            action = "tax.fund.verify"
        else:
            if existing is None or existing["decision"] != "verified":
                raise AccountingError("仅已核验通过的缴款资金可以撤销核验", 409)
            if existing["bank_line_id"] != bank_line_id:
                raise AccountingError("待撤销核验绑定的流水已变化，请重新核对", 409)
            row_id = _insert_verification(
                conn,
                actor,
                book,
                receipt,
                ret,
                target_kind="payment_fund",
                decision="revoked",
                checks=_loads(existing["checks_json"], []),
                failed=[],
                note=note,
                bank_line_id=existing["bank_line_id"],
                supersedes_id=existing["id"],
                amount_cents=int(existing["amount_cents"]),
            )
            action = "tax.fund.revoke"
        service._audit(
            conn,
            actor,
            book,
            action,
            receipt["id"],
            {
                "verification_id": row_id,
                "decision": decision,
                "bank_line_id": bank_line_id,
                "supersedes_id": existing["id"] if existing is not None else None,
            },
        )
        row = conn.execute(
            "SELECT * FROM tax_external_verifications WHERE id=?", (row_id,)
        ).fetchone()
    return {"verification": present_verification(row), "facts": service.get_facts(actor, book_id)}


def fund_checks_payload(line, receipt, total):
    signed = int(line["amount_cents"])
    amount = abs(signed)
    direction = "支出（流出）" if signed < 0 else ("收入（流入）" if signed > 0 else "方向不明")
    return [
        {
            "code": "bank_line",
            "label": "银行流水与缴款回执同公司、同期间、支出方向、金额一致且未被占用",
            "passed": True,
            "detail": (
                f"流水 {line['id']} 方向 {direction}，金额 {cents_to_money(amount)}，"
                f"回执金额 {cents_to_money(int(receipt['amount_cents']))}，应纳税额 {cents_to_money(total)}"
            ),
        }
    ]


def fund_source_lines(service, actor, book_id, receipt_id) -> dict:
    """从缴款回执差异直达本期银行原流水；只读核对，不自动改流水或核验。"""

    def signed_money(cents: int) -> str:
        value = int(cents)
        return f"-{cents_to_money(-value)}" if value < 0 else cents_to_money(value)

    with service.db.transaction(actor=actor) as conn:
        book = service.access.book(conn, actor, book_id, "read")
        receipt = conn.execute(
            "SELECT * FROM tax_filing_receipts WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
            (receipt_id, book["id"], actor.firm_id, book["company_id"]),
        ).fetchone()
        if receipt is None:
            raise AccountingError("缴款回执不存在或不属于当前账套", 404)
        if receipt["receipt_type"] != "payment":
            raise AccountingError("资金核验仅适用于缴款回执", 422)
        lines = conn.execute(
            "SELECT * FROM bank_statement_lines WHERE book_id=? AND period=? "
            "ORDER BY line_date, id",
            (book["id"], book["period"]),
        ).fetchall()
        receipt_amount = int(receipt["amount_cents"])
        items = []
        for line in lines:
            signed = int(line["amount_cents"])
            problem = _bank_line_direction_problem(conn, line)
            rows = conn.execute(
                "SELECT * FROM tax_external_verifications WHERE target_kind='payment_fund' "
                "AND bank_line_id=?",
                (line["id"],),
            ).fetchall()
            occupied_by = sorted(
                {
                    row["receipt_id"]
                    for row in _effective_groups(rows).values()
                    if row is not None and row["decision"] == "verified"
                }
            )
            difference = abs(signed) - receipt_amount
            matches = problem is None and line["status"] != "excluded" and difference == 0
            usable = matches and (not occupied_by or occupied_by == [receipt["id"]])
            items.append(
                {
                    "id": line["id"],
                    "line_date": line["line_date"],
                    "description": line["description"],
                    "amount_cents": signed,
                    "amount": signed_money(signed),
                    "absolute_amount_cents": abs(signed),
                    "absolute_amount": cents_to_money(abs(signed)),
                    "direction": ("out" if signed < 0 else ("in" if signed > 0 else "unknown")),
                    "direction_label": (
                        "支出（流出）"
                        if signed < 0
                        else ("收入（流入）" if signed > 0 else "方向不明")
                    ),
                    "direction_ok": problem is None,
                    "direction_problem": problem,
                    "status": line["status"],
                    "difference_cents": difference,
                    "difference": signed_money(difference),
                    "matches_receipt": matches,
                    "occupied": bool(occupied_by),
                    "occupied_by_receipt_ids": occupied_by,
                    "usable": usable,
                }
            )
    return {
        "book_id": book["id"],
        "period": book["period"],
        "receipt_id": receipt["id"],
        "external_ref": receipt["external_ref"],
        "receipt_amount_cents": receipt_amount,
        "receipt_amount": cents_to_money(receipt_amount),
        "lines": items,
        "line_count": len(items),
        "matched_count": sum(1 for item in items if item["usable"]),
        "note": (
            "仅列出当前账套本期银行原流水供人工核对；正数收入方向不得证明缴款，"
            "不自动改流水、不自动核验、不访问银行或税局。"
        ),
    }


def fund_checks(conn, book, receipt, ret, line, existing):
    """校验银行流水是否可作为缴款资金证据；不通过则抛出 409。"""
    if existing is not None and existing["decision"] == "verified":
        return
    if line["status"] == "excluded":
        raise AccountingError("银行流水已排除，不能作为缴款资金证据", 409)
    if line["book_firm_id"] != book["firm_id"] or line["book_company_id"] != book["company_id"]:
        raise AccountingError("银行流水不属于当前公司，不能用于核验缴款资金", 409)
    if line["book_id"] != book["id"]:
        raise AccountingError("银行流水属于其他账套，不能用于核验缴款资金", 409)
    if line["book_period"] != book["period"]:
        raise AccountingError("银行流水期间与申报期间不一致，不能用于核验缴款资金", 409)
    direction_problem = _bank_line_direction_problem(conn, line)
    if direction_problem == "inflow":
        raise AccountingError(
            "银行流水为收入方向（正数），不能作为缴款资金证据；缴款核验只接受支出方向（负数）流水，"
            "退税或退款资金请单独核对，禁止以收入流水或绝对值充抵缴款",
            409,
        )
    if direction_problem == "inconsistent":
        raise AccountingError(
            "银行流水写回元数据的方向、符号或金额与流水本身不一致，无法确认真实支出方向，"
            "不能作为缴款资金证据，请人工核对原流水",
            409,
        )
    if direction_problem == "unknown":
        raise AccountingError(
            "银行流水金额为 0，无法判断收支方向，不能作为缴款资金证据，请人工核对原流水",
            409,
        )
    if -int(line["amount_cents"]) != int(receipt["amount_cents"]):
        raise AccountingError("银行流水金额与缴款回执金额不一致，不能用于核验缴款资金", 409)
    rows = conn.execute(
        "SELECT * FROM tax_external_verifications WHERE target_kind='payment_fund' AND bank_line_id=?",
        (line["id"],),
    ).fetchall()
    for group in _effective_groups(rows).values():
        if group is not None and group["decision"] == "verified":
            raise AccountingError("银行流水已被其他资金核验占用，不能重复使用", 409)
    if receipt["receipt_type"] != "payment":
        raise AccountingError("资金核验仅适用于缴款回执", 422)
    valid_pay = _verified_payment_receipts(conn, ret, exclude_receipt_id=receipt["id"])
    valid_ids = {row["receipt_id"] for row, _ in valid_pay}
    funds = _verified_payment_funds(conn, ret, valid_ids)
    other_sum = sum(int(row["amount_cents"]) for row, _ in funds)
    if other_sum + (-int(line["amount_cents"])) > int(ret["total_cents"]):
        raise AccountingError("缴款资金核验合计将超过应纳税额，不能核验", 409)
