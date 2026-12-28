"""FSC-R09 on AK05 isolated PostgreSQL 16 and 17."""

from test_business_postgres import business_case
from test_fix03_tplus_postgres import _posted
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_fsc_r09_tplus import check_book


def test_pg_independent_handoff_per_dataset(pg):
    case = business_case.__wrapped__(pg)
    _posted(case)
    check_book(case.db, case.owner, case.book)
