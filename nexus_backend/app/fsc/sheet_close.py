"""Month-end and period freeze controls for industry originals."""

from collections import defaultdict
import json

from ..accounting.domain import AccountingError
from .industry_period import posting_basis


def sheet_is_open(conn, book) -> bool:
    return (
        book["period_status"] == "open"
        and not conn.execute(
            "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
            (book["id"], book["period"]),
        ).fetchone()
    )


def assert_sheet_open(conn, book):
    if not sheet_is_open(conn, book):
        raise AccountingError("本期已结账或已内部锁期，不能登记、确认原表或制单", 409)


def _postings(conn, book):
    from .sheet_vouchers import ORIGIN

    by_batch = defaultdict(list)
    rows = conn.execute(
        "SELECT s.external_id,s.fingerprint,s.amount_cents,d.id AS draft_id,d.version,"
        "d.status AS draft_status,v.id AS voucher_id,v.status AS voucher_status,"
        "v.review_mode,v.review_maker_id,v.review_reviewer_id "
        "FROM sources s JOIN drafts d ON d.source_id=s.id AND d.book_id=s.book_id "
        "LEFT JOIN vouchers v ON v.book_id=d.book_id AND v.source_kind='draft' "
        "AND v.source_id=d.id AND v.period=? "
        "WHERE s.book_id=? AND s.source_kind='business' AND s.external_id LIKE ? "
        "ORDER BY s.external_id,d.id,v.id",
        (book["period"], book["id"], "fsc-original:%"),
    ).fetchall()
    for row in rows:
        if match := ORIGIN.fullmatch(row["external_id"]):
            by_batch[match[1]].append(dict(row))
    return by_batch


def _pending(record, postings):
    from .imports import FscImportService
    from .sheet_vouchers import _check_binding

    if record["status"] == "draft":
        return "待独立确认"
    if not record["confirmed_by"] or record["confirmed_by"] in (
        record["created_by"],
        record["maker"],
    ):
        return "缺少独立确认"
    data = FscImportService.sheet_data(record)
    if (
        data["recipe"] == "media_followup"
        and record["has_original"]
        and not postings
        and not record["issuance"]
    ):
        # Receipt-only sheets still need the independent confirmation checked above.
        return None
    if data.get("voucher_blocker") or not record["has_original"]:
        return "请核查原件和制单依据"
    groups = posting_basis(data)["groups"]
    detail = record["issuance"]
    if not detail:
        return "待制单"
    detail = detail if isinstance(detail, dict) else json.loads(detail)
    if not groups or len(detail["ids"]) != len(groups):
        return "制单分组不完整"
    posted = set()
    for item in postings:
        index = _check_binding(item, item["draft_id"], detail)
        if index in posted or item["amount_cents"] != groups[index]["total_cents"]:
            return "制单分组与原表不一致"
        if (
            item["draft_status"] in ("approved", "exported")
            and item["voucher_status"] == "posted"
            and item["review_mode"] == "independent"
            and item["review_maker_id"]
            and item["review_reviewer_id"]
            and item["review_maker_id"] != item["review_reviewer_id"]
        ):
            posted.add(index)
    if len(posted) != len(groups):
        return f"{len(groups) - len(posted)} 组未记账"
    return None


def sheet_check(conn, book):
    """Seal the active posting batches, including the gap before any draft exists."""
    from .imports import _digest
    from .sheet_vouchers import LABELS

    rows = conn.execute(
        "SELECT e.*,d.actor_id AS maker,d.detail_json AS issuance,"
        "EXISTS(SELECT 1 FROM fsc_import_envelope_events f WHERE f.envelope_id=e.id "
        "AND f.event='sheet.original' AND f.actor_id=e.created_by) AS has_original "
        "FROM fsc_import_envelopes e JOIN books b ON b.id=e.book_id AND b.company_id=e.company_id "
        "AND b.firm_id=e.firm_id AND b.period=e.period "
        "LEFT JOIN fsc_import_envelope_events d ON d.envelope_id=e.id AND d.event='sheet.drafts' "
        "WHERE b.id=? AND b.period=? AND e.source_system='industry_original' "
        "AND e.status IN ('draft','confirmed') AND e.source_object NOT IN ('taxi_ledger','utilities') "
        "ORDER BY e.id,d.id",
        (book["id"], book["period"]),
    ).fetchall()
    if not rows:
        return None
    postings = _postings(conn, book)
    evidence, pending = [], []
    for row in rows:
        batch = postings[row["id"]]
        evidence.append(
            [
                row[key]
                for key in (
                    "id",
                    "source_object",
                    "source_version",
                    "fingerprint",
                    "status",
                    "confirmed_by",
                    "has_original",
                    "maker",
                    "issuance",
                )
            ]
            + [batch]
        )
        try:
            reason = _pending(row, batch)
        except (AccountingError, ValueError, TypeError, KeyError, IndexError):
            reason = "核对记录异常，请核查原表、分组及凭证"
        if reason:
            pending.append(LABELS.get(row["source_object"], "行业") + "原表" + reason)
    return {
        "count": len(rows),
        "total": len(pending),
        "pending": pending,
        "fingerprint": _digest(evidence),
    }
