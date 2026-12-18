"""Extra duty restriction for preparation only. Never confer posting or review rights."""

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError


def may_prepare_period(conn, actor, book):
    if not book["permissions"]["edit"]:
        return False
    # A withdrawn role must never reactivate a legacy editor's write path.
    managed = conn.execute(
        "SELECT 1 FROM book_duty_roles WHERE firm_id=? AND book_id=? "
        "AND (role IN ('accounting_operator','archive_manager') OR user_id=?) LIMIT 1",
        (book["firm_id"], book["id"], actor.user_id),
    ).fetchone()
    return not managed or (
        not book["permissions"]["review"]
        and "accounting_operator" in AccessControl.duty_roles(conn, actor, book["id"])
        and AccessControl.can_prepare(conn, actor, book)
    )


def require_period_preparer(conn, actor, book):
    if not may_prepare_period(conn, actor, book):
        raise AccountingError("请交由本账套已授权的核算会计办理制单和登记", 403)
