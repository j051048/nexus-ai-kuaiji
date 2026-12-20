"""Aggregate existing work and submission evidence inside the authorized snapshot."""

from contextlib import nullcontext
from datetime import datetime, timezone

from ..exception_pool.metrics import AutomationMetricsService, CALIBER_VERSION
from ..tax.workload import current_papers

COUNTS = ("automated_handling", "manual_change", "first_pass", "rejection")
ROLES = ("accounting", "cashier", "tax", "supervisor", "archive")


class _ReadSnapshot:
    """Reuse the portfolio transaction so a concurrent update cannot split the report."""

    def __init__(self, connection, actor):
        self.connection, self.actor = connection, actor

    def transaction(self, *, actor):
        if actor != self.actor:
            raise ValueError("统计身份不一致")
        return nullcontext(self.connection)


def _rates(counts):
    total = counts["submitted"]
    return {
        **counts,
        **{key + "_rate": round(counts[key] / total, 4) if total else None for key in COUNTS},
    }


def _roles(conn, book, period, company_id, firm_id, metrics, papers):
    # Count business objects, never clicks. A superseded version of a workpaper
    # or monthly delivery package cannot create an outstanding task.
    args = (book["book_id"], period, company_id, firm_id)
    payment = conn.execute(
        "SELECT COUNT(*) AS volume, COUNT(CASE WHEN status IN ('imported','exception') "
        "THEN 1 END) AS pending FROM payment_ledger_entries "
        "WHERE book_id=? AND period=? AND company_id=? AND firm_id=?",
        args,
    ).fetchone()
    delivery = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM archive_packages a WHERE a.source_package_id=p.id "
        "AND a.book_id=p.book_id AND a.firm_id=p.firm_id AND a.company_id=p.company_id "
        "AND a.period=p.period) AS archived FROM monthly_delivery_packages p "
        "WHERE p.book_id=? AND p.period=? AND p.company_id=? AND p.firm_id=? "
        "ORDER BY p.version DESC LIMIT 1",
        args,
    ).fetchone()
    return {
        "accounting": {
            "volume": book["draft_count"],
            "pending": book["draft_count"] - book["reviewed_drafts"],
        },
        "cashier": {"volume": payment["volume"], "pending": payment["pending"]},
        "tax": {
            "volume": int(book["book_id"] in papers),
            "pending": int(papers.get(book["book_id"], False)),
        },
        "supervisor": {
            "volume": metrics["counts"]["submitted_documents"],
            "pending": metrics["metrics"]["pending_count"]["components"][
                "documents_awaiting_review"
            ],
        },
        "archive": {
            "volume": int(bool(delivery)),
            "pending": int(bool(delivery) and not delivery["archived"]),
        },
    }


def enrich_workload(conn, actor, period, items):
    metrics = AutomationMetricsService(_ReadSnapshot(conn, actor))
    as_of = datetime.now(timezone.utc).isoformat()
    papers = current_papers(
        conn,
        actor.firm_id,
        period,
        {b["book_id"]: item["company_id"] for item in items for b in item["books"]},
    )
    for item in items:
        books = item["books"]
        for book in books:
            # The cohort is the selected accounting period, including later
            # submissions against that period, not the server's calendar month.
            report = metrics.compute(
                actor,
                company_id=item["company_id"],
                book_id=book["book_id"],
                period=period,
                date_from="2000-01-01T00:00:00+00:00",
                date_to=as_of,
            )
            book["roles"] = _roles(
                conn, book, period, item["company_id"], actor.firm_id, report, papers
            )
            book["automation"] = _rates(
                {
                    "submitted": report["counts"]["submitted_documents"],
                    **{key: report["breakdown"][key] for key in COUNTS},
                }
            )
            book["pending"] = report["metrics"]["pending_count"]["value"]
            book["overdue"] = report["metrics"]["overdue_count"]["value"]
        item["roles"] = {
            role: {
                key: sum(book["roles"][role][key] for book in books)
                for key in ("volume", "pending")
            }
            for role in ROLES
        }
        item["automation"] = _rates(
            {key: sum(book["automation"][key] for book in books) for key in ("submitted", *COUNTS)}
        )
        for key in ("pending", "overdue"):
            item[key] = sum(book[key] for book in books)
        item["as_of"] = as_of
        item["caliber_version"] = CALIBER_VERSION
