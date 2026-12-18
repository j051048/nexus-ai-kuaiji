"""Optional date window for an existing period. Never infer missing business dates."""

from datetime import date
from .domain import AccountingError


def intake_range(period, request):
    start, end = request.date_from, request.date_to
    if start is None and end is None:
        return None
    try:
        if (
            not start
            or not end
            or date.fromisoformat(start).isoformat() != start
            or date.fromisoformat(end).isoformat() != end
            or start > end
            or start[:7] != period
            or end[:7] != period
        ):
            raise ValueError
    except ValueError as exc:
        raise AccountingError("请填写本账套期间内有效的起止日期", 422) from exc
    return start, end
