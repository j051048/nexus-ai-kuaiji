"""Supervisor access under isolated app-role RLS."""

import pytest

from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_fsc_r01_r02_postgres import pg_case
from test_fsc_r10 import exercise


@pytest.mark.parametrize("workload", [True, False])
def test_pg_supervisor_uses_live_book_scope(pg, workload):
    exercise(pg_case(pg), workload)
