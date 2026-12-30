from app.accounting.directory import DirectoryService
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_fsc_r01_r02_postgres import pg_case
from test_fsc_r23_sheet_aux import exercise_management, exercise_taxi, issue_projects


def test_pg_auxiliary_original_cross_role_roundtrip(pg, tmp_path):
    issue_projects(pg_case(pg), tmp_path)


def test_pg_taxi_receipts_to_project_ledger_and_handoff(pg, tmp_path):
    c = pg_case(pg)
    c.directory = DirectoryService(c.db)
    exercise_taxi(c, tmp_path)


def test_pg_multiple_dimensions_through_formal_handoff(pg, tmp_path):
    c = pg_case(pg)
    c.directory = DirectoryService(c.db)
    exercise_management(c, tmp_path)


def test_pg_recheck_auxiliary_without_automatic_approval(pg, tmp_path):
    c = pg_case(pg)
    c.directory = DirectoryService(c.db)
    exercise_management(c, tmp_path, recheck=True)
