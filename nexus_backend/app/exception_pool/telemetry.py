"""Best-effort automation metric event recording.

Telemetry is observational only: each event is appended in its own
company-scoped transaction and every failure is logged and swallowed so the
business transition that triggered the event is never blocked or altered.
Metric definitions are documented in ``docs/B8_B9_EXCEPTION_POOL_METRICS_20261216.md``
and the aggregation in :mod:`app.exception_pool.metrics` recomputes every number
from these events plus the original business records.
"""

import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

logger = logging.getLogger(__name__)

METRIC_EVENT_TYPES = (
    "document_submitted",
    "document_approved",
    "document_rejected",
    "document_cancelled",
    "document_exception_recorded",
    "voucher_requested",
    "voucher_posted",
    "voucher_withdrawn",
    "voucher_reversal_requested",
    "voucher_reversal_posted",
    "pool_item_collected",
    "pool_item_assigned",
    "pool_item_claimed",
    "pool_item_resolved",
    "pool_item_reopened",
)


def record_metric_event(
    db,
    actor,
    *,
    event_type,
    object_type,
    object_id,
    firm_id,
    company_id,
    book_id=None,
    document_type=None,
    period=None,
    occurred_at=None,
    dedup_key=None,
    payload=None,
):
    """Append one automation metric event; never raise.

    Returns True when the event was written (or already present for the same
    dedup key), False when it could not be recorded. Callers must not depend
    on the return value for business correctness.
    """
    if event_type not in METRIC_EVENT_TYPES or not firm_id or not company_id:
        logger.warning("ignored unknown automation metric event %r", event_type)
        return False
    try:
        at = occurred_at or datetime.now(timezone.utc).isoformat()
        key = dedup_key or f"{event_type}:{uuid4().hex}"
        body = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
        with db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            conn.execute(
                "INSERT INTO automation_metric_events "
                "(id, firm_id, company_id, book_id, event_type, object_type, object_id, "
                "document_type, period, actor_id, occurred_at, dedup_key, payload_json, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(dedup_key) DO NOTHING",
                (
                    uuid4().hex,
                    firm_id,
                    company_id,
                    book_id,
                    event_type,
                    object_type,
                    object_id,
                    document_type,
                    period,
                    getattr(actor, "user_id", None),
                    at,
                    key,
                    body,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return True
    except Exception:  # telemetry must never block a business transition
        logger.warning(
            "automation metric event %s for %s %s was not recorded",
            event_type,
            object_type,
            object_id,
            exc_info=True,
        )
        return False
