from test_opt02_fix01_postgres import pg_case, pg_migrated, pytestmark  # noqa: F401
from test_t19_review_progress import check_progress


def test_restricted_review_progress(pg_case):
    check_progress(pg_case, pg_case.approver, pg_case.cashier)
