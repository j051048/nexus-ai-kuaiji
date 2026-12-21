"""Interpret frozen profit statements without changing their contents or hashes."""

from typing import NamedTuple


class ProfitBasis(NamedTuple):
    before_tax: int
    income_tax: int
    net: int


def profit_basis(statement) -> ProfitBasis | None:
    """The stored expense includes signed 6801 entries, including reversals."""
    if not isinstance(statement, dict):
        return None
    items = statement.get("items")
    if not isinstance(items, list) or not items:
        return None
    totals = {"income": 0, "expense": 0}
    tax = 0
    for item in items:
        if not isinstance(item, dict):
            return None
        section, code, amount = (item.get(k) for k in ("section", "code", "amount_cents"))
        if (
            section not in ("income", "expense")
            or not isinstance(code, str)
            or not code.strip()
            or type(amount) is not int
        ):
            return None
        totals[section] += amount
        if code.startswith("6801"):
            if section != "expense":
                return None
            tax += amount
    net = totals["income"] - totals["expense"]
    for name, amount in (
        ("revenue_cents", totals["income"]),
        ("expense_cents", totals["expense"]),
        ("profit_cents", net),
    ):
        if type(statement.get(name)) is not int or statement[name] != amount:
            return None
    return ProfitBasis(net + tax, tax, net)
