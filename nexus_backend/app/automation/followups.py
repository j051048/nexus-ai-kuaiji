"""Local-only continuations. The existing company transaction is the execution fence.

The dispatcher sees no files or amounts. After discovery, the actor-bound transaction
rechecks the row, computes suggestions and marks it complete in one commit. A crash
rolls all three back. Only pre-authorized draft resumes use the draft service's own
transaction and attempt key. No model or external actions belong here.
"""

import json
import logging
from uuid import uuid4

from ..accounting.domain import AccountingError, Actor
from ..accounting.service import now

logger = logging.getLogger(__name__)

RULES = {
    "invoice": "invoice-standard-mapping.v1",
    "bank_import": "bank-exact-five-fields.v1",
    "bank_intake": "receipt-recheck.v1",
    "auto_draft": "document-classification.v1",
}


def enqueue(conn, actor, book, kind, source_id, version):
    from ..exception_pool.inspections import schedule

    schedule(conn, actor, book)
    at = now()
    conn.execute(
        "INSERT INTO automation_followups(id,firm_id,company_id,book_id,period,kind,"
        "source_id,source_version,rule_version,created_by,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(firm_id,company_id,book_id,kind,source_id,source_version,rule_version) DO NOTHING",
        (
            "afu_" + uuid4().hex,
            actor.firm_id,
            book["company_id"],
            book["id"],
            book["period"],
            kind,
            source_id,
            str(version),
            RULES[kind],
            actor.user_id,
            at,
            at,
        ),
    )


def _dispatch(db, stop_id=None, *, job_id=None):
    conn = db.connect()
    try:
        if db.is_postgres:
            conn.begin(write=bool(stop_id), role="accounting_worker")
        else:
            conn.execute("BEGIN IMMEDIATE" if stop_id else "BEGIN")
        if stop_id:
            conn.execute(
                "UPDATE automation_followups SET state='attention',updated_at=? "
                "WHERE id=? AND state='queued'",
                (now(), stop_id),
            )
            conn.commit()
            return None
        head = conn.execute(
            "SELECT id,firm_id,company_id,created_by FROM automation_followups "
            "WHERE state='queued' "
            + ("AND id=? " if job_id else "")
            + "ORDER BY created_at,id LIMIT 1",
            (job_id,) if job_id else (),
        ).fetchone()
        conn.commit()
        return head
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finish(conn, task_id, summary):
    result = conn.execute(
        "UPDATE automation_followups SET state='done',summary_json=?,updated_at=? "
        "WHERE id=? AND state='queued'",
        (json.dumps(summary), now(), task_id),
    )
    if result.rowcount != 1:
        raise AccountingError("核对任务状态已变化，请重新查看", 409)


def validate_auto(conn, service, book, suggestion):
    task = conn.execute(
        "SELECT * FROM automation_followups WHERE book_id=? AND kind='auto_draft' "
        "AND source_id=? AND state='queued'",
        (book["id"], suggestion["id"]),
    ).fetchone()
    settings = service._settings_view(service._settings_row(conn, book["id"]), book["id"])
    document = json.loads(suggestion["payload_json"]).get("document") or {}
    if (
        not task
        or book["period_status"] != "open"
        or task["period"] != book["period"]
        or task["rule_version"] != suggestion["rule_id"]
        or suggestion["level"] != "L3"
        or task["source_version"] != str(settings["version"])
        or not settings["l3_enabled"]
        or document.get("document_type") not in settings["l3_whitelist"]
    ):
        raise AccountingError("自动草稿授权或来源已变化，请人工核对", 409)


def recheck_document(conn, service, book, suggestion):
    """Do not create from a retired template, changed mapping or stale classification."""
    run = conn.execute(
        "SELECT request_json FROM automation_runs WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
        (suggestion["run_id"], book["id"], book["firm_id"], book["company_id"]),
    ).fetchone()
    if not run:
        raise AccountingError("找不到原始建议，请重新核对", 409)
    data = json.loads(run["request_json"])
    if (
        data.pop("task_type", None) != "document_classification"
        or data.get("book_id") != book["id"]
    ):
        raise AccountingError("原单据范围已变化，请人工核对", 409)
    items, _ = service._evaluate_document(conn, book, service._settings_row(conn, book["id"]), data)
    if (
        len(items) != 1
        or items[0]["decision"] != "auto_suggest"
        or items[0]["dedup_key"] != suggestion["dedup_key"]
        or items[0]["rule_id"] != suggestion["rule_id"]
        or items[0]["payload"] != json.loads(suggestion["payload_json"])
    ):
        raise AccountingError("单据来源、科目或摊销模板已变化，请重新核对", 409)


def finish_auto(conn, service, suggestion, at):
    task = conn.execute(
        "SELECT id FROM automation_followups WHERE kind='auto_draft' AND "
        "source_id=? AND book_id=? AND state='queued'",
        (suggestion["id"], suggestion["book_id"]),
    ).fetchone()
    if not task:
        return
    _finish(conn, task["id"], {"total": 1, "draft": 1})
    run = conn.execute(
        "SELECT result_json FROM automation_runs WHERE id=?", (suggestion["run_id"],)
    ).fetchone()
    result = json.loads(run["result_json"])
    current = service._view(suggestion)
    result["suggestions"] = [
        current if x["id"] == current["id"] else x for x in result["suggestions"]
    ]
    result["l3_auto_drafts"].append(
        {
            "suggestion_id": current["id"],
            "status": "confirmed",
            "result": current["result"],
            "error": None,
        }
    )
    result["summary"]["l3_auto_draft_count"] = len(result["l3_auto_drafts"])
    conn.execute(
        "UPDATE automation_runs SET result_json=?,finished_at=? WHERE id=?",
        (json.dumps(result, ensure_ascii=False), at, suggestion["run_id"]),
    )


def _evaluate(service, conn, actor, book, task):
    kind, source, version = task["kind"], task["source_id"], task["source_version"]
    if kind == "invoice":
        batch = conn.execute(
            "SELECT sha256 FROM invoice_import_batches WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
            (source, book["id"], actor.firm_id, book["company_id"]),
        ).fetchone()
        if not batch or batch["sha256"] != version:
            raise AccountingError("发票来源已变化", 409)
        data = {"book_id": book["id"], "batch_id": source}

        def evaluate(c, b, _settings):
            return service._evaluate_invoice(c, b, data)

        result, _ = service._record_task(
            conn, actor, book, "invoice_voucher", data, task["id"], evaluate
        )
        stats = result["summary"]
        skipped = stats["skipped"]
        manual = sum(s["status"] == "manual_review" for s in result["suggestions"])
        return {
            "total": stats["rows_total"],
            "manual": manual,
            "suggested": len(result["suggestions"]) - manual,
            "skipped": sum(skipped.values()),
            "duplicates": skipped["duplicate"],
            "run_id": result["run"]["id"],
        }
    from ..writeoff.recheck import process_bank

    stats = process_bank(conn, actor, book, kind, source, version, service.db)
    ids = stats.pop("receipt_ids", [])
    if ids:
        scope = set(ids)

        def evaluate_bank(c, b, _settings):
            return service._evaluate_bank(c, b, {"receipt_ids": scope})

        run, _ = service._record_task(
            conn,
            actor,
            book,
            "bank_match",
            {"book_id": book["id"], "import_id": source},
            task["id"],
            evaluate_bank,
        )
        stats["run_id"] = run["run"]["id"]
    return stats


def process_one(db, *, job_id=None):
    from .service import AutomationService

    job = _dispatch(db, job_id=job_id)
    if not job:
        return False
    actor = Actor(job["created_by"], job["firm_id"])
    service = AutomationService(db)
    try:
        with db.transaction(
            write=True, actor=actor, company_id=job["company_id"], write_scope="company"
        ) as conn:
            task = conn.execute(
                "SELECT * FROM automation_followups WHERE id=? AND firm_id=? AND company_id=? AND created_by=?",
                (job["id"], actor.firm_id, job["company_id"], actor.user_id),
            ).fetchone()
            if not task:
                raise AccountingError("任务已不可访问", 403)
            if task["state"] != "queued":
                return False
            book = service.access.book(conn, actor, task["book_id"], "edit")
            if (
                book["company_id"] != task["company_id"]
                or book["period"] != task["period"]
                or book["period_status"] != "open"
                or RULES[task["kind"]] != task["rule_version"]
            ):
                raise AccountingError("期间或规则已变化", 409)
            if task["kind"] != "auto_draft":
                summary = _evaluate(service, conn, actor, book, task)
                service.access.book(conn, actor, task["book_id"], "edit")
                _finish(conn, task["id"], summary)
                return True
        service._confirm(
            actor,
            task["source_id"],
            expected_version=1,
            note="恢复中断的白名单草稿",
            source="L3_whitelist",
        )
    except AccountingError:
        _dispatch(db, job["id"])
    except Exception as exc:
        # The actor transaction has rolled back. Do not block unrelated jobs
        # behind malformed local data or log the original exception payload.
        logger.warning("自动核对转人工，任务 %s，错误类型 %s", job["id"], type(exc).__name__)
        _dispatch(db, job["id"])
    return True
