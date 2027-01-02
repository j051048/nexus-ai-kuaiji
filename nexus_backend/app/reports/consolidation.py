"""Group management consolidation trial worksheet (Batch 10-1.2).

This module deliberately stays outside the statutory ledger:

* it only reads posted vouchers and voucher lines;
* related-party matching is driven by an explicit firm-level mapping, never by
  guessing from account names or counterparty text;
* manual eliminations live in their own append-only table with an independent
  reviewer, so no single-company voucher, book or period is ever rewritten.

Every amount is an integer number of cents.
"""

import json
from datetime import datetime, timezone
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError

STATEMENT = "集团管理合并试算（非经审计法定合并报表）"

KINDS = (
    "internal_receivable",
    "internal_payable",
    "internal_revenue",
    "internal_cost",
    "internal_funding",
)
KIND_LABELS = {
    "internal_receivable": "内部应收",
    "internal_payable": "内部应付",
    "internal_revenue": "内部收入",
    "internal_cost": "内部成本",
    "internal_funding": "内部资金往来",
}

# Account-code prefix -> elimination dimension. Codes are the four-digit chart
# used by every book in this product; unknown prefixes are not guessed.
CODE_KINDS = {
    "1122": "internal_receivable",
    "1221": "internal_receivable",
    "1231": "internal_receivable",
    "2202": "internal_payable",
    "2203": "internal_payable",
    "2241": "internal_payable",
    "6001": "internal_revenue",
    "6051": "internal_revenue",
    "6301": "internal_revenue",
    "6401": "internal_cost",
    "6402": "internal_cost",
    "1001": "internal_funding",
    "1002": "internal_funding",
    "1012": "internal_funding",
}

# Debit-positive dimensions fund the debit side of the pair.
DEBIT_KINDS = frozenset({"internal_receivable", "internal_cost", "internal_funding"})

# Which two dimensions should offset each other inside one group pair.
COUNTERPARTS = {
    "internal_receivable": "internal_payable",
    "internal_payable": "internal_receivable",
    "internal_revenue": "internal_cost",
    "internal_cost": "internal_revenue",
    "internal_funding": "internal_funding",
}

STANDARD_LABELS = {
    "small_enterprise": "小企业会计准则",
    "enterprise": "企业会计准则",
    "unclassified": "未设置准则口径",
    "mixed": "多准则并行（不合并）",
}


def money(cents):
    whole, cents = divmod(int(cents), 100)
    return f"{whole:,}.{cents:02d}"


def _json(value, default):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def line_kind(code):
    return CODE_KINDS.get(str(code or "")[:4])


def line_amount(kind, debit_cents, credit_cents):
    debit = int(debit_cents or 0)
    credit = int(credit_cents or 0)
    return debit - credit if kind in DEBIT_KINDS else credit - debit


def classify_lines(rows):
    """Aggregate normalized voucher lines into internal balances per pair."""

    totals = {}
    skipped = []
    for row in rows:
        kind = line_kind(row.get("code"))
        if kind is None:
            continue
        counterparty = row.get("counterparty_company_id") or ""
        company = row.get("company_id") or ""
        if not counterparty or not company:
            skipped.append(
                {
                    "company_id": company,
                    "code": row.get("code") or "",
                    "reason": "unmapped_party",
                    "label": "该凭证未标注集团关联方标识",
                }
            )
            continue
        amount = line_amount(kind, row.get("debit_cents"), row.get("credit_cents"))
        if amount <= 0:
            skipped.append(
                {
                    "company_id": company,
                    "code": row.get("code") or "",
                    "reason": "direction",
                    "label": "科目方向与内部往来方向不一致，暂不纳入对平",
                }
            )
            continue
        key = (company, counterparty, kind)
        totals[key] = totals.get(key, 0) + amount
    balances = [
        {
            "company_id": company,
            "counterparty_company_id": counterparty,
            "kind": kind,
            "kind_label": KIND_LABELS[kind],
            "amount_cents": amount,
            "amount": money(amount),
        }
        for (company, counterparty, kind), amount in sorted(totals.items())
    ]
    return balances, skipped


def pair_up(balances):
    """Pair internal balances of every group pair and surface open differences."""

    index = {}
    for row in balances:
        index[(row["company_id"], row["counterparty_company_id"], row["kind"])] = row[
            "amount_cents"
        ]

    pairs = []
    seen = set()
    for row in balances:
        company = row["company_id"]
        counterparty = row["counterparty_company_id"]
        kind = row["kind"]
        opposite = COUNTERPARTS.get(kind)
        if opposite is None:
            continue
        if kind == opposite:
            # Funding balances are comparable in both directions; keep one entry
            # per unordered pair so the top and bottom side are not counted twice.
            if (counterparty, company, kind) in index and company > counterparty:
                continue
        else:
            if counterparty < company:
                # Report each pair from the smaller company id so a receivable and
                # its payable side collapse into one line.
                company, counterparty = counterparty, company
                kind, opposite = opposite, kind
        signature = (company, counterparty, kind)
        if signature in seen:
            continue
        seen.add(signature)
        left = index.get((company, counterparty, kind), 0)
        right = index.get((counterparty, company, opposite), 0)
        if not left and not right:
            continue
        if left == right:
            status = "balanced"
        elif not left or not right:
            status = "one_sided"
        else:
            status = "difference"
        pairs.append(
            {
                "company_id": company,
                "counterparty_company_id": counterparty,
                "kind": kind,
                "kind_label": KIND_LABELS[kind],
                "counterpart_kind": opposite,
                "counterpart_kind_label": KIND_LABELS[opposite],
                "left_cents": left,
                "right_cents": right,
                "left": money(left),
                "right": money(right),
                "matched_cents": min(left, right),
                "matched": money(min(left, right)),
                "difference_cents": abs(left - right),
                "difference": money(abs(left - right)),
                "status": status,
            }
        )
    pairs.sort(key=lambda row: (row["company_id"], row["counterparty_company_id"], row["kind"]))
    return pairs


def standards_by_company(policy_rows):
    buckets = {}
    for row in policy_rows:
        buckets.setdefault(row["company_id"], set()).add(row.get("standard_kind") or "")
    result = {}
    for company, values in buckets.items():
        values.discard("")
        if not values:
            result[company] = "unclassified"
        elif len(values) == 1:
            result[company] = next(iter(values))
        else:
            result[company] = "mixed"
    return result


def build_worksheet(*, requested, companies, standards, pairs, eliminations):
    """Assemble the worksheet. Approved eliminations only; pending ones are named."""

    names = {row["company_id"]: row.get("name") or row["company_id"] for row in companies}
    included = [cid for cid in requested if cid in names]
    missing = [cid for cid in requested if cid not in names]
    standard_groups = {}
    for cid in included:
        standard = standards.get(cid, "unclassified")
        standard_groups.setdefault(standard, []).append({"company_id": cid, "name": names[cid]})

    approved = [row for row in eliminations if row["status"] == "approved"]
    pending = [row for row in eliminations if row["status"] == "pending"]

    # Pairs only merge inside one accounting-standard scope: mixing standards
    # would silently add differently measured balances together.
    scoped_pairs = []
    not_mixed = []
    visible = set(included)
    for pair in pairs:
        if not {pair["company_id"], pair["counterparty_company_id"]} <= visible:
            continue
        left = standards.get(pair["company_id"], "unclassified")
        right = standards.get(pair["counterparty_company_id"], "unclassified")
        named = {
            **pair,
            "left_company_name": names.get(pair["company_id"], pair["company_id"]),
            "right_company_name": names.get(
                pair["counterparty_company_id"], pair["counterparty_company_id"]
            ),
        }
        unknown = "unclassified" in (left, right)
        if left == right and left != "mixed" and not unknown:
            scoped_pairs.append({**named, "standard": left})
        else:
            not_mixed.append(
                {
                    **named,
                    "reason": "standard_unknown" if unknown else "standard_mismatch",
                    "label": (
                        "会计准则尚未确认，未合并试算"
                        if unknown
                        else "会计准则不同或存在多套准则，未合并试算"
                    ),
                    "standards": [
                        STANDARD_LABELS.get(left, left),
                        STANDARD_LABELS.get(right, right),
                    ],
                }
            )

    totals = {}
    for row in approved:
        bucket = totals.setdefault(
            (row["company_id"], row["kind"]),
            {"entered_cents": 0, "entered": 0},
        )
        bucket["entered_cents"] += int(row["amount_cents"])
    elimination_rows = [
        {
            "company_id": company,
            "kind": kind,
            "kind_label": KIND_LABELS.get(kind, kind),
            "entered_cents": value["entered_cents"],
            "entered": money(value["entered_cents"]),
        }
        for (company, kind), value in sorted(totals.items())
    ]

    open_differences = [row for row in scoped_pairs if row["status"] != "balanced"]
    return {
        "statement": STATEMENT,
        "statement_note": "集团管理合并试算，非经审计法定合并报表；仅供内部管理参考，不能对外报送。",
        "requested_companies": list(requested),
        "included_companies": [{"company_id": cid, "name": names[cid]} for cid in included],
        "missing_companies": missing,
        "standard_groups": [
            {
                "standard": standard,
                "standard_label": STANDARD_LABELS.get(standard, standard),
                "companies": rows,
                "merged": standard not in {"mixed"},
            }
            for standard, rows in sorted(standard_groups.items())
        ],
        "pairs": scoped_pairs,
        "not_merged_pairs": not_mixed,
        "open_differences": open_differences,
        "eliminations": elimination_rows,
        "elimination_totals": {
            "approved_cents": sum(row["entered_cents"] for row in elimination_rows),
            "approved": money(sum(row["entered_cents"] for row in elimination_rows)),
            "approved_count": len(approved),
            "pending_count": len(pending),
        },
        "pending_eliminations": [
            {
                "id": row["id"],
                "company_id": row["company_id"],
                "kind": row["kind"],
                "amount_cents": int(row["amount_cents"]),
                "amount": money(int(row["amount_cents"])),
                "label": "尚未独立复核，未进入试算",
            }
            for row in pending
        ],
    }


def worksheet_totals(scoped_pairs, not_merged_pairs):
    """Totals for the worksheet: comparable pairs only, cross-standard kept apart.

    Recomputable by construction: the top-level numbers are exactly the sum of
    ``totals_by_standard`` (each of which is the sum of its own pairs), and the
    cross-standard pairs never enter either of them.
    """

    by_standard: dict[str, dict] = {}
    for row in scoped_pairs:
        standard = row.get("standard") or "unclassified"
        bucket = by_standard.setdefault(
            standard,
            {
                "standard": standard,
                "standard_label": STANDARD_LABELS.get(standard, standard),
                "pairs": 0,
                "matched_cents": 0,
                "difference_cents": 0,
                "open_pairs": 0,
            },
        )
        bucket["pairs"] += 1
        bucket["matched_cents"] += int(row["matched_cents"])
        bucket["difference_cents"] += int(row["difference_cents"])
        bucket["open_pairs"] += 1 if row["status"] != "balanced" else 0
    for bucket in by_standard.values():
        bucket["matched"] = money(bucket["matched_cents"])
        bucket["difference"] = money(bucket["difference_cents"])
    mixed_groups = len(by_standard) > 1
    if mixed_groups:
        # 存在多个会计准则分组时，不能把企业准则与小企业准则的小计混加为一个总计。
        totals = {
            "matched_cents": None,
            "matched": None,
            "difference_cents": None,
            "difference": None,
            "open_pairs": len([row for row in scoped_pairs if row["status"] != "balanced"]),
            "comparable": False,
            "scope": "存在多种会计准则分组，顶层不混算总计，请按下方分准则小计复算",
            "pairs": len(scoped_pairs),
        }
    else:
        matched_cents = sum(int(row["matched_cents"]) for row in scoped_pairs)
        difference_cents = sum(int(row["difference_cents"]) for row in scoped_pairs)
        totals = {
            "matched_cents": matched_cents,
            "matched": money(matched_cents),
            "difference_cents": difference_cents,
            "difference": money(difference_cents),
            "open_pairs": len([row for row in scoped_pairs if row["status"] != "balanced"]),
            "comparable": True,
            "scope": "同口径可比合计（只含会计准则一致的法人对）",
            "pairs": len(scoped_pairs),
        }
    unmatched_matched = sum(int(row["matched_cents"]) for row in not_merged_pairs)
    unmatched_difference = sum(int(row["difference_cents"]) for row in not_merged_pairs)
    not_merged_totals = {
        "pairs": len(not_merged_pairs),
        "matched_cents": unmatched_matched,
        "matched": money(unmatched_matched),
        "difference_cents": unmatched_difference,
        "difference": money(unmatched_difference),
        "label": "异准则未合并往来（未计入同口径可比合计）",
    }
    return totals, [by_standard[k] for k in sorted(by_standard)], not_merged_totals


class ConsolidationService:
    def __init__(self, db, accounting=None):
        self.db = db
        self.access = getattr(accounting, "access", None) or AccessControl()

    # ---------------------------------------------------------------- mapping
    def parties(self, actor, company_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.company(conn, actor, company_id)
            rows = conn.execute(
                "SELECT * FROM group_related_parties WHERE firm_id=? AND company_id=? "
                "ORDER BY party_key",
                (actor.firm_id, company_id),
            ).fetchall()
            _, denied = self._visible_companies(
                conn, actor, dict.fromkeys(r["counterparty_company_id"] for r in rows)
            )
        return {
            "company_id": company_id,
            "items": [
                self._party(row) for row in rows if row["counterparty_company_id"] not in denied
            ],
        }

    def _party(self, row):
        return {
            "id": row["id"],
            "company_id": row["company_id"],
            "party_key": row["party_key"],
            "party_name": row["party_name"],
            "counterparty_company_id": row["counterparty_company_id"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def map_counterparty(self, actor, company_id, counterparty_company_id, code):
        return self.save_party(actor, company_id, None, None, counterparty_company_id, _code=code)

    def save_party(
        self,
        actor,
        company_id,
        party_key,
        party_name,
        counterparty_company_id,
        status="active",
        *,
        now=None,
        _code=None,
    ):
        party_key = (party_key or "").strip()
        party_name = (party_name or "").strip()
        if _code is None and not 2 <= len(party_key) <= 120:
            raise AccountingError("关联方标识需 2-120 字", 422)
        if _code is None and not 1 <= len(party_name) <= 120:
            raise AccountingError("关联方名称需 1-120 字", 422)
        if status not in {"active", "inactive"}:
            raise AccountingError("未知的启用状态", 422)
        if counterparty_company_id == company_id:
            raise AccountingError("关联方不能是本企业自己", 422)
        stamp = now or self._now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.company(conn, actor, company_id, manage=True)
            self.access.company(conn, actor, counterparty_company_id)
            if _code is not None:
                self._require_pair_access(conn, actor, [company_id, counterparty_company_id])
                party = conn.execute(
                    "SELECT id,name FROM company_master_entities WHERE firm_id=? AND company_id=? "
                    "AND kind='counterparty' AND code=? AND active=1",
                    (actor.firm_id, company_id, _code.strip()),
                ).fetchone()
                if not party:
                    raise AccountingError("本方没有该编码的有效往来档案，请核对单位与编码", 404)
                party_key, party_name = party["id"], party["name"]
            existing = conn.execute(
                "SELECT * FROM group_related_parties "
                "WHERE firm_id=? AND company_id=? AND party_key=?",
                (actor.firm_id, company_id, party_key),
            ).fetchone()
            if existing:
                self.access.company(conn, actor, existing["counterparty_company_id"])
                if _code is not None:
                    raise AccountingError("该档案已有对应关系，请核实原设置后再变更", 409)
                conn.execute(
                    "UPDATE group_related_parties SET party_name=?,counterparty_company_id=?,"
                    "status=?,updated_at=? WHERE id=?",
                    (party_name, counterparty_company_id, status, stamp, existing["id"]),
                )
                row_id = existing["id"]
            else:
                row_id = uuid4().hex
                conn.execute(
                    "INSERT INTO group_related_parties(id,firm_id,company_id,party_key,"
                    "party_name,counterparty_company_id,status,created_by,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        row_id,
                        actor.firm_id,
                        company_id,
                        party_key,
                        party_name,
                        counterparty_company_id,
                        status,
                        actor.user_id,
                        stamp,
                        stamp,
                    ),
                )
            self._audit(conn, actor, "consolidation.party.save", row_id, {"party_key": party_key})
            row = conn.execute(
                "SELECT * FROM group_related_parties WHERE id=?", (row_id,)
            ).fetchone()
        return self._party(row)

    # ------------------------------------------------------------ eliminations
    def eliminations(self, actor, period, company_ids):
        self._check_period(period)
        with self.db.transaction(actor=actor) as conn:
            self.access.require_manager(conn, actor)
            companies, _ = self._visible_companies(conn, actor, dict.fromkeys(company_ids))
            rows = self._eliminations(conn, actor, period, [row["company_id"] for row in companies])
        return {
            "period": period,
            "items": [self._elimination(row) for row in rows],
            "statement": STATEMENT,
        }

    def _elimination(self, row):
        return {
            "id": row["id"],
            "company_id": row["company_id"],
            "counterparty_company_id": row["counterparty_company_id"],
            "period": row["period"],
            "kind": row["kind"],
            "kind_label": KIND_LABELS.get(row["kind"], row["kind"]),
            "amount_cents": int(row["amount_cents"]),
            "amount": money(int(row["amount_cents"])),
            "note": row["note"],
            "status": row["status"],
            "state_version": int(row["state_version"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
        }

    def _eliminations(self, conn, actor, period, company_ids):
        if not company_ids:
            return []
        marks = ",".join("?" for _ in company_ids)
        rows = conn.execute(
            "SELECT * FROM consolidation_eliminations WHERE firm_id=? AND period=? "
            f"AND company_id IN ({marks}) ORDER BY created_at,id",
            (actor.firm_id, period, *company_ids),
        ).fetchall()
        visible = set(company_ids)
        return [row for row in rows if row["counterparty_company_id"] in visible]

    def create_elimination(
        self,
        actor,
        company_id,
        counterparty_company_id,
        period,
        kind,
        amount_cents,
        note="",
        *,
        now=None,
        _match_id=None,
    ):
        from .intercompany import PREFIX, live_match

        if (note or "").strip().startswith(PREFIX):
            raise AccountingError("业务核对凭据须由服务器生成", 422)
        if _match_id is None and kind not in KINDS:
            raise AccountingError("未知的抵消分录类型", 422)
        if _match_id is None and (type(amount_cents) is not int or amount_cents <= 0):
            raise AccountingError("抵消金额必须是正整数分", 422)
        self._check_period(period)
        if counterparty_company_id == company_id:
            raise AccountingError("抵消分录必须跨法人", 422)
        if len(note or "") > 500:
            raise AccountingError("备注不能超过 500 字", 422)
        stamp = now or self._now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.company(conn, actor, company_id, manage=True)
            self.access.company(conn, actor, counterparty_company_id)
            ids = [company_id, counterparty_company_id]
            if _match_id is not None:
                self._require_pair_access(conn, actor, ids)
                live = live_match(self._recheck(conn, actor, period, ids), *ids, _match_id)
                amount_cents, kind = live["left_cents"], live["kind"]
                note = PREFIX + _match_id
            for existing in self._eliminations(conn, actor, period, ids):
                if existing["status"] == "rejected":
                    continue
                auto = (existing["note"] or "").startswith(PREFIX)
                if auto and note == existing["note"]:
                    raise AccountingError("该笔业务已有抵销草稿或已核准，请刷新查看", 409)
                if auto != (_match_id is not None) and existing["kind"] in {
                    kind,
                    COUNTERPARTS[kind],
                }:
                    raise AccountingError("该类往来已有另一方式录入的抵销，请先核查，避免重复", 409)
            row_id = uuid4().hex
            conn.execute(
                "INSERT INTO consolidation_eliminations(id,firm_id,company_id,"
                "counterparty_company_id,period,kind,amount_cents,note,status,state_version,"
                "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,'pending',1,?,?)",
                (
                    row_id,
                    actor.firm_id,
                    company_id,
                    counterparty_company_id,
                    period,
                    kind,
                    int(amount_cents),
                    note or "",
                    actor.user_id,
                    stamp,
                ),
            )
            self._audit(
                conn,
                actor,
                "consolidation.elimination.create",
                row_id,
                {"kind": kind, "amount_cents": int(amount_cents)},
            )
            row = conn.execute(
                "SELECT * FROM consolidation_eliminations WHERE id=?", (row_id,)
            ).fetchone()
        return self._elimination(row)

    def review_elimination(self, actor, elimination_id, approve, note="", *, now=None):
        from .intercompany import PREFIX, current_eliminations

        if type(approve) is not bool:
            raise AccountingError("请明确选择核准或退回", 422)
        if len(note or "") > 500:
            raise AccountingError("复核意见不能超过 500 字", 422)
        with self.db.transaction(actor=actor) as conn:
            head = conn.execute(
                "SELECT * FROM consolidation_eliminations WHERE id=?", (elimination_id,)
            ).fetchone()
            if not head:
                raise AccountingError("抵消分录不存在或无权访问", 404)
            if head["firm_id"] != actor.firm_id:
                raise AccountingError("抵消分录不存在或无权访问", 404)
            self.access.company(conn, actor, head["company_id"])
            company_id = head["company_id"]
        stamp = now or self._now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.company(conn, actor, company_id, manage=True)
            row = conn.execute(
                "SELECT * FROM consolidation_eliminations WHERE id=?", (elimination_id,)
            ).fetchone()
            if not row:
                raise AccountingError("抵消分录不存在或无权访问", 404)
            self.access.company(conn, actor, row["counterparty_company_id"])
            if row["status"] != "pending":
                raise AccountingError("该抵消分录已经复核，不能重复处理", 409)
            if row["created_by"] == actor.user_id:
                raise AccountingError("不能复核自己录入的抵消分录", 403)
            if (row["note"] or "").startswith(PREFIX):
                ids = [company_id, row["counterparty_company_id"]]
                self._require_pair_access(conn, actor, ids)
                if approve:
                    live = self._recheck(conn, actor, row["period"], ids)
                    _, stale = current_eliminations(live, [row], actor)
                    if stale:
                        raise AccountingError("往来依据已变化，请退回后重新核对", 409)
            updated = conn.execute(
                "UPDATE consolidation_eliminations SET status=?,reviewed_by=?,reviewed_at=?,"
                "review_note=?,state_version=state_version+1 WHERE id=? AND firm_id=? AND status='pending' AND state_version=?",
                (
                    "approved" if approve else "rejected",
                    actor.user_id,
                    stamp,
                    note or "",
                    elimination_id,
                    actor.firm_id,
                    row["state_version"],
                ),
            )
            if updated.rowcount != 1:
                raise AccountingError("抵销草稿已经变更，请刷新后核对", 409)
            self._audit(
                conn,
                actor,
                "consolidation.elimination.review",
                elimination_id,
                {"approved": bool(approve)},
            )
            row = conn.execute(
                "SELECT * FROM consolidation_eliminations WHERE id=?", (elimination_id,)
            ).fetchone()
        return self._elimination(row)

    # ---------------------------------------------------------------- worksheet
    def _require_pair_access(self, conn, actor, ids):
        self.access.require_manager(conn, actor)
        for cid in ids:
            self.access.company(conn, actor, cid, manage=True)

    def propose_match(self, actor, period, company_id, counterparty_company_id, match_id):
        if not match_id:
            raise AccountingError("请选择已对平的业务", 422)
        return self.create_elimination(
            actor, company_id, counterparty_company_id, period, None, None, _match_id=match_id
        )

    def allocation_sheets(self, actor, period, source):
        from .expense_shares import sheets

        return sheets(self, actor, period, source)

    def send_allocation(self, actor, period, source, eid, weights, total, previous=""):
        from .expense_shares import send

        return send(self, actor, period, source, eid, weights, total, previous)

    def answer_allocation(self, actor, period, source, eid, target, fp, agree, note):
        from .expense_shares import answer

        return answer(self, actor, period, source, eid, target, fp, agree, note)

    def allocation_preview(self, actor, period, source_id, amount_cents, weights):
        from .intercompany import allocate

        self._check_period(period)
        result = allocate(amount_cents, weights)
        with self.db.transaction(actor=actor) as conn:
            self._require_pair_access(conn, actor, {source_id, *(cid for cid, _ in weights)})
        return {**result, "period": period, "source_company_id": source_id}

    def _recheck(self, conn, actor, period, ids):
        from .intercompany import reconcile

        standards, lines, _ = self._scope_lines(conn, actor, period, ids)
        return reconcile(lines, period, standards)

    def _scope_lines(self, conn, actor, period, ids):
        marks = ",".join("?" for _ in ids)
        policies = conn.execute(
            "SELECT id,company_id,ledger_id,standard_kind,approved_by FROM accounting_policies "
            f"WHERE firm_id=? AND company_id IN ({marks}) AND status='active' "
            "AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?)",
            (actor.firm_id, *ids, period, period),
        ).fetchall()
        standards = standards_by_company([dict(r) for r in policies])
        active = {}
        for policy in policies:
            if policy["approved_by"]:
                active.setdefault(policy["ledger_id"], []).append(policy["id"])
        parties = self._party_index(conn, actor, ids)
        lines = self._internal_lines(conn, actor, period, ids, parties)
        for row in lines:
            approved = active.get(row["ledger_id"], [])
            row["policy"] = approved[0] if len(approved) == 1 else None
        return standards, lines, parties

    def _visible_companies(self, conn, actor, company_ids):
        companies = []
        denied = []
        for company_id in company_ids:
            try:
                row = self.access.company(conn, actor, company_id)
            except AccountingError as error:
                if error.status not in {403, 404}:
                    raise
                denied.append(company_id)
                continue
            companies.append({"company_id": company_id, "name": row["name"]})
        return companies, denied

    def worksheet(self, actor, period, company_ids):
        """Read-only: never opens a write transaction and never touches a ledger."""
        from .intercompany import reconcile, current_eliminations, qualify_pairs

        self._check_period(period)
        company_ids = [cid for cid in dict.fromkeys(company_ids or []) if cid]
        if not company_ids:
            raise AccountingError("请至少选择一家法人", 422)
        with self.db.transaction(actor=actor) as conn:
            self.access.require_manager(conn, actor)
            companies, denied = self._visible_companies(conn, actor, company_ids)
            if not companies:
                raise AccountingError("所选法人中没有可访问的账套范围", 404)
            visible_ids = [row["company_id"] for row in companies]
            marks = ",".join("?" for _ in visible_ids)
            book_rows = conn.execute(
                "SELECT id,company_id FROM books "
                f"WHERE firm_id=? AND period=? AND company_id IN ({marks})",
                (actor.firm_id, period, *visible_ids),
            ).fetchall()
            reviewed_rows = conn.execute(
                "SELECT DISTINCT b.company_id,rr.book_id FROM report_runs rr "
                "JOIN books b ON b.id=rr.book_id "
                f"WHERE b.firm_id=? AND rr.period=? AND b.company_id IN ({marks}) "
                "AND rr.status IN ('reviewed','published')",
                (actor.firm_id, period, *visible_ids),
            ).fetchall()
            standards, lines, parties = self._scope_lines(conn, actor, period, visible_ids)
            matches = reconcile(lines, period, standards)
            rows = [line for line in lines if line["period"] == period]
            eliminations = [
                dict(row) for row in self._eliminations(conn, actor, period, visible_ids)
            ]
            eliminations, stale = current_eliminations(matches, eliminations, actor)
        books_by_company: dict[str, set[str]] = {}
        for row in book_rows:
            books_by_company.setdefault(row["company_id"], set()).add(row["id"])
        reviewed_by_company: dict[str, set[str]] = {}
        for row in reviewed_rows:
            reviewed_by_company.setdefault(row["company_id"], set()).add(row["book_id"])

        balances, skipped = classify_lines(rows)
        pairs = pair_up(balances)
        qualify_pairs(pairs, matches)
        sheet = build_worksheet(
            requested=company_ids,
            companies=companies,
            standards=standards,
            pairs=pairs,
            eliminations=eliminations,
        )
        # 明确区分「档案可见」与「当期已开账 / 已报齐」，防止负责人把可见误读成已报齐。
        unopened_companies = []
        unreported_companies = []
        opened_count = 0
        reported_count = 0
        partial_count = 0
        for item in sheet["included_companies"]:
            cid = item["company_id"]
            total_books = len(books_by_company.get(cid, set()))
            reviewed_books = len(
                reviewed_by_company.get(cid, set()) & books_by_company.get(cid, set())
            )
            opened = total_books > 0
            if not opened:
                reporting_status = "not_opened"
                reporting_label = "本期未开账"
                unopened_companies.append({"company_id": cid, "name": item["name"]})
            elif reviewed_books >= total_books:
                reporting_status = "reported"
                reporting_label = "已报齐"
                opened_count += 1
                reported_count += 1
            elif reviewed_books > 0:
                reporting_status = "partial"
                reporting_label = f"部分待复核（{reviewed_books}/{total_books} 套）"
                opened_count += 1
                partial_count += 1
                unreported_companies.append(
                    {
                        "company_id": cid,
                        "name": item["name"],
                        "reporting_status": reporting_status,
                        "book_count": total_books,
                        "reviewed_book_count": reviewed_books,
                    }
                )
            else:
                reporting_status = "not_reported"
                reporting_label = "已开账未报送"
                opened_count += 1
                unreported_companies.append(
                    {
                        "company_id": cid,
                        "name": item["name"],
                        "reporting_status": reporting_status,
                        "book_count": total_books,
                        "reviewed_book_count": 0,
                    }
                )
            item.update(
                opened=opened,
                book_count=total_books,
                reviewed_book_count=reviewed_books,
                reporting_status=reporting_status,
                reporting_label=reporting_label,
            )
        sheet["period"] = period
        sheet["reconciliation"] = matches
        sheet["stale_eliminations"] = stale
        sheet["party_links"] = [
            {k: r[k] for k in ("company_id", "counterparty_company_id", "party_key", "party_code")}
            for r in parties.values()
            if r["party_code"] and r["counterparty_company_id"] in visible_ids
        ]
        sheet["denied_companies"] = denied
        sheet["scope_summary"] = {
            "requested_companies": len(company_ids),
            "accessible_companies": len(companies),
            "denied_companies": len(denied),
            "opened_companies": opened_count,
            "reported_companies": reported_count,
            "partial_companies": partial_count,
            "unopened_companies": unopened_companies,
            "unreported_companies": unreported_companies,
        }
        sheet["balances"] = balances
        sheet["unmapped_lines"] = skipped
        sheet["standards"] = [
            {
                "company_id": cid,
                "standard": standards.get(cid, "unclassified"),
                "standard_label": STANDARD_LABELS.get(standards.get(cid, "unclassified"), ""),
            }
            for cid in company_ids
        ]
        # 顶层合计只累加同准则可比对；异准则往来单列，绝不混加进匹配金额。
        sheet["totals"], sheet["totals_by_standard"], sheet["not_merged_totals"] = worksheet_totals(
            sheet["pairs"], sheet["not_merged_pairs"]
        )
        return sheet

    def _party_index(self, conn, actor, company_ids):
        marks = ",".join("?" for _ in company_ids)
        rows = conn.execute(
            "SELECT g.company_id,g.party_key,g.counterparty_company_id,g.id,g.updated_at,"
            "e.version AS party_version,e.code AS party_code FROM group_related_parties g "
            "LEFT JOIN company_master_entities e ON e.firm_id=g.firm_id AND e.company_id=g.company_id "
            "AND e.id=g.party_key AND e.kind='counterparty' "
            "WHERE (e.id IS NULL OR e.active=1) AND g.firm_id=? AND g.status='active' "
            f"AND g.company_id IN ({marks}) ORDER BY g.company_id,g.party_key",
            (actor.firm_id, *company_ids),
        ).fetchall()
        return {(row["company_id"], row["party_key"]): row for row in rows}

    def _internal_lines(self, conn, actor, period, company_ids, parties):
        from .intercompany import months, reference

        marks = ",".join("?" for _ in company_ids)
        rows = conn.execute(
            "SELECT v.id AS voucher_id,v.content_fingerprint,v.company_id,v.book_id,v.ledger_id,v.period,l.code_snapshot AS code,"
            "v.voucher_type,v.voucher_no,l.id AS line_id,l.source_ref,s.external_id,s.evidence_ref,"
            "(v.reversal_of IS NOT NULL OR EXISTS(SELECT 1 FROM vouchers rv WHERE "
            "rv.reversal_of=v.id AND rv.firm_id=v.firm_id AND rv.company_id=v.company_id)) AS reversed,"
            "l.debit_cents,l.credit_cents,l.aux_json "
            "FROM vouchers v JOIN voucher_lines l ON l.voucher_id=v.id "
            "LEFT JOIN sources s ON v.source_kind='draft' AND l.source_ref=s.id AND s.book_id=v.book_id "
            f"WHERE v.firm_id=? AND v.period IN (?,?,?) AND v.company_id IN ({marks}) "
            "AND (v.period=? OR CAST(l.aux_json AS TEXT) LIKE ? OR CAST(l.aux_json AS TEXT) LIKE ?)",
            (
                actor.firm_id,
                *months(period),
                *company_ids,
                period,
                "%counterparty%",
                "%related_party_key%",
            ),
        ).fetchall()
        readable = self.access.readable_books(conn, actor, sorted({row["book_id"] for row in rows}))
        visible = set(company_ids)
        result = []
        for row in rows:
            if row["book_id"] not in readable:
                continue
            data = _json(row["aux_json"], {})
            # Posted auxiliary data uses the counterparty master ID. Accept it
            # only through the same active map; never infer a link by name.
            key = data.get("related_party_key", data.get("counterparty"))
            key = key.strip() if isinstance(key, str) else ""
            mapping = parties.get((row["company_id"], key))
            counterparty = mapping["counterparty_company_id"] if mapping else ""
            if counterparty and counterparty not in visible:
                continue
            result.append(
                {
                    "company_id": row["company_id"],
                    "book_id": row["book_id"],
                    "ledger_id": row["ledger_id"],
                    "line_id": row["line_id"],
                    "evidence": {
                        "voucher_id": row["voucher_id"],
                        "fingerprint": row["content_fingerprint"],
                        "book_id": row["book_id"],
                    },
                    "voucher_no": f"{row['voucher_type']}-{row['voucher_no']:04d}",
                    "reference": reference(
                        row["source_ref"], row["external_id"], row["evidence_ref"]
                    ),
                    "reversed": bool(row["reversed"]),
                    "mapping": [mapping["id"], str(mapping["updated_at"]), mapping["party_version"]]
                    if mapping
                    else None,
                    "period": row["period"],
                    "code": row["code"],
                    "debit_cents": int(row["debit_cents"]),
                    "credit_cents": int(row["credit_cents"]),
                    "counterparty_company_id": counterparty,
                }
            )
        return result

    # ------------------------------------------------------------------ helpers
    def _check_period(self, period):
        if not isinstance(period, str) or len(period) != 7 or period[4] != "-":
            raise AccountingError("期间须为 YYYY-MM", 422)
        if not period[:4].isdigit() or not period[5:].isdigit() or not 1 <= int(period[5:]) <= 12:
            raise AccountingError("期间须为 YYYY-MM", 422)

    def _now(self):
        return datetime.now(timezone.utc).isoformat()

    def _audit(self, conn, actor, action, object_id, details):
        conn.execute(
            "INSERT INTO audit_events(firm_id,user_id,action,object_id,details,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                actor.firm_id,
                actor.user_id,
                action,
                object_id,
                json.dumps(details, ensure_ascii=False),
                self._now(),
            ),
        )
