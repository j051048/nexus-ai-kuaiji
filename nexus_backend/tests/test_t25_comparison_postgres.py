from test_postgres_integration import case, postgres, pytestmark  # noqa: F401
from test_t25_comparison import check_ledgers


def test_different_ledgers_pg(case):
    check_ledgers(case, case.company, "2026-11", "2026-12")
