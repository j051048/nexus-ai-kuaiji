"""E2/E3/E5 只读比对与经营分析共享工具。

模块内所有查询均为只读：不写发票、报销、付款、凭证、申报或账簿状态。
金额统一按整数分计算并同时输出两位小数字符串；模型不参与金额/税额计算。
"""

from __future__ import annotations

import json
from datetime import date

from ..accounting.domain import AccountingError
from ..accounting.invariants import (
    cents_to_money,
    signed_cents_to_money,
    validate_date,
    validate_period,
)
from ..accounting.service import now

READ_ONLY_NOTICE = (
    "只读分析：本模块不修改发票、报销、付款、凭证、申报或账簿状态；"
    "差异仅提示，需人工复核处理，不自动调整、不自动过账。"
)

AGING_BUCKETS = ("zero_30", "days_31_60", "days_61_90", "over_90", "unknown")
AGING_LABELS = {
    "zero_30": "0-30 天",
    "days_31_60": "31-60 天",
    "days_61_90": "61-90 天",
    "over_90": "90 天以上",
    "unknown": "日期缺失或无法解析",
}


def as_of_date(value):
    """校验可选基准日，默认取当前 UTC 日期。"""
    if value is None:
        return now()[:10]
    try:
        return validate_date(value)
    except ValueError as exc:
        raise AccountingError("as_of 必须是 YYYY-MM-DD", 422) from exc


def checked_period(value):
    try:
        return validate_period(value)
    except ValueError as exc:
        raise AccountingError(str(exc), 422) from exc


def checked_date(value, label="日期"):
    try:
        return validate_date(value)
    except ValueError as exc:
        raise AccountingError(f"{label}必须是 YYYY-MM-DD", 422) from exc


def optional_date(value):
    """尽力解析日期（支持 /、时间后缀），无法解析返回 None。"""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    raw = raw.replace("/", "-")
    for separator in ("T", " "):
        if separator in raw:
            raw = raw.split(separator, 1)[0]
    try:
        return validate_date(raw)
    except ValueError:
        return None


def parse_json(text, fallback):
    if text is None:
        return fallback
    if isinstance(text, type(fallback)):
        return text
    if not isinstance(text, str) or not text.strip():
        return fallback
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def money(cents):
    if cents is None:
        return None
    return cents_to_money(int(cents))


def signed_money(cents):
    if cents is None:
        return None
    return signed_cents_to_money(int(cents))


def normalize_key(value):
    if not isinstance(value, str):
        return ""
    return "".join(value.split()).upper()


def days_between(start_date, as_of):
    if not start_date:
        return None
    try:
        return (date.fromisoformat(as_of) - date.fromisoformat(start_date)).days
    except (TypeError, ValueError):
        return None


def aging_bucket(days):
    if days is None:
        return "unknown"
    if days <= 30:
        return "zero_30"
    if days <= 60:
        return "days_31_60"
    if days <= 90:
        return "days_61_90"
    return "over_90"


def empty_aging():
    return {key: {"count": 0, "amount_cents": 0, "amount": "0.00"} for key in AGING_BUCKETS}


def add_aging(target, bucket, cents):
    slot = target[bucket]
    slot["count"] += 1
    slot["amount_cents"] += int(cents)
    slot["amount"] = cents_to_money(slot["amount_cents"])


def _posted_voucher(conn, book_id, voucher_id):
    row = conn.execute(
        "SELECT * FROM vouchers WHERE id=? AND book_id=?", (voucher_id, book_id)
    ).fetchone()
    if not row or row["status"] != "posted":
        return None
    return row


def voucher_reversed(conn, book_id, voucher_id):
    direct = conn.execute(
        "SELECT 1 FROM vouchers WHERE reversal_of=? AND book_id=? AND status='posted' LIMIT 1",
        (voucher_id, book_id),
    ).fetchone()
    if direct:
        return True
    relation = conn.execute(
        "SELECT 1 FROM voucher_relations vr JOIN vouchers v ON v.id=vr.related_voucher_id "
        "WHERE vr.original_voucher_id=? AND vr.kind='reversal' AND v.book_id=? "
        "AND v.status='posted' LIMIT 1",
        (voucher_id, book_id),
    ).fetchone()
    return bool(relation)


def effective_voucher(conn, book_id, voucher_id):
    row = _posted_voucher(conn, book_id, voucher_id)
    if not row or voucher_reversed(conn, book_id, voucher_id):
        return None
    return row


def voucher_nets(conn, voucher_id):
    """按科目类别汇总凭证净额：收入净额=贷-借，成本/费用净额=借-贷。"""
    rows = conn.execute(
        "SELECT category_snapshot, debit_cents, credit_cents FROM voucher_lines WHERE voucher_id=?",
        (voucher_id,),
    ).fetchall()
    income = cost = expense = other = 0
    for line in rows:
        category = line["category_snapshot"]
        debit = int(line["debit_cents"] or 0)
        credit = int(line["credit_cents"] or 0)
        if category == "income":
            income += credit - debit
        elif category == "cost":
            cost += debit - credit
        elif category == "expense":
            expense += debit - credit
        else:
            other += debit - credit
    return {
        "income_cents": income,
        "cost_cents": cost,
        "expense_cents": expense,
        "expense_total_cents": cost + expense,
        "other_debit_net_cents": other,
    }


def voucher_summary(row):
    if not row:
        return None
    return {
        "voucher_id": row["id"],
        "voucher_no": row["voucher_no"],
        "voucher_date": row["voucher_date"],
        "description": row["description"],
        "source_kind": row["source_kind"],
        "source_id": row["source_id"],
        "posted_at": row["posted_at"],
    }


def draft_chain(conn, book_id, draft_id):
    """草稿 → 已过账且未红冲凭证的确定性链路。"""
    if not draft_id:
        return {
            "state": "no_draft",
            "draft_id": None,
            "draft_status": None,
            "voucher": None,
            "nets": None,
        }
    draft = conn.execute(
        "SELECT id, status, description, version FROM drafts WHERE id=? AND book_id=?",
        (draft_id, book_id),
    ).fetchone()
    if not draft:
        return {
            "state": "draft_missing",
            "draft_id": draft_id,
            "draft_status": None,
            "voucher": None,
            "nets": None,
        }
    rows = conn.execute(
        "SELECT v.* FROM voucher_sources vs JOIN vouchers v ON v.id=vs.voucher_id "
        "WHERE vs.source_kind='draft' AND vs.source_id=? AND v.book_id=? "
        "ORDER BY v.posted_at, v.id",
        (draft_id, book_id),
    ).fetchall()
    voucher = None
    for candidate in rows:
        if effective_voucher(conn, book_id, candidate["id"]):
            voucher = candidate
            break
    if voucher is not None:
        state = "posted"
    elif rows:
        state = "reversed"
    elif draft["status"] in ("approved", "exported"):
        state = "approved_unposted"
    else:
        state = "draft_pending"
    return {
        "state": state,
        "draft_id": draft_id,
        "draft_status": draft["status"],
        "voucher": voucher_summary(voucher) if voucher else None,
        "nets": voucher_nets(conn, voucher["id"]) if voucher else None,
    }


def document_chain(conn, book_id, document_id):
    """单据 → 生成凭证的确定性链路。"""
    if not document_id:
        return {
            "state": "no_document",
            "document_id": None,
            "document": None,
            "voucher": None,
            "nets": None,
        }
    document = conn.execute(
        "SELECT id, document_no, status, document_type, period, total_amount_cents "
        "FROM accounting_documents WHERE id=?",
        (document_id,),
    ).fetchone()
    if not document:
        return {
            "state": "document_missing",
            "document_id": document_id,
            "document": None,
            "voucher": None,
            "nets": None,
        }
    rows = conn.execute(
        "SELECT v.* FROM accounting_document_vouchers dv JOIN vouchers v ON v.id=dv.voucher_id "
        "WHERE dv.document_id=? AND dv.kind='generation' AND v.book_id=? "
        "ORDER BY v.posted_at, v.id",
        (document_id, book_id),
    ).fetchall()
    voucher = None
    for candidate in rows:
        if effective_voucher(conn, book_id, candidate["id"]):
            voucher = candidate
            break
    if voucher is not None:
        state = "posted"
    elif rows:
        state = "voucher_reversed"
    else:
        state = "unposted"
    return {
        "state": state,
        "document_id": document_id,
        "document": {
            "id": document["id"],
            "document_no": document["document_no"],
            "status": document["status"],
            "document_type": document["document_type"],
            "period": document["period"],
            "total_amount_cents": int(document["total_amount_cents"] or 0),
        },
        "voucher": voucher_summary(voucher) if voucher else None,
        "nets": voucher_nets(conn, voucher["id"]) if voucher else None,
    }


def invoice_booking(conn, book_id, batch_id, line):
    """发票挂账：sources.external_id=invoice:{batch_id}:{line} → 草稿 → 已过账未红冲凭证。"""
    external_id = f"invoice:{batch_id}:{line}"
    source = conn.execute(
        "SELECT id, external_id, source_kind, date, description, counterparty, amount_cents "
        "FROM sources WHERE book_id=? AND external_id=?",
        (book_id, external_id),
    ).fetchone()
    if not source:
        return {
            "state": "not_accrued",
            "external_id": external_id,
            "source_id": None,
            "draft": None,
            "voucher": None,
            "nets": None,
        }
    draft = conn.execute(
        "SELECT id, status FROM drafts WHERE book_id=? AND source_id=? "
        "ORDER BY version DESC, id DESC LIMIT 1",
        (book_id, source["id"]),
    ).fetchone()
    if not draft:
        return {
            "state": "source_without_draft",
            "external_id": external_id,
            "source_id": source["id"],
            "draft": None,
            "voucher": None,
            "nets": None,
        }
    chain = draft_chain(conn, book_id, draft["id"])
    return {
        "state": chain["state"],
        "external_id": external_id,
        "source_id": source["id"],
        "draft": {"draft_id": draft["id"], "status": chain["draft_status"]},
        "voucher": chain["voucher"],
        "nets": chain["nets"],
    }


def latest_declared_vat(conn, book_id, period):
    """E3 申报口径：取本账套本期间最新已确认增值税申报表的 output_net 行合计。"""
    latest_any = conn.execute(
        "SELECT id, version_no, status, fingerprint FROM tax_return_runs "
        "WHERE book_id=? AND period=? AND tax_kind='vat' "
        "ORDER BY version_no DESC, id DESC LIMIT 1",
        (book_id, period),
    ).fetchone()
    latest_any_summary = (
        {
            "id": latest_any["id"],
            "version_no": int(latest_any["version_no"]),
            "status": latest_any["status"],
            "fingerprint": latest_any["fingerprint"],
        }
        if latest_any
        else None
    )
    confirmed = conn.execute(
        "SELECT * FROM tax_return_runs WHERE book_id=? AND period=? AND tax_kind='vat' "
        "AND status='confirmed' ORDER BY version_no DESC, id DESC LIMIT 1",
        (book_id, period),
    ).fetchone()
    if not confirmed:
        return {
            "available": False,
            "reason": "本期没有已确认的增值税申报表版本；不代申报，仅读取已存在的确认版本，申报口径暂不可比",
            "amount_cents": None,
            "run": None,
            "latest_any": latest_any_summary,
        }
    run_summary = {
        "id": confirmed["id"],
        "version_no": int(confirmed["version_no"]),
        "status": confirmed["status"],
        "fingerprint": confirmed["fingerprint"],
        "confirmed_by": confirmed["confirmed_by"],
        "confirmed_at": confirmed["confirmed_at"],
        "template_key": confirmed["template_key"],
        "total_cents": int(confirmed["total_cents"] or 0),
        "line_count": int(confirmed["line_count"] or 0),
    }
    lines = parse_json(confirmed["lines_json"], [])
    values = []
    for item in lines:
        if isinstance(item, dict) and item.get("source") == "output_net":
            try:
                values.append(int(item.get("amount_cents")))
            except (TypeError, ValueError):
                continue
    if not values:
        return {
            "available": False,
            "reason": "已确认的增值税申报表中没有 output_net（销项净额）口径行次，无法比对",
            "amount_cents": None,
            "run": run_summary,
            "latest_any": latest_any_summary,
        }
    amount = sum(values)
    return {
        "available": True,
        "reason": None,
        "amount_cents": amount,
        "amount": signed_money(amount),
        "run": run_summary,
        "latest_any": latest_any_summary,
        "line_sources": {"output_net": amount},
    }
