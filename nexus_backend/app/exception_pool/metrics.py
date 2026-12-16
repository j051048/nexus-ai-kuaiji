"""B9 automation metrics: straight-through rate, exception rate, manual minutes,
pending backlog and SLA overdue.

All window metrics are recomputed from the authoritative business event tables
(``accounting_document_events``, ``accounting_document_vouchers``,
``manual_review_withdrawals``, ``document_exception_records`` and the exception
pool tables).  The ``automation_metric_events`` stream is append-only
observability instrumentation; it is never the source of a reported value and
its absence cannot change business facts.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from ..accounting.domain import Actor
from ..accounting.domain import AccountingError
from ..accounting.service import now
from .models import SHANGHAI, parse_timestamp

logger = logging.getLogger(__name__)

METRIC_DEFINITIONS = [
    {
        "code": "straight_through_rate",
        "name": "直通率",
        "numerator": "统计窗口内提交且未经驳回、未登记异常、未撤回凭证申请，且生成凭证已记账的单据数",
        "denominator": "统计窗口内提交的单据数（按 submitted 事件时间落入窗口的单据去重）",
        "unit": "ratio",
        "time_window": "按单据事件时间（UTC ISO8601，半开区间 [from, to)）",
        "source": "accounting_document_events / accounting_document_vouchers / document_exception_records",
    },
    {
        "code": "exception_rate",
        "name": "异常率",
        "numerator": "统计窗口内提交且存在单据异常记录或当前凭证申请已撤回的单据数",
        "denominator": "统计窗口内提交的单据数",
        "unit": "ratio",
        "time_window": "按单据事件时间（UTC ISO8601，半开区间 [from, to)）",
        "source": "document_exception_records / manual_review_withdrawals",
    },
    {
        "code": "manual_minutes",
        "name": "人工处理分钟",
        "numerator": "统计窗口内发生的 independent 复核批准事件与其对应单据最近一次提交事件的时间差之和（分钟，保留 1 位小数）",
        "denominator": "—",
        "unit": "minutes",
        "time_window": "按 approved 事件时间落入窗口；对应 submitted 事件须在批准事件之前",
        "source": "accounting_document_events",
    },
    {
        "code": "pending_count",
        "name": "待处理量",
        "numerator": "截至 as_of 的未解决异常池项 + 待独立复核单据 + 待复核/已批准未记账凭证申请",
        "denominator": "—",
        "unit": "count",
        "time_window": "快照口径，as_of 为计算时刻（UTC）",
        "source": "exception_pool_items / accounting_documents / accounting_document_vouchers / manual_review_requests",
    },
    {
        "code": "overdue_count",
        "name": "超时数",
        "numerator": "截至 as_of 未解决且 due_at 早于 as_of 的异常池项数（SLA 逾期）",
        "denominator": "—",
        "unit": "count",
        "time_window": "快照口径，as_of 为计算时刻（UTC）",
        "source": "exception_pool_items",
    },
]


def _placeholders(count: int) -> str:
    return ",".join("?" for _ in range(count))


def _rate(numerator: int, denominator: int):
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


def _percent(value) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _ratio_metric(code: str, label: str, numerator: int, denominator: int, source: str):
    value = _rate(numerator, denominator)
    return {
        "code": code,
        "label": label,
        "value": value,
        "numerator": numerator,
        "denominator": denominator,
        "unit": "ratio",
        "display": _percent(value),
        "source": source,
    }


class AutomationMetricsService:
    """Compute the fixed-definition automation metrics for a scope."""

    def __init__(self, db):
        from ..accounting.access import AccessControl

        self.db = db
        self.access = AccessControl()

    # ------------------------------------------------------------------ utils
    def definitions(self) -> dict:
        return {
            "definitions": METRIC_DEFINITIONS,
            "notes": [
                "所有比率在分母为 0 时返回 null，页面显示“—”，不填充样本或占位数值。",
                "指标由单据事件、凭证关联、撤回记录、单据异常记录与异常池事实重算；"
                "automation_metric_events 仅为观测埋点，埋点失败不影响业务也不改变指标。",
            ],
        }

    def _scope_companies(self, conn, actor, company_id, book_id):
        if book_id:
            book = self.access.book(conn, actor, book_id, "read")
            if company_id and book["company_id"] != company_id:
                raise AccountingError("账套不属于该企业", 422)
            return [book["company_id"]]
        if company_id:
            self.access.company(conn, actor, company_id)
            return [company_id]
        role = self.access.firm_role(conn, actor)
        if role in {"owner", "admin"}:
            rows = conn.execute(
                "SELECT DISTINCT fc.company_id FROM firm_clients fc WHERE fc.firm_id=? "
                "AND fc.status='active' ORDER BY fc.company_id",
                (actor.firm_id,),
            ).fetchall()
            return [row["company_id"] for row in rows]
        rows = conn.execute(
            "SELECT DISTINCT m.company_id FROM company_memberships m "
            "JOIN firm_clients fc ON fc.company_id=m.company_id "
            "WHERE m.user_id=? AND fc.firm_id=? AND fc.status='active' "
            "ORDER BY m.company_id",
            (actor.user_id, actor.firm_id),
        ).fetchall()
        return [row["company_id"] for row in rows]

    def _window(self, date_from, date_to, now_dt):
        if date_from:
            parsed_from = parse_timestamp(date_from)
            if parsed_from is None:
                raise AccountingError("统计开始时间格式无效，须为 ISO 时间", 422)
            window_from = parsed_from.astimezone(timezone.utc)
        else:
            local_now = now_dt.astimezone(SHANGHAI)
            start_of_month = local_now.replace(
                day=1, hour=0, minute=0, second=0, microsecond=0
            )
            window_from = start_of_month.astimezone(timezone.utc)
        if date_to:
            parsed_to = parse_timestamp(date_to)
            if parsed_to is None:
                raise AccountingError("统计结束时间格式无效，须为 ISO 时间", 422)
            window_to = parsed_to.astimezone(timezone.utc)
        else:
            window_to = now_dt.astimezone(timezone.utc)
        if window_from >= window_to:
            raise AccountingError("统计开始时间必须早于结束时间", 422)
        return window_from, window_to

    # ---------------------------------------------------------------- compute
    def compute(
        self,
        actor: Actor,
        *,
        company_id: str | None = None,
        book_id: str | None = None,
        document_type: str | None = None,
        period: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict:
        now_dt = datetime.now(timezone.utc)
        window_from, window_to = self._window(date_from, date_to, now_dt)
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            company_ids = self._scope_companies(conn, actor, company_id, book_id)
            if not company_ids:
                return self._empty_response(
                    company_id, book_id, document_type, period, window_from, window_to, now_dt
                )
            marks = _placeholders(len(company_ids))
            doc_where = [f"d.company_id IN ({marks})"]
            params = list(company_ids)
            if book_id:
                doc_where.append("d.book_id=?")
                params.append(book_id)
            if document_type:
                doc_where.append("d.document_type=?")
                params.append(document_type)
            if period:
                doc_where.append("d.period=?")
                params.append(period)
            doc_rows = conn.execute(
                "SELECT d.id, d.company_id, d.book_id, d.document_type, d.period, "
                "d.document_no, d.status FROM accounting_documents d WHERE "
                + " AND ".join(doc_where),
                tuple(params),
            ).fetchall()
            docs = {row["id"]: row for row in doc_rows}
            doc_ids = list(docs)
            events = []
            links = []
            exceptions = set()
            if doc_ids:
                doc_marks = _placeholders(len(doc_ids))
                events = conn.execute(
                    "SELECT id, document_id, action, actor_id, created_at, sequence "
                    "FROM accounting_document_events WHERE document_id IN ("
                    + doc_marks
                    + ") ORDER BY document_id, sequence",
                    tuple(doc_ids),
                ).fetchall()
                links = conn.execute(
                    "SELECT l.id, l.document_id, l.kind, l.review_request_id, "
                    "l.voucher_id, w.request_id AS withdrawal_id, w.created_at AS withdrawn_at "
                    "FROM accounting_document_vouchers l LEFT JOIN manual_review_withdrawals w "
                    "ON w.request_id=l.review_request_id AND w.book_id=l.book_id "
                    "WHERE l.document_id IN (" + doc_marks + ")",
                    tuple(doc_ids),
                ).fetchall()
                for row in conn.execute(
                    "SELECT DISTINCT document_id FROM document_exception_records "
                    "WHERE document_id IN (" + doc_marks + ")",
                    tuple(doc_ids),
                ):
                    exceptions.add(row["document_id"])

            events_by_doc: dict[str, list] = {}
            for event in events:
                events_by_doc.setdefault(event["document_id"], []).append(event)
            links_by_doc: dict[str, list] = {}
            for link in links:
                links_by_doc.setdefault(link["document_id"], []).append(link)

            # --- submitted cohort: first submitted event inside [from, to)
            submitted_in_window: dict[str, dict] = {}
            for doc_id, items in events_by_doc.items():
                for event in items:
                    if event["action"] != "submitted":
                        continue
                    occurred = parse_timestamp(event["created_at"])
                    if occurred is None:
                        continue
                    occurred = occurred.astimezone(timezone.utc)
                    if window_from <= occurred < window_to:
                        submitted_in_window.setdefault(
                            doc_id,
                            {
                                "document_id": doc_id,
                                "submitted_at": occurred,
                                "submitted_event_id": event["id"],
                            },
                        )
                        break

            def is_exception_document(doc_id: str) -> bool:
                if doc_id in exceptions:
                    return True
                return any(
                    link["withdrawal_id"] is not None for link in links_by_doc.get(doc_id, [])
                )

            def is_straight_through(doc_id: str) -> bool:
                if is_exception_document(doc_id):
                    return False
                items = events_by_doc.get(doc_id, [])
                if any(event["action"] == "rejected" for event in items):
                    return False
                return any(
                    link["kind"] == "generation" and link["voucher_id"] is not None
                    for link in links_by_doc.get(doc_id, [])
                )

            # --- manual minutes: approved events inside window minus preceding submit
            manual_seconds = 0.0
            manual_documents = 0
            for doc_id, doc in docs.items():
                if book_id and doc["book_id"] != book_id:
                    continue
                items = events_by_doc.get(doc_id, [])
                submitted_events = [
                    (event, parse_timestamp(event["created_at"]))
                    for event in items
                    if event["action"] == "submitted"
                ]
                submitted_events = [
                    (event, moment.astimezone(timezone.utc))
                    for event, moment in submitted_events
                    if moment is not None
                ]
                for event in items:
                    if event["action"] != "approved":
                        continue
                    approved_at = parse_timestamp(event["created_at"])
                    if approved_at is None:
                        continue
                    approved_at = approved_at.astimezone(timezone.utc)
                    if not (window_from <= approved_at < window_to):
                        continue
                    prior = [
                        moment
                        for _, moment in submitted_events
                        if moment <= approved_at
                    ]
                    if not prior:
                        continue
                    latest_submit = max(prior)
                    delta = (approved_at - latest_submit).total_seconds()
                    if delta < 0:
                        continue
                    manual_seconds += delta
                    manual_documents += 1

            # --- snapshot metrics (as of now)
            all_marks = _placeholders(len(company_ids))
            pool_where = [f"p.company_id IN ({all_marks})"]
            pool_params = list(company_ids)
            if book_id:
                pool_where.append("p.book_id=?")
                pool_params.append(book_id)
            pool_rows = conn.execute(
                "SELECT p.id, p.status, p.due_at FROM exception_pool_items p WHERE "
                + " AND ".join(pool_where),
                tuple(pool_params),
            ).fetchall()
            pool_open = 0
            pool_overdue = 0
            for row in pool_rows:
                if row["status"] == "resolved":
                    continue
                pool_open += 1
                due_at = parse_timestamp(row["due_at"])
                if due_at is not None and due_at.astimezone(timezone.utc) < now_dt:
                    pool_overdue += 1
            docs_pending_where = [
                "d.company_id IN (" + all_marks + ")",
                "d.status='submitted'",
            ]
            docs_pending_params = list(company_ids)
            if book_id:
                docs_pending_where.append("d.book_id=?")
                docs_pending_params.append(book_id)
            if document_type:
                docs_pending_where.append("d.document_type=?")
                docs_pending_params.append(document_type)
            if period:
                docs_pending_where.append("d.period=?")
                docs_pending_params.append(period)
            documents_awaiting_review = conn.execute(
                "SELECT COUNT(*) AS count FROM accounting_documents d WHERE "
                + " AND ".join(docs_pending_where),
                tuple(docs_pending_params),
            ).fetchone()["count"]
            voucher_where = [
                "l.company_id IN (" + all_marks + ")",
                "w.request_id IS NULL",
                "l.voucher_id IS NULL",
            ]
            voucher_params = list(company_ids)
            if book_id:
                voucher_where.append("l.book_id=?")
                voucher_params.append(book_id)
            if document_type:
                voucher_where.append("d.document_type=?")
                voucher_params.append(document_type)
            if period:
                voucher_where.append("d.period=?")
                voucher_params.append(period)
            voucher_rows = conn.execute(
                "SELECT r.status, COUNT(*) AS count FROM accounting_document_vouchers l "
                "JOIN manual_review_requests r ON r.id=l.review_request_id "
                "JOIN accounting_documents d ON d.id=l.document_id "
                "LEFT JOIN manual_review_withdrawals w ON w.request_id=l.review_request_id "
                "AND w.book_id=l.book_id WHERE " + " AND ".join(voucher_where)
                + " GROUP BY r.status",
                tuple(voucher_params),
            ).fetchall()
            vouchers_pending = 0
            vouchers_approved_unposted = 0
            for row in voucher_rows:
                if row["status"] == "pending":
                    vouchers_pending += int(row["count"])
                elif row["status"] == "approved":
                    vouchers_approved_unposted += int(row["count"])
            pending_count = (
                int(pool_open) + int(documents_awaiting_review) + vouchers_pending
                + vouchers_approved_unposted
            )

            # --- aggregate metrics
            submitted_docs = list(submitted_in_window)
            straight_through_count = sum(
                1 for doc_id in submitted_docs if is_straight_through(doc_id)
            )
            exception_count = sum(
                1 for doc_id in submitted_docs if is_exception_document(doc_id)
            )
            submitted_count = len(submitted_docs)
            manual_minutes = round(manual_seconds / 60.0, 1)

            def build_group(doc_ids_group) -> dict:
                in_window = [doc_id for doc_id in doc_ids_group if doc_id in submitted_in_window]
                stp = sum(1 for doc_id in in_window if is_straight_through(doc_id))
                exc = sum(1 for doc_id in in_window if is_exception_document(doc_id))
                return {
                    "submitted_count": len(in_window),
                    "straight_through_count": stp,
                    "straight_through_rate": _rate(stp, len(in_window)),
                    "straight_through_display": _percent(_rate(stp, len(in_window))),
                    "exception_document_count": exc,
                    "exception_rate": _rate(exc, len(in_window)),
                    "exception_display": _percent(_rate(exc, len(in_window))),
                }

            by_type: dict[str, list] = {}
            by_period: dict[str, list] = {}
            for doc_id, doc in docs.items():
                by_type.setdefault(doc["document_type"], []).append(doc_id)
                by_period.setdefault(doc["period"], []).append(doc_id)
            groups_by_type = [
                {"key": key, "label": key, **build_group(ids)}
                for key, ids in sorted(by_type.items())
            ]
            groups_by_period = [
                {"key": key, "label": key, **build_group(ids)}
                for key, ids in sorted(by_period.items())
            ]

            # --- telemetry observability block (never the metric source)
            telemetry_rows = conn.execute(
                "SELECT event_type, COUNT(*) AS count FROM automation_metric_events "
                "WHERE company_id IN (" + all_marks + ") AND occurred_at >= ? AND occurred_at < ? "
                "GROUP BY event_type",
                (*company_ids, window_from.isoformat(), window_to.isoformat()),
            ).fetchall()
            telemetry_by_type = {row["event_type"]: int(row["count"]) for row in telemetry_rows}
            telemetry_count = sum(telemetry_by_type.values())

        response = {
            "company_id": company_id,
            "book_id": book_id,
            "document_type": document_type,
            "period": period,
            "window": {
                "from": window_from.isoformat(),
                "to": window_to.isoformat(),
                "timezone": "Asia/Shanghai",
                "basis": "单据事件时间（UTC ISO8601），半开区间 [from, to)",
            },
            "as_of": now_dt.isoformat(),
            "metrics": {
                "straight_through_rate": _ratio_metric(
                    "straight_through_rate",
                    "直通率",
                    straight_through_count,
                    submitted_count,
                    "accounting_document_events",
                ),
                "exception_rate": _ratio_metric(
                    "exception_rate",
                    "异常率",
                    exception_count,
                    submitted_count,
                    "document_exception_records",
                ),
                "manual_minutes": {
                    "code": "manual_minutes",
                    "label": "人工处理分钟",
                    "value": manual_minutes,
                    "unit": "minutes",
                    "display": f"{manual_minutes} 分钟",
                    "document_count": manual_documents,
                    "source": "accounting_document_events",
                },
                "pending_count": {
                    "code": "pending_count",
                    "label": "待处理量",
                    "value": pending_count,
                    "unit": "count",
                    "display": str(pending_count),
                    "components": {
                        "pool_open": pool_open,
                        "documents_awaiting_review": int(documents_awaiting_review),
                        "voucher_requests_pending": vouchers_pending,
                        "voucher_requests_approved_unposted": vouchers_approved_unposted,
                    },
                    "source": "exception_pool_items / accounting_documents / accounting_document_vouchers",
                },
                "overdue_count": {
                    "code": "overdue_count",
                    "label": "超时数",
                    "value": pool_overdue,
                    "unit": "count",
                    "display": str(pool_overdue),
                    "components": {"pool_overdue": pool_overdue},
                    "source": "exception_pool_items",
                },
            },
            "counts": {
                "submitted_documents": submitted_count,
                "straight_through_documents": straight_through_count,
                "exception_documents": exception_count,
                "documents_in_scope": len(docs),
            },
            "by_document_type": groups_by_type,
            "by_period": groups_by_period,
            "definitions": METRIC_DEFINITIONS,
            "telemetry": {
                "event_count": telemetry_count,
                "by_type": telemetry_by_type,
                "note": "埋点仅用于观测；指标由单据事件与异常池事实重算，埋点缺失或失败不影响指标与业务",
            },
            "source": "document_events",
            "computed_at": now(),
        }
        return response

    def _empty_response(
        self,
        company_id,
        book_id,
        document_type,
        period,
        window_from,
        window_to,
        now_dt,
    ) -> dict:
        return {
            "company_id": company_id,
            "book_id": book_id,
            "document_type": document_type,
            "period": period,
            "window": {
                "from": window_from.isoformat(),
                "to": window_to.isoformat(),
                "timezone": "Asia/Shanghai",
                "basis": "单据事件时间（UTC ISO8601），半开区间 [from, to)",
            },
            "as_of": now_dt.isoformat(),
            "metrics": {
                "straight_through_rate": _ratio_metric(
                    "straight_through_rate", "直通率", 0, 0, "accounting_document_events"
                ),
                "exception_rate": _ratio_metric(
                    "exception_rate", "异常率", 0, 0, "document_exception_records"
                ),
                "manual_minutes": {
                    "code": "manual_minutes",
                    "label": "人工处理分钟",
                    "value": 0.0,
                    "unit": "minutes",
                    "display": "0.0 分钟",
                    "document_count": 0,
                    "source": "accounting_document_events",
                },
                "pending_count": {
                    "code": "pending_count",
                    "label": "待处理量",
                    "value": 0,
                    "unit": "count",
                    "display": "0",
                    "components": {
                        "pool_open": 0,
                        "documents_awaiting_review": 0,
                        "voucher_requests_pending": 0,
                        "voucher_requests_approved_unposted": 0,
                    },
                    "source": "exception_pool_items / accounting_documents / accounting_document_vouchers",
                },
                "overdue_count": {
                    "code": "overdue_count",
                    "label": "超时数",
                    "value": 0,
                    "unit": "count",
                    "display": "0",
                    "components": {"pool_overdue": 0},
                    "source": "exception_pool_items",
                },
            },
            "counts": {
                "submitted_documents": 0,
                "straight_through_documents": 0,
                "exception_documents": 0,
                "documents_in_scope": 0,
            },
            "by_document_type": [],
            "by_period": [],
            "definitions": METRIC_DEFINITIONS,
            "telemetry": {
                "event_count": 0,
                "by_type": {},
                "note": "埋点仅用于观测；指标由单据事件与异常池事实重算，埋点缺失或失败不影响指标与业务",
            },
            "source": "document_events",
            "computed_at": now(),
        }
