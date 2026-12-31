"""集团管理底稿的逐笔核对与费用试算。这里不具备法人写账能力。"""

from collections import defaultdict
import re

from ..accounting.domain import AccountingError
from ..group_consolidation.service import _fingerprint
from .consolidation import COUNTERPARTS, KIND_LABELS, line_amount, line_kind, money

PREFIX = "往来核对凭据："
LABELS = {
    "exact": "同号同额，双方唯一",
    "one_sided": "只有单方记录",
    "wrong_period": "对方记入相邻月份",
    "multiple": "同号多笔，核对部分收付",
    "difference": "双方金额不一致",
    "refund": "退款或冲销，核查原凭证",
    "missing": "缺少共同业务编号",
    "policy": "双方核算口径未确认或不一致",
}
LEFT = {"internal_receivable", "internal_revenue"}


def months(period):
    year, month = map(int, period.split("-"))
    return [
        f"{y:04d}-{m + 1:02d}"
        for y, m in (divmod(year * 12 + month - 1 + i, 12) for i in (-1, 0, 1))
    ]


def reference(*values):
    # 原件引用也可能是路径、姓名或其他单据号。只有显式的往来编号可用于匹配。
    ids = set()
    for value in values:
        match = re.fullmatch(r"往来[:：]([A-Za-z0-9][A-Za-z0-9._/-]{0,63})", (value or "").strip())
        if match:
            ids.add(match[1])
    return ids.pop() if len(ids) == 1 else ""


def reconcile(rows, period, standards):
    groups = defaultdict(list)
    for row in rows:
        a, b = row["company_id"], row["counterparty_company_id"]
        kind = line_kind(row["code"])
        if not b or a == b or not kind or kind == "internal_funding":
            continue
        left = kind in LEFT
        pair = (a, b, kind) if left else (b, a, COUNTERPARTS[kind])
        groups[(*pair, row["reference"] or "", "" if row["reference"] else row["line_id"])].append(
            {
                **row,
                "left": left,
                "amount": line_amount(kind, row["debit_cents"], row["credit_cents"]),
            }
        )
    result = []
    for (a, b, kind, ref, _), all_rows in sorted(groups.items()):
        current = [r for r in all_rows if r["period"] == period]
        if not current:
            continue
        left = [r for r in current if r["left"]]
        right = [r for r in current if not r["left"]]
        # A repeated reference next month is evidence, not another way to
        # balance this month. Do not include adjacent amounts in this pair.
        adjacent = sorted(
            (r for r in all_rows if r["period"] != period and r["period"] in months(period)),
            key=lambda r: (r["period"], r["line_id"]),
        )
        other_months = sorted({r["period"] for r in adjacent})
        amount_a = sum(r["amount"] for r in left)
        amount_b = sum(r["amount"] for r in right)
        if not ref:
            status = "missing"
        elif any(r["reversed"] or r["amount"] <= 0 for r in current):
            status = "refund"
        elif len(left) > 1 or len(right) > 1:
            status = "multiple"
        elif not left or not right:
            opposite = any(r["left"] != bool(left) for r in adjacent)
            status = "wrong_period" if opposite else "one_sided"
        elif amount_a != amount_b:
            status = "difference"
        elif adjacent:
            status = "multiple"
        elif (
            standards.get(a) not in {"enterprise", "small_enterprise"}
            or standards.get(a) != standards.get(b)
            or not all(r["policy"] for r in current)
        ):
            status = "policy"
        else:
            status = "exact"
        current.sort(key=lambda r: (not r["left"], r["line_id"]))
        result.append(
            {
                "company_id": a,
                "counterparty_company_id": b,
                "kind": kind,
                "kind_label": KIND_LABELS[kind] + " / " + KIND_LABELS[COUNTERPARTS[kind]],
                "reference": ref,
                "status": status,
                "label": LABELS[status],
                "left_cents": amount_a if left else None,
                "right_cents": amount_b if right else None,
                "difference_cents": amount_a - amount_b if left and right else None,
                "other_months": other_months,
                "entries": [_entry(r) for r in current],
                "adjacent_entries": [dict(_entry(r), period=r["period"]) for r in adjacent],
                "match_id": _fingerprint(
                    [
                        standards[a],
                        [{k: v for k, v in r.items() if k != "evidence"} for r in current],
                    ]
                )
                if status == "exact"
                else None,
            }
        )
    return result


def _entry(row):
    data = {
        "company_id": row["company_id"],
        "voucher_no": row["voucher_no"],
        "amount_cents": row["amount"],
    }
    if row.get("evidence"):
        data.update({k: row["evidence"][k] for k in ("voucher_id", "fingerprint", "book_id")})
    return data


def qualify_pairs(pairs, checks):
    """Gross totals may agree even with completely unrelated business references."""
    exact = defaultdict(int)
    unresolved = set()
    for r in checks:
        key = r["company_id"], r["counterparty_company_id"], r["kind"]
        if r["match_id"]:
            exact[key] += r["left_cents"]
        else:
            unresolved.add(key)
    for pair in pairs:
        a, b, kind = pair["company_id"], pair["counterparty_company_id"], pair["kind"]
        key = (a, b, kind) if kind in LEFT else (b, a, COUNTERPARTS[kind])
        amount = exact[key]
        if pair["status"] == "balanced" and (key in unresolved or amount != pair["left_cents"]):
            pair["status"] = "pending_detail"
        pair.update(matched_cents=amount, matched=money(amount))


def live_match(rows, a, b, match_id):
    for row in rows:
        if (
            match_id
            and row["match_id"] == match_id
            and row["company_id"] == a
            and row["counterparty_company_id"] == b
        ):
            return row
    raise AccountingError("双方记录已变化或未唯一对平，请重新核对后再办理", 409)


def current_eliminations(matches, entries, actor):
    """Exclude stale approvals on every read. Stale pending items remain rejectable."""
    index = {r["match_id"]: r for r in matches if r["match_id"]}
    usable = []
    stale = []
    for item in entries:
        note = item["note"] or ""
        if item["status"] == "rejected" or not note.startswith(PREFIX):
            usable.append(item)
            continue
        match = index.get(note[len(PREFIX) :])
        if (
            match
            and item["company_id"] == match["company_id"]
            and item["counterparty_company_id"] == match["counterparty_company_id"]
            and item["kind"] == match["kind"]
            and item["amount_cents"] == match["left_cents"]
        ):
            match["decision"] = {
                "id": item["id"],
                "status": item["status"],
                "own": item["created_by"] == actor.user_id,
            }
            usable.append(item)
        else:
            stale.append(
                {
                    "id": item["id"],
                    "status": item["status"],
                    "company_id": item["company_id"],
                    "counterparty_company_id": item["counterparty_company_id"],
                    "own": item["created_by"] == actor.user_id,
                }
            )
    return usable, stale


def allocate(total, weights):
    if (
        type(total) is not int
        or not 0 < total <= 10**15
        or not 1 <= len(weights) <= 50
        or any(type(w) is not int or not 0 < w <= 10**9 or not cid for cid, w in weights)
        or len(dict(weights)) != len(weights)
    ):
        raise AccountingError("请填写正金额和正整数权重，每家单位只能选一次", 422)
    denominator = sum(w for _, w in weights)
    items = []
    for cid, w in sorted(weights):
        base, remainder = divmod(total * w, denominator)
        items.append({"company_id": cid, "weight": w, "base_cents": base, "remainder": remainder})
    tail = total - sum(r["base_cents"] for r in items)
    for i, row in enumerate(sorted(items, key=lambda r: (-r["remainder"], r["company_id"]))):
        row["rank"] = i + 1
        row["extra_cents"] = int(i < tail)
        row["amount_cents"] = row["base_cents"] + row["extra_cents"]
        row["amount"] = money(row["amount_cents"])
    if sum(r["amount_cents"] for r in items) != total:
        raise AccountingError("分摊前后金额不符", 409)
    return {
        "weight_total": denominator,
        "total_cents": total,
        "tail_cents": tail,
        "total": money(total),
        "items": items,
        "basis": "按权重取整到分，尾差按余数从大到小各补一分，同余数按单位标识排序。",
    }
