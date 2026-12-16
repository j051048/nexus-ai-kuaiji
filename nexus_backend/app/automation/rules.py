"""Deterministic rule engine behind the L2 automation suggestions.

The rules only classify documents, extract literal fields (dates, amounts,
tax amounts, counterparty names) and map fixed/template accounts. Amount and
tax values are never computed or guessed: they must be present either as
structured input or as explicit literal text patterns, and all arithmetic is
integer-cents arithmetic performed by deterministic code. Ambiguity or missing
facts always lower confidence and route the item to manual review.
"""

from __future__ import annotations

import re
from datetime import date

from ..accounting.invariants import MAX_CENTS, cents_to_money, money_to_cents

AUTOMATION_DOCUMENT_TYPES = ("income_confirmation", "accrual_amortization")
DOCUMENT_TYPE_LABELS = {
    "income_confirmation": "收入确认单",
    "accrual_amortization": "计提摊销单",
}

KEYWORDS = {
    "income_confirmation": (
        "收入确认",
        "确认收入",
        "验收确认",
        "验收合格",
        "服务完成",
        "交付确认",
        "销售商品",
        "提供劳务",
    ),
    "accrual_amortization": (
        "计提",
        "摊销",
        "折旧",
        "待摊费用",
        "预付费用",
        "应付利息",
        "租金计提",
        "保险费计提",
        "维修费计提",
    ),
}

SOURCE_KIND_KEYWORDS = {
    "lease": ("租赁", "租金", "房租", "承租"),
    "insurance": ("保险", "保费"),
    "repair": ("维修", "修理", "维护"),
    "charging": ("充电", "电费"),
}

ACCOUNT_MAPPING = {
    "income_confirmation": {"debit": "1122", "revenue": "6001", "tax": "2221"},
    "invoice_input": {"settlement": "2202", "profit": "6601", "tax": "2221"},
    "invoice_output": {"settlement": "1122", "profit": "6001", "tax": "2221"},
}

DATE_RE = re.compile(r"(20\d{2})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*日?")
AMOUNT_RE = re.compile(
    r"(价税合计|合计金额|金额|总额|原值|本金)\s*[：:为]?\s*[¥￥]?\s*"
    r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
)
TAX_RE = re.compile(
    r"(税额|增值税额)\s*[：:为]?\s*[¥￥]?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
)
PARTY_RE = re.compile(
    r"(客户|供应商|对方户名|对方|收款方|付款方|往来单位|承租方|出租方)"
    r"\s*[：:]\s*([^\s，,；;。]{1,60})"
)


def _literal_amount(raw: str) -> int | None:
    cleaned = raw.replace(",", "").strip()
    try:
        return money_to_cents(cleaned)
    except ValueError:
        return None


def parse_date_from_text(text: str) -> list[str]:
    found: list[str] = []
    for match in DATE_RE.finditer(text or ""):
        year, month, day = (int(part) for part in match.groups())
        try:
            value = date(year, month, day).isoformat()
        except ValueError:
            continue
        if value not in found:
            found.append(value)
    return found


def _extract_values(pattern: re.Pattern, text: str) -> list[int]:
    values: list[int] = []
    for match in pattern.finditer(text or ""):
        cents = _literal_amount(match.group(2))
        if cents is not None and cents not in values:
            values.append(cents)
    return values


def _reason(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def infer_template_kinds(text: str) -> list[str]:
    body = text or ""
    return [
        kind
        for kind, words in SOURCE_KIND_KEYWORDS.items()
        if any(word in body for word in words)
    ]


def classify_document_request(data: dict) -> dict:
    """Classify a document request and extract literal fields deterministically."""

    text = data.get("source_text") or ""
    reasons: list[dict] = []
    explicit_type = data.get("document_type")
    type_hits = [
        doc_type
        for doc_type, words in KEYWORDS.items()
        if any(word in text for word in words)
    ]
    document_type: str | None = None
    method = "none"
    base = 0.3
    if explicit_type:
        document_type = explicit_type
        if explicit_type in AUTOMATION_DOCUMENT_TYPES:
            method = "explicit"
            base = 0.9
            conflicts = [kind for kind in type_hits if kind != explicit_type]
            if conflicts:
                reasons.append(
                    _reason(
                        "type_conflict",
                        f"指定类型 {DOCUMENT_TYPE_LABELS[explicit_type]} 与描述命中的"
                        f"其它类型关键词冲突，转人工核对",
                    )
                )
                base = 0.4
        else:
            method = "unsupported"
            base = 0.2
            reasons.append(
                _reason(
                    "unsupported_document_type",
                    f"单据类型 {explicit_type} 不在本期自动化模板范围"
                    "（仅收入确认单、计提摊销单）",
                )
            )
    elif len(type_hits) == 1:
        document_type = type_hits[0]
        method = "keyword"
        base = 0.85
    elif len(type_hits) > 1:
        reasons.append(
            _reason(
                "type_ambiguous",
                "描述同时命中多类单据关键词，无法唯一分类，转人工核对",
            )
        )
        base = 0.4
    else:
        reasons.append(
            _reason("type_missing", "无法从描述唯一确定单据类型，转人工核对")
        )

    document_date = data.get("document_date")
    if not document_date:
        dates = parse_date_from_text(text)
        if len(dates) == 1:
            document_date = dates[0]
        elif len(dates) > 1:
            reasons.append(
                _reason(
                    "date_ambiguous",
                    f"描述中出现多个日期（{', '.join(dates)}），不猜测单据日期",
                )
            )
        else:
            reasons.append(_reason("date_missing", "未提供或未抽取到单据日期"))

    amount_cents: int | None = None
    raw_amount = data.get("amount")
    if raw_amount is not None:
        amount_cents = money_to_cents(raw_amount)
        if amount_cents <= 0:
            reasons.append(_reason("amount_not_positive", "金额必须大于零"))
            amount_cents = None
    else:
        values = _extract_values(AMOUNT_RE, text)
        if len(values) == 1:
            amount_cents = values[0]
        elif len(values) > 1:
            reasons.append(
                _reason(
                    "amount_ambiguous",
                    "描述中出现多个金额，不按其中任一金额制单，转人工核对",
                )
            )
        else:
            reasons.append(_reason("amount_missing", "未提供或未抽取到金额"))
        if amount_cents == 0:
            reasons.append(_reason("amount_not_positive", "金额必须大于零"))
            amount_cents = None

    tax_cents: int | None = None
    raw_tax = data.get("tax_amount")
    if raw_tax is not None:
        tax_cents = money_to_cents(raw_tax)
    else:
        values = _extract_values(TAX_RE, text)
        if len(values) == 1:
            tax_cents = values[0]
        elif len(values) > 1:
            reasons.append(
                _reason(
                    "tax_ambiguous",
                    "描述中出现多个税额，不按其中任一税额制单，转人工核对",
                )
            )

    if document_type == "accrual_amortization":
        if tax_cents not in (None, 0):
            reasons.append(
                _reason(
                    "tax_unsupported",
                    "计提摊销模板不包含税额，含税额场景转人工处理",
                )
            )
        if "tax_ambiguous" not in {item["code"] for item in reasons}:
            tax_cents = 0 if tax_cents is None else tax_cents
    elif tax_cents is None and "tax_ambiguous" not in {
        item["code"] for item in reasons
    }:
        reasons.append(
            _reason(
                "tax_missing",
                "未提供或未抽取到税额，系统不臆造税额，转人工核对",
            )
        )

    total_cents: int | None = None
    if amount_cents is not None and tax_cents is not None:
        total_cents = amount_cents + tax_cents
        if total_cents > MAX_CENTS:
            reasons.append(_reason("amount_overflow", "价税合计超出允许金额范围"))
            total_cents = None

    counterparty = (data.get("counterparty") or "").strip()
    if not counterparty:
        parties = [match.group(2).strip() for match in PARTY_RE.finditer(text)
                   if match.group(2).strip()]
        unique_parties = list(dict.fromkeys(parties))
        if len(unique_parties) == 1:
            counterparty = unique_parties[0]
        elif len(unique_parties) > 1:
            reasons.append(
                _reason(
                    "counterparty_ambiguous",
                    "描述中出现多个往来方，不猜测对方户名，转人工核对",
                )
            )
        else:
            reasons.append(_reason("counterparty_missing", "未提供或未抽取到往来方"))

    summary = (data.get("summary") or "").strip()
    if not summary:
        collapsed = " ".join(text.split())
        summary = collapsed[:200]
    if not summary:
        reasons.append(_reason("summary_missing", "缺少摘要且描述为空"))

    if reasons:
        confidence = max(0.0, min(base - 0.15 * len(reasons), 0.6))
    else:
        confidence = min(1.0, base + 0.1)
    auto_eligible = (
        not reasons
        and document_type in AUTOMATION_DOCUMENT_TYPES
        and amount_cents is not None
        and tax_cents is not None
        and total_cents is not None
        and confidence >= 0.8
    )
    return {
        "document_type": document_type,
        "type_method": method,
        "confidence": round(confidence, 2),
        "confidence_band": "high" if auto_eligible else "low",
        "auto_eligible": auto_eligible,
        "reasons": reasons,
        "fields": {
            "document_type": document_type,
            "document_date": document_date or None,
            "counterparty": counterparty,
            "summary": summary,
            "amount": cents_to_money(amount_cents) if amount_cents is not None else None,
            "tax_amount": cents_to_money(tax_cents) if tax_cents is not None else None,
            "amount_cents": amount_cents,
            "tax_cents": tax_cents,
            "total_cents": total_cents,
            "template_id": data.get("template_id"),
        },
        "signals": {
            "keyword_types": type_hits,
            "method": method,
        },
    }


def build_document_lines(
    document_type: str,
    amount_cents: int,
    tax_cents: int,
    *,
    debit_code: str | None = None,
    credit_code: str | None = None,
) -> list[dict]:
    """Build balanced document lines from fixed/template accounts and cents."""

    if document_type == "income_confirmation":
        mapping = ACCOUNT_MAPPING["income_confirmation"]
        total_cents = amount_cents + tax_cents
        if total_cents > MAX_CENTS:
            raise ValueError("价税合计超出允许金额范围")
        lines = [
            {
                "summary": "应收账款",
                "account_code": mapping["debit"],
                "direction": "debit",
                "amount": cents_to_money(total_cents),
            },
            {
                "summary": "主营业务收入",
                "account_code": mapping["revenue"],
                "direction": "credit",
                "amount": cents_to_money(amount_cents),
            },
        ]
        if tax_cents > 0:
            lines.append(
                {
                    "summary": "应交税费-应交增值税（销项税额）",
                    "account_code": mapping["tax"],
                    "direction": "credit",
                    "amount": cents_to_money(tax_cents),
                }
            )
        return lines
    if document_type == "accrual_amortization":
        if not debit_code or not credit_code:
            raise ValueError("计提摊销必须由唯一模板确定借贷科目")
        amount = cents_to_money(amount_cents)
        return [
            {
                "summary": "计提摊销",
                "account_code": debit_code,
                "direction": "debit",
                "amount": amount,
            },
            {
                "summary": "计提摊销",
                "account_code": credit_code,
                "direction": "credit",
                "amount": amount,
            },
        ]
    raise ValueError(f"不支持的自动化单据类型：{document_type}")


def income_required_account_codes(tax_cents: int) -> list[str]:
    mapping = ACCOUNT_MAPPING["income_confirmation"]
    codes = [mapping["debit"], mapping["revenue"]]
    if tax_cents > 0:
        codes.append(mapping["tax"])
    return codes


def invoice_mapping(direction: str) -> dict | None:
    if direction == "input":
        return dict(ACCOUNT_MAPPING["invoice_input"])
    if direction == "output":
        return dict(ACCOUNT_MAPPING["invoice_output"])
    return None
