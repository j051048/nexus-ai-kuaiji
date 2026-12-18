from app.accounting.database import Database
from app.connectors.service import ConnectorService
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_opt07_writeoff import make_book
from test_t04_range import verify_range
from test_t06_proxy import scenario


def test_restricted_role_collections(pg_migrated, tmp_path):
    c = make_book(Database(APP_URL))
    company = c.writeoff._read_book(c.manager, c.book["id"])["company_id"]
    verify_range(ConnectorService(c.db), c.manager, company, c.book["id"])
    scenario(c, tmp_path)
