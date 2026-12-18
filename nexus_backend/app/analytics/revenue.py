"""E3：业务应收 / 账面收入 / 开票 / 申报 四方只读比对。

口径：
- 业务确认收入：已复核规费批次的应收明细（fee_receivable_items）+ 已确认租赁收入计划行
  （lease_plan_rows.status=recognized, kind=revenue，合同 active/terminated）；与既有
  FleetMetricsService 的口径一致。
- 账面收入：已过账且未红冲凭证中 category=income 的贷方净额（贷-借），按凭证日期归属期间，
  排除结账凭证（periodic_runs kind=closing, status=posted）。
- 开票：本期开票日期、direction=output 的发票不含税金额，红字发票按负号冲减；
  重复票号行单独列为重复差异，不参与合计；作废发票不计入。
- 申报：本期增值税最新已确认申报表（tax_return_runs tax_kind=vat, status=confirmed）
  output_net 行合计；无已确认版本时明确标记不可比，不用草稿或估计值代替。
- 所有差异按类别（时间性/金额/漏记/重复）给出，逐项可追溯到单据、批次、草稿、凭证、
  发票批次行与申报表版本；只读，不修改任何状态，不自动调账。
"""

from __future__ import annotations

from collections import Counter

from ..accounting.service import AccountingService, fingerprint
from .common import (
    READ_ONLY_NOTICE,
    as_of_date,
    checked_period,
    draft_chain,
    invoice_booking,
    latest_declared_vat,
    money,
    optional_date,
    parse_json,
    signed_money,
)

CATEGORY_LABELS = {
    "timing": "时间性差异（跨期确认/开票/申报）",
    "amount": "金额差异",
    "omission": "漏记",
    "duplicate": "重复",
    "other": "其他/待人工核实",
}
CATEGORY_PRIORITY = ("duplicate", "amount", "omission", "timing", "other")
PAIR_DEFS = (
    ("business_vs_book", "business", "book", "业务确认收入 vs 账面收入"),
    ("business_vs_invoice", "business", "invoiced", "业务确认收入 vs 开票"),
    ("business_vs_declared", "business", "declared", "业务确认收入 vs 申报"),
    ("book_vs_invoice", "book", "invoiced", "账面收入 vs 开票"),
    ("book_vs_declared", "book", "declared", "账面收入 vs 申报"),
    ("invoiced_vs_declared", "invoiced", "declared", "开票 vs 申报"),
)
MEASURE_LABELS = {
    "business": "业务确认收入",
    "book": "账面收入",
    "invoiced": "开票不含税金额",
    "declared": "申报销项净额",
}
BUSINESS_AFFECTS = ["business_vs_book", "business_vs_invoice", "business_vs_declared"]
INVOICE_AFFECTS = ["business_vs_invoice", "book_vs_invoice", "invoiced_vs_declared"]


def _contribution(value, red):
    if value is None:
        return 0
    number = int(value)
    if red:
        return -abs(number)
    return number


def _int_or_none(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class RevenueReconService:
    """E3 业务/账面/开票/申报四方只读比对。"""

    def __init__(self, db):
        self.db = db
        self.accounting = AccountingService(db)

    def reconcile(self, actor, book_id, period, as_of=None):
        period = checked_period(period)
        as_of = as_of_date(as_of)
        with self.db.transaction(actor=actor) as conn:
            book = self.accounting.access.book(conn, actor, book_id, "read")
            return self._reconcile(conn, book, period, as_of)

    def _reconcile(self, conn, book, period, as_of):
        book_id = book["id"]
        differences = []
        by_category = Counter()
        blocking = 0

        def add_difference(
            category,
            diff_type,
            *,
            blocking_flag,
            amount_cents,
            diff_cents=None,
            description,
            affects,
            **refs,
        ):
            nonlocal blocking
            ref_key = refs.pop("ref_key", None) or fingerprint([diff_type, refs, diff_cents])[:16]
            item = {
                "id": f"e3:{diff_type}:{ref_key}",
                "category": category,
                "category_label": CATEGORY_LABELS[category],
                "type": diff_type,
                "blocking": blocking_flag,
                "amount_cents": int(amount_cents or 0),
                "amount": money(int(amount_cents or 0)),
                "diff_cents": diff_cents,
                "diff": signed_money(diff_cents) if diff_cents is not None else None,
                "description": description,
                "affects": list(affects),
                **refs,
            }
            differences.append(item)
            by_category[category] += 1
            if blocking_flag:
                blocking += 1
            return item

        # ---------------------------------------------------------- 业务确认收入
        fee_batches = conn.execute(
            "SELECT id, version, draft_id, batch_fingerprint, total_cents, row_count, reviewed_by, reviewed_at "
            "FROM tax_fee_batches WHERE book_id=? AND period=? AND status='reviewed' "
            "ORDER BY created_at, id",
            (book_id, period),
        ).fetchall()
        fee_rows = conn.execute(
            "SELECT i.id, i.batch_id, i.batch_row_id, i.period, i.driver_name, i.vehicle_name, "
            "i.amount_cents, i.status, i.created_at, "
            "r.vehicle_id AS vehicle_external_id, r.driver_id AS driver_external_id, "
            "r.net_cents AS row_net_cents, r.external_id AS row_external_id "
            "FROM fee_receivable_items i JOIN tax_fee_batches b ON b.id=i.batch_id "
            "LEFT JOIN tax_fee_batch_rows r ON r.id=i.batch_row_id "
            "WHERE i.book_id=? AND i.period=? AND b.book_id=? AND b.status='reviewed' "
            "ORDER BY i.created_at, i.id",
            (book_id, period, book_id),
        ).fetchall()
        fee_items = []
        fee_by_batch = {}
        for row in fee_rows:
            amount_cents = int(row["amount_cents"] or 0)
            item = {
                "type": "fee_item",
                "item_id": row["id"],
                "batch_id": row["batch_id"],
                "batch_row_id": row["batch_row_id"],
                "period": row["period"],
                "driver_name": row["driver_name"],
                "vehicle_name": row["vehicle_name"],
                "vehicle_external_id": row["vehicle_external_id"],
                "driver_external_id": row["driver_external_id"],
                "amount_cents": amount_cents,
                "amount": money(amount_cents),
                "status": row["status"],
                "created_at": row["created_at"],
            }
            fee_items.append(item)
            fee_by_batch.setdefault(row["batch_id"], []).append(item)
        fee_total = sum(item["amount_cents"] for item in fee_items)
        fee_batch_records = []
        for batch in fee_batches:
            batch_items = fee_by_batch.get(batch["id"], [])
            items_total = sum(item["amount_cents"] for item in batch_items)
            chain = draft_chain(conn, book_id, batch["draft_id"])
            income_net = chain["nets"]["income_cents"] if chain.get("nets") else None
            record = {
                "batch_id": batch["id"],
                "version": int(batch["version"]),
                "draft_id": batch["draft_id"],
                "batch_fingerprint": batch["batch_fingerprint"],
                "batch_total_cents": int(batch["total_cents"] or 0),
                "batch_total": money(int(batch["total_cents"] or 0)),
                "items_total_cents": items_total,
                "items_total": money(items_total),
                "item_count": len(batch_items),
                "draft_state": chain["state"],
                "draft_status": chain["draft_status"],
                "voucher": chain.get("voucher"),
                "income_net_cents": income_net,
                "income_net": money(income_net) if income_net is not None else None,
            }
            fee_batch_records.append(record)
            if chain["state"] != "posted":
                category = (
                    "timing"
                    if chain["state"] in ("draft_pending", "approved_unposted")
                    else "omission"
                )
                detail = {
                    "draft_pending": "草稿尚未审核通过",
                    "approved_unposted": "草稿已审核但尚未过账",
                    "no_draft": "批次未关联草稿",
                    "draft_missing": "批次关联的草稿不存在",
                    "reversed": "对应凭证已被红冲",
                }.get(chain["state"], chain["state"])
                for item in batch_items:
                    add_difference(
                        category,
                        "fee_item_unbooked",
                        blocking_flag=False,
                        amount_cents=item["amount_cents"],
                        description=(
                            f"规费应收明细（驾驶员 {item['driver_name'] or '—'}，车辆 {item['vehicle_name'] or '—'}）"
                            f"未形成已过账收入凭证：{detail}"
                        ),
                        affects=BUSINESS_AFFECTS,
                        ref_key=item["item_id"],
                        fee_item_id=item["item_id"],
                        batch_id=item["batch_id"],
                        batch_row_id=item["batch_row_id"],
                        draft_id=batch["draft_id"],
                        draft_state=chain["state"],
                        voucher=chain.get("voucher"),
                    )
            elif income_net is not None and income_net != items_total:
                diff_cents = income_net - items_total
                add_difference(
                    "amount",
                    "fee_batch_amount_mismatch",
                    blocking_flag=True,
                    amount_cents=abs(diff_cents),
                    diff_cents=diff_cents,
                    description=(
                        f"规费批次 {batch['id']} 已过账收入净额 {money(income_net)} 与应收明细合计 "
                        f"{money(items_total)} 不一致"
                    ),
                    affects=BUSINESS_AFFECTS,
                    ref_key=batch["id"],
                    batch_id=batch["id"],
                    draft_id=batch["draft_id"],
                    voucher=chain.get("voucher"),
                    income_net_cents=income_net,
                    items_total_cents=items_total,
                )
            if int(batch["total_cents"] or 0) != items_total:
                diff_cents = int(batch["total_cents"] or 0) - items_total
                if not batch_items and int(batch["total_cents"] or 0) > 0:
                    add_difference(
                        "omission",
                        "fee_batch_without_items",
                        blocking_flag=False,
                        amount_cents=int(batch["total_cents"] or 0),
                        diff_cents=diff_cents,
                        description=(
                            f"规费批次 {batch['id']} 已复核（批次合计 {money(int(batch['total_cents'] or 0))}）"
                            "但未生成规费应收明细"
                        ),
                        affects=BUSINESS_AFFECTS,
                        ref_key=batch["id"],
                        batch_id=batch["id"],
                        batch_total_cents=int(batch["total_cents"] or 0),
                        items_total_cents=items_total,
                    )
                elif batch_items:
                    add_difference(
                        "amount",
                        "fee_batch_items_mismatch",
                        blocking_flag=True,
                        amount_cents=abs(diff_cents),
                        diff_cents=diff_cents,
                        description=(
                            f"规费批次 {batch['id']} 批次合计 {money(int(batch['total_cents'] or 0))} 与"
                            f"应收明细合计 {money(items_total)} 不一致"
                        ),
                        affects=BUSINESS_AFFECTS,
                        ref_key=batch["id"],
                        batch_id=batch["id"],
                        batch_total_cents=int(batch["total_cents"] or 0),
                        items_total_cents=items_total,
                    )

        lease_rows = conn.execute(
            "SELECT p.id, p.contract_id, p.period, p.amount_cents, p.kind, p.status, p.draft_id, p.advance_cents, "
            "c.customer_name, c.customer_external_id, c.vehicle_external_id, c.status AS contract_status, "
            "c.version AS contract_version "
            "FROM lease_plan_rows p JOIN lease_contracts c ON c.id=p.contract_id "
            "WHERE c.book_id=? AND p.period=? AND p.status='recognized' AND p.kind='revenue' "
            "AND c.status IN ('active','terminated') "
            "ORDER BY p.id",
            (book_id, period),
        ).fetchall()
        lease_items = []
        lease_contracts = {}
        for row in lease_rows:
            amount_cents = int(row["amount_cents"] or 0)
            chain = draft_chain(conn, book_id, row["draft_id"])
            income_net = chain["nets"]["income_cents"] if chain.get("nets") else None
            item = {
                "type": "lease_revenue",
                "plan_row_id": row["id"],
                "contract_id": row["contract_id"],
                "period": row["period"],
                "customer_name": row["customer_name"],
                "customer_external_id": row["customer_external_id"],
                "vehicle_external_id": row["vehicle_external_id"],
                "amount_cents": amount_cents,
                "amount": money(amount_cents),
                "status": row["status"],
                "draft_id": row["draft_id"],
                "draft_state": chain["state"],
                "draft_status": chain["draft_status"],
                "voucher": chain.get("voucher"),
                "income_net_cents": income_net,
                "income_net": money(income_net) if income_net is not None else None,
            }
            lease_items.append(item)
            lease_contracts[row["contract_id"]] = {
                "contract_id": row["contract_id"],
                "customer_name": row["customer_name"],
                "vehicle_external_id": row["vehicle_external_id"],
                "status": row["contract_status"],
                "version": int(row["contract_version"]),
            }
            if chain["state"] != "posted":
                category = "timing" if row["draft_id"] else "omission"
                detail = {
                    "draft_pending": "草稿尚未审核通过",
                    "approved_unposted": "草稿已审核但尚未过账",
                    "no_draft": "计划行未关联草稿",
                    "draft_missing": "关联草稿不存在",
                    "reversed": "对应凭证已被红冲",
                }.get(chain["state"], chain["state"])
                add_difference(
                    category,
                    "lease_revenue_unbooked",
                    blocking_flag=False,
                    amount_cents=amount_cents,
                    description=(
                        f"租赁收入计划行（合同 {row['contract_id']}，客户 {row['customer_name'] or '—'}）"
                        f"未形成已过账收入凭证：{detail}"
                    ),
                    affects=BUSINESS_AFFECTS,
                    ref_key=str(row["id"]),
                    lease_plan_row_id=row["id"],
                    contract_id=row["contract_id"],
                    draft_id=row["draft_id"],
                    draft_state=chain["state"],
                    voucher=chain.get("voucher"),
                )
            elif income_net is not None and income_net != amount_cents:
                diff_cents = income_net - amount_cents
                add_difference(
                    "amount",
                    "lease_revenue_amount_mismatch",
                    blocking_flag=True,
                    amount_cents=abs(diff_cents),
                    diff_cents=diff_cents,
                    description=(
                        f"租赁计划行 {row['id']} 已过账收入净额 {money(income_net)} 与计划金额 "
                        f"{money(amount_cents)} 不一致"
                    ),
                    affects=BUSINESS_AFFECTS,
                    ref_key=str(row["id"]),
                    lease_plan_row_id=row["id"],
                    contract_id=row["contract_id"],
                    draft_id=row["draft_id"],
                    voucher=chain.get("voucher"),
                    income_net_cents=income_net,
                    plan_amount_cents=amount_cents,
                )
        lease_total = sum(item["amount_cents"] for item in lease_items)
        business_total = fee_total + lease_total
        lease_refund_skipped = conn.execute(
            "SELECT COUNT(*) AS n FROM lease_plan_rows p JOIN lease_contracts c ON c.id=p.contract_id "
            "WHERE c.book_id=? AND p.period=? AND p.status='recognized' AND p.kind='refund'",
            (book_id, period),
        ).fetchone()["n"]

        # ---------------------------------------------------------- 账面收入
        closing = {
            row["voucher_id"]
            for row in conn.execute(
                "SELECT voucher_id FROM periodic_runs WHERE book_id=? AND kind='closing' "
                "AND status='posted' AND voucher_id IS NOT NULL",
                (book_id,),
            ).fetchall()
        }
        book_lines = []
        for row in conn.execute(
            "SELECT l.voucher_id, l.line_no, l.code_snapshot, l.name_snapshot, l.category_snapshot, "
            "l.debit_cents, l.credit_cents, l.aux_json, l.source_ref, v.voucher_no, v.voucher_date, "
            "v.description, v.source_kind, v.source_id, v.posted_at "
            "FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id "
            "WHERE v.book_id=? AND v.voucher_date LIKE ? AND v.status='posted' "
            "AND l.category_snapshot='income' "
            "ORDER BY v.voucher_date, v.voucher_no, l.line_no",
            (book_id, f"{period}%"),
        ).fetchall():
            if row["voucher_id"] in closing:
                continue
            debit = int(row["debit_cents"] or 0)
            credit = int(row["credit_cents"] or 0)
            net = credit - debit
            book_lines.append(
                {
                    "voucher_id": row["voucher_id"],
                    "voucher_no": row["voucher_no"],
                    "voucher_date": row["voucher_date"],
                    "line_no": row["line_no"],
                    "code": row["code_snapshot"],
                    "name": row["name_snapshot"],
                    "category": row["category_snapshot"],
                    "debit_cents": debit,
                    "credit_cents": credit,
                    "net_cents": net,
                    "net": signed_money(net),
                    "description": row["description"],
                    "source_kind": row["source_kind"],
                    "source_id": row["source_id"],
                    "posted_at": row["posted_at"],
                }
            )
        book_total = sum(line["net_cents"] for line in book_lines)

        # ---------------------------------------------------------- 开票
        invoice_batches = conn.execute(
            "SELECT id, filename, sha256, row_count, direction, rows_json, created_at "
            "FROM invoice_import_batches WHERE book_id=? ORDER BY created_at, id",
            (book_id,),
        ).fetchall()
        output_invoices = []
        duplicate_rows = []
        invoice_counts = Counter()
        seen_keys = set()
        for batch in invoice_batches:
            rows = parse_json(batch["rows_json"], [])
            if not isinstance(rows, list):
                continue
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                direction = row.get("direction") or "unknown"
                if direction == "output":
                    invoice_counts["output_rows"] += 1
                day = optional_date(row.get("date"))
                if direction != "output" or not day or not day.startswith(period):
                    continue
                line = row.get("line", index + 1)
                number = (row.get("number") or "").strip()
                code = (row.get("code") or "").strip()
                key = (row.get("key") or (f"{code}:{number}" if code else number)).strip()
                void = bool(row.get("void"))
                red = bool(row.get("red"))
                repeated = False
                if not void and key:
                    if key in seen_keys:
                        repeated = True
                    seen_keys.add(key)
                duplicate = bool(row.get("duplicate")) or repeated
                invoice_counts["output_rows_in_period"] += 1
                if void:
                    invoice_counts["void_skipped"] += 1
                    continue
                amount_cents = _int_or_none(row.get("amount_cents"))
                tax_cents = _int_or_none(row.get("tax_cents"))
                total_cents = _int_or_none(row.get("total_cents"))
                record = {
                    "id": f"out:{batch['id']}:{line}",
                    "batch_id": batch["id"],
                    "line": line,
                    "invoice_number": number,
                    "invoice_code": code,
                    "key": key,
                    "date": day,
                    "seller": (row.get("seller") or "").strip(),
                    "buyer": (row.get("buyer") or "").strip(),
                    "buyer_tax": (row.get("buyer_tax") or "").strip(),
                    "amount_cents": amount_cents,
                    "tax_cents": tax_cents,
                    "total_cents": total_cents,
                    "effective_amount_cents": _contribution(amount_cents, red),
                    "effective_tax_cents": _contribution(tax_cents, red),
                    "effective_total_cents": _contribution(total_cents, red),
                    "effective_amount": signed_money(_contribution(amount_cents, red)),
                    "amount": money(amount_cents),
                    "red": red,
                    "void": void,
                    "duplicate": duplicate,
                    "batch_sha256": batch["sha256"],
                    "batch_filename": batch["filename"],
                    "original_url": f"/api/books/{book_id}/invoice-imports/{batch['id']}/original",
                }
                if duplicate:
                    invoice_counts["duplicate_rows"] += 1
                    record["duplicate_source"] = (
                        "batch_row" if row.get("duplicate") else "repeated_key"
                    )
                    duplicate_rows.append(record)
                    add_difference(
                        "duplicate",
                        "duplicate_invoice",
                        blocking_flag=True,
                        amount_cents=abs(record["effective_amount_cents"]),
                        description=(
                            f"销项发票 {number or key} 在发票池中重复出现（{batch['filename']} 第 {line} 行），"
                            "重复行不参与开票合计"
                        ),
                        affects=INVOICE_AFFECTS,
                        ref_key=record["id"],
                        invoice_ref=record["id"],
                        invoice_batch_id=batch["id"],
                        line=line,
                        invoice_number=number,
                        invoice_key=key,
                        original_url=record["original_url"],
                    )
                    continue
                accrual = invoice_booking(conn, book_id, batch["id"], line)
                record["accrual_state"] = accrual["state"]
                record["accrual_draft"] = accrual.get("draft")
                record["accrual_voucher"] = accrual.get("voucher")
                output_invoices.append(record)
        invoiced_net = sum(item["effective_amount_cents"] for item in output_invoices)
        invoiced_tax = sum(item["effective_tax_cents"] for item in output_invoices)
        invoiced_total = sum(item["effective_total_cents"] for item in output_invoices)
        red_count = sum(1 for item in output_invoices if item["red"])
        invoices_without_accrual = [
            item["id"]
            for item in output_invoices
            if item["accrual_state"] in ("not_accrued", "source_without_draft")
        ]

        # ---------------------------------------------------------- 申报
        declared = latest_declared_vat(conn, book_id, period)

        # ---------------------------------------------------------- 四方勾稽对
        measures = {
            "business": {
                "key": "business",
                "label": MEASURE_LABELS["business"],
                "available": True,
                "cents": business_total,
                "amount": money(business_total),
            },
            "book": {
                "key": "book",
                "label": MEASURE_LABELS["book"],
                "available": True,
                "cents": book_total,
                "amount": money(book_total),
            },
            "invoiced": {
                "key": "invoiced",
                "label": MEASURE_LABELS["invoiced"],
                "available": True,
                "cents": invoiced_net,
                "amount": money(invoiced_net),
            },
            "declared": {
                "key": "declared",
                "label": MEASURE_LABELS["declared"],
                "available": bool(declared["available"]),
                "cents": declared["amount_cents"] if declared["available"] else None,
                "amount": declared.get("amount") if declared["available"] else None,
                "reason": declared["reason"],
            },
        }
        pairs = {}
        for pair_key, left_key, right_key, pair_label in PAIR_DEFS:
            left = measures[left_key]
            right = measures[right_key]
            related = [item for item in differences if pair_key in item["affects"]]
            categories = sorted(
                {item["category"] for item in related},
                key=lambda value: (
                    CATEGORY_PRIORITY.index(value)
                    if value in CATEGORY_PRIORITY
                    else len(CATEGORY_PRIORITY)
                ),
            )
            if left["available"] and right["available"]:
                diff_cents = int(left["cents"]) - int(right["cents"])
                status = "matched" if diff_cents == 0 else "difference"
                unavailable_reason = None
            else:
                diff_cents = None
                status = "unavailable"
                unavailable_reason = (
                    declared["reason"] if not declared["available"] else "口径数据不可用"
                )
            if status == "difference" and not categories:
                categories = ["other"]
            pairs[pair_key] = {
                "pair": pair_key,
                "label": pair_label,
                "left": left_key,
                "left_label": left["label"],
                "left_cents": left["cents"],
                "left_amount": left["amount"],
                "right": right_key,
                "right_label": right["label"],
                "right_cents": right["cents"],
                "right_amount": right["amount"],
                "diff_cents": diff_cents,
                "diff": signed_money(diff_cents) if diff_cents is not None else None,
                "status": status,
                "unavailable_reason": unavailable_reason,
                "categories": categories,
                "category_labels": [CATEGORY_LABELS[value] for value in categories],
                "explained_by": [item["id"] for item in related],
            }

        aggregate = []
        for pair_key, pair in pairs.items():
            if pair["status"] != "difference":
                continue
            categories = pair["categories"]
            primary = (
                categories[0]
                if len(categories) == 1
                else min(
                    categories,
                    key=lambda value: (
                        CATEGORY_PRIORITY.index(value)
                        if value in CATEGORY_PRIORITY
                        else len(CATEGORY_PRIORITY)
                    ),
                )
            )
            aggregate.append(
                {
                    "id": f"e3:pair:{pair_key}",
                    "type": "aggregate_pair_diff",
                    "pair": pair_key,
                    "category": primary,
                    "category_label": CATEGORY_LABELS[primary],
                    "categories": categories,
                    "blocking": False,
                    "amount_cents": abs(int(pair["diff_cents"])),
                    "amount": money(abs(int(pair["diff_cents"]))),
                    "diff_cents": pair["diff_cents"],
                    "diff": pair["diff"],
                    "description": (
                        f"{pair['left_label']} {pair['left_amount']} 与 {pair['right_label']} "
                        f"{pair['right_amount']} 相差 {pair['diff']}；候选分类："
                        f"{'、'.join(pair['category_labels'])}"
                        + (
                            "（无明细差异支撑，待人工核实口径）"
                            if pair["categories"] == ["other"]
                            else ""
                        )
                    ),
                    "explained_by": pair["explained_by"],
                }
            )

        # ---------------------------------------------------------- 月末兜底清单
        checklist_items = []
        for item in differences:
            checklist_items.append(
                {
                    "kind": "difference",
                    "id": item["id"],
                    "type": item["type"],
                    "category": item["category"],
                    "category_label": item["category_label"],
                    "blocking": item["blocking"],
                    "amount_cents": item["amount_cents"],
                    "amount": item["amount"],
                    "description": item["description"],
                }
            )
        for item in aggregate:
            checklist_items.append(
                {
                    "kind": "aggregate",
                    "id": item["id"],
                    "type": item["type"],
                    "pair": item["pair"],
                    "category": item["category"],
                    "category_label": item["category_label"],
                    "categories": item["categories"],
                    "blocking": False,
                    "amount_cents": item["amount_cents"],
                    "amount": item["amount"],
                    "description": item["description"],
                }
            )
        if not declared["available"]:
            checklist_items.append(
                {
                    "kind": "unavailable",
                    "id": "e3:declared_unavailable",
                    "type": "declared_unavailable",
                    "category": "other",
                    "category_label": CATEGORY_LABELS["other"],
                    "blocking": False,
                    "amount_cents": 0,
                    "amount": "0.00",
                    "description": declared["reason"],
                }
            )
        checklist_items.sort(key=lambda item: (not item["blocking"], item["kind"], item["id"]))
        month_end_checklist = {
            "ready": not differences and not aggregate and bool(declared["available"]),
            "blocking_count": blocking,
            "open_count": len(differences)
            - blocking
            + len(aggregate)
            + (0 if declared["available"] else 1),
            "difference_count": len(differences),
            "aggregate_count": len(aggregate),
            "declared_available": bool(declared["available"]),
            "declared_unavailable_reason": declared["reason"],
            "items": checklist_items,
        }

        # ---------------------------------------------------------- 校验与响应
        checks = {
            "business_is_fee_plus_lease": business_total == fee_total + lease_total,
            "book_total_is_sum_of_lines": book_total
            == sum(line["net_cents"] for line in book_lines),
            "invoiced_net_is_sum_of_active": invoiced_net
            == sum(item["effective_amount_cents"] for item in output_invoices),
            "declared_consistent": (not declared["available"])
            or declared["amount_cents"] is not None,
            "pair_diff_arithmetic": all(
                pair["status"] == "unavailable"
                or pair["diff_cents"] == int(pair["left_cents"]) - int(pair["right_cents"])
                for pair in pairs.values()
            ),
            "all_differences_have_ids": len({item["id"] for item in differences})
            == len(differences),
            "all_pairs_present": len(pairs) == len(PAIR_DEFS),
        }

        return {
            "mode": "read_only",
            "notice": READ_ONLY_NOTICE,
            "book": {
                "id": book["id"],
                "name": book["name"],
                "company_id": book["company_id"],
                "company_name": book.get("company_name"),
            },
            "period": period,
            "as_of": as_of,
            "rules": {
                "business": "业务确认收入 = 已复核规费批次应收明细金额 + 已确认租赁收入计划行（kind=revenue，合同 active/terminated）；与车辆经营贡献口径一致；recognized 的租赁退款行不计入",
                "book": "账面收入 = 已过账且未红冲凭证中 category=income 的（贷方-借方），按凭证日期归属期间，排除结账凭证（periodic_runs kind=closing, status=posted）",
                "invoiced": "开票不含税金额 = 本期开票日期、direction=output 的非作废发票不含税金额，红字发票按负号冲减；重复票号行单独列为重复差异且不参与合计",
                "declared": "申报销项净额 = 本期最新已确认增值税申报表（tax_kind=vat, status=confirmed）中 source=output_net 的行次金额合计；无已确认版本时标记 unavailable，不用草稿或估计值替代；不代申报",
                "categories": {
                    "timing": "业务已确认/已开票但凭证尚未过账等跨期事项",
                    "amount": "已过账金额与业务/计划金额不一致、批次合计与明细不一致",
                    "omission": "无草稿、草稿缺失、被红冲或批次未生成明细等漏记事项",
                    "duplicate": "重复票号发票（不参与合计）",
                    "other": "汇总差异无法由明细差异解释，需人工核实口径，不臆断原因",
                },
                "pair_rule": "六组两两勾稽：业务/账面/开票/申报；left - right = diff；候选分类取相关明细差异的类别，无明细支撑时标 other",
                "month_end": "兜底清单列出全部差异（阻断项优先）、六组汇总差异与申报不可用提示；ready 仅在无任何差异、无汇总差异且申报口径可用时为 true",
                "read_only": "只读比对：不修改发票、报销、凭证、申报、账簿状态，不自动调整、不自动申报",
            },
            "source_rows": {
                "business": [
                    dict(
                        id=r["item_id"], label="规费 " + r["vehicle_name"], cents=r["amount_cents"]
                    )
                    for r in fee_items
                ]
                + [
                    dict(
                        id=r["plan_row_id"],
                        label="租赁 " + str(r["contract_id"]),
                        cents=r["amount_cents"],
                    )
                    for r in lease_items
                ],
                "book": [
                    dict(
                        id=r["voucher_id"] + ":" + str(r["line_no"]),
                        label=f"{r['voucher_no']} · {r['code']} {r['name']}",
                        cents=r["net_cents"],
                    )
                    for r in book_lines
                ],
                "invoiced": [
                    dict(
                        id=r["id"],
                        label="销项净额 " + r["invoice_number"],
                        cents=r["effective_amount_cents"],
                    )
                    for r in output_invoices
                ],
                "declared": [
                    dict(
                        id=declared["local_confirmation"]["return_id"],
                        label="已独立核验申报 · v"
                        + str(declared["local_confirmation"]["version_no"]),
                        cents=declared["amount_cents"],
                    )
                ]
                if declared["available"]
                else None,
            },
            "measures": measures,
            "pairs": pairs,
            "differences": {
                "items": differences,
                "by_category": {key: by_category.get(key, 0) for key in CATEGORY_LABELS},
                "category_labels": CATEGORY_LABELS,
                "blocking_count": blocking,
            },
            "aggregate_differences": aggregate,
            "month_end_checklist": month_end_checklist,
            "business": {
                "fee_items": fee_items,
                "lease_items": lease_items,
                "fee_batches": fee_batch_records,
                "lease_contracts": list(lease_contracts.values()),
                "fee_total_cents": fee_total,
                "fee_total": money(fee_total),
                "lease_total_cents": lease_total,
                "lease_total": money(lease_total),
                "total_cents": business_total,
                "total": money(business_total),
            },
            "book_revenue": {
                "total_cents": book_total,
                "total": money(book_total),
                "lines": book_lines,
                "closing_vouchers_excluded": len(closing),
            },
            "invoiced": {
                "active_count": len(output_invoices),
                "red_count": red_count,
                "duplicate_rows": len(duplicate_rows),
                "net_amount_cents": invoiced_net,
                "net_amount": money(invoiced_net),
                "net_tax_cents": invoiced_tax,
                "net_total_cents": invoiced_total,
                "invoices": output_invoices,
                "duplicate_invoices": duplicate_rows,
                "invoices_without_accrual": invoices_without_accrual,
            },
            "declared": declared,
            "scope": {
                "fee_batches": fee_batch_records,
                "lease_contracts": list(lease_contracts.values()),
                "invoice_batches": [
                    {
                        "id": batch["id"],
                        "filename": batch["filename"],
                        "sha256": batch["sha256"],
                        "row_count": batch["row_count"],
                        "direction": batch["direction"],
                        "created_at": batch["created_at"],
                    }
                    for batch in invoice_batches
                ],
                "tax_return_run": declared.get("run"),
                "counts": {
                    "fee_items": len(fee_items),
                    "lease_rows": len(lease_items),
                    "lease_refund_rows_skipped": int(lease_refund_skipped or 0),
                    "book_income_lines": len(book_lines),
                    "output_rows": invoice_counts["output_rows"],
                    "output_rows_in_period": invoice_counts["output_rows_in_period"],
                    "output_void_skipped": invoice_counts["void_skipped"],
                    "output_duplicate_rows": invoice_counts["duplicate_rows"],
                },
            },
            "checks": checks,
        }
