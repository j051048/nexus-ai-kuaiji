from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint
from .contracts import Scope


def permitted_goals(conn, actor, book):
    """Only expose read projections authorized by the corresponding business duties."""
    permissions = book["permissions"]
    goals = set()
    if permissions["review"]:
        goals.update(("delivery_blocker", "tplus_report"))
    if permissions["export"] or permissions["review"]:
        goals.add("tplus_receipt")
    if permissions["pay"] or AccessControl.can_prepare(conn, actor, book):
        goals.add("settlement")
    return goals


def bind(conn, actor, book_id, period, goal="delivery_blocker"):
    book = AccessControl().book(conn, actor, book_id)
    allowed = permitted_goals(conn, actor, book)
    if not allowed or (goal is not None and goal not in allowed):
        raise AccountingError("当前岗位无权调查此事项", 403)
    if book["period"] != period:
        raise AccountingError("调查期间与所选账套不一致", 422)
    scope_version = fingerprint(book["permissions"])
    if goal == "tplus_receipt" and not book["permissions"]["export"]:
        # PG RLS distinguishes summaries from both new and pre-split detail runs.
        scope_version = "summary:" + scope_version
    return Scope(
        actor_id=actor.user_id,
        firm_id=actor.firm_id,
        company_id=book["company_id"],
        book_id=book_id,
        period=period,
        scope_version=scope_version,
    )


def authorize(conn, actor, scope, goal="delivery_blocker"):
    if (actor.user_id, actor.firm_id) != (scope.actor_id, scope.firm_id):
        raise AccountingError("调查不可见", 404)
    if bind(conn, actor, scope.book_id, scope.period, goal) != scope:
        raise AccountingError("调查范围已变化", 403)
