"""B9 automation metrics v2 (OPT05): automated straight-through rate, first-pass,
formal completion, exception, manual change and rejection breakdowns, process
elapsed time vs effective work time, pending backlog and SLA overdue.

Caliber version ``2026-12-OPT05-v2`` keeps the historical metric codes and adds
an explicit caliber history.  All window metrics are recomputed from the
authoritative business event tables (``accounting_document_events``,
``accounting_document_vouchers``, ``manual_review_withdrawals``,
``document_exception_records``, ledger source rows and the exception pool
tables).  The ``automation_metric_events`` stream is append-only observability
instrumentation; it is never the source of a reported value.

Key OPT05 rules:
* Every ratio is recomputed from a verifiable numerator/denominator; the
  denominator is the fixed cohort of documents submitted inside the window and
  always includes failures, exceptions and manually handled documents.  When
  the denominator is 0 the value is ``None`` and displayed as ``—``.
* A document keyed by its unique document id is counted once even if it has
  repeated events.
* Manual entry from start to finish never counts as automated straight-through,
  even with zero rejections.
* Process elapsed time (approved minus latest submitted event) is reported
  separately from effective work time.  Effective work time requires task
  start/pause/resume/complete events plus manual sample reconciliation; without
  that evidence it stays empty instead of being estimated from calendar time.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from ..accounting.domain import Actor
from ..accounting.domain import AccountingError
from ..accounting.service import now
from .models import SHANGHAI, parse_timestamp

logger = logging.getLogger(__name__)

CALIBER_VERSION = "2026-12-OPT05-v2"
CALIBER_HISTORY = [
    {
        "version": "2026-12-B8B9-v1",
        "note": "初版指标：直通率未区分自动化来源与人工全程录入；manual_minutes 为 "
        "approved 与最近 submitted 的流程时间差，命名易被误读为人工有效工时。",
    },
    {
        "version": CALIBER_VERSION,
        "note": "OPT05：新增自动处理/一次通过/正式完成/人工改动/驳回拆分，手工全程录入不计自动直通；"
        "人工全程录入即使零驳回也不计入直通率分子；流程历时与有效工时分开，有效工时缺证据留空；"
        "所有比率展示分子、分母、期间、来源与更新时间；集团/多账套汇总均按基础数量重算。",
    },
]

WAIT_CATEGORIES = [
    "wait_queue",
    "machine_time",
    "business_supplement",
    "rework",
    "temp_support",
    "idle_background",
    "shift_break",
    "other",
]

WAIT_CATEGORY_LABELS = {
    "wait_queue": "等待（排队/待审批/隔夜等待）",
    "machine_time": "机器耗时",
    "business_supplement": "业务人员补件",
    "rework": "返工",
    "temp_support": "临时支援",
    "idle_background": "切后台/闲置",
    "shift_break": "跨日/休息",
    "other": "其他等待",
}

EXCLUSION_REASON_LABELS = {
    "manual_source": "人工全程录入（不计自动直通）",
    "exception_recorded": "已登记异常",
    "withdrawal": "凭证申请已撤回",
    "manual_change": "自动来源经人工改动",
    "rejected": "曾被驳回",
    "not_approved": "尚未复核批准",
    "not_posted": "尚未正式完成（凭证未记账）",
}

DEFAULT_MAX_ACTIVE_SECONDS = 7200.0

METRIC_DEFINITIONS = [
    {
        "code": "straight_through_rate",
        "name": "自动直通率",
        "numerator": "窗口内提交、来源为系统生成（付款台账/计提计划/欠费档案）、未经人工草稿改动、"
        "未登记异常、未撤回凭证申请、未被驳回、已批准且生成凭证已记账的单据数",
        "denominator": "统计窗口内提交的单据数（按 submitted 事件时间落入窗口的单据唯一标识去重，"
        "固定包含失败、异常与转人工单据）",
        "unit": "ratio",
        "time_window": "按单据事件时间（UTC ISO8601，半开区间 [from, to)）",
        "source": "accounting_document_events / accounting_document_vouchers / "
        "document_exception_records / payment_ledger_entries / accrual_plans",
        "version": CALIBER_VERSION,
    },
    {
        "code": "automated_handling_rate",
        "name": "自动处理率（至强制复核前）",
        "numerator": "窗口内提交、系统来源、提交前无人工改动、无异常/撤回/驳回记录的单据数；"
        "人工全程录入不算自动处理",
        "denominator": "统计窗口内提交的单据数",
        "unit": "ratio",
        "time_window": "按单据事件时间半开区间 [from, to)",
        "source": "accounting_document_events / ledger source rows",
        "version": CALIBER_VERSION,
    },
    {
        "code": "first_pass_rate",
        "name": "一次通过率",
        "numerator": "窗口内提交、首次复核批准且无驳回、无异常/撤回、无人工改动的单据数",
        "denominator": "统计窗口内提交的单据数",
        "unit": "ratio",
        "time_window": "按单据事件时间半开区间 [from, to)",
        "source": "accounting_document_events / document_exception_records",
        "version": CALIBER_VERSION,
    },
    {
        "code": "formal_completion_rate",
        "name": "正式完成率",
        "numerator": "窗口内提交且生成凭证已记账的单据数",
        "denominator": "统计窗口内提交的单据数",
        "unit": "ratio",
        "time_window": "按单据事件时间半开区间 [from, to)",
        "source": "accounting_document_vouchers",
        "version": CALIBER_VERSION,
    },
    {
        "code": "exception_rate",
        "name": "异常率",
        "numerator": "窗口内提交且存在单据异常记录或凭证申请已撤回的单据数",
        "denominator": "统计窗口内提交的单据数（固定包含失败、异常与转人工单据）",
        "unit": "ratio",
        "time_window": "按单据事件时间半开区间 [from, to)",
        "source": "document_exception_records / manual_review_withdrawals",
        "version": CALIBER_VERSION,
    },
    {
        "code": "manual_change_rate",
        "name": "人工改动率",
        "numerator": "窗口内提交、系统来源且在提交前发生草稿修改（updated 事件）的单据数；"
        "人工全程录入另计 manual_source，不重复计为自动后改动",
        "denominator": "统计窗口内提交的单据数",
        "unit": "ratio",
        "time_window": "按单据事件时间半开区间 [from, to)",
        "source": "accounting_document_events / ledger source rows",
        "version": CALIBER_VERSION,
    },
    {
        "code": "rejection_rate",
        "name": "驳回率",
        "numerator": "窗口内提交且在流程中出现过 rejected 事件的单据数",
        "denominator": "统计窗口内提交的单据数",
        "unit": "ratio",
        "time_window": "按单据事件时间半开区间 [from, to)",
        "source": "accounting_document_events",
        "version": CALIBER_VERSION,
    },
    {
        "code": "process_elapsed_minutes",
        "name": "流程历时（分钟）",
        "numerator": "窗口内 approved 事件与其对应单据最近一次 submitted 事件的时间差之和（秒）",
        "denominator": "窗口内存在可配对 approve/submitted 事件的单据数",
        "unit": "minutes_total",
        "time_window": "按 approved 事件时间半开区间 [from, to)；含等待、隔夜、机器耗时，"
        "是流程历时而非人工有效工时",
        "source": "accounting_document_events",
        "version": CALIBER_VERSION,
    },
    {
        "code": "effective_work_minutes",
        "name": "有效工时（分钟）",
        "numerator": "任务开始/暂停/恢复/完成事件计算的有效区间（暂停等待、切后台/闲置超时、并行重叠不计），"
        "并经人工抽样核对后方可确认的秒数",
        "denominator": "经人工抽样核对的完成样本数",
        "unit": "minutes_total",
        "time_window": "缺少任务事件与抽样核对证据时留空，不以流程历时推算",
        "source": "worktime_samples（任务开始/暂停/恢复/完成事件与人工抽样）",
        "version": CALIBER_VERSION,
    },
    {
        "code": "manual_minutes",
        "name": "人工处理分钟（历史名称，保留为流程历时别名）",
        "numerator": "历史口径：approved 与最近 submitted 时间差之和；v2 起明确为流程历时，"
        "不等同人工有效工时，不得用于人工降本结论",
        "denominator": "—",
        "unit": "minutes_total",
        "time_window": "按 approved 事件时间半开区间 [from, to)",
        "source": "accounting_document_events",
        "version": CALIBER_VERSION,
        "deprecated_alias_of": "process_elapsed_minutes",
    },
    {
        "code": "pending_count",
        "name": "待处理量",
        "numerator": "截至 as_of 的未解决异常池项 + 待独立复核单据 + 待复核/已批准未记账凭证申请",
        "denominator": "—",
        "unit": "count",
        "time_window": "快照口径，as_of 为计算时刻（UTC）",
        "source": "exception_pool_items / accounting_documents / accounting_document_vouchers / "
        "manual_review_requests",
        "version": CALIBER_VERSION,
    },
    {
        "code": "overdue_count",
        "name": "超时数",
        "numerator": "截至 as_of 未解决且 due_at 早于 as_of 的异常池项数（SLA 逾期）",
        "denominator": "—",
        "unit": "count",
        "time_window": "快照口径，as_of 为计算时刻（UTC）",
        "source": "exception_pool_items",
        "version": CALIBER_VERSION,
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


def _moment(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = parse_timestamp(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _ratio_metric(
    code: str,
    label: str,
    numerator: int,
    denominator: int,
    source: str,
    *,
    period: str,
    updated_at: str,
    extra: dict | None = None,
):
    value = _rate(numerator, denominator)
    payload = {
        "code": code,
        "label": label,
        "value": value,
        "numerator": numerator,
        "denominator": denominator,
        "unit": "ratio",
        "display": _percent(value),
        "data_status": "sufficient" if denominator > 0 else "insufficient_denominator",
        "period": period,
        "source": source,
        "updated_at": updated_at,
        "caliber_version": CALIBER_VERSION,
    }
    if extra:
        payload.update(extra)
    return payload


def _split_interval_by_local_day(start: datetime, end: datetime):
    """Split [start, end) at local (Asia/Shanghai) midnight boundaries."""
    segments = []
    cursor = start
    while cursor < end:
        local = cursor.astimezone(SHANGHAI)
        next_midnight_local = (local + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        next_midnight = next_midnight_local.astimezone(timezone.utc)
        boundary = min(end, next_midnight)
        if boundary > cursor:
            segments.append((cursor, boundary))
        cursor = boundary
    return segments


def _merge_intervals(intervals):
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: (item[0], item[1]))
    merged = [list(ordered[0])]
    for start, end in ordered[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(item[0], item[1]) for item in merged]


def estimate_effective_work_seconds(
    sessions,
    *,
    max_active_seconds: float = DEFAULT_MAX_ACTIVE_SECONDS,
) -> dict:
    """Estimate effective task work seconds from start/pause/resume/complete events.

    ``sessions`` is a list of ``{"sample_id", "operator_ref", "events": [
    {"kind": "start|pause|resume|complete", "at": ISO|datetime,
     "category": optional pause category}]}``.

    Rules (OPT05):
    * Only intervals between start/resume and pause/complete are active.
    * Paused gaps (queue wait, overnight wait, machine time, business
      supplement, rework, temporary support, idle) are never active work; they
      are reported separately by category.
    * Any continuous active interval longer than ``max_active_seconds`` is capped
      and the excess is reported as ``idle_excluded_seconds`` (handles
      background/idle time without keyboard or document-content monitoring).
    * Active intervals are split at local midnight boundaries (cross-day).
    * Parallel active windows for the same operator are unioned so overlapping
      time is counted once and reported as ``parallel_overlap_excluded_seconds``.
    * Missing start/complete pairs or malformed order make the estimate
      insufficient (``effective_seconds=None``) instead of guessing.
    """
    waiting = {key: 0.0 for key in WAIT_CATEGORIES}
    idle_excluded = 0.0
    active_intervals_by_operator: dict[str, list] = {}
    process_elapsed_total = 0.0
    by_sample = []
    cross_day_segments = 0
    insufficient_reason = None
    total_active = 0.0

    for session in sessions:
        sample_id = str(session.get("sample_id") or "")
        operator_ref = str(session.get("operator_ref") or "unassigned")
        parsed_events = []
        malformed = None
        for event in session.get("events") or []:
            kind = event.get("kind")
            at = _moment(event.get("at"))
            if kind not in {"start", "pause", "resume", "complete"} or at is None:
                malformed = f"样本 {sample_id} 存在无效任务事件"
                break
            parsed_events.append((at, kind, event.get("category") or "other"))
        if malformed is None:
            parsed_events.sort(key=lambda item: item[0])
        state = "not_started"
        started_at = None
        active_from = None
        paused_at = None
        pause_category = "other"
        completed_at = None
        sample_active = 0.0
        sample_idle = 0.0
        sample_wait = 0.0

        def close_active(start_value, end_value, sample_ref):
            nonlocal idle_excluded, cross_day_segments, total_active
            nonlocal sample_active, sample_idle
            if end_value <= start_value:
                return
            duration = (end_value - start_value).total_seconds()
            if duration > max_active_seconds:
                idle_excluded += duration - max_active_seconds
                sample_idle += duration - max_active_seconds
                duration = max_active_seconds
                end_value = start_value + timedelta(seconds=duration)
            sample_active += duration
            total_active += duration
            active_intervals_by_operator.setdefault(operator_ref, []).append(
                (start_value, end_value, sample_ref)
            )
            nonlocal_segments = _split_interval_by_local_day(start_value, end_value)
            cross_day_segments += max(0, len(nonlocal_segments) - 1)
            return duration

        if malformed is None:
            for at, kind, category in parsed_events:
                if kind == "start":
                    if state != "not_started":
                        malformed = f"样本 {sample_id} 出现重复/乱序任务开始"
                        break
                    state = "active"
                    started_at = at
                    active_from = at
                elif kind == "pause":
                    if state != "active":
                        malformed = f"样本 {sample_id} 在非活动状态暂停"
                        break
                    close_active(active_from, at, sample_id)
                    state = "paused"
                    paused_at = at
                    pause_category = category if category in waiting else "other"
                    active_from = None
                elif kind == "resume":
                    if state != "paused":
                        malformed = f"样本 {sample_id} 在非暂停状态恢复"
                        break
                    if at > paused_at:
                        gap = (at - paused_at).total_seconds()
                        waiting[pause_category] += gap
                        sample_wait += gap
                    state = "active"
                    active_from = at
                    paused_at = None
                elif kind == "complete":
                    if state not in {"active", "paused"}:
                        malformed = f"样本 {sample_id} 在未开始状态完成"
                        break
                    if state == "active":
                        close_active(active_from, at, sample_id)
                    else:
                        if at > paused_at:
                            gap = (at - paused_at).total_seconds()
                            waiting[pause_category] += gap
                            sample_wait += gap
                    state = "completed"
                    completed_at = at
                    break
        if malformed is None and (state != "completed" or started_at is None):
            malformed = f"样本 {sample_id} 缺少任务开始或完成事件，有效工时留空"
        if malformed is not None:
            insufficient_reason = insufficient_reason or malformed
            by_sample.append(
                {
                    "sample_id": sample_id,
                    "operator_ref": operator_ref,
                    "sufficient": False,
                    "effective_seconds": None,
                    "process_elapsed_seconds": None,
                    "active_seconds": None,
                    "idle_excluded_seconds": None,
                    "waiting_seconds": None,
                    "reason": malformed,
                }
            )
            continue
        process_seconds = (completed_at - started_at).total_seconds()
        process_elapsed_total += process_seconds
        by_sample.append(
            {
                "sample_id": sample_id,
                "operator_ref": operator_ref,
                "sufficient": True,
                "effective_seconds": round(sample_active, 1),
                "process_elapsed_seconds": round(process_seconds, 1),
                "active_seconds": round(sample_active, 1),
                "idle_excluded_seconds": round(sample_idle, 1),
                "waiting_seconds": round(sample_wait, 1),
                "reason": None,
            }
        )

    if insufficient_reason is not None:
        return {
            "sufficient": False,
            "reason": insufficient_reason,
            "effective_seconds": None,
            "effective_minutes": None,
            "process_elapsed_seconds": round(process_elapsed_total, 1),
            "waiting_seconds_by_category": {key: round(value, 1) for key, value in waiting.items()},
            "idle_excluded_seconds": round(idle_excluded, 1),
            "parallel_overlap_excluded_seconds": None,
            "cross_day_segment_count": cross_day_segments,
            "by_sample": by_sample,
        }

    union_total = 0.0
    for intervals in active_intervals_by_operator.values():
        for start, end in _merge_intervals([(item[0], item[1]) for item in intervals]):
            union_total += (end - start).total_seconds()
    overlap = max(0.0, total_active - union_total)
    return {
        "sufficient": True,
        "reason": None,
        "effective_seconds": round(union_total, 1),
        "effective_minutes": round(union_total / 60.0, 1),
        "process_elapsed_seconds": round(process_elapsed_total, 1),
        "waiting_seconds_by_category": {key: round(value, 1) for key, value in waiting.items()},
        "idle_excluded_seconds": round(idle_excluded, 1),
        "parallel_overlap_excluded_seconds": round(overlap, 1),
        "cross_day_segment_count": cross_day_segments,
        "by_sample": by_sample,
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
            "caliber_version": CALIBER_VERSION,
            "definitions": METRIC_DEFINITIONS,
            "caliber_history": CALIBER_HISTORY,
            "notes": [
                "所有比率在分母为 0 时返回 null，页面显示“—”，不填充样本或占位数值。",
                "分母固定为统计窗口内提交的单据唯一标识数，包含失败、异常与转人工单据；"
                "分子与分母均可按样本台账核对。",
                "指标由单据事件、凭证关联、撤回记录、单据异常记录、来源台账与异常池事实重算；"
                "automation_metric_events 仅为观测埋点，埋点失败不影响业务也不改变指标。",
                "流程历时（approved 与最近 submitted 时间差）含等待、隔夜与机器耗时，"
                "不等同人工有效工时；有效工时须由任务开始/暂停/恢复/完成事件与人工抽样核对。",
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
            start_of_month = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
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
                "d.document_no, d.status, d.version FROM accounting_documents d WHERE "
                + " AND ".join(doc_where),
                tuple(params),
            ).fetchall()
            docs = {row["id"]: row for row in doc_rows}
            doc_ids = list(docs)
            events = []
            links = []
            exceptions = set()
            source_by_doc: dict[str, str] = {}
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
                for kind, table in (
                    ("payment_ledger", "payment_ledger_entries"),
                    ("accrual_plan", "accrual_plans"),
                    ("arrears_profile", "arrears_settlement_profiles"),
                ):
                    rows = conn.execute(
                        f"SELECT DISTINCT document_id FROM {table} "
                        f"WHERE document_id IN ({doc_marks})",
                        tuple(doc_ids),
                    ).fetchall()
                    for row in rows:
                        source_by_doc.setdefault(row["document_id"], kind)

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

            def flags_for(doc_id: str) -> dict:
                items = events_by_doc.get(doc_id, [])
                source_kind = source_by_doc.get(doc_id, "manual")
                system_sourced = source_kind != "manual"
                rejected = any(event["action"] == "rejected" for event in items)
                approved_events = [
                    parse_timestamp(event["created_at"])
                    for event in items
                    if event["action"] == "approved"
                ]
                approved_events = [
                    moment.astimezone(timezone.utc)
                    for moment in approved_events
                    if moment is not None
                ]
                approved = bool(approved_events)
                withdrawal = any(
                    link["withdrawal_id"] is not None for link in links_by_doc.get(doc_id, [])
                )
                has_exception_record = doc_id in exceptions
                exception = has_exception_record or withdrawal
                manual_change = system_sourced and any(
                    event["action"] == "updated" for event in items
                )
                posted = any(
                    link["kind"] == "generation" and link["voucher_id"] is not None
                    for link in links_by_doc.get(doc_id, [])
                )
                automated_handling = (
                    system_sourced and not manual_change and not exception and not rejected
                )
                first_pass = approved and not rejected and not exception and not manual_change
                formal_completion = posted
                straight_through = (
                    automated_handling and first_pass and formal_completion and not withdrawal
                )
                exclusion_reasons = []
                if not straight_through:
                    if not system_sourced:
                        exclusion_reasons.append("manual_source")
                    if has_exception_record:
                        exclusion_reasons.append("exception_recorded")
                    if withdrawal:
                        exclusion_reasons.append("withdrawal")
                    if manual_change:
                        exclusion_reasons.append("manual_change")
                    if rejected:
                        exclusion_reasons.append("rejected")
                    if not approved:
                        exclusion_reasons.append("not_approved")
                    if not posted:
                        exclusion_reasons.append("not_posted")
                return {
                    "source_kind": source_kind,
                    "system_sourced": system_sourced,
                    "automated_handling": automated_handling,
                    "first_pass": first_pass,
                    "formal_completion": formal_completion,
                    "exception": exception,
                    "withdrawal": withdrawal,
                    "manual_change": manual_change,
                    "rejection": rejected,
                    "approved": approved,
                    "posted": posted,
                    "straight_through": straight_through,
                    "exclusion_reasons": exclusion_reasons,
                }

            # --- process elapsed: approved events inside window minus preceding submit
            manual_seconds = 0.0
            manual_documents = 0
            elapsed_by_doc: dict[str, float] = {}
            approved_at_by_doc: dict[str, datetime] = {}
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
                    prior = [moment for _, moment in submitted_events if moment <= approved_at]
                    if not prior:
                        continue
                    latest_submit = max(prior)
                    delta = (approved_at - latest_submit).total_seconds()
                    if delta < 0:
                        continue
                    manual_seconds += delta
                    manual_documents += 1
                    elapsed_by_doc[doc_id] = elapsed_by_doc.get(doc_id, 0.0) + delta
                    approved_at_by_doc[doc_id] = max(
                        approved_at_by_doc.get(doc_id, approved_at), approved_at
                    )

            # --- snapshot metrics (as of now)
            all_marks = _placeholders(len(company_ids))
            from .service import ExceptionPoolService

            pool_where = ["p.firm_id=?", f"p.company_id IN ({all_marks})"]
            pool_params = [actor.firm_id, *company_ids]
            if book_id:
                pool_where.append("p.book_id=?")
                pool_params.append(book_id)
            pool_rows = conn.execute(
                "SELECT p.id, p.status, p.due_at,p.firm_id,p.company_id,p.book_id,p.dedup_key FROM exception_pool_items p WHERE "
                + " AND ".join(pool_where),
                tuple(pool_params),
            ).fetchall()
            pool_open = 0
            pool_overdue = 0
            for row in ExceptionPoolService(self.db).visible_rows(conn, actor, pool_rows):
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
                "AND w.book_id=l.book_id WHERE "
                + " AND ".join(voucher_where)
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
                int(pool_open)
                + int(documents_awaiting_review)
                + vouchers_pending
                + vouchers_approved_unposted
            )

            # --- aggregate metrics from unique submitted documents
            submitted_docs = list(submitted_in_window)
            flags_by_doc = {doc_id: flags_for(doc_id) for doc_id in docs}
            submitted_count = len(submitted_docs)
            breakdown_counts = {
                "automated_handling": sum(
                    1 for doc_id in submitted_docs if flags_by_doc[doc_id]["automated_handling"]
                ),
                "first_pass": sum(
                    1 for doc_id in submitted_docs if flags_by_doc[doc_id]["first_pass"]
                ),
                "formal_completion": sum(
                    1 for doc_id in submitted_docs if flags_by_doc[doc_id]["formal_completion"]
                ),
                "exception": sum(
                    1 for doc_id in submitted_docs if flags_by_doc[doc_id]["exception"]
                ),
                "manual_change": sum(
                    1 for doc_id in submitted_docs if flags_by_doc[doc_id]["manual_change"]
                ),
                "rejection": sum(
                    1 for doc_id in submitted_docs if flags_by_doc[doc_id]["rejection"]
                ),
                "straight_through": sum(
                    1 for doc_id in submitted_docs if flags_by_doc[doc_id]["straight_through"]
                ),
            }
            exclusion_reasons = {key: 0 for key in EXCLUSION_REASON_LABELS}
            for doc_id in submitted_docs:
                for reason in flags_by_doc[doc_id]["exclusion_reasons"]:
                    if reason in exclusion_reasons:
                        exclusion_reasons[reason] += 1
            manual_minutes = round(manual_seconds / 60.0, 1)
            updated_at = now_dt.isoformat()
            scope_period = period or "全部"

            sample_ledger = []
            for doc_id in sorted(
                submitted_docs, key=lambda item: (docs[item]["document_no"], item)
            ):
                doc = docs[doc_id]
                flags = flags_by_doc[doc_id]
                sample_ledger.append(
                    {
                        "sample_id": doc_id,
                        "document_no": doc["document_no"],
                        "company_id": doc["company_id"],
                        "book_id": doc["book_id"],
                        "document_type": doc["document_type"],
                        "period": doc["period"],
                        "process_version": "未记录（单据未存流程定义版本，待样本台账补充）",
                        "process_version_recorded": False,
                        "source_kind": flags["source_kind"],
                        "flags": {
                            key: flags[key]
                            for key in (
                                "automated_handling",
                                "first_pass",
                                "formal_completion",
                                "exception",
                                "manual_change",
                                "rejection",
                                "straight_through",
                            )
                        },
                        "exclusion_reasons": flags["exclusion_reasons"],
                        "submitted_at": submitted_in_window[doc_id]["submitted_at"].isoformat(),
                        "approved_at": (
                            approved_at_by_doc[doc_id].isoformat()
                            if doc_id in approved_at_by_doc
                            else None
                        ),
                        "process_elapsed_seconds": round(elapsed_by_doc.get(doc_id, 0.0), 1),
                    }
                )

            def build_group(doc_ids_group) -> dict:
                all_scoped = list(doc_ids_group)
                in_window = [doc_id for doc_id in all_scoped if doc_id in submitted_in_window]
                total = len(in_window)
                stp = sum(1 for doc_id in in_window if flags_by_doc[doc_id]["straight_through"])
                exc = sum(1 for doc_id in in_window if flags_by_doc[doc_id]["exception"])
                auto = sum(1 for doc_id in in_window if flags_by_doc[doc_id]["automated_handling"])
                first = sum(1 for doc_id in in_window if flags_by_doc[doc_id]["first_pass"])
                formal = sum(1 for doc_id in in_window if flags_by_doc[doc_id]["formal_completion"])
                changed = sum(1 for doc_id in in_window if flags_by_doc[doc_id]["manual_change"])
                rejected = sum(1 for doc_id in in_window if flags_by_doc[doc_id]["rejection"])
                group_exclusions = {key: 0 for key in EXCLUSION_REASON_LABELS}
                for doc_id in in_window:
                    for reason in flags_by_doc[doc_id]["exclusion_reasons"]:
                        if reason in group_exclusions:
                            group_exclusions[reason] += 1
                return {
                    "documents_in_scope": len(all_scoped),
                    "submitted_count": total,
                    "straight_through_count": stp,
                    "straight_through_rate": _rate(stp, total),
                    "straight_through_display": _percent(_rate(stp, total)),
                    "automated_handling_count": auto,
                    "automated_handling_rate": _rate(auto, total),
                    "automated_handling_display": _percent(_rate(auto, total)),
                    "first_pass_count": first,
                    "first_pass_rate": _rate(first, total),
                    "first_pass_display": _percent(_rate(first, total)),
                    "formal_completion_count": formal,
                    "formal_completion_rate": _rate(formal, total),
                    "formal_completion_display": _percent(_rate(formal, total)),
                    "manual_change_count": changed,
                    "manual_change_rate": _rate(changed, total),
                    "manual_change_display": _percent(_rate(changed, total)),
                    "rejection_count": rejected,
                    "rejection_rate": _rate(rejected, total),
                    "rejection_display": _percent(_rate(rejected, total)),
                    "exception_document_count": exc,
                    "exception_rate": _rate(exc, total),
                    "exception_display": _percent(_rate(exc, total)),
                    "exclusion_reasons": group_exclusions,
                }

            by_type: dict[str, list] = {}
            by_period: dict[str, list] = {}
            by_company: dict[str, list] = {}
            by_book: dict[str, list] = {}
            by_version: dict[str, list] = {}
            for doc_id, doc in docs.items():
                by_type.setdefault(doc["document_type"], []).append(doc_id)
                by_period.setdefault(doc["period"], []).append(doc_id)
                by_company.setdefault(doc["company_id"], []).append(doc_id)
                by_book.setdefault(doc["book_id"], []).append(doc_id)
                by_version.setdefault(
                    f"未记录（单据修订 v{doc['version']}；流程定义版本未记录）", []
                ).append(doc_id)
            groups_by_type = [
                {"key": key, "label": key, **build_group(ids)}
                for key, ids in sorted(by_type.items())
            ]
            groups_by_period = [
                {"key": key, "label": key, **build_group(ids)}
                for key, ids in sorted(by_period.items())
            ]
            groups_by_company = [
                {"key": key, "label": key, **build_group(ids)}
                for key, ids in sorted(by_company.items())
            ]
            groups_by_book = [
                {"key": key, "label": key, **build_group(ids)}
                for key, ids in sorted(by_book.items())
            ]
            groups_by_version = [
                {"key": key, "label": key, **build_group(ids)}
                for key, ids in sorted(by_version.items())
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

        def metric(code, label, numerator, source):
            return _ratio_metric(
                code,
                label,
                numerator,
                submitted_count,
                source,
                period=scope_period,
                updated_at=updated_at,
            )

        straight_metric = metric(
            "straight_through_rate",
            "自动直通率",
            breakdown_counts["straight_through"],
            "accounting_document_events / accounting_document_vouchers / "
            "document_exception_records / ledger source rows",
        )
        straight_metric["numerator_definition"] = METRIC_DEFINITIONS[0]["numerator"]
        straight_metric["denominator_definition"] = METRIC_DEFINITIONS[0]["denominator"]

        process_elapsed = {
            "code": "process_elapsed_minutes",
            "label": "流程历时（分钟）",
            "value": manual_minutes,
            "numerator": round(manual_seconds, 1),
            "denominator": manual_documents,
            "unit": "minutes_total",
            "display": f"{manual_minutes} 分钟",
            "document_count": manual_documents,
            "measure": "process_elapsed",
            "is_labour_time": False,
            "period": scope_period,
            "source": "accounting_document_events",
            "updated_at": updated_at,
            "caliber_version": CALIBER_VERSION,
            "note": "approved 与最近 submitted 事件时间差之和，含等待、隔夜、补件、返工与机器耗时；"
            "仅为流程历时，不等同人工有效工时",
        }
        effective_work = {
            "code": "effective_work_minutes",
            "label": "有效工时（分钟）",
            "value": None,
            "numerator": None,
            "denominator": 0,
            "unit": "minutes_total",
            "display": "—",
            "data_status": "insufficient_evidence",
            "display_reason": "缺少任务开始/暂停/恢复/完成事件与人工抽样核对证据，有效工时留空，"
            "不以流程历时推算",
            "waiting_seconds_by_category": {key: None for key in WAIT_CATEGORIES},
            "period": scope_period,
            "source": "worktime_samples",
            "updated_at": None,
            "caliber_version": CALIBER_VERSION,
        }
        legacy_manual = {
            "code": "manual_minutes",
            "label": "人工处理分钟（历史名称，实为流程历时）",
            "value": manual_minutes,
            "numerator": round(manual_seconds, 1),
            "denominator": manual_documents,
            "unit": "minutes_total",
            "display": f"{manual_minutes} 分钟",
            "document_count": manual_documents,
            "measure": "process_elapsed",
            "is_labour_time": False,
            "deprecated": True,
            "deprecated_alias_of": "process_elapsed_minutes",
            "period": scope_period,
            "source": "accounting_document_events",
            "updated_at": updated_at,
            "caliber_version": CALIBER_VERSION,
            "note": "历史指标名保留以便对照；v2 口径下其数值是流程历时而非人工有效工时，"
            "不得用于人工时间下降或降本结论",
        }

        response = {
            "company_id": company_id,
            "book_id": book_id,
            "document_type": document_type,
            "period": period,
            "caliber_version": CALIBER_VERSION,
            "caliber_history": CALIBER_HISTORY,
            "window": {
                "from": window_from.isoformat(),
                "to": window_to.isoformat(),
                "timezone": "Asia/Shanghai",
                "basis": "单据事件时间（UTC ISO8601），半开区间 [from, to)",
            },
            "as_of": now_dt.isoformat(),
            "metrics": {
                "straight_through_rate": straight_metric,
                "automated_handling_rate": metric(
                    "automated_handling_rate",
                    "自动处理率（至强制复核前）",
                    breakdown_counts["automated_handling"],
                    "accounting_document_events / ledger source rows",
                ),
                "first_pass_rate": metric(
                    "first_pass_rate",
                    "一次通过率",
                    breakdown_counts["first_pass"],
                    "accounting_document_events / document_exception_records",
                ),
                "formal_completion_rate": metric(
                    "formal_completion_rate",
                    "正式完成率",
                    breakdown_counts["formal_completion"],
                    "accounting_document_vouchers",
                ),
                "exception_rate": metric(
                    "exception_rate",
                    "异常率",
                    breakdown_counts["exception"],
                    "document_exception_records",
                ),
                "manual_change_rate": metric(
                    "manual_change_rate",
                    "人工改动率",
                    breakdown_counts["manual_change"],
                    "accounting_document_events / ledger source rows",
                ),
                "rejection_rate": metric(
                    "rejection_rate",
                    "驳回率",
                    breakdown_counts["rejection"],
                    "accounting_document_events",
                ),
                "process_elapsed_minutes": process_elapsed,
                "effective_work_minutes": effective_work,
                "manual_minutes": legacy_manual,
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
                    "period": scope_period,
                    "source": "exception_pool_items / accounting_documents / accounting_document_vouchers",
                    "updated_at": updated_at,
                    "caliber_version": CALIBER_VERSION,
                },
                "overdue_count": {
                    "code": "overdue_count",
                    "label": "超时数",
                    "value": pool_overdue,
                    "unit": "count",
                    "display": str(pool_overdue),
                    "components": {"pool_overdue": pool_overdue},
                    "period": scope_period,
                    "source": "exception_pool_items",
                    "updated_at": updated_at,
                    "caliber_version": CALIBER_VERSION,
                },
            },
            "breakdown": {
                "automated_handling": breakdown_counts["automated_handling"],
                "first_pass": breakdown_counts["first_pass"],
                "formal_completion": breakdown_counts["formal_completion"],
                "exception": breakdown_counts["exception"],
                "manual_change": breakdown_counts["manual_change"],
                "rejection": breakdown_counts["rejection"],
                "straight_through": breakdown_counts["straight_through"],
            },
            "exclusions": {
                "straight_through_rate": {
                    "excluded_documents": submitted_count - breakdown_counts["straight_through"],
                    "reasons": exclusion_reasons,
                    "reason_labels": EXCLUSION_REASON_LABELS,
                }
            },
            "counts": {
                "submitted_documents": submitted_count,
                "straight_through_documents": breakdown_counts["straight_through"],
                "automated_handling_documents": breakdown_counts["automated_handling"],
                "first_pass_documents": breakdown_counts["first_pass"],
                "formal_completion_documents": breakdown_counts["formal_completion"],
                "manual_change_documents": breakdown_counts["manual_change"],
                "rejection_documents": breakdown_counts["rejection"],
                "exception_documents": breakdown_counts["exception"],
                "documents_in_scope": len(docs),
            },
            "sample_ledger": sample_ledger,
            "by_document_type": groups_by_type,
            "by_period": groups_by_period,
            "by_company": groups_by_company,
            "by_book": groups_by_book,
            "by_process_version": groups_by_version,
            "definitions": METRIC_DEFINITIONS,
            "caliber_history": CALIBER_HISTORY,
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
        updated_at = now_dt.isoformat()
        scope_period = period or "全部"
        return {
            "company_id": company_id,
            "book_id": book_id,
            "document_type": document_type,
            "period": period,
            "caliber_version": CALIBER_VERSION,
            "caliber_history": CALIBER_HISTORY,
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
                    "自动直通率",
                    0,
                    0,
                    "accounting_document_events / accounting_document_vouchers / "
                    "document_exception_records / ledger source rows",
                    period=scope_period,
                    updated_at=updated_at,
                ),
                "automated_handling_rate": _ratio_metric(
                    "automated_handling_rate",
                    "自动处理率（至强制复核前）",
                    0,
                    0,
                    "accounting_document_events / ledger source rows",
                    period=scope_period,
                    updated_at=updated_at,
                ),
                "first_pass_rate": _ratio_metric(
                    "first_pass_rate",
                    "一次通过率",
                    0,
                    0,
                    "accounting_document_events / document_exception_records",
                    period=scope_period,
                    updated_at=updated_at,
                ),
                "formal_completion_rate": _ratio_metric(
                    "formal_completion_rate",
                    "正式完成率",
                    0,
                    0,
                    "accounting_document_vouchers",
                    period=scope_period,
                    updated_at=updated_at,
                ),
                "exception_rate": _ratio_metric(
                    "exception_rate",
                    "异常率",
                    0,
                    0,
                    "document_exception_records",
                    period=scope_period,
                    updated_at=updated_at,
                ),
                "manual_change_rate": _ratio_metric(
                    "manual_change_rate",
                    "人工改动率",
                    0,
                    0,
                    "accounting_document_events / ledger source rows",
                    period=scope_period,
                    updated_at=updated_at,
                ),
                "rejection_rate": _ratio_metric(
                    "rejection_rate",
                    "驳回率",
                    0,
                    0,
                    "accounting_document_events",
                    period=scope_period,
                    updated_at=updated_at,
                ),
                "process_elapsed_minutes": {
                    "code": "process_elapsed_minutes",
                    "label": "流程历时（分钟）",
                    "value": 0.0,
                    "numerator": 0.0,
                    "denominator": 0,
                    "unit": "minutes_total",
                    "display": "0.0 分钟",
                    "document_count": 0,
                    "data_status": "insufficient_evidence",
                    "measure": "process_elapsed",
                    "is_labour_time": False,
                    "period": scope_period,
                    "source": "accounting_document_events",
                    "updated_at": updated_at,
                    "caliber_version": CALIBER_VERSION,
                },
                "effective_work_minutes": {
                    "code": "effective_work_minutes",
                    "label": "有效工时（分钟）",
                    "value": None,
                    "numerator": None,
                    "denominator": 0,
                    "unit": "minutes_total",
                    "display": "—",
                    "data_status": "insufficient_evidence",
                    "display_reason": "缺少任务开始/暂停/恢复/完成事件与人工抽样核对证据，有效工时留空",
                    "waiting_seconds_by_category": {key: None for key in WAIT_CATEGORIES},
                    "period": scope_period,
                    "source": "worktime_samples",
                    "updated_at": None,
                    "caliber_version": CALIBER_VERSION,
                },
                "manual_minutes": {
                    "code": "manual_minutes",
                    "label": "人工处理分钟（历史名称，实为流程历时）",
                    "value": 0.0,
                    "numerator": 0.0,
                    "denominator": 0,
                    "unit": "minutes_total",
                    "display": "0.0 分钟",
                    "document_count": 0,
                    "measure": "process_elapsed",
                    "is_labour_time": False,
                    "deprecated": True,
                    "deprecated_alias_of": "process_elapsed_minutes",
                    "period": scope_period,
                    "source": "accounting_document_events",
                    "updated_at": updated_at,
                    "caliber_version": CALIBER_VERSION,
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
                    "period": scope_period,
                    "source": "exception_pool_items / accounting_documents / accounting_document_vouchers",
                    "updated_at": updated_at,
                    "caliber_version": CALIBER_VERSION,
                },
                "overdue_count": {
                    "code": "overdue_count",
                    "label": "超时数",
                    "value": 0,
                    "unit": "count",
                    "display": "0",
                    "components": {"pool_overdue": 0},
                    "period": scope_period,
                    "source": "exception_pool_items",
                    "updated_at": updated_at,
                    "caliber_version": CALIBER_VERSION,
                },
            },
            "breakdown": {
                "automated_handling": 0,
                "first_pass": 0,
                "formal_completion": 0,
                "exception": 0,
                "manual_change": 0,
                "rejection": 0,
                "straight_through": 0,
            },
            "exclusions": {
                "straight_through_rate": {
                    "excluded_documents": 0,
                    "reasons": {key: 0 for key in EXCLUSION_REASON_LABELS},
                    "reason_labels": EXCLUSION_REASON_LABELS,
                }
            },
            "counts": {
                "submitted_documents": 0,
                "straight_through_documents": 0,
                "automated_handling_documents": 0,
                "first_pass_documents": 0,
                "formal_completion_documents": 0,
                "manual_change_documents": 0,
                "rejection_documents": 0,
                "exception_documents": 0,
                "documents_in_scope": 0,
            },
            "sample_ledger": [],
            "by_document_type": [],
            "by_period": [],
            "by_company": [],
            "by_book": [],
            "by_process_version": [],
            "definitions": METRIC_DEFINITIONS,
            "caliber_history": CALIBER_HISTORY,
            "telemetry": {
                "event_count": 0,
                "by_type": {},
                "note": "埋点仅用于观测；指标由单据事件与异常池事实重算，埋点缺失或失败不影响指标与业务",
            },
            "source": "document_events",
            "computed_at": now(),
        }
