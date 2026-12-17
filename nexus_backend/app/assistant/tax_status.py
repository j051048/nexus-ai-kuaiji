"""Read-only tax filing status for the assistant and group overviews.

The projection comes from ``app.tax_workbench.facts`` (the single source of
truth for local confirmations, registered external receipts and independent
verification).  This module never writes to the tax tables, never creates a
second filing ledger and never guesses a rate.  Only an external filing receipt
that passed independent verification is described as filed; a local return
confirmation is explicitly reported as *not* equivalent to filing.
"""

from __future__ import annotations

import re

from ..tax_workbench.facts import project as tax_facts_project
from .scope import book_read_scope
from .tax_rates import period_of

KIND_LABELS = {"vat": "增值税", "surtax": "附加税费"}
KINDS = ("vat", "surtax")

_RATE_WORDS = re.compile(r"税率|征收率|几个点|[%％]")
_FILING_HINTS = (
    "申报状态",
    "申报进度",
    "申报了吗",
    "申报了没",
    "是否已申报",
    "有没有申报",
    "有没有报税",
    "已申报",
    "申报成功",
    "申报结果",
    "申报情况",
    "外部回执",
    "申报回执",
    "回执核验",
    "报税了吗",
    "报税状态",
    "税款事实",
    "缴款状态",
    "是否已缴",
    "完税",
)
_GROUP_HINTS = (
    "集团",
    "各公司",
    "各家",
    "全部公司",
    "所有公司",
    "子公司",
    "公司对比",
    "企业对比",
    "跨公司",
    "排名",
)
_NOTICE = "仅经独立核验的外部申报回执计为已申报；本地确认不等同于已申报；系统不代申报"


def is_filing_status_question(text: str) -> bool:
    """Only status questions are answered locally; policy/how-to stays with the model."""
    text = str(text or "")
    if _RATE_WORDS.search(text):
        return False
    if any(word in text for word in _GROUP_HINTS):
        return False
    return any(word in text for word in _FILING_HINTS)


def tax_filing_projection(conn, book, period=None) -> dict:
    """Compact, verified-only tax filing state for snapshots (read-only)."""
    period = period or book["period"]
    facts = tax_facts_project(conn, book, period)
    kinds = facts["kinds"]
    external = [kind for kind in KINDS if kinds[kind]["external_verified"]]
    local_only = [
        kind
        for kind in KINDS
        if kinds[kind]["local_confirmed"] and not kinds[kind]["external_verified"]
    ]
    return {
        "period": period,
        "vat_external_verified": bool(kinds["vat"]["external_verified"]),
        "surtax_external_verified": bool(kinds["surtax"]["external_verified"]),
        "external_filing_verified": (
            bool(kinds["vat"]["external_verified"]) and bool(kinds["surtax"]["external_verified"])
        ),
        "vat_local_confirmed": bool(kinds["vat"]["local_confirmed"]),
        "surtax_local_confirmed": bool(kinds["surtax"]["local_confirmed"]),
        "local_confirmed_only_kinds": local_only,
        "external_verified_kinds": external,
        "externally_filed": bool(external),
        "states": {kind: kinds[kind]["filing_state"] for kind in KINDS},
        "note": _NOTICE,
    }


def _describe(kind: str, fact: dict) -> str:
    label = KIND_LABELS[kind]
    if fact["external_verified"]:
        version = fact.get("return_version_no")
        version_text = f"（申报表 v{version}）" if version else ""
        return (
            f"{label}：外部申报回执已通过独立核验{version_text}，可按已申报口径；不代表已完成缴款。"
        )
    if not fact.get("local_confirmed"):
        return f"{label}：尚未完成本地确认，也未取得经独立核验的外部申报回执，不能视为已申报。"
    version = fact.get("return_version_no")
    total = fact.get("return_total_cents")
    amount_text = ""
    if total is not None:
        from ..accounting.invariants import cents_to_money

        amount_text = f"，应纳税额 {cents_to_money(int(total))} 元"
    state = fact.get("external_state") or "missing"
    if state == "missing":
        return (
            f"{label}：仅完成本地确认（申报表 v{version}，金额口径{amount_text}），"
            "尚无经独立核验的外部申报回执；本地确认不等同于已申报，不能当作申报成功。"
        )
    if state == "unverified":
        return f"{label}：已登记外部申报回执但尚未通过独立复核人核验，不能视为已申报。"
    if state == "stale":
        return (
            f"{label}：已核验的外部回执属于旧版申报表或与其他回执编号重复，"
            "需按最新已确认版本重新登记并核验，不能视为已申报。"
        )
    if state == "rejected":
        return f"{label}：外部申报回执核验未通过，不能视为已申报。"
    if state == "revoked":
        return f"{label}：外部申报回执核验已撤销，不能视为已申报。"
    return f"{label}：{fact.get('external_state_label') or '外部申报回执状态未通过核验'}，不能视为已申报。"


def _book_for(conn, actor, company_id, period):
    scope, params = book_read_scope(actor, "b")
    if period:
        return conn.execute(
            f"SELECT b.* FROM books b WHERE b.company_id=? AND b.period=? AND {scope} "
            "ORDER BY b.id DESC LIMIT 1",
            [company_id, period, *params],
        ).fetchone()
    return conn.execute(
        f"SELECT b.* FROM books b WHERE b.company_id=? AND {scope} "
        "ORDER BY b.period DESC, b.id DESC LIMIT 1",
        [company_id, *params],
    ).fetchone()


def resolve(conn, actor, company_id: str, question: str) -> dict:
    """Answer a filing-status question from the read-only facts projection."""
    period = period_of(question)
    book = _book_for(conn, actor, company_id, period)
    if book is None:
        target = period or "当前"
        return {
            "code": "tax_filing_no_book",
            "period": period,
            "answer": (
                f"{target}期间没有当前账号可读的账套，无法核对税款申报状态；"
                "本地确认或系统内凭证均不代表已向税务机关申报。系统不代申报，请人工到电子税务局核实。"
            ),
        }
    period = book["period"]
    facts = tax_facts_project(conn, book, period)
    kinds = facts["kinds"]
    lines = [_describe(kind, kinds[kind]) for kind in KINDS]
    external = [kind for kind in KINDS if kinds[kind]["external_verified"]]
    local_only = [
        kind
        for kind in KINDS
        if kinds[kind]["local_confirmed"] and not kinds[kind]["external_verified"]
    ]
    if external:
        code = "tax_filing_external_verified"
    elif local_only:
        code = "tax_filing_local_only"
    else:
        code = "tax_filing_not_confirmed"
    answer = f"{period} 税款申报状态（{_NOTICE}）：\n" + "\n".join(f"- {line}" for line in lines)
    return {"code": code, "period": period, "answer": answer}
