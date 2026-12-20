"""Read-only close cockpit: real progress from current grants and recorded facts.

Nothing here approves, posts, withdraws or writes. Every number is derived on
read from the same tables the underlying workbenches use; the cockpit never
substitutes an inferred amount, tax figure or completion claim.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from ..accounting.domain import AccountingError
from ..accounting.service import now

PERIOD_PATTERN = re.compile(r"20[0-9]{2}-(?:0[1-9]|1[0-2])")

STATUS_LABELS = {
    "not_started": "未开始",
    "in_progress": "进行中",
    "blocked": "有异常",
    "complete": "已完成",
}

FILTER_STATUSES = {"all", "not_started", "in_progress", "blocked", "complete"}

DOCUMENT_NODES = (
    ("income", "收入确认", "income_confirmation"),
    ("receipt", "收款核销", "receipt_settlement"),
    ("arrears", "欠费结算", "arrears_settlement"),
    ("payment", "付款台账", "payment_ledger"),
    ("accrual", "计提摊销", "accrual_amortization"),
)


class CloseCockpitService:
    def __init__(self, db, accounting, cases):
        self.db, self.accounting, self.cases = db, accounting, cases
        self.access = accounting.access

    @staticmethod
    def _today():
        return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()

    def cockpit(self, actor, period, company_id=None, status="all"):
        if not isinstance(period, str) or not PERIOD_PATTERN.fullmatch(period):
            raise AccountingError("请选择有效的 YYYY-MM 月份")
        if company_id is not None and (not isinstance(company_id, str) or len(company_id) > 200):
            raise AccountingError("企业标识无效")
        if status not in FILTER_STATUSES:
            raise AccountingError("请选择有效的结账进度状态")
        today = self._today()
        with self.db.transaction(actor=actor) as conn:
            role = self.access.firm_role(conn, actor)
            scope, values = self.accounting._summary_scope(actor)
            if role not in {"owner", "admin"}:
                scope += (
                    " AND a.role IS NOT NULL AND (?=1 OR cm.role IN ('owner','admin','finance'))"
                )
                values.append(1 if role else 0)
            scope += " AND b.period=?"
            values.append(period)
            base_values = list(values)
            companies = [
                {"company_id": row["company_id"], "company_name": row["company_name"]}
                for row in conn.execute(
                    f"SELECT DISTINCT company_id,company_name FROM ({scope}) v "
                    "ORDER BY company_name,company_id",
                    base_values,
                )
            ]
            if company_id:
                scope += " AND b.company_id=?"
                values.append(company_id)
            books = [
                dict(row)
                for row in conn.execute(
                    f"SELECT * FROM ({scope}) v ORDER BY company_name,COALESCE(name,''),id",
                    values,
                )
            ]
            case_scope, case_params = self.cases._scope_sql(actor)
            items = [
                self._book(conn, actor, book, period, today, case_scope, case_params)
                for book in books
            ]
            if status != "all":
                items = [item for item in items if item["status"] == status]
            summary = self._summary(items)
            return {
                "period": period,
                "today": today,
                "status": status,
                "company_id": company_id or None,
                "companies": companies,
                "items": items,
                "summary": summary,
                "updated_at": now(),
                "notes": [
                    "只读汇总：仅按当前账号可见账套与真实记录计算，不代审批、不代过账、不推断金额或税额。",
                    "节点状态只反映单据、凭证、归档、报表、税务底稿与申报登记的实际记录；金额与明细请进入对应工作台核对。",
                    "有异常包含节点异常、逾期事项/必交资料与未解决异常池事项；异常记录只统计与本月单据关联的登记条数。",
                    "税务登记以当前有效的申报/缴款记录为准；未登记不代表无需申报。",
                ],
            }

    def _book(self, conn, actor, book, period, today, case_scope, case_params):
        book_id = book["id"]
        nodes = []
        for key, label, document_type in DOCUMENT_NODES:
            nodes.append(self._document_node(conn, book, period, key, label, document_type))
        nodes.append(self._voucher_node(conn, book, period))
        nodes.append(self._archive_node(conn, book, period))
        nodes.append(self._report_node(conn, book, period))
        nodes.append(self._tax_node(conn, book, period))

        overdue_cases = conn.execute(
            f"""SELECT COUNT(*) FROM {self.cases._task_table()} t
                LEFT JOIN business_mappings bm ON bm.event_id=t.event_id
                WHERE t.firm_id=? AND t.state<>'closed' AND t.due_on<?
                AND COALESCE(t.book_id,bm.book_id)=? AND {case_scope}""",
            [actor.firm_id, today, book_id, *case_params],
        ).fetchone()[0]
        overdue_materials = conn.execute(
            """SELECT COUNT(*) FROM material_requests r
                LEFT JOIN material_request_actions a ON a.request_id=r.id AND a.version=(
                    SELECT MAX(q.version) FROM material_request_actions q WHERE q.request_id=r.id)
                WHERE r.book_id=? AND r.period=? AND r.due_on<?
                AND COALESCE(a.state,'pending') IN ('pending','returned')""",
            (book_id, period, today),
        ).fetchone()[0]
        from ..exception_pool.service import ExceptionPoolService

        open_items = conn.execute(
            """SELECT firm_id,company_id,book_id,dedup_key FROM exception_pool_items
                WHERE book_id=? AND status IN ('open','acknowledged','in_progress')""",
            (book_id,),
        )
        open_pool = sum(
            1 for _ in ExceptionPoolService(self.db).visible_rows(conn, actor, open_items)
        )
        document_exceptions = conn.execute(
            """SELECT COUNT(*) FROM document_exception_records r
                JOIN accounting_documents d ON d.id=r.document_id AND d.book_id=r.book_id
                WHERE r.book_id=? AND d.period=?""",
            (book_id, period),
        ).fetchone()[0]
        overdue = {
            "cases": int(overdue_cases),
            "materials": int(overdue_materials),
            "total": int(overdue_cases) + int(overdue_materials),
        }
        exceptions = {
            "open_pool": int(open_pool),
            "document_records": int(document_exceptions),
        }
        node_statuses = {node["status"] for node in nodes}
        if "blocked" in node_statuses or overdue["total"] > 0 or open_pool > 0:
            overall = "blocked"
        elif all(node["status"] == "complete" for node in nodes):
            overall = "complete"
        elif all(node["status"] == "not_started" for node in nodes):
            overall = "not_started"
        else:
            overall = "in_progress"
        return {
            "book_id": book_id,
            "book_name": book["name"],
            "company_id": book["company_id"],
            "company_name": book["company_name"],
            "period": period,
            "period_status": book["period_status"],
            "status": overall,
            "status_label": STATUS_LABELS[overall],
            "nodes": nodes,
            "overdue": overdue,
            "exceptions": exceptions,
        }

    @staticmethod
    def _summary(items):
        counts = {key: 0 for key in STATUS_LABELS}
        for item in items:
            counts[item["status"]] += 1
        return {
            "books": len(items),
            "complete": counts["complete"],
            "in_progress": counts["in_progress"],
            "not_started": counts["not_started"],
            "blocked": counts["blocked"],
            "overdue": sum(item["overdue"]["total"] for item in items),
            "exceptions": sum(item["exceptions"]["open_pool"] for item in items),
            "document_exceptions": sum(item["exceptions"]["document_records"] for item in items),
        }

    @staticmethod
    def _node(key, label, status, counts, destination):
        return {
            "key": key,
            "label": label,
            "status": status,
            "status_label": STATUS_LABELS[status],
            "counts": counts,
            "destination": destination,
        }

    def _document_node(self, conn, book, period, key, label, document_type):
        rows = conn.execute(
            """SELECT status,COUNT(*) AS count FROM accounting_documents
                WHERE book_id=? AND period=? AND document_type=?
                GROUP BY status""",
            (book["id"], period, document_type),
        ).fetchall()
        counts = {status: 0 for status in DOCUMENT_NODE_STATUSES}
        for row in rows:
            if row["status"] in counts:
                counts[row["status"]] = int(row["count"])
        total = sum(counts.values())
        if counts["rejected"] > 0:
            status = "blocked"
        elif total == 0 or all(counts[value] == 0 for value in counts if value != "cancelled"):
            status = "not_started"
        elif counts["draft"] + counts["submitted"] > 0:
            status = "in_progress"
        else:
            status = "complete"
        return self._node(
            key,
            label,
            status,
            {"total": total, **counts},
            {
                "view": "documents",
                "companyId": book["company_id"],
                "bookId": book["id"],
                "period": period,
                "documentType": document_type,
            },
        )

    def _voucher_node(self, conn, book, period):
        document_counts = {
            row["status"]: int(row["count"])
            for row in conn.execute(
                """SELECT status,COUNT(*) AS count FROM accounting_documents
                    WHERE book_id=? AND period=? GROUP BY status""",
                (book["id"], period),
            )
        }
        expected_generation = document_counts.get("approved", 0) + document_counts.get(
            "reversed", 0
        )
        expected_reversal = document_counts.get("reversed", 0)
        link_rows = conn.execute(
            """SELECT l.kind,
                    COUNT(*) AS total,
                    SUM(CASE WHEN l.voucher_id IS NOT NULL THEN 1 ELSE 0 END) AS posted,
                    SUM(CASE WHEN l.voucher_id IS NULL AND r.status='pending'
                        AND NOT EXISTS(SELECT 1 FROM manual_review_withdrawals w
                            WHERE w.request_id=l.review_request_id AND w.book_id=l.book_id)
                        THEN 1 ELSE 0 END) AS pending
                FROM accounting_document_vouchers l
                JOIN accounting_documents d ON d.id=l.document_id AND d.book_id=l.book_id
                JOIN manual_review_requests r ON r.id=l.review_request_id AND r.book_id=l.book_id
                WHERE l.book_id=? AND d.period=?
                GROUP BY l.kind""",
            (book["id"], period),
        ).fetchall()
        kinds = {
            row["kind"]: {
                "total": int(row["total"]),
                "posted": int(row["posted"] or 0),
                "pending": int(row["pending"] or 0),
            }
            for row in link_rows
        }
        generation = kinds.get("generation", {"total": 0, "posted": 0, "pending": 0})
        reversal = kinds.get("reversal", {"total": 0, "posted": 0, "pending": 0})
        pending = generation["pending"] + reversal["pending"]
        counts = {
            "expected_generation": expected_generation,
            "posted_generation": generation["posted"],
            "expected_reversal": expected_reversal,
            "posted_reversal": reversal["posted"],
            "pending": pending,
            "links": generation["total"] + reversal["total"],
        }
        if (
            expected_generation == 0
            and expected_reversal == 0
            and counts["links"] == 0
            and pending == 0
        ):
            status = "not_started"
        elif (
            pending == 0
            and generation["posted"] >= expected_generation
            and reversal["posted"] >= expected_reversal
        ):
            status = "complete"
        else:
            status = "in_progress"
        return self._node(
            "voucher",
            "凭证入账",
            status,
            counts,
            {
                "view": "accounting",
                "companyId": book["company_id"],
                "bookId": book["id"],
                "period": period,
            },
        )

    def _archive_node(self, conn, book, period):
        row = conn.execute(
            """SELECT COUNT(*) AS packages,MAX(version) AS latest_version
                FROM monthly_delivery_packages WHERE book_id=? AND period=?""",
            (book["id"], period),
        ).fetchone()
        packages = int(row["packages"])
        latest_version = row["latest_version"]
        acknowledged = False
        if latest_version is not None:
            acknowledged = (
                conn.execute(
                    """SELECT 1 FROM monthly_delivery_packages p
                        JOIN monthly_delivery_acknowledgements a ON a.package_id=p.id
                        WHERE p.book_id=? AND p.period=? AND p.version=?""",
                    (book["id"], period, latest_version),
                ).fetchone()
                is not None
            )
        if packages == 0:
            status = "not_started"
        elif acknowledged:
            status = "complete"
        else:
            status = "in_progress"
        return self._node(
            "archive",
            "归档签收",
            status,
            {
                "packages": packages,
                "latest_version": latest_version,
                "acknowledged": acknowledged,
            },
            {
                "view": "delivery",
                "companyId": book["company_id"],
                "bookId": book["id"],
                "period": period,
            },
        )

    def _report_node(self, conn, book, period):
        counts = {status: 0 for status in REPORT_STATUSES}
        for row in conn.execute(
            """SELECT status,COUNT(*) AS count FROM report_runs
                WHERE book_id=? AND period=? GROUP BY status""",
            (book["id"], period),
        ):
            if row["status"] in counts:
                counts[row["status"]] = int(row["count"])
        total = sum(counts.values())
        active = counts["draft"] + counts["validated"] + counts["reviewed"]
        if counts["published"] > 0 and active == 0:
            status = "complete"
        elif total == 0:
            status = "not_started"
        else:
            status = "in_progress"
        return self._node(
            "report",
            "报表发布",
            status,
            {"total": total, **counts},
            {
                "view": "delivery",
                "companyId": book["company_id"],
                "bookId": book["id"],
                "period": period,
            },
        )

    def _tax_node(self, conn, book, period):
        from ..tax_workbench.facts import project as tax_facts_project

        workpaper = conn.execute(
            """SELECT version,status FROM tax_workpapers
                WHERE book_id=? AND period=? ORDER BY version DESC LIMIT 1""",
            (book["id"], period),
        ).fetchone()
        facts = tax_facts_project(conn, book, period)["kinds"]

        def _state(kind):
            item = facts[kind]
            if item["paid_state"] in ("paid_verified", "not_required"):
                return "paid"
            if item["external_verified"]:
                return "filed"
            return "not_filed"

        vat = _state("vat")
        surtax = _state("surtax")
        workpaper_status = workpaper["status"] if workpaper else None
        if (
            workpaper_status == "reviewed"
            and facts["vat"]["external_verified"]
            and facts["surtax"]["external_verified"]
            and vat == "paid"
            and surtax == "paid"
        ):
            status = "complete"
        elif (
            workpaper is None
            and not facts["vat"]["local_confirmed"]
            and not facts["surtax"]["local_confirmed"]
        ):
            status = "not_started"
        else:
            status = "in_progress"
        return self._node(
            "tax",
            "税务底稿与申报",
            status,
            {
                "workpaper_status": workpaper_status,
                "workpaper_version": workpaper["version"] if workpaper else None,
                "vat": vat,
                "surtax": surtax,
                "vat_external_verified": facts["vat"]["external_verified"],
                "surtax_external_verified": facts["surtax"]["external_verified"],
                "vat_paid_state": facts["vat"]["paid_state"],
                "surtax_paid_state": facts["surtax"]["paid_state"],
            },
            {
                "view": "delivery",
                "companyId": book["company_id"],
                "bookId": book["id"],
                "period": period,
                "section": "tax",
            },
        )

    @staticmethod
    def _filing_state(statuses):
        if "paid" in statuses:
            return "paid"
        if "filed" in statuses:
            return "filed"
        return "not_filed"


DOCUMENT_NODE_STATUSES = (
    "draft",
    "submitted",
    "approved",
    "rejected",
    "cancelled",
    "reversed",
)
REPORT_STATUSES = (
    "draft",
    "validated",
    "reviewed",
    "published",
    "expired",
    "superseded",
)
