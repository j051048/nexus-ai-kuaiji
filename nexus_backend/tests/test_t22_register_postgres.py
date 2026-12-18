from app.accounting.database import Database
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_t01_t08_workspace_postgres import _case
from policy_fixtures import independent_manager
from test_t22_register import verify_register


def test_register(pg_migrated):
    db = Database(APP_URL)
    try:
        case = _case(db)
        case.actors = {"accountant": independent_manager(db, case.manager)}
        verify_register(case)
    finally:
        db.close()
