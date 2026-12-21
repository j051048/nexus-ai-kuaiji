import pytest
from app.accounting.database import Database
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_opt07_writeoff import make_book
from test_t77_handoffs import check_inbox, check_return, check_tax


@pytest.mark.parametrize("scenario", [check_inbox, check_tax, check_return])
def test_five_handoffs_pg(pg_migrated, scenario):
    scenario(make_book(Database(APP_URL)))
