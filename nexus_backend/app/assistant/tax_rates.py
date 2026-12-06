"""Deterministic tax-rate questions for the assistant.

A model may draft prose, but a specific rate is a business fact that must be
bound to an effective taxpayer profile and a dated, approved policy item.  This
module answers from those records only; when any of them is missing or
ambiguous it says what is missing instead of guessing.
"""

from __future__ import annotations

import re
from decimal import Decimal

KINDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("surtax", "附加税费", ("附加税", "城市维护建设税", "教育费附加", "地方教育附加")),
    ("culture_fee", "文化事业建设费", ("文化事业建设费", "文化费")),
    ("agriculture_deduction", "农产品加计扣除", ("农产品", "加计扣除")),
    ("cit_prepayment", "企业所得税预缴", ("企业所得税", "预缴")),
    ("stamp_duty", "印花税", ("印花税",)),
    ("vat_output", "增值税", ("增值税", "销项", "开具发票")),
)

TAXPAYER_LABELS = {
    "small_scale": "小规模纳税人",
    "general": "一般纳税人",
}


def is_rate_question(text: str) -> bool:
    text = str(text or "")
    if not re.search(r"税率|征收率|几个点|[%％]", text):
        return False
    return any(any(word in text for word in words) for _, _, words in KINDS)


def _kind(text: str) -> tuple[str, str]:
    for code, label, words in KINDS:
        if any(word in text for word in words):
            return code, label
    # ``is_rate_question`` guarantees a hit; keep the fallback explicit.
    return "vat_output", "增值税"


def period_of(text: str) -> str | None:
    match = re.search(r"(20\d{2})\s*[年./-]\s*(\d{1,2})(?![0-9A-Za-z])(?:\s*月)?", str(text or ""))
    if not match:
        return None
    month = int(match.group(2))
    if not 1 <= month <= 12:
        return None
    return f"{match.group(1)}-{month:02d}"


def _rate(rate_bp: int) -> str:
    value = Decimal(int(rate_bp)) / Decimal(100)
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _items(conn, profile_id: str, kind: str, period: str):
    return conn.execute(
        "SELECT * FROM tax_policy_items WHERE profile_id=? AND kind=? AND effective_from<=? "
        "AND (effective_to IS NULL OR effective_to>=?) ORDER BY kind,code,effective_from",
        (profile_id, kind, period, period),
    ).fetchall()


def resolve(conn, actor, company_id: str, question: str) -> dict:
    """Return ``{"code": ..., "answer": ...}`` for the user-visible reply.

    The caller must already hold a transaction and an authorized actor.  No
    supplier, bank, tax-bureau or notification channel is touched here.
    """
    kind, label = _kind(question)
    period = period_of(question)
    if period is None:
        return {
            "code": "tax_rate_missing_period",
            "answer": (
                "要先确定具体税率，请说明所属期间（YYYY-MM，例如 2026-09）。"
                "未确定适用期间，不能给出具体税率。"
            ),
        }
    profile = conn.execute(
        "SELECT * FROM tax_profiles WHERE company_id=? AND effective_from<=? "
        "ORDER BY effective_from DESC LIMIT 1",
        (company_id, period),
    ).fetchone()
    if profile is None:
        return {
            "code": "tax_rate_missing_taxpayer",
            "answer": (
                f"{period} 尚未登记该期间生效的纳税人档案（小规模/一般纳税人及征收方式），"
                "无法确定税率。请先在税务工作底稿补充档案后再问。"
            ),
        }
    rows = _items(conn, profile["id"], kind, period)
    if not rows:
        return {
            "code": "tax_rate_missing_basis",
            "answer": (
                f"{period} 已有纳税人档案，但缺少该期间适用的{label}政策依据"
                "（文号、批准人、有效期），不能只凭档案税率或别的税种依据回答。"
                "请补充政策依据后复核。"
            ),
        }
    by_code: dict[str, list] = {}
    for row in rows:
        by_code.setdefault(row["code"], []).append(row)
    conflicts = [
        (code, items)
        for code, items in by_code.items()
        if len({(item["kind"], int(item["rate_bp"])) for item in items}) > 1
    ]
    if conflicts:
        detail = "；".join(
            f"{code}："
            + "、".join(
                sorted(
                    {
                        _rate(int(item["rate_bp"])) + "%（自 " + item["effective_from"] + "）"
                        for item in items
                    }
                )
            )
            for code, items in conflicts
        )
        return {
            "code": "tax_rate_conflict",
            "answer": (
                f"{period} {label}存在相互冲突的政策版本：{detail}。"
                "请先由税务负责人确定唯一有效依据；系统不会猜一个税率。"
            ),
        }
    if len(by_code) > 1:
        detail = "；".join(
            f"{items[0]['code']} {items[0]['name']} {_rate(int(items[0]['rate_bp']))}%"
            for items in by_code.values()
        )
        return {
            "code": "tax_rate_ambiguous",
            "answer": (
                f"{period} {label}存在多档税率：{detail}。"
                "请按业务类型（如货物/服务、专票/普票）确认后我再给出对应税率；"
                "系统不会合并成一个税率。"
            ),
        }
    item = next(iter(by_code.values()))[0]
    taxpayer = TAXPAYER_LABELS.get(profile["taxpayer_type"], profile["taxpayer_type"])
    return {
        "code": "tax_rate_grounded",
        "answer": (
            f"{period} {label}税率：{_rate(int(item['rate_bp']))}%（{taxpayer}）。"
            f"依据：{item['code']} {item['name']}，{item['authority']}，"
            f"自 {item['effective_from']} 生效。"
            "以上为政策查询，不构成纳税申报；请会计按实际业务复核。"
        ),
    }
