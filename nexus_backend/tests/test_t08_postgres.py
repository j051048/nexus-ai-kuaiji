from app.accounting.database import Database
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_t01_t08_workspace_postgres import _case
from test_t08_close import receipt_checks


def test_scoped_receipt_recheck(pg_migrated):
    db = Database(APP_URL)
    try:
        receipt_checks(_case(db))
    finally:
        db.close()
