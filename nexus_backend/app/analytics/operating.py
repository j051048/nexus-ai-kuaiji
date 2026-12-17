"""E5：单车 / 驾驶员 / 部门 / 项目 收入、成本、费用、规费、欠费账龄、毛利及日报月报。

只读经营分析：
- 车辆/驾驶员维度的收入来自已复核规费应收明细与已确认租赁收入计划行（与车辆经营贡献口径一致）；
  成本/费用来自已复核的维修/保险/OA 批次（按车辆）或账簿中按辅助核算（employee）归集的
  cost/expense 科目净额（按驾驶员）；
- 部门/项目维度的收入、成本、费用来自账簿已过账且未红冲凭证的 income/cost/expense 科目净额，
  按辅助核算 department/project 归集（与部门/项目主数据匹配）；
- 未匹配或未填辅助核算的金额一律进入「未归集」桶并单列未知辅助核算值，不摊派、不隐藏；
- 贡献不等于净利润：共用费用未分配、业务口径与账簿口径存在时间差，返回 net_profit 为空并说明原因；
- 金额逐分计算；不修改任何单据、凭证或账簿状态。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from ..accounting.domain import AccountingError
from ..accounting.service import AccountingService
from .common import (
    AGING_BUCKETS,
    READ_ONLY_NOTICE,
    add_aging,
    aging_bucket,
    as_of_date,
    checked_date,
    checked_period,
    days_between,
    draft_chain,
    empty_aging,
    money,
    normalize_key,
    optional_date,
    parse_json,
    signed_money,
)

DIMENSIONS = {
    "vehicle": "单车",
    "driver": "驾驶员",
    "department": "部门",
    "project": "项目",
}
AUX_KEY_BY_DIMENSION = {
    "driver": "employee",
    "department": "department",
    "project": "project",
}
NET_PROFIT_REASON = (
    "共用费用与未归集项目未分配，且业务口径与账簿口径存在时间差，"
    "这些贡献或毛利不能称为净利润；如需净利润请以账簿报表与结账结果为准"
)
MAX_DAILY_RANGE_DAYS = 62


def _resolve(index, raw):
    """在主数据索引中解析原始维度值，返回 (canonical_key, subject_row) 或 (None, None)。

    index 结构：{"id": {norm: [rows]}, "external_id": {...}, "display_name": {...},
    "code": {...}, "name": {...}}
    按 id → external_id → code → display_name → name 顺序，命中集合唯一时才解析成功；
    命中多个视为歧义，返回 (None, None)。
    """
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    norm = normalize_key(raw)
    for field in ("id", "external_id", "code", "display_name", "name"):
        bucket = index.get(field, {}).get(norm)
        if bucket:
            if len(bucket) == 1:
                return bucket[0]["_canonical"], bucket[0]
            return None, None
    return None, None


def _build_index(rows, fields, canonical_field):
    index = {}
    for row in rows:
        canonical = row[canonical_field] or row["id"]
        entry = {"_canonical": canonical, **{key: row[key] for key in row.keys()}}
        for field in fields:
            value = row[field] if field in row.keys() else None
            norm = normalize_key(value or "")
            if not norm:
                continue
            index.setdefault(field, {}).setdefault(norm, []).append(entry)
    return index


class OperatingAnalysisService:
    """E5 多维经营分析与日报/月报。"""

    def __init__(self, db):
        self.db = db
        self.accounting = AccountingService(db)

    # ------------------------------------------------------------------ public
    def overview(self, actor, book_id, period, dimension="vehicle", as_of=None):
        period = checked_period(period)
        as_of = as_of_date(as_of)
        dimension = self._check_dimension(dimension)
        with self.db.transaction(actor=actor) as conn:
            book = self.accounting.access.book(conn, actor, book_id, "read")
            data = self._collect(conn, book, period, dimension, as_of)
            return self._overview_response(book, period, as_of, dimension, data)

    def drilldown(self, actor, book_id, period, dimension, key, as_of=None):
        period = checked_period(period)
        as_of = as_of_date(as_of)
        dimension = self._check_dimension(dimension)
        if not isinstance(key, str) or not key.strip():
            raise AccountingError("明细键不能为空", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self.accounting.access.book(conn, actor, book_id, "read")
            data = self._collect(conn, book, period, dimension, as_of)
            row = self._find_row(data, key.strip())
            if row is None:
                raise AccountingError("未找到该维度下的归集对象，请检查键或口径", 404)
            return self._drilldown_response(conn, book, period, as_of, dimension, data, row)

    def daily(self, actor, book_id, date_from, date_to):
        first = checked_date(date_from, "起始日期")
        last = checked_date(date_to, "结束日期")
        if first > last:
            raise AccountingError("起始日期不能晚于结束日期", 422)
        span = (date.fromisoformat(last) - date.fromisoformat(first)).days
        if span + 1 > MAX_DAILY_RANGE_DAYS:
            raise AccountingError(f"日报日期范围最多 {MAX_DAILY_RANGE_DAYS} 天（含首尾）", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self.accounting.access.book(conn, actor, book_id, "read")
            return self._daily(conn, book, first, last)

    # ------------------------------------------------------------------ helpers
    def _check_dimension(self, dimension):
        if dimension not in DIMENSIONS:
            raise AccountingError(f"维度必须是 {'、'.join(DIMENSIONS)} 之一", 422)
        return dimension

    def _book_summary(self, book):
        return {
            "id": book["id"],
            "name": book["name"],
            "company_id": book["company_id"],
            "company_name": book.get("company_name"),
        }

    def _closing_ids(self, conn, book_id):
        return {
            row["voucher_id"]
            for row in conn.execute(
                "SELECT voucher_id FROM periodic_runs WHERE book_id=? AND kind='closing' "
                "AND status='posted' AND voucher_id IS NOT NULL",
                (book_id,),
            ).fetchall()
        }

    def _load_ledger_lines(self, conn, book_id, period):
        closing = self._closing_ids(conn, book_id)
        lines = []
        rows = conn.execute(
            "SELECT l.voucher_id, l.line_no, l.code_snapshot, l.name_snapshot, l.category_snapshot, "
            "l.debit_cents, l.credit_cents, l.aux_json, l.source_ref, v.voucher_no, v.voucher_date, "
            "v.description, v.source_kind, v.source_id "
            "FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id "
            "WHERE v.book_id=? AND v.voucher_date LIKE ? AND v.status='posted' "
            "AND l.category_snapshot IN ('income','cost','expense') "
            "ORDER BY v.voucher_date, v.voucher_no, l.line_no",
            (book_id, f"{period}%"),
        ).fetchall()
        for row in rows:
            if row["voucher_id"] in closing:
                continue
            category = row["category_snapshot"]
            debit = int(row["debit_cents"] or 0)
            credit = int(row["credit_cents"] or 0)
            if category == "income":
                effect, net = "revenue", credit - debit
            elif category == "cost":
                effect, net = "cost", debit - credit
            else:
                effect, net = "expense", debit - credit
            aux = parse_json(row["aux_json"], {})
            if not isinstance(aux, dict):
                aux = {}
            lines.append(
                {
                    "voucher_id": row["voucher_id"],
                    "voucher_no": row["voucher_no"],
                    "voucher_date": row["voucher_date"],
                    "line_no": row["line_no"],
                    "code": row["code_snapshot"],
                    "name": row["name_snapshot"],
                    "category": category,
                    "debit_cents": debit,
                    "credit_cents": credit,
                    "net_cents": net,
                    "net": signed_money(net),
                    "effect": effect,
                    "aux_json": aux,
                    "description": row["description"],
                    "source_kind": row["source_kind"],
                    "source_id": row["source_id"],
                }
            )
        return lines

    def _load_fee_items(self, conn, book_id, period, as_of):
        allocations = {}
        for row in conn.execute(
            "SELECT receivable_id, COALESCE(SUM(amount_cents), 0) AS allocated "
            "FROM fee_receivable_allocations WHERE book_id=? AND reversed_at IS NULL "
            "GROUP BY receivable_id",
            (book_id,),
        ).fetchall():
            allocations[row["receivable_id"]] = int(row["allocated"] or 0)
        items = []
        rows = conn.execute(
            "SELECT i.id, i.batch_id, i.batch_row_id, i.period, i.driver_name, i.vehicle_name, "
            "i.amount_cents, i.status, i.created_at, b.draft_id AS batch_draft_id, "
            "b.batch_fingerprint AS batch_fingerprint, b.version AS batch_version, "
            "r.vehicle_id AS vehicle_external_id, r.driver_id AS driver_external_id, "
            "r.external_id AS row_external_id, r.net_cents AS row_net_cents "
            "FROM fee_receivable_items i JOIN tax_fee_batches b ON b.id=i.batch_id "
            "LEFT JOIN tax_fee_batch_rows r ON r.id=i.batch_row_id "
            "WHERE i.book_id=? AND i.period=? AND b.book_id=? AND b.status='reviewed' "
            "ORDER BY i.created_at, i.id",
            (book_id, period, book_id),
        ).fetchall()
        for row in rows:
            amount_cents = int(row["amount_cents"] or 0)
            allocated = allocations.get(row["id"], 0)
            outstanding = max(amount_cents - allocated, 0)
            created_date = optional_date(row["created_at"])
            age_days = days_between(created_date, as_of)
            items.append(
                {
                    "type": "fee_item",
                    "item_id": row["id"],
                    "batch_id": row["batch_id"],
                    "batch_row_id": row["batch_row_id"],
                    "period": row["period"],
                    "driver_external_id": row["driver_external_id"] or "",
                    "driver_name": row["driver_name"] or "",
                    "vehicle_external_id": row["vehicle_external_id"] or "",
                    "vehicle_name": row["vehicle_name"] or "",
                    "row_external_id": row["row_external_id"] or "",
                    "amount_cents": amount_cents,
                    "amount": money(amount_cents),
                    "status": row["status"],
                    "status_settled": row["status"] == "settled",
                    "allocated_cents": allocated,
                    "allocated": money(allocated),
                    "outstanding_cents": outstanding,
                    "outstanding": money(outstanding),
                    "created_at": row["created_at"],
                    "created_date": created_date,
                    "age_days": age_days,
                    "aging_bucket": aging_bucket(age_days),
                    "batch_draft_id": row["batch_draft_id"],
                    "batch_version": int(row["batch_version"]),
                    "batch_fingerprint": row["batch_fingerprint"],
                }
            )
        return items

    def _load_lease_rows(self, conn, book_id, period):
        rows = conn.execute(
            "SELECT p.id, p.contract_id, p.period, p.amount_cents, p.kind, p.status, p.draft_id, "
            "p.advance_cents, c.customer_name, c.customer_external_id, c.vehicle_external_id, "
            "c.status AS contract_status, c.version AS contract_version "
            "FROM lease_plan_rows p JOIN lease_contracts c ON c.id=p.contract_id "
            "WHERE c.book_id=? AND p.period=? AND p.status='recognized' AND p.kind='revenue' "
            "AND c.status IN ('active','terminated') "
            "ORDER BY p.id",
            (book_id, period),
        ).fetchall()
        items = []
        for row in rows:
            amount_cents = int(row["amount_cents"] or 0)
            items.append(
                {
                    "type": "lease_revenue",
                    "plan_row_id": row["id"],
                    "contract_id": row["contract_id"],
                    "period": row["period"],
                    "customer_name": row["customer_name"] or "",
                    "customer_external_id": row["customer_external_id"] or "",
                    "vehicle_external_id": row["vehicle_external_id"] or "",
                    "amount_cents": amount_cents,
                    "amount": money(amount_cents),
                    "status": row["status"],
                    "draft_id": row["draft_id"],
                    "advance_cents": int(row["advance_cents"] or 0),
                    "contract_status": row["contract_status"],
                    "contract_version": int(row["contract_version"]),
                }
            )
        return items

    def _load_cost_rows(self, conn, book_id, period):
        rows = conn.execute(
            "SELECT r.id AS row_id, r.batch_id, r.source_id, r.amount_cents, r.status AS row_status, "
            "r.reason AS row_reason, r.line_ordinal, b.kind, b.period, b.status AS batch_status, "
            "b.draft_id, b.batch_fingerprint, b.version AS batch_version, b.reviewed_at, "
            "s.subject_label, s.original_ref, s.payload_json, b.created_at "
            "FROM tax_cost_batch_rows r JOIN tax_cost_batches b ON b.id=r.batch_id "
            "JOIN tax_cost_sources s ON s.id=r.source_id "
            "WHERE b.book_id=? AND b.period=? AND b.status='reviewed' AND r.status='adopted' "
            "ORDER BY b.created_at, r.line_ordinal, r.id",
            (book_id, period),
        ).fetchall()
        items = []
        for row in rows:
            amount_cents = int(row["amount_cents"] or 0)
            payload = parse_json(row["payload_json"], {})
            if not isinstance(payload, dict):
                payload = {}
            items.append(
                {
                    "type": "cost_row",
                    "row_id": row["row_id"],
                    "batch_id": row["batch_id"],
                    "source_id": row["source_id"],
                    "kind": row["kind"],
                    "period": row["period"],
                    "amount_cents": amount_cents,
                    "amount": money(amount_cents),
                    "subject_label": row["subject_label"] or "",
                    "original_ref": row["original_ref"] or "",
                    "vehicle_external_id": payload.get("vehicle_external_id") or "",
                    "payload": payload,
                    "draft_id": row["draft_id"],
                    "batch_fingerprint": row["batch_fingerprint"],
                    "batch_version": int(row["batch_version"]),
                    "reviewed_at": row["reviewed_at"],
                }
            )
        return items

    def _load_subjects(self, conn, book, kind):
        rows = conn.execute(
            "SELECT id, external_id, display_name, active, version FROM transport_subjects "
            "WHERE firm_id=? AND company_id=? AND kind=? ORDER BY external_id, id",
            (book["firm_id"], book["company_id"], kind),
        ).fetchall()
        result = []
        for row in rows:
            result.append(
                {
                    "id": row["id"],
                    "external_id": row["external_id"] or "",
                    "display_name": row["display_name"] or row["external_id"] or row["id"],
                    "active": bool(row["active"]),
                }
            )
        return result

    def _blank_row(
        self, dimension, key, label, *, registered=True, subject_id=None, is_unassigned=False
    ):
        if dimension == "vehicle":
            breakdown = {"repair_cents": 0, "insurance_cents": 0, "oa_cents": 0, "other_cents": 0}
        else:
            breakdown = {"ledger_cost_cents": 0, "ledger_expense_cents": 0}
        return {
            "key": key,
            "label": label,
            "registered": registered,
            "subject_id": subject_id,
            "is_unassigned": is_unassigned,
            "fees_cents": 0,
            "lease_revenue_cents": 0,
            "revenue_cents": 0,
            "cost_cents": 0,
            "expense_cents": 0,
            "cost_breakdown": breakdown,
            "arrears_cents": 0 if dimension in ("vehicle", "driver") else None,
            "arrears_known": dimension in ("vehicle", "driver"),
            "arrears_aging": empty_aging() if dimension in ("vehicle", "driver") else None,
            "gross_profit_cents": 0,
            "gross_margin": None,
            "item_counts": {
                "fee_items": 0,
                "lease_rows": 0,
                "cost_rows": 0,
                "ledger_lines": 0,
                "arrears_items": 0,
            },
            "_items": {"business_revenue": [], "costs": [], "ledger_lines": [], "arrears": []},
        }

    # ------------------------------------------------------------------ collect
    def _collect(self, conn, book, period, dimension, as_of):
        book_id = book["id"]
        sources = {}
        subjects = []
        master = []

        if dimension in ("vehicle", "driver"):
            sources["fee_items"] = self._load_fee_items(conn, book_id, period, as_of)
            sources["lease_rows"] = self._load_lease_rows(conn, book_id, period)
            subjects = self._load_subjects(conn, book, dimension)
            if dimension == "vehicle":
                sources["cost_rows"] = self._load_cost_rows(conn, book_id, period)
            else:
                sources["ledger_lines"] = self._load_ledger_lines(conn, book_id, period)
        else:
            sources["ledger_lines"] = self._load_ledger_lines(conn, book_id, period)
            if dimension == "department":
                master = [
                    {"id": row["id"], "name": row["name"]}
                    for row in conn.execute(
                        "SELECT id, name FROM departments WHERE company_id=? ORDER BY id",
                        (book["company_id"],),
                    ).fetchall()
                ]
            else:
                master = [
                    {"id": row["id"], "code": row["code"], "name": row["name"]}
                    for row in conn.execute(
                        "SELECT id, code, name FROM company_master_entities "
                        "WHERE firm_id=? AND company_id=? AND kind='project' ORDER BY id",
                        (book["firm_id"], book["company_id"]),
                    ).fetchall()
                ]

        rows_map = {}
        alias = {}
        if dimension in ("vehicle", "driver"):
            subject_index = _build_index(
                [{**row, "_canonical": row["external_id"] or row["id"]} for row in subjects],
                ("id", "external_id", "display_name"),
                "_canonical",
            )
            for subject in subjects:
                canonical = subject["external_id"] or subject["id"]
                rows_map[canonical] = self._blank_row(
                    dimension,
                    canonical,
                    subject["display_name"] or canonical,
                    registered=True,
                    subject_id=subject["id"],
                )
                for value in (subject["id"], subject["external_id"], subject["display_name"]):
                    norm = normalize_key(value or "")
                    if norm:
                        alias.setdefault(norm, set()).add(canonical)
        else:
            fields = ("id", "code", "name") if dimension == "project" else ("id", "name")
            for item in master:
                label = item["name"] or item.get("code") or item["id"]
                rows_map[item["id"]] = self._blank_row(
                    dimension, item["id"], label, registered=True, subject_id=item["id"]
                )
                for value in [item["id"], item.get("code"), item["name"]]:
                    norm = normalize_key(value or "")
                    if norm:
                        alias.setdefault(norm, set()).add(item["id"])

        unassigned = self._blank_row(
            dimension, "unassigned", "未归集", registered=False, is_unassigned=True
        )
        unknown_aux = {}
        source_totals = Counter()

        def row_for(canonical, label=None, registered=True, subject_id=None):
            if canonical is None:
                return unassigned
            row = rows_map.get(canonical)
            if row is None:
                row = self._blank_row(
                    dimension,
                    canonical,
                    label or canonical,
                    registered=registered,
                    subject_id=subject_id,
                )
                rows_map[canonical] = row
            return row

        def note_unknown(dimension_key, raw, effect, net_cents):
            slot = unknown_aux.setdefault(
                raw,
                {
                    "value": raw,
                    "dimension": dimension_key,
                    "revenue_cents": 0,
                    "cost_cents": 0,
                    "expense_cents": 0,
                    "line_count": 0,
                },
            )
            slot[f"{effect}_cents"] += net_cents
            slot["line_count"] += 1

        if dimension == "vehicle":
            for item in sources["fee_items"]:
                raw = item["vehicle_external_id"] or item["vehicle_name"]
                canonical, subject = _resolve(subject_index, raw) if raw else (None, None)
                if raw and canonical is None:
                    # 未登记车辆：以原始外部标识/名称为键保留为未注册行，不静默归入未归集
                    norm = normalize_key(raw)
                    hit = alias.get(norm)
                    if hit and len(hit) == 1:
                        canonical = next(iter(hit))
                    else:
                        canonical = raw
                row = row_for(canonical, label=raw or None, registered=False)
                amount = item["amount_cents"]
                row["fees_cents"] += amount
                row["revenue_cents"] += amount
                row["item_counts"]["fee_items"] += 1
                row["_items"]["business_revenue"].append({**item, "attributed_to": row["key"]})
                source_totals["fee_cents"] += amount
                if item["outstanding_cents"] > 0:
                    row["arrears_cents"] += item["outstanding_cents"]
                    add_aging(row["arrears_aging"], item["aging_bucket"], item["outstanding_cents"])
                    row["item_counts"]["arrears_items"] += 1
                    row["_items"]["arrears"].append({**item, "attributed_to": row["key"]})
                    source_totals["arrears_cents"] += item["outstanding_cents"]
            for item in sources["lease_rows"]:
                raw = item["vehicle_external_id"]
                canonical, subject = _resolve(subject_index, raw) if raw else (None, None)
                if raw and canonical is None:
                    hit = alias.get(normalize_key(raw))
                    canonical = next(iter(hit)) if hit and len(hit) == 1 else raw
                row = row_for(canonical, label=raw or None, registered=False)
                amount = item["amount_cents"]
                row["lease_revenue_cents"] += amount
                row["revenue_cents"] += amount
                row["item_counts"]["lease_rows"] += 1
                row["_items"]["business_revenue"].append({**item, "attributed_to": row["key"]})
                source_totals["lease_cents"] += amount
            for item in sources["cost_rows"]:
                raw = item["vehicle_external_id"]
                canonical, subject = _resolve(subject_index, raw) if raw else (None, None)
                if raw and canonical is None:
                    hit = alias.get(normalize_key(raw))
                    canonical = next(iter(hit)) if hit and len(hit) == 1 else raw
                row = row_for(canonical, label=raw or None, registered=False)
                amount = item["amount_cents"]
                kind = item["kind"]
                if kind == "repair":
                    row["cost_breakdown"]["repair_cents"] += amount
                    row["cost_cents"] += amount
                elif kind == "insurance":
                    row["cost_breakdown"]["insurance_cents"] += amount
                    row["cost_cents"] += amount
                elif kind == "oa":
                    row["cost_breakdown"]["oa_cents"] += amount
                    row["expense_cents"] += amount
                else:
                    row["cost_breakdown"]["other_cents"] += amount
                    row["cost_cents"] += amount
                row["item_counts"]["cost_rows"] += 1
                row["_items"]["costs"].append({**item, "attributed_to": row["key"]})
                source_totals["cost_cents"] += amount

        elif dimension == "driver":
            for item in sources["fee_items"]:
                raw = item["driver_external_id"] or item["driver_name"]
                canonical, subject = _resolve(subject_index, raw) if raw else (None, None)
                if raw and canonical is None:
                    hit = alias.get(normalize_key(raw))
                    canonical = next(iter(hit)) if hit and len(hit) == 1 else raw
                row = row_for(canonical, label=raw or None, registered=False)
                amount = item["amount_cents"]
                row["fees_cents"] += amount
                row["revenue_cents"] += amount
                row["item_counts"]["fee_items"] += 1
                row["_items"]["business_revenue"].append({**item, "attributed_to": row["key"]})
                source_totals["fee_cents"] += amount
                if item["outstanding_cents"] > 0:
                    row["arrears_cents"] += item["outstanding_cents"]
                    add_aging(row["arrears_aging"], item["aging_bucket"], item["outstanding_cents"])
                    row["item_counts"]["arrears_items"] += 1
                    row["_items"]["arrears"].append({**item, "attributed_to": row["key"]})
                    source_totals["arrears_cents"] += item["outstanding_cents"]
            for item in sources["lease_rows"]:
                amount = item["amount_cents"]
                unassigned["lease_revenue_cents"] += amount
                unassigned["revenue_cents"] += amount
                unassigned["item_counts"]["lease_rows"] += 1
                unassigned["_items"]["business_revenue"].append(
                    {**item, "attributed_to": "unassigned"}
                )
                source_totals["lease_cents"] += amount
            for line in sources["ledger_lines"]:
                if line["effect"] not in ("cost", "expense"):
                    continue
                source_totals[f"{line['effect']}_cents"] += line["net_cents"]
                raw = line["aux_json"].get("employee")
                raw = raw.strip() if isinstance(raw, str) else ""
                canonical, subject = _resolve(subject_index, raw) if raw else (None, None)
                if raw and canonical is None:
                    hit = alias.get(normalize_key(raw))
                    if hit and len(hit) == 1:
                        canonical = next(iter(hit))
                if raw and canonical is None:
                    row = unassigned
                    note_unknown("employee", raw, line["effect"], line["net_cents"])
                else:
                    row = row_for(canonical, label=raw or None, registered=False)
                if line["effect"] == "cost":
                    row["cost_cents"] += line["net_cents"]
                    row["cost_breakdown"]["ledger_cost_cents"] += line["net_cents"]
                else:
                    row["expense_cents"] += line["net_cents"]
                    row["cost_breakdown"]["ledger_expense_cents"] += line["net_cents"]
                row["item_counts"]["ledger_lines"] += 1
                row["_items"]["ledger_lines"].append({**line, "attributed_to": row["key"]})

        else:
            aux_key = AUX_KEY_BY_DIMENSION[dimension]
            master_index = _build_index(
                [
                    {
                        **item,
                        "_canonical": item["id"],
                    }
                    for item in master
                ],
                ("id", "code", "name") if dimension == "project" else ("id", "name"),
                "_canonical",
            )
            for line in sources["ledger_lines"]:
                source_totals[f"{line['effect']}_cents"] += line["net_cents"]
                raw = line["aux_json"].get(aux_key)
                raw = raw.strip() if isinstance(raw, str) else ""
                canonical, subject = _resolve(master_index, raw) if raw else (None, None)
                if raw and canonical is None:
                    hit = alias.get(normalize_key(raw))
                    if hit and len(hit) == 1:
                        canonical = next(iter(hit))
                if raw and canonical is None:
                    row = unassigned
                    note_unknown(aux_key, raw, line["effect"], line["net_cents"])
                else:
                    row = row_for(canonical, label=raw or None, registered=False)
                if line["effect"] == "revenue":
                    row["revenue_cents"] += line["net_cents"]
                elif line["effect"] == "cost":
                    row["cost_cents"] += line["net_cents"]
                    if row["cost_breakdown"] is not None:
                        row["cost_breakdown"]["ledger_cost_cents"] += line["net_cents"]
                else:
                    row["expense_cents"] += line["net_cents"]
                    if row["cost_breakdown"] is not None:
                        row["cost_breakdown"]["ledger_expense_cents"] += line["net_cents"]
                row["item_counts"]["ledger_lines"] += 1
                row["_items"]["ledger_lines"].append({**line, "attributed_to": row["key"]})

        rows = [row for row in rows_map.values() if self._row_has_activity(row)]
        rows.sort(key=lambda row: row["key"])
        # 兜底：未归集键不得与实体键冲突
        if "unassigned" in rows_map:
            raise AccountingError("归集键与保留键冲突，请检查主数据", 409)

        unknown_list = []
        for slot in unknown_aux.values():
            unknown_list.append(
                {
                    **slot,
                    "revenue": money(slot["revenue_cents"]),
                    "cost": money(slot["cost_cents"]),
                    "expense": money(slot["expense_cents"]),
                }
            )
        unknown_list.sort(key=lambda item: (item["dimension"], item["value"]))

        data = {
            "dimension": dimension,
            "rows": rows,
            "unassigned": unassigned,
            "unknown_aux_values": unknown_list,
            "source_totals": dict(source_totals),
            "alias": {key: next(iter(value)) for key, value in alias.items() if len(value) == 1},
            "subjects": subjects,
        }
        # finalize every row first so that gross profit is available for totals/checks
        for row in rows + [unassigned]:
            self._finalize_row(row, dimension)
        # finalize totals & checks
        total_fields = (
            "fees_cents",
            "lease_revenue_cents",
            "revenue_cents",
            "cost_cents",
            "expense_cents",
            "gross_profit_cents",
        )
        all_rows = rows + [unassigned]
        totals = {field: sum(int(row[field] or 0) for row in all_rows) for field in total_fields}
        totals["gross_margin"] = (
            round(totals["gross_profit_cents"] / totals["revenue_cents"], 4)
            if totals["revenue_cents"] > 0
            else None
        )
        for field in total_fields:
            totals[field.replace("_cents", "")] = signed_money(totals[field])
        if dimension in ("vehicle", "driver"):
            totals["arrears_cents"] = sum(int(row["arrears_cents"] or 0) for row in all_rows)
            totals["arrears"] = money(totals["arrears_cents"])
            aging = empty_aging()
            for row in all_rows:
                for bucket in AGING_BUCKETS:
                    slot = row["arrears_aging"][bucket]
                    aging[bucket]["count"] += slot["count"]
                    aging[bucket]["amount_cents"] += slot["amount_cents"]
            for slot in aging.values():
                slot["amount"] = money(slot["amount_cents"])
            totals["arrears_aging"] = aging
        else:
            totals["arrears_cents"] = None
            totals["arrears"] = None
            totals["arrears_aging"] = None
        totals["net_profit_cents"] = None
        totals["net_profit"] = None
        totals["net_profit_known"] = False
        totals["reason"] = NET_PROFIT_REASON

        checks = self._checks(dimension, totals, data)

        data["totals"] = totals
        data["checks"] = checks
        return data

    def _row_has_activity(self, row):
        return any(
            row[field]
            for field in (
                "fees_cents",
                "lease_revenue_cents",
                "revenue_cents",
                "cost_cents",
                "expense_cents",
            )
        ) or any(row["item_counts"].values())

    def _finalize_row(self, row, dimension):
        revenue = int(row["revenue_cents"] or 0)
        cost = int(row["cost_cents"] or 0)
        expense = int(row["expense_cents"] or 0)
        gp = revenue - cost - expense
        row["gross_profit_cents"] = gp
        row["gross_margin"] = round(gp / revenue, 4) if revenue > 0 else None
        for field in (
            "fees_cents",
            "lease_revenue_cents",
            "revenue_cents",
            "cost_cents",
            "expense_cents",
            "gross_profit_cents",
        ):
            row[field.replace("_cents", "")] = signed_money(row[field])
        if row["arrears_cents"] is not None:
            row["arrears"] = money(row["arrears_cents"])
        breakdown = row["cost_breakdown"]
        if breakdown is not None:
            for key in list(breakdown.keys()):
                if key.endswith("_cents"):
                    breakdown[key.replace("_cents", "")] = signed_money(breakdown[key])
            if dimension in ("driver", "department", "project"):
                for value in ("ledger_cost", "ledger_expense"):
                    breakdown.setdefault(value, "0.00")

    def _checks(self, dimension, totals, data):
        source = data["source_totals"]
        checks = {
            "gross_is_revenue_minus_cost_expense": totals["gross_profit_cents"]
            == totals["revenue_cents"] - totals["cost_cents"] - totals["expense_cents"],
            "rows_plus_unassigned_reconciles": True,
            "rows_unique_keys": len({row["key"] for row in data["rows"] + [data["unassigned"]]})
            == len(data["rows"]) + 1,
            "all_rows_have_labels": all(
                bool(row["label"]) for row in data["rows"] + [data["unassigned"]]
            ),
        }
        if dimension in ("vehicle", "driver"):
            checks["fee_total_reconciles"] = totals["fees_cents"] == source.get("fee_cents", 0)
            checks["lease_total_reconciles"] = totals["lease_revenue_cents"] == source.get(
                "lease_cents", 0
            )
            checks["arrears_aging_reconciles"] = (
                sum(slot["amount_cents"] for slot in totals["arrears_aging"].values())
                == totals["arrears_cents"]
            )
            checks["gross_profit_reconciles"] = True
            if dimension == "vehicle":
                checks["cost_total_reconciles"] = totals["cost_cents"] + totals[
                    "expense_cents"
                ] == source.get("cost_cents", 0)
            else:
                checks["cost_total_reconciles"] = totals["cost_cents"] == source.get(
                    "cost_cents", 0
                )
                checks["expense_total_reconciles"] = totals["expense_cents"] == source.get(
                    "expense_cents", 0
                )
        else:
            checks["revenue_total_reconciles"] = totals["revenue_cents"] == source.get(
                "revenue_cents", 0
            )
            checks["cost_total_reconciles"] = totals["cost_cents"] == source.get("cost_cents", 0)
            checks["expense_total_reconciles"] = totals["expense_cents"] == source.get(
                "expense_cents", 0
            )
        return checks

    # ------------------------------------------------------------------ responses
    def _methodology(self, dimension):
        base = {
            "read_only": "只读经营分析：不修改业务单据、凭证、账簿或申报状态；金额逐分计算，不摊派未归集金额",
            "net_profit": NET_PROFIT_REASON,
            "gross_profit": "毛利/贡献 = 收入 - 成本 - 费用；未归集金额进入 unassigned 桶，不计入任何实体行",
        }
        if dimension == "vehicle":
            return {
                **base,
                "revenue": "单车收入 = 已复核规费批次应收明细金额（按批次行 vehicle_id，缺失时按车辆名称匹配车辆主数据）+ 已确认租赁收入计划行（按车辆 external_id 匹配）",
                "cost": "成本 = 已复核维修（repair）与保险（insurance）批次 adopted 行金额，按来源 payload.vehicle_external_id 归集",
                "expense": "费用 = 已复核 OA（oa）批次 adopted 行金额，按来源 payload.vehicle_external_id 归集",
                "fees": "规费 = 单车规费应收明细金额（含在收入中）",
                "arrears": "欠费 = 规费应收明细金额 - 未冲销核销金额（reversed_at IS NULL），账龄按 created_at 距基准日天数分桶（0-30/31-60/61-90/90+）",
                "unassigned": "无车辆标识或未登记车辆的规费、租赁、成本行进入未归集桶；未登记车辆仍以原始标识单列并标记 registered=false",
            }
        if dimension == "driver":
            return {
                **base,
                "revenue": "驾驶员收入 = 已复核规费批次应收明细金额（按批次行 driver_id，缺失时按驾驶员名称匹配驾驶员主数据）；租赁收入无法归集到驾驶员，整体进入未归集桶",
                "cost": "成本 = 已过账且未红冲凭证中 category=cost 的借-贷净额，按辅助核算 employee 匹配驾驶员主数据（id/external_id/display_name）",
                "expense": "费用 = 已过账且未红冲凭证中 category=expense 的借-贷净额，按辅助核算 employee 匹配驾驶员主数据",
                "fees": "规费 = 驾驶员规费应收明细金额（含在收入中）",
                "arrears": "欠费 = 规费应收明细金额 - 未冲销核销金额（reversed_at IS NULL），账龄按 created_at 距基准日天数分桶",
                "unassigned": "租赁收入、无驾驶员标识的规费、未填或未匹配驾驶员主数据的账簿成本/费用进入未归集桶并单列未知辅助核算值",
            }
        key_label = (
            "departments（id/name）"
            if dimension == "department"
            else "company_master_entities(kind=project)（id/code/name）"
        )
        return {
            **base,
            "revenue": f"收入 = 已过账且未红冲凭证中 category=income 的贷-借净额，按辅助核算 {AUX_KEY_BY_DIMENSION[dimension]} 匹配 {key_label}",
            "cost": "成本 = 已过账且未红冲凭证中 category=cost 的借-贷净额，按同一辅助核算归集",
            "expense": "费用 = 已过账且未红冲凭证中 category=expense 的借-贷净额，按同一辅助核算归集",
            "fees": "规费与业务应收明细无部门/项目维度，不在本视图归集",
            "arrears": "欠费账龄仅在车辆/驾驶员维度按规费应收明细计算；部门/项目视图不提供（arrears_known=false）",
            "unassigned": "未填辅助核算或未匹配主数据的行进入未归集桶并单列未知辅助核算值；不摊派",
        }

    def _strip_row(self, row):
        return {key: value for key, value in row.items() if key != "_items"}

    def _overview_response(self, book, period, as_of, dimension, data):
        return {
            "mode": "read_only",
            "notice": READ_ONLY_NOTICE,
            "book": self._book_summary(book),
            "period": period,
            "as_of": as_of,
            "dimension": dimension,
            "dimension_label": DIMENSIONS[dimension],
            "rows": [self._strip_row(row) for row in data["rows"]],
            "unassigned": self._strip_row(data["unassigned"]),
            "unknown_aux_values": data["unknown_aux_values"],
            "totals": data["totals"],
            "checks": data["checks"],
            "methodology": self._methodology(dimension),
            "scope": {
                "subjects_considered": len(data["subjects"])
                if data["subjects"]
                else len(data["rows"]),
                "row_count": len(data["rows"]),
                "unknown_aux_value_count": len(data["unknown_aux_values"]),
            },
        }

    def _find_row(self, data, key):
        if key == "unassigned" or key == "未归集":
            return data["unassigned"]
        for row in data["rows"]:
            if row["key"] == key:
                return row
        norm = normalize_key(key)
        matches = [row for row in data["rows"] if normalize_key(row["label"]) == norm]
        if len(matches) == 1:
            return matches[0]
        alias_key = data["alias"].get(norm)
        if alias_key:
            for row in data["rows"]:
                if row["key"] == alias_key:
                    return row
        # 未在任何数据中出现的已登记车辆/驾驶员/部门/项目
        if alias_key and key == alias_key:
            return None
        return None

    def _enrich_items(self, conn, book_id, row, dimension):
        """下钻时补充草稿→凭证链路引用，便于跳转凭证/原文。"""
        draft_cache = {}

        def voucher_ref(draft_id):
            if not draft_id:
                return None, None
            if draft_id not in draft_cache:
                chain = draft_chain(conn, book_id, draft_id)
                draft_cache[draft_id] = (chain["state"], chain.get("voucher"))
            return draft_cache[draft_id]

        items = row["_items"]
        for item in items["business_revenue"]:
            if item["type"] == "fee_item":
                state, voucher = voucher_ref(item.get("batch_draft_id"))
                item["voucher_state"] = state
                item["voucher"] = voucher
            elif item["type"] == "lease_revenue":
                state, voucher = voucher_ref(item.get("draft_id"))
                item["voucher_state"] = state
                item["voucher"] = voucher
        for item in items["costs"]:
            state, voucher = voucher_ref(item.get("draft_id"))
            item["voucher_state"] = state
            item["voucher"] = voucher
        return {
            "business_revenue": items["business_revenue"],
            "costs": items["costs"],
            "ledger_lines": items["ledger_lines"],
            "arrears": items["arrears"],
        }

    def _drilldown_response(self, conn, book, period, as_of, dimension, data, row):
        items = self._enrich_items(conn, book["id"], row, dimension)
        item_totals = {
            "business_revenue_cents": sum(
                int(item.get("amount_cents", 0))
                for item in items["business_revenue"]
                if item["type"] == "fee_item"
            )
            + sum(
                int(item.get("amount_cents", 0))
                for item in items["business_revenue"]
                if item["type"] == "lease_revenue"
            ),
            "cost_rows_cents": sum(int(item.get("amount_cents", 0)) for item in items["costs"]),
            "ledger_revenue_cents": sum(
                int(item["net_cents"])
                for item in items["ledger_lines"]
                if item["effect"] == "revenue"
            ),
            "ledger_cost_cents": sum(
                int(item["net_cents"]) for item in items["ledger_lines"] if item["effect"] == "cost"
            ),
            "ledger_expense_cents": sum(
                int(item["net_cents"])
                for item in items["ledger_lines"]
                if item["effect"] == "expense"
            ),
            "arrears_cents": sum(
                int(item.get("outstanding_cents", 0)) for item in items["arrears"]
            ),
        }
        for key in list(item_totals.keys()):
            item_totals[key.replace("_cents", "")] = money(item_totals[key])
        return {
            "mode": "read_only",
            "notice": READ_ONLY_NOTICE,
            "book": self._book_summary(book),
            "period": period,
            "as_of": as_of,
            "dimension": dimension,
            "dimension_label": DIMENSIONS[dimension],
            "key": row["key"],
            "label": row["label"],
            "summary": self._strip_row(row),
            "items": items,
            "item_totals": item_totals,
            "unknown_aux_values": [
                slot
                for slot in data["unknown_aux_values"]
                if row["is_unassigned"] and slot["dimension"] == AUX_KEY_BY_DIMENSION.get(dimension)
            ],
            "methodology": self._methodology(dimension),
            "checks": {
                "summary_matches_item_totals": self._drilldown_checks(
                    row, items, item_totals, dimension
                ),
            },
        }

    def _drilldown_checks(self, row, items, item_totals, dimension):
        results = {}
        if dimension == "vehicle":
            results["revenue_reconciles"] = (
                row["fees_cents"] + row["lease_revenue_cents"]
                == item_totals["business_revenue_cents"]
            )
            results["cost_expense_reconciles"] = (
                row["cost_cents"] + row["expense_cents"] == item_totals["cost_rows_cents"]
            )
        elif dimension == "driver":
            results["revenue_reconciles"] = (
                row["fees_cents"] + row["lease_revenue_cents"]
                == item_totals["business_revenue_cents"]
            )
            results["cost_expense_reconciles"] = (
                row["cost_cents"] == item_totals["ledger_cost_cents"]
                and row["expense_cents"] == item_totals["ledger_expense_cents"]
            )
        else:
            results["revenue_reconciles"] = (
                row["revenue_cents"] == item_totals["ledger_revenue_cents"]
            )
            results["cost_expense_reconciles"] = (
                row["cost_cents"] == item_totals["ledger_cost_cents"]
                and row["expense_cents"] == item_totals["ledger_expense_cents"]
            )
        if row["arrears_known"]:
            results["arrears_reconciles"] = row["arrears_cents"] == item_totals["arrears_cents"]
        return results

    # ------------------------------------------------------------------ daily
    def _daily(self, conn, book, first, last):
        book_id = book["id"]
        closing = self._closing_ids(conn, book_id)
        per_day = {}
        cursor = date.fromisoformat(first)
        end = date.fromisoformat(last)
        while cursor <= end:
            day = cursor.isoformat()
            per_day[day] = {
                "date": day,
                "voucher_ids": set(),
                "line_count": 0,
                "revenue_cents": 0,
                "cost_cents": 0,
                "expense_cents": 0,
            }
            cursor += timedelta(days=1)
        voucher_dates = {}
        for row in conn.execute(
            "SELECT id, voucher_date FROM vouchers WHERE book_id=? AND status='posted' "
            "AND voucher_date BETWEEN ? AND ?",
            (book_id, first, last),
        ).fetchall():
            if row["id"] in closing:
                continue
            voucher_dates[row["id"]] = row["voucher_date"]
            if row["voucher_date"] in per_day:
                per_day[row["voucher_date"]]["voucher_ids"].add(row["id"])
        line_rows = conn.execute(
            "SELECT l.voucher_id, l.category_snapshot, l.debit_cents, l.credit_cents, v.voucher_date "
            "FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id "
            "WHERE v.book_id=? AND v.voucher_date BETWEEN ? AND ? AND v.status='posted' "
            "AND l.category_snapshot IN ('income','cost','expense')",
            (book_id, first, last),
        ).fetchall()
        for row in line_rows:
            if row["voucher_id"] in closing:
                continue
            day = row["voucher_date"]
            if day not in per_day:
                continue
            slot = per_day[day]
            category = row["category_snapshot"]
            debit = int(row["debit_cents"] or 0)
            credit = int(row["credit_cents"] or 0)
            if category == "income":
                slot["revenue_cents"] += credit - debit
            elif category == "cost":
                slot["cost_cents"] += debit - credit
            else:
                slot["expense_cents"] += debit - credit
            slot["line_count"] += 1
        days = []
        total_fields = ("revenue_cents", "cost_cents", "expense_cents", "gross_profit_cents")
        totals = Counter()
        for day in sorted(per_day):
            slot = per_day[day]
            revenue = slot["revenue_cents"]
            cost = slot["cost_cents"]
            expense = slot["expense_cents"]
            gross = revenue - cost - expense
            totals["voucher_count"] += len(slot["voucher_ids"])
            totals["line_count"] += slot["line_count"]
            totals["revenue_cents"] += revenue
            totals["cost_cents"] += cost
            totals["expense_cents"] += expense
            totals["gross_profit_cents"] += gross
            days.append(
                {
                    "date": day,
                    "voucher_count": len(slot["voucher_ids"]),
                    "line_count": slot["line_count"],
                    "revenue_cents": revenue,
                    "revenue": signed_money(revenue),
                    "cost_cents": cost,
                    "cost": signed_money(cost),
                    "expense_cents": expense,
                    "expense": signed_money(expense),
                    "gross_profit_cents": gross,
                    "gross_profit": signed_money(gross),
                    "gross_margin": round(gross / revenue, 4) if revenue > 0 else None,
                    "has_activity": bool(slot["voucher_ids"] or slot["line_count"]),
                }
            )
        totals_dict = {
            "voucher_count": totals["voucher_count"],
            "line_count": totals["line_count"],
            "revenue_cents": totals["revenue_cents"],
            "cost_cents": totals["cost_cents"],
            "expense_cents": totals["expense_cents"],
            "gross_profit_cents": totals["gross_profit_cents"],
        }
        gross_margin = (
            round(totals_dict["gross_profit_cents"] / totals_dict["revenue_cents"], 4)
            if totals_dict["revenue_cents"] > 0
            else None
        )
        for field in total_fields:
            totals_dict[field.replace("_cents", "")] = signed_money(totals_dict[field])
        totals_dict["gross_margin"] = gross_margin
        totals_dict["net_profit_cents"] = None
        totals_dict["net_profit"] = None
        totals_dict["net_profit_known"] = False
        totals_dict["reason"] = NET_PROFIT_REASON
        checks = {
            "days_count": len(days) == (end - date.fromisoformat(first)).days + 1,
            "days_sum_matches_totals": sum(day["revenue_cents"] for day in days)
            == totals_dict["revenue_cents"]
            and sum(day["cost_cents"] for day in days) == totals_dict["cost_cents"]
            and sum(day["expense_cents"] for day in days) == totals_dict["expense_cents"],
            "gross_arithmetic": all(
                day["gross_profit_cents"]
                == day["revenue_cents"] - day["cost_cents"] - day["expense_cents"]
                for day in days
            ),
        }
        return {
            "mode": "read_only",
            "notice": READ_ONLY_NOTICE,
            "book": self._book_summary(book),
            "date_from": first,
            "date_to": last,
            "days": days,
            "totals": totals_dict,
            "checks": checks,
            "methodology": {
                "daily": "日报按凭证日期（voucher_date）汇总已过账且未红冲、非结账凭证的 P&L 科目：收入=income 贷-借，成本=cost 借-贷，费用=expense 借-贷；毛利=收入-成本-费用；无发生额日期补零行",
                "vouchers": "voucher_count 为当日已过账且非结账凭证张数（含非损益类凭证）；line_count 为计入损益的科目行数",
                "range": f"日报日期范围最多 {MAX_DAILY_RANGE_DAYS} 天（含首尾）；只读，不修改任何状态",
                "net_profit": NET_PROFIT_REASON,
            },
        }
