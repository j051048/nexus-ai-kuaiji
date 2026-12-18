from types import SimpleNamespace
from test_fix03_tplus_postgres import business_case, business_postgres, _posted, pytestmark  # noqa: F401
from test_t23_cash_allocation import cash_split


def test_postgres_split_cash(business_case):
    c = business_case
    _posted(c)
    cash_split(
        SimpleNamespace(
            db=c.db, book={"id": c.book}, manager=c.owner, reviewer=c.person(firm_role="admin")
        )
    )
