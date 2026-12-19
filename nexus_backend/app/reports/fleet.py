"""Read-only fleet contribution and driver receivable views.

Revenue is limited to reviewed fee and recognized lease plans. Costs are limited
to reviewed repair/insurance/OA batches. Shared costs without a vehicle stay in
``unallocated_cost_cents`` and are never silently spread over vehicles.
"""

from __future__ import annotations

import calendar
import hashlib
import json
from datetime import date
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from ..accounting.domain import AccountingError
from ..accounting.service import AccountingService


def _money(cents):
    return f"{Decimal(int(cents)) / 100:.2f}"


def _age_days(value, today):
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return max(0, (today - moment.astimezone(timezone.utc)).days)
    except (TypeError, ValueError):
        return None


def _source(group, evidence, offset=0):
    group["source_count"] = group.get("source_count", 0) + 1
    if offset < group["source_count"] <= offset + 100:
        group.setdefault("evidence", []).append(evidence)


def _contract_rows(conn, book, period, fees, costs, vehicles, drivers, trace, offset=0):
    """Group only proven service-day relationships. Never distribute a shared or undated cost."""
    try:
        first = date.fromisoformat(period + "-01")
    except ValueError as e:
        raise AccountingError("无效期间", 422) from e
    assignments = defaultdict(list)
    for row in conn.execute(
        "SELECT vehicle_id,driver_id,contract_external_id,valid_from,valid_to FROM transport_assignments WHERE firm_id=? AND company_id=? AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?)",
        (
            book["firm_id"],
            book["company_id"],
            str(first.replace(day=calendar.monthrange(first.year, first.month)[1])),
            period + "-01",
        ),
    ).fetchall():
        assignments[row["vehicle_id"]].append(row)
    contracts = {}

    def match(vehicle, driver, day):
        try:
            day = date.fromisoformat(str(day)).isoformat()
        except ValueError:
            return None
        if day[:7] != period:
            return None
        active = {
            (a["driver_id"], a["contract_external_id"])
            for a in assignments[vehicle]
            if (driver is None or driver == a["driver_id"])
            and str(a["valid_from"]) <= day
            and (not a["valid_to"] or str(a["valid_to"]) >= day)
        }
        if len(active) != 1:
            return None
        d, contract = active.pop()
        if not contract or d not in drivers or vehicle not in vehicles:
            return None
        return contracts.setdefault(
            (contract, vehicle, d),
            dict(
                contract=contract,
                vehicle=vehicles[vehicle]["external_id"],
                driver=drivers[d]["external_id"],
                evidence=[],
                fee_cents=0,
                cost_cents=0,
                outstanding_cents=0,
            ),
        )

    dates = {}
    for src in conn.execute(
        "SELECT DISTINCT s.id,s.rows_json FROM tax_source_files s JOIN tax_fee_batch_rows r ON r.source_file_id=s.id JOIN tax_fee_batches b ON b.id=r.batch_id WHERE b.book_id=? AND s.book_id=? AND b.period=? AND b.status='reviewed' AND s.status='active'",
        (book["id"], book["id"], period),
    ).fetchall():
        dates[src["id"]] = {
            r["row_number"]: r.get("date")
            for r in json.loads(src["rows_json"])
            if r.get("row_number") is not None
        }
    open_amounts = {
        r["batch_row_id"]: int(r["balance"])
        for r in conn.execute(
            "SELECT i.batch_row_id,i.amount_cents-COALESCE((SELECT SUM(a.amount_cents) FROM fee_receivable_allocations a WHERE a.receivable_id=i.id AND a.reversed_at IS NULL),0)+COALESCE((SELECT SUM(r.amount_cents) FROM fee_receivable_refunds r WHERE r.receivable_id=i.id),0) AS balance FROM fee_receivable_items i WHERE i.book_id=? AND i.period=?",
            (book["id"], period),
        ).fetchall()
    }
    missing_fee = missing_cost = 0
    for r in fees:
        day = dates.get(r["source_file_id"], {}).get(r["source_row_number"])
        target = match(r["vehicle_id"], r["driver_id"], day)
        if trace:
            evidence = trace(
                "fee",
                r,
                r["source_file_id"],
                r["net_cents"],
                row_no=r["source_row_number"],
                contract=target["contract"] if target else None,
                vehicle_id=r["vehicle_id"],
                driver_id=r["driver_id"],
                day=day,
                outstanding=open_amounts.get(r["id"]),
            )
            if r["vehicle_id"] in vehicles:
                _source(vehicles[r["vehicle_id"]], evidence, offset)
            if target:
                _source(target, evidence, offset)
        if not target:
            missing_fee += r["net_cents"]
            continue
        target["fee_cents"] += r["net_cents"]
        if target["outstanding_cents"] is not None and r["net_cents"]:
            if r["id"] in open_amounts:
                target["outstanding_cents"] += open_amounts[r["id"]]
            else:
                target["outstanding_cents"] = None
    ids = {v["external_id"]: v["id"] for v in vehicles.values()}
    for r in costs:
        payload = json.loads(r["payload_json"])
        vehicle = ids.get(payload.get("vehicle_external_id"))
        target = match(vehicle, None, str(payload.get("date") or ""))
        if trace:
            evidence = trace(
                r["kind"],
                r,
                r["source_id"],
                r["amount_cents"],
                day=payload.get("date"),
                contract=target["contract"] if target else None,
                vehicle_id=vehicle,
                original_ref=r["original_ref"],
            )
            if vehicle:
                _source(vehicles[vehicle], evidence, offset)
            if target:
                _source(target, evidence, offset)
        if not target:
            missing_cost += r["amount_cents"]
        else:
            target["cost_cents"] += r["amount_cents"]
    return dict(
        contracts=[contracts[k] for k in sorted(contracts)],
        contract_unassigned_cost_cents=missing_cost,
        contract_unassigned_fee_cents=missing_fee,
    )


class FleetMetricsService:
    def __init__(self, db):
        self.db = db
        self.accounting = AccountingService(db)

    def _book(self, conn, actor, book_id):
        book = self.accounting.access.book(conn, actor, book_id, "read")
        return book

    def overview(self, actor, book_id, period, *, evidence_offset=0, evidence_version=None):
        if len(period) != 7 or period[4] != "-":
            raise AccountingError("期间格式应为 YYYY-MM", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self._book(conn, actor, book_id)
            if book["period"] != period:
                raise AccountingError("账套与查询期间不一致", 409)
            detailed = book["permissions"]["edit"] or book["permissions"]["review"]
            if (
                evidence_offset < 0
                or evidence_offset % 100
                or (evidence_offset and not evidence_version)
            ):
                raise AccountingError("请从第一页查看来源", 422)
            if (evidence_offset or evidence_version) and not detailed:
                raise AccountingError("无权查看来源明细", 403)
            version = hashlib.sha256(json.dumps([actor.firm_id, book_id, period]).encode())
            posted = (
                {
                    r["source_id"]: dict(
                        id=r["id"],
                        word=r["voucher_type"],
                        number=r["voucher_no"],
                        status=r["status"],
                    )
                    for r in conn.execute(
                        "SELECT id,source_id,voucher_type,voucher_no,status FROM vouchers WHERE firm_id=? AND company_id=? AND book_id=? AND period=? AND source_kind='draft'",
                        (book["firm_id"], book["company_id"], book_id, period),
                    ).fetchall()
                }
                if detailed
                else {}
            )

            def trace(kind, r, source_id, amount, **fields):
                entry = dict(
                    kind=kind,
                    source_id=source_id,
                    amount_cents=amount,
                    draft_id=r["draft_id"],
                    voucher=posted.get(r["draft_id"]),
                    **fields,
                )

                version.update(json.dumps(entry, sort_keys=True).encode())
                return entry

            vehicles = {
                row["id"]: {
                    "id": row["id"],
                    "external_id": row["external_id"],
                    "name": row["display_name"],
                    "active": bool(row["active"]),
                    "revenue_cents": 0,
                    "assigned_cost_cents": 0,
                    "cost_kind_cents": {"repair": 0, "insurance": 0, "oa": 0},
                    "evidence": [],
                    "fee_batch_ids": set(),
                    "lease_contract_ids": set(),
                    "cost_batch_ids": set(),
                    "cost_source_ids": set(),
                }
                for row in conn.execute(
                    "SELECT s.id,s.external_id,s.display_name,s.active FROM transport_subjects s "
                    "JOIN books b ON b.id=? AND b.company_id=s.company_id AND b.firm_id=s.firm_id "
                    "WHERE s.kind='vehicle' ORDER BY s.display_name,s.id",
                    (book_id,),
                )
            }
            by_external = {v["external_id"]: v for v in vehicles.values()}
            fee_rows = conn.execute(
                "SELECT b.draft_id,r.id,r.source_file_id,r.source_row_number,r.driver_id,r.vehicle_id,r.net_cents,b.id AS batch_id "
                "FROM tax_fee_batch_rows r JOIN tax_fee_batches b ON b.id=r.batch_id "
                "WHERE b.book_id=? AND b.period=? AND b.status='reviewed' AND r.status='adopted' ORDER BY b.id,r.id",
                (book_id, period),
            ).fetchall()
            for row in fee_rows:
                vehicle = vehicles.get(row["vehicle_id"])
                if vehicle:
                    vehicle["revenue_cents"] += int(row["net_cents"])
                    vehicle["fee_batch_ids"].add(row["batch_id"])
            lease_rows = conn.execute(
                "SELECT p.draft_id,p.amount_cents,c.id AS contract_id,c.vehicle_external_id "
                "FROM lease_plan_rows p JOIN lease_contracts c ON c.id=p.contract_id "
                "WHERE c.book_id=? AND p.period=? AND p.status='recognized' "
                "AND p.kind='revenue' AND c.status IN ('active','terminated') ORDER BY c.id,p.id",
                (book_id, period),
            ).fetchall()
            for row in lease_rows:
                vehicle = by_external.get(row["vehicle_external_id"])
                if vehicle:
                    vehicle["revenue_cents"] += int(row["amount_cents"])
                    vehicle["lease_contract_ids"].add(row["contract_id"])
                    if detailed:
                        _source(
                            vehicle,
                            trace(
                                "lease",
                                row,
                                row["contract_id"],
                                row["amount_cents"],
                                vehicle_id=vehicle["id"],
                            ),
                            evidence_offset,
                        )
            unallocated = 0
            cost_rows = conn.execute(
                "SELECT b.draft_id,r.amount_cents,b.id AS batch_id,b.kind,s.id AS source_id,s.payload_json,s.original_ref "
                "FROM tax_cost_batch_rows r "
                "JOIN tax_cost_batches b ON b.id=r.batch_id "
                "JOIN tax_cost_sources s ON s.id=r.source_id "
                "WHERE b.book_id=? AND b.period=? AND b.status='reviewed' AND r.status='adopted' ORDER BY b.id,s.id",
                (book_id, period),
            ).fetchall()
            for row in cost_rows:
                payload = {}
                try:
                    payload = json.loads(row["payload_json"] or "{}")
                except (TypeError, ValueError):
                    payload = {}
                external_id = str(payload.get("vehicle_external_id") or "").strip()
                vehicle = by_external.get(external_id)
                if vehicle:
                    vehicle["assigned_cost_cents"] += int(row["amount_cents"])
                    if row["kind"] in vehicle["cost_kind_cents"]:
                        vehicle["cost_kind_cents"][row["kind"]] += int(row["amount_cents"])
                    vehicle["cost_batch_ids"].add(row["batch_id"])
                    vehicle["cost_source_ids"].add(row["source_id"])
                else:
                    unallocated += int(row["amount_cents"])
            if not vehicles and (fee_rows or lease_rows or cost_rows):
                raise AccountingError("没有车辆主数据，不能归属到车辆", 409)
            total_revenue = sum(v["revenue_cents"] for v in vehicles.values())
            total_cost = sum(v["assigned_cost_cents"] for v in vehicles.values())
            total_fee = sum(int(row["net_cents"]) for row in fee_rows)
            total_lease = sum(int(row["amount_cents"]) for row in lease_rows)
            if total_revenue != total_fee + total_lease:
                raise AccountingError("车辆收入合计与来源合计不一致", 500)
            lines = []
            for vehicle in sorted(vehicles.values(), key=lambda v: (v["name"], v["id"])):
                lines.append(
                    {
                        **{
                            key: value for key, value in vehicle.items() if key != "cost_kind_cents"
                        },
                        "fee_batch_ids": sorted(vehicle["fee_batch_ids"]),
                        "lease_contract_ids": sorted(vehicle["lease_contract_ids"]),
                        "cost_batch_ids": sorted(vehicle["cost_batch_ids"]),
                        "cost_source_ids": sorted(vehicle["cost_source_ids"]),
                        "revenue": _money(vehicle["revenue_cents"]),
                        "assigned_cost": _money(vehicle["assigned_cost_cents"]),
                        "repair_cost_cents": vehicle["cost_kind_cents"]["repair"],
                        "insurance_cost_cents": vehicle["cost_kind_cents"]["insurance"],
                        "oa_cost_cents": vehicle["cost_kind_cents"]["oa"],
                        "contribution_cents": vehicle["revenue_cents"]
                        - vehicle["assigned_cost_cents"],
                        "contribution": _money(
                            vehicle["revenue_cents"] - vehicle["assigned_cost_cents"]
                        ),
                    }
                )
            today = datetime.now(timezone.utc)
            aging = defaultdict(
                lambda: {"zero_30": 0, "days_31_60": 0, "days_61_90": 0, "over_90": 0}
            )
            driver_rows = conn.execute(
                "SELECT s.id AS driver_id,s.external_id,s.display_name,"
                "i.id AS item_id,i.counterparty_id,i.amount_cents,i.created_at "
                "FROM settlement_items i JOIN transport_subjects s "
                "ON s.company_id=i.company_id AND s.firm_id=i.firm_id AND s.external_id=i.counterparty_id AND s.kind='driver' "
                "WHERE i.book_id=? AND i.direction='income' AND i.clearing_account='1122'",
                (book_id,),
            ).fetchall()
            drivers = {}
            for subject in conn.execute(
                "SELECT s.id,s.external_id,s.display_name FROM transport_subjects s "
                "JOIN books b ON b.id=? AND b.company_id=s.company_id AND b.firm_id=s.firm_id "
                "WHERE s.kind='driver' ORDER BY s.display_name,s.id",
                (book_id,),
            ):
                drivers[subject["id"]] = {
                    "id": subject["id"],
                    "external_id": subject["external_id"],
                    "name": subject["display_name"],
                    "billed_cents": 0,
                    "outstanding_cents": None,
                    "collection_progress": None,
                    "aging_known": False,
                    "aging": None,
                    "fee_batch_ids": [],
                }
            fee_batch_ids = defaultdict(set)
            for row in fee_rows:
                driver = drivers.get(row["driver_id"])
                if driver:
                    driver["billed_cents"] += int(row["net_cents"])
                    fee_batch_ids[row["driver_id"]].add(row["batch_id"])

            for row in driver_rows:
                item_id = row["item_id"]
                used = conn.execute(
                    "SELECT COALESCE(SUM(a.amount_cents),0) AS used FROM settlement_allocations a "
                    "WHERE a.item_id=? AND NOT EXISTS(SELECT 1 FROM settlement_reversals r WHERE r.allocation_id=a.id)",
                    (item_id,),
                ).fetchone()["used"]
                outstanding = int(row["amount_cents"]) - int(used)
                if outstanding <= 0:
                    continue
                driver_id = row["driver_id"]
                driver = drivers.get(driver_id)
                if not driver:
                    continue
                driver["outstanding_cents"] = int(driver["outstanding_cents"] or 0) + outstanding
                driver["aging_known"] = True
                days = _age_days(row["created_at"], today)
                bucket = (
                    "over_90"
                    if days is None or days > 90
                    else "days_61_90"
                    if days > 60
                    else "days_31_60"
                    if days > 30
                    else "zero_30"
                )
                aging[driver_id][bucket] += outstanding
            for driver_id, driver in drivers.items():
                driver["fee_batch_ids"] = sorted(fee_batch_ids[driver_id]) if detailed else []
                if not driver["aging_known"]:
                    continue
                driver["aging"] = dict(aging[driver_id])
                if driver["billed_cents"] > 0:
                    driver["collection_progress"] = round(
                        (driver["billed_cents"] - int(driver["outstanding_cents"]))
                        / driver["billed_cents"],
                        4,
                    )
            total_driver_billed = sum(d["billed_cents"] for d in drivers.values())
            total_outstanding = sum(int(d["outstanding_cents"] or 0) for d in drivers.values())
            contracts = _contract_rows(
                conn,
                book,
                period,
                fee_rows,
                cost_rows,
                vehicles,
                drivers,
                trace if detailed else None,
                evidence_offset,
            )
            for line in lines:
                line["source_count"] = vehicles[line["id"]].get("source_count", 0)
                if not detailed:
                    for key in (
                        "fee_batch_ids",
                        "lease_contract_ids",
                        "cost_batch_ids",
                        "cost_source_ids",
                    ):
                        line[key] = []
            # Bind continuation to the grouping as well as all underlying entries.
            for group in [*lines, *contracts["contracts"]]:
                version.update(
                    json.dumps(
                        {k: v for k, v in group.items() if k != "evidence"}, sort_keys=True
                    ).encode()
                )
            if evidence_version and version.hexdigest() != evidence_version:
                raise AccountingError("来源已变化，请刷新后从第一页核对", 409)
            return {
                "can_trace": bool(detailed),
                "evidence_offset": evidence_offset,
                "evidence_version": version.hexdigest() if detailed else None,
                "book_id": book_id,
                "period": period,
                **contracts,
                "vehicles": lines,
                "drivers": sorted(drivers.values(), key=lambda d: (d["name"], d["id"])),
                "totals": {
                    "revenue_cents": total_revenue,
                    "assigned_cost_cents": total_cost,
                    "contribution_cents": total_revenue - total_cost,
                    "unallocated_cost_cents": unallocated,
                    "net_profit_cents": None,
                    "net_profit_known": False,
                    "net_profit_reason": "共用费用未分配，不能把车辆贡献称为净利润",
                    "driver_billed_cents": total_driver_billed,
                    "driver_outstanding_cents": total_outstanding,
                },
                "checks": {
                    "revenue_matches_sources": total_revenue == total_fee + total_lease,
                    "assigned_cost_not_negative": total_cost >= 0,
                    "unallocated_cost_cents": unallocated,
                    "aging_known_driver_count": sum(
                        1 for d in drivers.values() if d["aging_known"]
                    ),
                },
            }
