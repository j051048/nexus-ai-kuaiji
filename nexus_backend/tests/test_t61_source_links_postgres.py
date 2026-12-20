from test_postgres_integration import case, postgres, pytestmark  # noqa: F401
from test_t61_source_links import verify_error


def test_import_error_points_to_authorized_row(case):
    verify_error(case.db, case.actor, case.company, case.book)
