from urllib.parse import urlsplit
import pytest
from app.accounting.database import Database
from test_t01_t08_workspace_postgres import _case
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from policy_fixtures import independent_manager
from test_t11_formal_controls import check_review, check_word, check_future


def _require_local_test_database():
    target = urlsplit(APP_URL)
    if target.hostname not in {"localhost", "127.0.0.1", "::1"} or "test" not in target.path:
        pytest.fail("仅可对隔离的本机测试库运行专项", pytrace=False)


@pytest.mark.parametrize("verify", [check_review, check_word, check_future])
def test_formal_controls(pg_migrated, verify):
    _require_local_test_database()
    db = Database(APP_URL)
    try:
        case = _case(db)
        case.actors = {"accountant": independent_manager(db, case.manager)}
        verify(case)
    finally:
        db.close()


@pytest.mark.parametrize("scenario", ["project", "return", "transport"])
def test_workbook_controls(pg_migrated, scenario):
    from test_opt07_writeoff import make_book
    import test_t11_formal_controls as cases

    _require_local_test_database()
    db = Database(APP_URL)
    try:
        case = make_book(db)
        if scenario == "project":
            cases.test_workbook_vehicle_is_not_a_project(case)
        elif scenario == "transport":
            cases.test_explicit_vehicle_driver_contract_check(case)
        else:
            cases.test_return_unposted_workbook(case)
    finally:
        db.close()


def test_structured_proxy_handoff(pg_migrated, tmp_path):
    from test_opt07_writeoff import make_book
    from test_t06_proxy import scenario

    _require_local_test_database()
    db = Database(APP_URL)
    try:
        scenario(make_book(db), tmp_path, structured=True)
    finally:
        db.close()


def test_project_ledger_pg(pg_migrated):
    from test_t19_23_workbench import test_aux_choices_only_used_and_scoped
    _require_local_test_database()
    db=Database(APP_URL)
    try:
        c=_case(db)
        c.actors={"accountant":independent_manager(db,c.manager),"employee":_case(db).manager}
        test_aux_choices_only_used_and_scoped(c)
    finally:
        db.close()
