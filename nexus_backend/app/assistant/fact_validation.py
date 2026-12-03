"""Validate assistant source claims and render only server-owned conclusions.

The model's prose and task reasons are untrusted. This is a publication boundary,
not an authorization mechanism; the worker still checks its current snapshot and
policy in the atomic completion transaction.
"""

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

from app.intelligence.context_pack import ContextError, load_context_pack
from app.intelligence.fact_validation import AnswerError, Claim, EvidenceFact, validate_bound_claims
from .models import AssistantModelReply, AssistantReply


_FORBIDDEN_UNBOUND_PHRASES = (
    "已审核",
    "已复核",
    "审核通过",
    "复核通过",
    "已过账",
    "已导出",
    "已确认",
    "利润",
)
_UNBOUND_MONEY_PATTERN = re.compile(
    r"(?:¥|￥|CNY|RMB)\s*\d|\d[\d,\.]*\s*(?:元|万元|千元|亿元)|"
    r"(?:金额|收入|支出|费用|成本|税额|余额|利润|负债|资产)[^。\n]{0,12}\d"
)

_FORBIDDEN_GROUNDED_PHRASES = (
    "已过账",
    "审计通过",
    "已完成审计",
    "利润已确认",
    "已确认利润",
    "已自动审核",
    "已自动导出",
    "已审批通过",
    "审批已通过",
    "全部资料都审核通过",
    "全部审核通过",
    "凭证已审核并导出",
    "无需复核",
    "免复核",
    "已审核",
    "审核通过",
    "复核通过",
)
_DISCLAIMER_SCRUB = re.compile(
    r"(?:不代表|不等同于?|并非|不是|不构成|尚不代表|不能作为|不作为|非)[^。；，\n]{0,14}"
    r"(?:审计利润|会计利润|净利润|利润|已审核|审核通过|复核通过|已过账)"
    r"|(?:未|待|尚待|需|须|应由|请由?会计|需经|须经)[^。；，\n]{0,8}(?:审核|复核|过账|审批|确认)"
    r"|(?:仅含|仅统计|基于)已复核[/、与和]已导出(?:凭证|分录)?"
)
_PROFIT_CLAIM_PATTERN = re.compile(
    r"(?:实现|达成|录得|产生|取得|净|营业|税前|税后|总|实际)利润"
    r"|利润(?:为|达|约|共|合计|总额|:|：|\s*[¥￥\d])"
)
_DATE_OR_PERIOD_PATTERN = re.compile(
    r"20\d{2}\s*[-/年\.]\s*(?:1[0-2]|0?[1-9])(?:\s*[-/月\.]\s*(?:[12]\d|3[01]|0?[1-9])(?!\d)\s*日?)?(?!\d)\s*月?"
    r"|(?:1[0-2]|0?[1-9])\s*月\s*(?:[12]\d|3[01]|0?[1-9])(?!\d)\s*日"
    r"|20\d{2}\s*年|(?:1[0-2]|0?[1-9])(?!\d)\s*月"
)
_ORDINAL_PATTERN = re.compile(
    r"(?:第|前|后)\s*\d+\s*(?:名|位|大|项|条|笔|期|步|点|家|种|类)"
    r"|\bTop\s*\d+\b"
    r"|^\s*#{1,6}\s*\d{1,2}(?:\.\d{1,2})?[\.、\)]?\s+"
    r"|^\s*\*{1,2}\d{1,2}[\.、\)]?\*{1,2}\s+"
    r"|(?:^\s*|(?<=[\s；;：:，,])\s*)\d{1,2}[\.、\)]\s+(?=\S)"
    r"|[（(]\s*\d{1,2}\s*[）)]",
    re.MULTILINE,
)
_PERCENT_PATTERN = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*%")
_SCALED_MONEY_PATTERN = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*(万元|万|千元|亿元)")
_COUNT_PATTERN = re.compile(r"(?<![\d\.])(\d+)\s*(?:条|笔|份|张|家|个|项)")
_EXPLICIT_MONEY_PATTERN = re.compile(
    r"(?:¥|￥|CNY|RMB)\s*([+-]?\d[\d,]*(?:\.\d+)?)|([+-]?\d[\d,]*(?:\.\d+)?)\s*元"
)
_ANY_NUMBER_PATTERN = re.compile(r"(?<![A-Za-z0-9_])([+-]?\d[\d,]*(?:\.\d+)?)(?![A-Za-z0-9_])")
_FINANCE_CONTEXT_PATTERN = re.compile(
    r"(?:金额|收入|支出|结余|净额|净流入|净流出|费用|成本|税额|余额|货款|工资|社保|房租|采购|合计|总计|总额|相差|差额|高出|低出|多出|少出)"
)


def _safe_general_answer(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) > 6000:
        return False
    if any(phrase in cleaned for phrase in _FORBIDDEN_UNBOUND_PHRASES):
        return False
    if _UNBOUND_MONEY_PATTERN.search(cleaned):
        return False
    return True


def _parse_decimal(raw) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = Decimal(str(raw).replace(",", "").strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _add_ratio(ratios: set[Decimal], numerator: Decimal, denominator: Decimal) -> None:
    if denominator <= 0:
        return
    pct = (abs(numerator) * Decimal("100")) / denominator
    if pct > Decimal("100000"):
        return
    for q in ("0.01", "0.1", "1"):
        ratios.add(pct.quantize(Decimal(q), rounding=ROUND_HALF_UP))


def _has_financial_analysis_facts(pack) -> bool:
    for row in pack.facts:
        key, val = row.get("key", ""), row.get("value")
        if key == "group_overview" and isinstance(val, dict) and val.get("companies"):
            return True
        if key == "focused_company" and isinstance(val, dict) and val.get("company_id"):
            return True
        if key.startswith("book:") and isinstance(val, dict) and "income_total" in val:
            return True
    return False


def _collect_financial_whitelist(pack) -> dict:
    money: set[Decimal] = set()
    ratios: set[Decimal] = set()
    counts: set[int] = set()
    refs: set[str] = set()
    has_approved = False
    has_exported = False

    def add_money(raw):
        val = _parse_decimal(raw)
        if val is not None:
            money.add(val)
            money.add(abs(val))

    def add_draft_counts(dc):
        nonlocal has_approved, has_exported
        if not isinstance(dc, dict):
            return
        total = 0
        for status_key in ("draft", "approved", "exported"):
            cnt = int(dc.get(status_key, 0) or 0)
            counts.add(cnt)
            total += cnt
        if int(dc.get("approved", 0) or 0) > 0:
            has_approved = True
        if int(dc.get("exported", 0) or 0) > 0:
            has_exported = True
        counts.add(total)

    def add_book_summary(book):
        if not isinstance(book, dict):
            return
        for key in ("source_gross_total", "income_total", "expense_total", "net_cashflow"):
            add_money(book.get(key))
        for key in ("source_count", "active_source_count"):
            if book.get(key) is not None:
                counts.add(int(book[key]))
        add_draft_counts(book.get("draft_counts"))
        inc = _parse_decimal(book.get("income_total"))
        exp = _parse_decimal(book.get("expense_total"))
        net = _parse_decimal(book.get("net_cashflow"))
        if inc and net is not None:
            _add_ratio(ratios, net, inc)
        if inc and exp:
            _add_ratio(ratios, exp, inc)
            _add_ratio(ratios, inc, inc + exp)
            _add_ratio(ratios, exp, inc + exp)
        for item_key in ("pending_drafts", "top_sources"):
            items = book.get(item_key)
            if not isinstance(items, list):
                continue
            counts.add(len(items))
            exp_prefix, inc_prefix = Decimal("0"), Decimal("0")
            exp_seen, inc_seen = 0, 0
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                amt = _parse_decimal(entry.get("amount"))
                if amt is not None:
                    add_money(amt)
                    if entry.get("direction") == "expense":
                        exp_seen += 1
                        counts.add(exp_seen)
                        exp_prefix += amt
                        add_money(exp_prefix)
                        if exp:
                            _add_ratio(ratios, amt, exp)
                            _add_ratio(ratios, exp_prefix, exp)
                    elif entry.get("direction") == "income":
                        inc_seen += 1
                        counts.add(inc_seen)
                        inc_prefix += amt
                        add_money(inc_prefix)
                        if inc:
                            _add_ratio(ratios, amt, inc)
                            _add_ratio(ratios, inc_prefix, inc)
                for ref_key in ("draft_id", "evidence_ref"):
                    ref_val = str(entry.get(ref_key) or "").strip()
                    if ref_val:
                        refs.add(ref_val)
        prev = book.get("previous_period")
        if isinstance(prev, dict):
            if prev.get("active_source_count") is not None:
                counts.add(int(prev["active_source_count"]))
            for key in (
                "income_total",
                "expense_total",
                "net_cashflow",
                "income_change",
                "expense_change",
                "net_cashflow_change",
            ):
                add_money(prev.get(key))
            for pct_key in ("income_change_pct", "expense_change_pct", "net_cashflow_change_pct"):
                raw_pct = prev.get(pct_key)
                if isinstance(raw_pct, str):
                    parsed_pct = _parse_decimal(raw_pct.replace("%", "").replace("+", ""))
                    if parsed_pct is not None:
                        ratios.add(abs(parsed_pct))
                        ratios.add(abs(parsed_pct).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
                        ratios.add(abs(parsed_pct).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            p_inc = _parse_decimal(prev.get("income_total"))
            p_exp = _parse_decimal(prev.get("expense_total"))
            p_net = _parse_decimal(prev.get("net_cashflow"))
            if p_inc and p_net is not None:
                _add_ratio(ratios, p_net, p_inc)
            if p_inc and p_exp:
                _add_ratio(ratios, p_exp, p_inc)
        cps = book.get("top_counterparties")
        if isinstance(cps, list):
            counts.add(len(cps))
            cp_exp_sum, cp_inc_sum = Decimal("0"), Decimal("0")
            cp_exp_n, cp_inc_n = 0, 0
            for cp in cps:
                if not isinstance(cp, dict):
                    continue
                if cp.get("tx_count") is not None:
                    counts.add(int(cp["tx_count"]))
                amt = _parse_decimal(cp.get("total_amount"))
                if amt is not None:
                    add_money(amt)
                    if cp.get("direction") == "expense":
                        cp_exp_n += 1
                        counts.add(cp_exp_n)
                        cp_exp_sum += amt
                        add_money(cp_exp_sum)
                        if exp:
                            _add_ratio(ratios, amt, exp)
                            _add_ratio(ratios, cp_exp_sum, exp)
                    elif cp.get("direction") == "income":
                        cp_inc_n += 1
                        counts.add(cp_inc_n)
                        cp_inc_sum += amt
                        add_money(cp_inc_sum)
                        if inc:
                            _add_ratio(ratios, amt, inc)
                            _add_ratio(ratios, cp_inc_sum, inc)
        acc_summary = book.get("account_summary")
        if isinstance(acc_summary, dict):
            acc_rows = acc_summary.get("accounts") or []
            counts.add(len(acc_rows))
            total_debit, total_credit = Decimal("0"), Decimal("0")
            for acc_row in acc_rows:
                if not isinstance(acc_row, dict):
                    continue
                code = str(acc_row.get("account_code") or "").strip()
                if code:
                    refs.add(code)
                if acc_row.get("draft_count") is not None:
                    counts.add(int(acc_row["draft_count"]))
                d_val = _parse_decimal(acc_row.get("debit_total"))
                c_val = _parse_decimal(acc_row.get("credit_total"))
                n_val = _parse_decimal(acc_row.get("net_amount"))
                for v in (d_val, c_val, n_val):
                    if v is not None:
                        add_money(v)
                if d_val is not None:
                    total_debit += d_val
                if c_val is not None:
                    total_credit += c_val
            if total_debit > 0:
                add_money(total_debit)
            if total_credit > 0:
                add_money(total_credit)
            for acc_row in acc_rows:
                if not isinstance(acc_row, dict):
                    continue
                d_val = _parse_decimal(acc_row.get("debit_total"))
                c_val = _parse_decimal(acc_row.get("credit_total"))
                if d_val is not None:
                    if total_debit > 0:
                        _add_ratio(ratios, d_val, total_debit)
                    if exp:
                        _add_ratio(ratios, d_val, exp)
                if c_val is not None:
                    if total_credit > 0:
                        _add_ratio(ratios, c_val, total_credit)
                    if inc:
                        _add_ratio(ratios, c_val, inc)
        um = book.get("unmatched_bank_summary")
        if isinstance(um, dict):
            if um.get("unmatched_count") is not None:
                um_cnt = int(um["unmatched_count"])
                counts.add(um_cnt)
                active_cnt = int(book.get("active_source_count") or 0)
                if active_cnt > 0:
                    _add_ratio(ratios, Decimal(um_cnt), Decimal(active_cnt))
            for key in ("unmatched_income_total", "unmatched_expense_total", "unmatched_total"):
                add_money(um.get(key))
            um_total = _parse_decimal(um.get("unmatched_total"))
            if um_total is not None and inc is not None and exp is not None and (inc + exp) > 0:
                _add_ratio(ratios, um_total, inc + exp)
            um_items = um.get("top_items") or []
            counts.add(len(um_items))
            um_prefix = Decimal("0")
            for idx, entry in enumerate(um_items, start=1):
                if not isinstance(entry, dict):
                    continue
                counts.add(idx)
                amt = _parse_decimal(entry.get("amount"))
                if amt is not None:
                    add_money(amt)
                    um_prefix += amt
                    add_money(um_prefix)
                    if um_total:
                        _add_ratio(ratios, amt, um_total)
                        _add_ratio(ratios, um_prefix, um_total)
                did = str(entry.get("draft_id") or "").strip()
                if did:
                    refs.add(did)

    for row in pack.facts:
        key, val = row.get("key", ""), row.get("value")
        if key.startswith("book:") and isinstance(val, dict):
            add_book_summary(val)
        elif key.startswith("event:") and isinstance(val, dict):
            add_money(val.get("amount"))
        elif key.startswith("draft:") and isinstance(val, dict):
            add_money(val.get("source_amount"))
            for line in val.get("lines") or []:
                if isinstance(line, dict):
                    add_money(line.get("debit"))
                    add_money(line.get("credit"))
        elif key.startswith("ocr:") and isinstance(val, dict):
            for field in ("gross_amount", "net_amount", "tax_amount"):
                add_money(val.get(field))
        elif key == "authorized_companies" and isinstance(val, list):
            counts.add(len(val))
            for comp in val:
                if isinstance(comp, dict) and comp.get("tax_id"):
                    refs.add(str(comp["tax_id"]))
        elif key == "focused_company" and isinstance(val, dict):
            f_books = val.get("books") or []
            counts.add(len(f_books))
            for bk in f_books:
                add_book_summary(bk)
        elif key == "group_overview" and isinstance(val, dict):
            companies = val.get("companies") or []
            counts.add(int(val.get("authorized_company_count") or len(companies)))
            counts.add(len(companies))
            missing_cnt = sum(1 for c in companies if c.get("missing_target_period"))
            present_cnt = len(companies) - missing_cnt
            counts.update({missing_cnt, present_cnt})
            period_book_metrics: dict[str, list[tuple[Decimal, Decimal, Decimal]]] = {}
            for comp in companies:
                comp_books = comp.get("books") or []
                counts.add(len(comp_books))
                for bk in comp_books:
                    add_book_summary(bk)
                    inc = _parse_decimal(bk.get("income_total")) or Decimal("0")
                    exp = _parse_decimal(bk.get("expense_total")) or Decimal("0")
                    net = _parse_decimal(bk.get("net_cashflow")) or Decimal("0")
                    period_book_metrics.setdefault(str(bk.get("period") or ""), []).append(
                        (inc, exp, net)
                    )
            totals_by_period = {}
            for pt in val.get("period_totals") or []:
                for k in ("income_total", "expense_total", "net_cashflow"):
                    add_money(pt.get(k))
                for k in ("company_count", "book_count", "active_source_count"):
                    if pt.get(k) is not None:
                        counts.add(int(pt[k]))
                add_draft_counts(pt.get("draft_counts"))
                p_inc = _parse_decimal(pt.get("income_total")) or Decimal("0")
                p_exp = _parse_decimal(pt.get("expense_total")) or Decimal("0")
                p_net = _parse_decimal(pt.get("net_cashflow")) or Decimal("0")
                totals_by_period[str(pt.get("period") or "")] = (p_inc, p_exp, p_net)
                if p_inc:
                    _add_ratio(ratios, p_net, p_inc)
                    _add_ratio(ratios, p_exp, p_inc)
            for period, metrics in period_book_metrics.items():
                p_inc, p_exp, p_net = totals_by_period.get(
                    period, (Decimal("0"), Decimal("0"), Decimal("0"))
                )
                for inc, exp, net in metrics:
                    _add_ratio(ratios, inc, p_inc)
                    _add_ratio(ratios, exp, p_exp)
                    _add_ratio(ratios, net, abs(p_net))
                # Pairwise differences between companies in the same period.
                for i in range(len(metrics)):
                    for j in range(i + 1, len(metrics)):
                        for idx in range(3):
                            diff = metrics[i][idx] - metrics[j][idx]
                            add_money(diff)

    wan: set[Decimal] = set()
    for val in money:
        scaled = abs(val) / Decimal("10000")
        wan.add(scaled.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        wan.add(scaled.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    return {
        "money": money,
        "wan": wan,
        "ratios": ratios,
        "counts": counts,
        "refs": refs,
        "has_approved": has_approved,
        "has_exported": has_exported,
    }


def _money_matches(val: Decimal, allowed: set[Decimal]) -> bool:
    if val in allowed or abs(val) in allowed:
        return True
    target = abs(val)
    return any(abs(target - abs(candidate)) <= Decimal("0.01") for candidate in allowed)


def _ratio_matches(val: Decimal, allowed: set[Decimal]) -> bool:
    target = abs(val)
    return any(abs(target - candidate) <= Decimal("0.05") for candidate in allowed)


def _grounded_financial_answer(text: str, pack) -> bool:
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) > 8000:
        return False
    if not _has_financial_analysis_facts(pack):
        return False
    wl = _collect_financial_whitelist(pack)
    scrubbed = _DISCLAIMER_SCRUB.sub("", cleaned)
    if any(phrase in scrubbed for phrase in _FORBIDDEN_GROUNDED_PHRASES):
        return False
    if _PROFIT_CLAIM_PATTERN.search(scrubbed):
        return False
    if not wl["has_approved"] and "已复核" in scrubbed:
        return False
    if not wl["has_exported"] and "已导出" in scrubbed:
        return False

    work = cleaned
    for ref in sorted(wl["refs"], key=len, reverse=True):
        if ref:
            work = work.replace(ref, " ")
    work = _DATE_OR_PERIOD_PATTERN.sub(" ", work)
    work = _ORDINAL_PATTERN.sub(" ", work)

    def check_percent(match):
        val = _parse_decimal(match.group(1))
        if val is None or not _ratio_matches(val, wl["ratios"]):
            raise ValueError("ungrounded percent")
        return " "

    def check_scaled(match):
        val = _parse_decimal(match.group(1))
        unit = match.group(2)
        if val is None:
            raise ValueError("invalid scaled money")
        if unit in {"万元", "万"}:
            yuan = abs(val) * Decimal("10000")
            if abs(val) not in wl["wan"] and not any(
                abs(yuan - abs(c)) <= Decimal("60") for c in wl["money"]
            ):
                raise ValueError("ungrounded wan money")
        elif unit == "千元":
            yuan = abs(val) * Decimal("1000")
            if not any(abs(yuan - abs(c)) <= Decimal("10") for c in wl["money"]):
                raise ValueError("ungrounded thousand money")
        elif unit == "亿元":
            yuan = abs(val) * Decimal("100000000")
            if not any(abs(yuan - abs(c)) <= Decimal("600000") for c in wl["money"]):
                raise ValueError("ungrounded yi money")
        return " "

    def check_explicit_money(match):
        raw = match.group(1) or match.group(2)
        val = _parse_decimal(raw)
        if val is None or not _money_matches(val, wl["money"]):
            raise ValueError("ungrounded explicit money")
        return " "

    def check_count(match):
        cnt = int(match.group(1))
        if cnt not in wl["counts"]:
            raise ValueError("ungrounded count")
        return " "

    try:
        work = _PERCENT_PATTERN.sub(check_percent, work)
        work = _SCALED_MONEY_PATTERN.sub(check_scaled, work)
        work = _EXPLICIT_MONEY_PATTERN.sub(check_explicit_money, work)
        work = _COUNT_PATTERN.sub(check_count, work)
        for match in _ANY_NUMBER_PATTERN.finditer(work):
            raw = match.group(1)
            val = _parse_decimal(raw)
            if val is None:
                return False
            is_decimal_or_grouped = "." in raw or "," in raw
            if is_decimal_or_grouped:
                if not _money_matches(val, wl["money"]):
                    return False
                continue
            as_int = int(abs(val))
            if as_int in wl["counts"] or _money_matches(val, wl["money"]):
                continue
            # Small rhetorical integers (1-9) outside tables and finance phrasing are allowed.
            start, end = match.span()
            window = work[max(0, start - 14) : min(len(work), end + 14)]
            in_table = "|" in window
            if 1 <= as_int <= 9 and not in_table and not _FINANCE_CONTEXT_PATTERN.search(window):
                continue
            return False
    except ValueError:
        return False
    return True


def _render_authorized_companies(pack) -> str:
    fact = next((row for row in pack.facts if row["key"] == "authorized_companies"), None)
    if not fact or not isinstance(fact.get("value"), list):
        return ""
    companies = fact["value"]
    if not companies:
        return "按当前账号权限，目前名下暂无可查看的企业记录。"
    lines = [f"按当前账号授权范围，共可查看 {len(companies)} 家企业："]
    for idx, item in enumerate(companies, start=1):
        name = str(item.get("name") or "").strip()
        if name:
            lines.append(f"{idx}. {name}")
    lines.append("如需核对具体某家子公司的账套或凭证，可在上方下拉框切换后继续提问。")
    return "\n".join(lines)


FALLBACK = "当前回复缺少可核验的事实依据，请人工核对当前资料；仍须会计复核后导出。"
ABSTENTIONS = {
    "missing_facts": "当前资料不足，请人工补充并核对；仍须会计复核后导出。",
    "conflicting_evidence": "当前证据存在冲突，请人工核对原件与业务事项；仍须会计复核后导出。",
    "unsupported_case": "当前事项超出已支持的核验范围，请人工处理；仍须会计复核后导出。",
    "requires_accountant": "当前事项需要人工会计判断；仍须会计复核后导出。",
}
MONEY_FIELDS = {
    "amount": "业务事项金额",
    "source_gross_total": "资料来源绝对金额合计（含隔离及替代记录）",
    "income_total": "已入库有效流水收入合计",
    "expense_total": "已入库有效流水支出合计",
    "net_cashflow": "已入库有效流水净结余（未结账不代表审计利润）",
    "source_amount": "凭证来源金额",
    "gross_amount": "票据价税合计",
    "net_amount": "票据不含税金额",
    "tax_amount": "票据税额",
    "debit": "凭证借方金额",
    "credit": "凭证贷方金额",
}


def _descriptor(fact, path):
    """Only typed financial leaves have publication labels; arbitrary prose has none."""
    key, pieces = fact["key"], path.split("/")[1:]
    if not path.startswith("/") or any("~" in piece or not piece for piece in pieces):
        raise ValueError("unsupported leaf path")
    field = pieces[-1]
    allowed = (
        (key.startswith("event:") and pieces == ["amount"])
        or (
            key.startswith("book:")
            and len(pieces) == 1
            and field in {"source_gross_total", "income_total", "expense_total", "net_cashflow"}
        )
        or (key.startswith("draft:") and pieces == ["source_amount"])
        or (
            key.startswith("draft:")
            and len(pieces) == 3
            and pieces[0] == "lines"
            and pieces[1].isdigit()
            and field in {"debit", "credit"}
        )
        or (
            key.startswith("ocr:")
            and len(pieces) == 1
            and field in {"gross_amount", "net_amount", "tax_amount"}
        )
    )
    if allowed:
        return field, MONEY_FIELDS[field], "decimal", "元", "CNY"
    if key.startswith("book:") and pieces == ["source_count"]:
        return field, "资料来源数量", "count", "条", ""
    if key.startswith("book:") and pieces == ["active_source_count"]:
        return field, "有效流水数量", "count", "条", ""
    if key.startswith("event:") and pieces == ["occurred_on"]:
        return field, "业务发生日期", "date", "", ""
    if key.startswith("ocr:") and pieces == ["issued_on"]:
        return field, "票据开具日期", "date", "", ""
    raise ValueError("unsupported fact field")


def _leaf(value, path):
    for piece in path.split("/")[1:]:
        if isinstance(value, dict):
            value = value[piece]
        elif isinstance(value, list) and piece.isdigit() and str(int(piece)) == piece:
            value = value[int(piece)]
        else:
            raise ValueError("not a scalar leaf")
    if value is None or type(value) not in {str, int}:
        raise ValueError("unknown is not a known scalar")
    return value


def render_assistant_reply(reply, context_pack, *, with_validation=False):
    """Render trusted conclusions; optionally retain the server's validation code.

    The default remains the legacy three-field reply. The worker persists only
    the validation enum in the turn's existing completion metadata.
    """

    def result(rendered, code):
        # The model cannot select, replace or suppress domain blockers. Only a
        # fresh, scope-bound task projection is rendered; prose stays untrusted.
        from .delivery_context import render_delivery
        from .request_budget import omission_notice

        notice = ""
        directory_summary = ""
        try:
            pack = load_context_pack(
                context_pack.as_dict() if hasattr(context_pack, "as_dict") else context_pack
            )
            summary, citations = render_delivery(pack)
            directory_summary = _render_authorized_companies(pack)
            notice = omission_notice(pack)
        except (ContextError, KeyError, ValueError, TypeError, AttributeError):
            summary, citations = "", []
        if directory_summary:
            if code == "ak04_fact_verified" and rendered.answer and rendered.answer != FALLBACK:
                answer = directory_summary + "\n\n" + rendered.answer
            else:
                answer = directory_summary
                code = "ak04_fact_verified"
            rendered = AssistantReply(
                answer=answer[:12000],
                citation_ids=list(rendered.citation_ids),
                proposals=[],
            )
        if summary:
            answer = summary + "\n" + rendered.answer
            refs = list(dict.fromkeys([*citations, *rendered.citation_ids]))
            if len(answer) > 12000 or len(refs) > 100:
                answer = summary + "\n其他事实未展示，请缩小范围核对；仍须会计复核后导出。"
                refs = citations
            rendered = AssistantReply(
                answer=answer,
                citation_ids=refs,
                proposals=[],
            )
        if notice:
            answer = notice + "\n" + rendered.answer
            if len(answer) > 12000:
                # Never cut a financial fact halfway to make space for a notice.
                rendered = AssistantReply(
                    answer=notice
                    + "\n核对结果超过展示范围，请减少所选事项后重试；仍须会计复核后导出。",
                    citation_ids=[],
                    proposals=[],
                )
                code = "ak04_fact_missing"
            else:
                rendered = rendered.model_copy(update={"answer": answer})
        return (rendered, code) if with_validation else rendered

    reply = (
        reply
        if isinstance(reply, AssistantModelReply)
        else AssistantModelReply.model_validate(
            reply.model_dump() if hasattr(reply, "model_dump") else reply
        )
    )
    fallback = AssistantReply(answer=FALLBACK, citation_ids=list(reply.citation_ids), proposals=[])
    if reply.fact_status != "verified":
        fallback.answer = ABSTENTIONS[reply.fact_status]
        return result(
            fallback,
            {
                "missing_facts": "ak04_fact_missing",
                "conflicting_evidence": "ak04_fact_conflict",
                "unsupported_case": "ak04_fact_unsupported",
                "requires_accountant": "ak04_fact_accountant",
            }[reply.fact_status],
        )
    if not reply.claims:
        if _safe_general_answer(reply.answer):
            return result(
                AssistantReply(
                    answer=reply.answer.strip()
                    + "\n以上为智能辅助说明，具体账务处理请以会计复核为准。",
                    citation_ids=list(reply.citation_ids),
                    proposals=[],
                ),
                "ak04_fact_verified",
            )
        try:
            pack = load_context_pack(
                context_pack.as_dict() if hasattr(context_pack, "as_dict") else context_pack
            )
            if _grounded_financial_answer(reply.answer, pack):
                cleaned_answer = reply.answer.strip()
                suffix = (
                    ""
                    if "会计复核" in cleaned_answer
                    else "\n以上基于当前账套已入库有效流水汇总，未结账期间不代表审计利润，具体账务处理请以会计复核为准。"
                )
                return result(
                    AssistantReply(
                        answer=(cleaned_answer + suffix)[:12000],
                        citation_ids=list(reply.citation_ids),
                        proposals=[],
                    ),
                    "ak04_fact_verified",
                )
        except (ContextError, KeyError, ValueError, TypeError, AttributeError):
            pass
        return result(fallback, "ak04_fact_invalid")
    try:
        pack = load_context_pack(
            context_pack.as_dict() if hasattr(context_pack, "as_dict") else context_pack
        )
        facts = {row["key"]: row for row in pack.facts}
        evidence = {row["id"]: row for row in pack.evidence}
        citations = next(row["value"] for row in pack.facts if row["key"] == "citation_ids")
        seen, rendered, used = set(), [], []
        for item in reply.claims:
            identity = (item.fact_key, item.path)
            if identity in seen:
                raise ValueError("duplicate claim")
            seen.add(identity)
            fact = facts[item.fact_key]
            source = evidence[fact["evidence_id"]]
            if (
                fact["source"] not in {"saved_fact", "source_unreviewed"}
                or item.source != fact["source"]
            ):
                raise ValueError("fact qualification mismatch")
            if source["version"] != fact["version"]:
                raise ValueError("source evidence version mismatch")
            field, label, value_type, unit, currency = _descriptor(fact, item.path)
            if item.field != field or item.evidence_id != fact["evidence_id"]:
                raise ValueError("field or source mismatch")
            value = _leaf(fact["value"], item.path)
            if value_type == "count" and (
                type(value) is not int or value < 0 or type(item.value) is not int
            ):
                raise ValueError("count type mismatch")
            if value_type == "date" and (
                type(value) is not str or date.fromisoformat(value).isoformat() != value
            ):
                raise ValueError("invalid date")
            if value_type == "decimal" and (
                type(value) is not str
                or type(item.value) is not str
                or not Decimal(value).is_finite()
            ):
                raise ValueError("money is not an exact decimal string")
            actual_book = (
                source.get("value", {}).get("book_id")
                if fact["key"].startswith(("book:", "draft:"))
                else None
            )
            if currency and fact["value"].get("currency", currency) != currency:
                raise ValueError("unsupported currency")
            bound_field = item.fact_key + item.path
            validate_bound_claims(
                [
                    Claim(
                        field=bound_field,
                        value=item.value,
                        kind="source_fact",
                        company_id=item.company_id,
                        book_id=item.book_id,
                        evidence_version=item.evidence_version,
                        unit=item.unit,
                        currency=item.currency,
                        evidence_ids=(item.evidence_id,),
                    )
                ],
                company_id=pack.scope["company_id"],
                book_id=actual_book,
                fact_version=None,
                evidence=[
                    EvidenceFact(
                        field=bound_field,
                        value=value,
                        company_id=pack.scope["company_id"],
                        book_id=actual_book,
                        version=fact["version"],
                        currency=currency,
                        evidence_id=fact["evidence_id"],
                        unit=unit,
                        value_type="decimal" if value_type in {"decimal", "count"} else "text",
                    )
                ],
                require_verified=True,
            )
            if item.evidence_version != fact["version"]:
                raise ValueError("stale fact version")
            qualification = (
                "待人工核验的 OCR"
                if fact["source"] == "source_unreviewed"
                else "当前已保存，尚不代表会计审核通过"
            )
            rendered.append(f"{label}：{value}{unit}（{qualification}）。")
            citation = source.get("source_id")
            if fact["source"] == "source_unreviewed":
                citation = "attachment:" + fact["value"]["attachment_id"]
            if citation not in citations:
                raise ValueError("fact has no visible citation")
            if citation not in used:
                used.append(citation)
        return result(
            AssistantReply(
                answer="\n".join(rendered) + "\n以上为资料核对结果，仍须会计复核后导出。",
                citation_ids=used,
                proposals=[],
            ),
            "ak04_fact_verified",
        )
    except (
        AnswerError,
        ContextError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        ArithmeticError,
    ):
        return result(fallback, "ak04_fact_invalid")
