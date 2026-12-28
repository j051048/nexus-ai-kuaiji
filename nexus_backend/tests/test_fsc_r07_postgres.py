"""FSC-R07 against the explicitly isolated PostgreSQL runner."""

from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_fsc_r01_r02_postgres import pg_case
from test_fsc_r07 import exercise_registration


def test_restricted_role_sheet_registration(pg, tmp_path):
    exercise_registration(pg_case(pg), tmp_path)
