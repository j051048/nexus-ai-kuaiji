from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint
from .contracts import Scope


def bind(conn, actor, book_id, period):
    # The pilot includes client acknowledgement status. Match DeliveryFollowupService.
    book = AccessControl().book(conn, actor, book_id, "review")
    if book["period"] != period:
        raise AccountingError("调查期间与所选账套不一致", 422)
    return Scope(
        actor_id=actor.user_id,
        firm_id=actor.firm_id,
        company_id=book["company_id"],
        book_id=book_id,
        period=period,
        scope_version=fingerprint(book["permissions"]),
    )


def authorize(conn, actor, scope):
    if (actor.user_id, actor.firm_id) != (scope.actor_id, scope.firm_id):
        raise AccountingError("调查不可见", 404)
    if bind(conn, actor, scope.book_id, scope.period) != scope:
        raise AccountingError("调查范围已变化", 403)
