"""Deactivation gate: block stopping T+ (switching authority back to ours)
until every book has a signed monthly reconciliation whose latest run has zero
differences, no task's latest run carries unresolved differences, and every
signed monthly run is still fresh against the current ledger, opening binding
and external source version (OPT03).
"""

from __future__ import annotations

from ..accounting.service import fingerprint
from .freshness import evaluate_run_freshness

GATE_NOTE = (
    "停用 T+ 记账（切回本系统账簿）要求全部账套的月度对账差异归零、已独立签认，"
    "且签认后来源范围/版本未发生变化（过期须重新对账并重新签认）"
)


def _signoff_integrity_ok(task, run, signoff) -> bool:
    if signoff is None:
        return False
    if (
        signoff["run_sha256"] != run["report_sha256"]
        or int(signoff["diff_count_at_signoff"]) != 0
        or signoff["signed_by"] != task["signed_by"]
    ):
        return False
    expected = fingerprint(
        {
            "task_id": task["id"],
            "run_id": run["id"],
            "run_sha256": run["report_sha256"],
            "diff_count_at_signoff": 0,
            "signed_by": signoff["signed_by"],
            "signed_at": signoff["signed_at"],
            "note": signoff["note"],
        }
    )
    return expected == signoff["signature_sha256"]


def deactivation_gate(conn, firm_id: str, company_id: str) -> dict:
    books = conn.execute(
        "SELECT id, name, period, firm_id, company_id FROM books "
        "WHERE firm_id=? AND company_id=? ORDER BY id",
        (firm_id, company_id),
    ).fetchall()
    books_without_monthly: list[dict] = []
    unsigned_monthly: list[dict] = []
    unresolved_diff: list[dict] = []
    stale_recon: list[dict] = []
    details: list[dict] = []
    for book in books:
        tasks = conn.execute(
            "SELECT * FROM tplus_recon_tasks WHERE firm_id=? AND company_id=? AND book_id=? "
            "ORDER BY frequency, scope_key, source_type, id",
            (firm_id, company_id, book["id"]),
        ).fetchall()
        monthly = [task for task in tasks if task["frequency"] == "monthly"]
        book_ok = True
        if not monthly:
            books_without_monthly.append({"book_id": book["id"], "book_name": book["name"]})
            book_ok = False
        signed_monthly = 0
        for task in tasks:
            latest_run_id = task["latest_run_id"]
            if latest_run_id is None:
                if task["frequency"] == "monthly":
                    unsigned_monthly.append(
                        {
                            "task_id": task["id"],
                            "scope_key": task["scope_key"],
                            "source_type": task["source_type"],
                            "reason": "尚未创建对账运行",
                        }
                    )
                    book_ok = False
                continue
            run = conn.execute(
                "SELECT * FROM tplus_recon_runs "
                "WHERE id=? AND firm_id=? AND company_id=? AND task_id=?",
                (latest_run_id, firm_id, company_id, task["id"]),
            ).fetchone()
            if run is None or run["status"] != "balanced" or int(run["diff_count"]) > 0:
                unresolved_diff.append(
                    {
                        "task_id": task["id"],
                        "run_id": latest_run_id,
                        "frequency": task["frequency"],
                        "scope_key": task["scope_key"],
                        "source_type": task["source_type"],
                        "diff_count": int(run["diff_count"]) if run is not None else None,
                    }
                )
                book_ok = False
                continue
            if task["frequency"] == "monthly":
                signoff = conn.execute(
                    "SELECT * FROM tplus_recon_signoffs WHERE run_id=? AND task_id=? "
                    "AND firm_id=? AND company_id=?",
                    (run["id"], task["id"], firm_id, company_id),
                ).fetchone()
                if (
                    signoff is None
                    or task["status"] != "signed"
                    or task["signed_run_id"] != run["id"]
                ):
                    unsigned_monthly.append(
                        {
                            "task_id": task["id"],
                            "run_id": run["id"],
                            "scope_key": task["scope_key"],
                            "source_type": task["source_type"],
                            "reason": "最新对账结果尚未独立签认",
                        }
                    )
                    book_ok = False
                    continue
                if not _signoff_integrity_ok(task, run, signoff):
                    stale_recon.append(
                        {
                            "task_id": task["id"],
                            "run_id": run["id"],
                            "frequency": task["frequency"],
                            "scope_key": task["scope_key"],
                            "source_type": task["source_type"],
                            "signed_by": task["signed_by"],
                            "signed_at": task["signed_at"],
                            "freshness": None,
                            "reasons": [
                                {
                                    "code": "signoff_integrity_failed",
                                    "label": "签认记录指纹校验失败，须重新对账并独立签认",
                                    "detail": "signoff signature/run_sha256 mismatch",
                                }
                            ],
                            "action": "rerun_recon",
                            "action_label": "重新对账",
                        }
                    )
                    book_ok = False
                    continue
                state = evaluate_run_freshness(conn, run, task, book)
                if not state["fresh"]:
                    stale_recon.append(
                        {
                            "task_id": task["id"],
                            "run_id": run["id"],
                            "frequency": task["frequency"],
                            "scope_key": task["scope_key"],
                            "source_type": task["source_type"],
                            "signed_by": task["signed_by"],
                            "signed_at": task["signed_at"],
                            "freshness": state,
                            "reasons": state["reasons"],
                            "action": state["action"],
                            "action_label": state["action_label"],
                        }
                    )
                    book_ok = False
                    continue
                signed_monthly += 1
        details.append(
            {
                "book_id": book["id"],
                "book_name": book["name"],
                "ok": book_ok,
                "monthly_task_count": len(monthly),
                "signed_monthly_count": signed_monthly,
                "task_count": len(tasks),
                "stale_recon_count": sum(
                    1 for item in stale_recon if item["task_id"] in {t["id"] for t in tasks}
                ),
            }
        )
    items = [
        {
            "code": "books_without_monthly_recon",
            "label": "尚无月度双轨对账的账套",
            "count": len(books_without_monthly),
            "ok": not books_without_monthly,
            "hint": "每个账套至少建立一个月的月度 T+ 对账任务",
        },
        {
            "code": "unsigned_monthly_recon",
            "label": "未完成独立签认的月度对账",
            "count": len(unsigned_monthly),
            "ok": not unsigned_monthly,
            "hint": "月度对账差异归零后须由独立复核人签认",
        },
        {
            "code": "unresolved_recon_differences",
            "label": "最新对账仍存在差异的任务",
            "count": len(unresolved_diff),
            "ok": not unresolved_diff,
            "hint": "差异未归零前不允许停用 T+ 记账",
        },
        {
            "code": "stale_signed_recon",
            "label": "签认后来源变化、须重新对账签认的月度对账",
            "count": len(stale_recon),
            "ok": not stale_recon,
            "hint": "签认后我方账簿（补记/冲销/期初修订）或 T+ 来源版本发生变化时，须重新对账并独立签认后再停用 T+",
        },
    ]
    return {
        "ok": all(item["ok"] for item in items),
        "items": items,
        "books": details,
        "unsigned_monthly": unsigned_monthly,
        "unresolved_diff": unresolved_diff,
        "stale_recon": stale_recon,
        "books_without_monthly": books_without_monthly,
        "note": GATE_NOTE,
    }
