"""Monthly, read-only task facts for firm managers. No commands or evidence payloads."""

import re
from collections import defaultdict

from ..documents.month_end import current
from ..handoff.service import HandoffService
from ..operations.meter import MeterService
from ..operations.pricing import micro_decimal
from ..operations.service import HELD_STATES
from .domain import AccountingError
from .queries import inactive_source_sql


# Each group retains its own last activity. A later successful import must never
# mask a different file that still needs manual investigation.
_FACTS = """
, facts AS (
 SELECT b.id AS book_id,'bank' AS kind,
  CASE WHEN f.rejected_rows>0 THEN 'partial' WHEN f.exception_count>0 THEN 'exception'
    ELSE 'completed' END AS status, f.created_at AS stamp
 FROM scoped b JOIN writeoff_bank_files f ON f.book_id=b.id AND f.firm_id=b.firm_id AND f.company_id=b.company_id
 UNION ALL
 SELECT b.id,'bank','handoff',i.created_at FROM scoped b
 JOIN writeoff_intakes i ON i.book_id=b.id AND i.firm_id=b.firm_id AND i.company_id=b.company_id AND i.period=b.period
 WHERE NOT EXISTS (SELECT 1 FROM writeoff_bank_files x WHERE x.book_id=b.id AND x.firm_id=b.firm_id
   AND x.company_id=b.company_id AND x.kind=i.kind AND x.sha256=i.sha256)
 UNION ALL
 SELECT b.id,'bank',CASE WHEN i.state='completed' AND EXISTS (
   SELECT 1 FROM connector_import_rows r WHERE r.import_id=i.id AND r.firm_id=i.firm_id
     AND r.company_id=i.company_id AND r.state='accepted' AND r.code='exception'
 ) THEN 'exception' ELSE i.state END,COALESCE(i.finished_at,i.created_at)
 FROM scoped b JOIN connector_imports i ON i.book_id=b.id AND i.firm_id=b.firm_id AND i.company_id=b.company_id
 WHERE i.channel IN ('bank_receipt','bank_statement')
 UNION ALL
 SELECT b.id,'periodic',p.status,p.created_at FROM scoped b
 JOIN periodic_runs p ON p.book_id=b.id AND p.period=b.period
 WHERE substr(p.run_key,1,9)='workbook:'
 UNION ALL
 SELECT b.id,'voucher',d.status,COALESCE(d.exported_at,d.approved_at,p.updated_at)
 FROM scoped b JOIN drafts d ON d.book_id=b.id
 JOIN sources s ON s.book_id=d.book_id AND s.id=d.source_id
 LEFT JOIN draft_preparations p ON p.book_id=b.id AND p.draft_id=d.id
 WHERE NOT ({inactive})
 UNION ALL
 SELECT b.id,'posted_voucher',v.status,v.posted_at FROM scoped b
 JOIN vouchers v ON v.book_id=b.id AND v.firm_id=b.firm_id AND v.company_id=b.company_id AND v.period=b.period
 UNION ALL
 SELECT b.id,'tplus',
  CASE WHEN t.status='receipt_diff' AND EXISTS (
    SELECT 1 FROM tplus_export_receipt_items x WHERE x.batch_id=t.id AND x.batch_version=t.current_version
     AND x.firm_id=t.firm_id AND x.company_id=t.company_id AND x.result IN ('missing','amount_diff','extra')
     AND x.receipt_id=(SELECT r.id FROM tplus_export_receipts r WHERE r.batch_id=t.id
       AND r.batch_version=t.current_version ORDER BY r.received_at DESC,r.id DESC LIMIT 1)
  ) THEN 'unknown' WHEN t.status='exported' THEN 'awaiting' ELSE t.status END,t.updated_at
 FROM scoped b JOIN tplus_export_batches t ON t.book_id=b.id AND t.firm_id=b.firm_id
  AND t.company_id=b.company_id AND t.period=b.period
 UNION ALL
 SELECT b.id,r.task_type,COALESCE(s.status,'evaluated'),COALESCE(s.updated_at,r.finished_at)
 FROM scoped b JOIN automation_runs r ON r.book_id=b.id AND r.firm_id=b.firm_id AND r.company_id=b.company_id
 LEFT JOIN automation_suggestions s ON s.run_id=r.id AND s.book_id=b.id AND s.firm_id=b.firm_id AND s.company_id=b.company_id
 UNION ALL
 SELECT b.id,'exceptions',e.status,e.last_seen_at FROM scoped b
 JOIN exception_pool_items e ON e.book_id=b.id AND e.firm_id=b.firm_id AND e.company_id=b.company_id
 WHERE e.status<>'resolved'
)
SELECT book_id,kind,status,COUNT(*) AS total,MAX(stamp) AS last_at
FROM facts GROUP BY book_id,kind,status
"""

# Only fixed explanations are exposed. Notes, raw provider errors, file names,
# request JSON, private evidence and employee identifiers stay in the source.
_REASONS = {
    "partial": "有明细未通过解析，请核对被拒行。",
    "failed": "导入未完成，请核对模板和文件。",
    "exception": "导入记录有异常，请核对重复或匹配情况。",
    "handoff": "已收件，尚无解析结果，请经办人核对。",
    "blocked": "底稿校验未通过或已退回，请核对错误行。",
    "stale": "底稿依据或复核权限已变化，请重新核对。",
    "receipt_diff": "回执与导出批次不一致，请逐项核对。",
    "unknown": "缺少一致的结果，请人工核对原始回执，不重发。",
    "manual_review": "规则无法直接确定结果，请核对建议依据。",
    "confirm_failed": "建议确认失败，请检查原单和当前版本。",
    "open": "异常尚未处理，请核对来源。",
    "acknowledged": "已确认异常，尚未解决。",
    "in_progress": "异常处理中，请跟进处理结果。",
}


def _usage(conn, firm, period, companies, selection, args):
    records = defaultdict(list)
    carried = defaultdict(int)
    for row in conn.execute(
        "SELECT m.company_id,m.period,m.state,m.reserved_micro,m.confirmed_micro,m.estimated_micro,"
        "m.input_tokens,m.output_tokens FROM model_costs m "
        "JOIN companies c ON c.id=m.company_id AND c.status='active' "
        "JOIN firm_clients f ON f.company_id=c.id AND f.firm_id=m.firm_id AND f.status='active' "
        "WHERE f.firm_id=? AND (m.period=? OR (m.period<? AND m.state IN ('reserved','sent','uncertain')))"
        + selection,
        (firm, period, period, *args),
    ).fetchall():
        if row["period"] == period:
            records[row["company_id"]].append(row)
        elif row["state"] in HELD_STATES:
            carried[row["company_id"]] += row["reserved_micro"]
    for company in companies:
        cid = company["id"]
        rows = records[cid]
        charged = [r for r in rows if r["state"] != "released"]
        confirmed = [r["confirmed_micro"] for r in charged if r["confirmed_micro"] is not None]
        estimated = [
            r["estimated_micro"]
            for r in charged
            if r["confirmed_micro"] is None and r["estimated_micro"] is not None
        ]
        tokens = [
            r["input_tokens"] + r["output_tokens"]
            for r in charged
            if r["input_tokens"] is not None and r["output_tokens"] is not None
        ]
        yield dict(
            company_id=cid,
            company_name=company["name"],
            runs=len(rows),
            tokens=sum(tokens) if tokens else None,
            unknown_tokens=len(charged) - len(tokens),
            unknown_cost=len(charged) - len(confirmed) - len(estimated),
            confirmed=micro_decimal(sum(confirmed)) if confirmed else None,
            estimated=micro_decimal(sum(estimated)) if estimated else None,
            exposure=micro_decimal(MeterService.exposure(rows) + carried[cid]),
            carried=micro_decimal(carried[cid]),
            limit=micro_decimal(company["monthly_limit_micro"])
            if company["quota_enabled"]
            else None,
        )


def _handoffs(conn, service, actor, companies, books, period):
    handoff = HandoffService(service.db)
    pending = handoff._batch_pending(conn, actor) + handoff._notification_pending(conn, actor)
    for item in pending:
        scope, source = item["scope"], item["source"]
        if scope["company_id"] not in companies or scope["period"] != period:
            continue
        if scope["book_id"] and scope["book_id"] not in books:
            continue
        batch = source["kind"] == "batch_item"
        record = conn.execute(
            (
                "SELECT updated_at,error_code FROM batch_operation_items WHERE status='failed' "
                if batch
                else "SELECT updated_at,state FROM delivery_notifications WHERE state='unknown' "
            )
            + "AND id=? AND firm_id=? AND company_id=?",
            (source["id"], actor.firm_id, scope["company_id"]),
        ).fetchone()
        if record is None:
            continue
        unknown = not batch or "unknown" in (record["error_code"] or "").lower()
        yield dict(
            **{k: scope[k] for k in ("book_id", "book_name", "company_id", "company_name")},
            source=source,
            kind="batch" if batch else "notification",
            status="unknown" if unknown else "failed",
            attention=True,
            last_at=record["updated_at"],
            total=1,
            reason=(_REASONS["unknown"] if unknown else "批量任务失败，请核对来源和失败原因。")
            + handoff._with_assignment(conn, item)["label"],
        )


def operations(service, actor, period, company_id=None):
    if not isinstance(period, str) or not re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", period):
        raise AccountingError("请选择有效的查询月份", 422)
    with service.db.transaction(actor=actor) as conn:
        service.access.require_manager(conn, actor)
        firm = actor.firm_id
        selection, args = (" AND c.id=?", (company_id,)) if company_id is not None else ("", ())
        active = (
            " FROM companies c JOIN firm_clients f ON f.company_id=c.id "
            "LEFT JOIN model_company_policies p ON p.company_id=c.id AND p.firm_id=f.firm_id "
            "WHERE c.status='active' AND f.status='active' AND f.firm_id=?" + selection
        )
        companies = conn.execute(
            "SELECT c.id,c.name,p.monthly_limit_micro,p.quota_enabled"
            + active
            + " ORDER BY c.name,c.id",
            (firm, *args),
        ).fetchall()
        if company_id is not None and not companies:
            raise AccountingError("单位不存在或无权访问", 404)
        usage = list(_usage(conn, firm, period, companies, selection, args))
        cte = (
            "WITH units AS (SELECT c.id,c.name,f.firm_id" + active + "), scoped AS ("
            "SELECT b.id,b.name,b.company_id,b.firm_id,b.period,u.name AS company_name "
            "FROM books b JOIN units u ON b.company_id=u.id AND b.firm_id=u.firm_id WHERE b.period=?) "
        )
        params = (firm, *args, period)
        books = {
            r["id"]: dict(r) for r in conn.execute(cte + "SELECT * FROM scoped", params).fetchall()
        }
        tasks = []
        present = set()

        def add(book_id, kind, status, last_at=None, total=0):
            book = books[book_id]
            present.add((book_id, kind))
            tasks.append(
                dict(
                    company_id=book["company_id"],
                    company_name=book["company_name"],
                    book_id=book_id,
                    book_name=book["name"],
                    kind=kind,
                    status=status,
                    total=total,
                    last_at=last_at,
                    attention=status in _REASONS,
                    reason=_REASONS.get(status, ""),
                )
            )

        facts = _FACTS.format(inactive=inactive_source_sql(service.db.dialect))
        for row in conn.execute(cte + facts, params).fetchall():
            add(**dict(row))
        for row in conn.execute(
            cte
            + """SELECT e.book_id,e.kind,e.revision,e.actor_id,e.created_at,e.digest,e.step,e.result_json
            FROM scoped b JOIN month_end_evidence e ON e.book_id=b.id AND e.company_id=b.company_id
              AND e.firm_id=b.firm_id AND e.period=b.period AND e.kind='workbook'
            WHERE e.revision=(SELECT MAX(x.revision) FROM month_end_evidence x
              WHERE x.book_id=b.id AND x.kind=e.kind)""",
            params,
        ).fetchall():
            bid = row["book_id"]
            latest = current(conn, books[bid], row)
            add(bid, "accrual", latest["status"], row["created_at"], 1)
        for bid in books:
            for kind in ("bank", "accrual", "voucher", "tplus"):
                if (bid, kind) not in present:
                    add(bid, kind, "empty")
        tasks.extend(_handoffs(conn, service, actor, {c["id"] for c in companies}, books, period))
        tasks.sort(key=lambda r: (r["attention"], r["last_at"] or ""), reverse=True)
        return dict(period=period, company_id=company_id, usage=usage, tasks=tasks)
