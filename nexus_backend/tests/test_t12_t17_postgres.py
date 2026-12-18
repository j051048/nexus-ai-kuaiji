"""Repeat monthly evidence and duty tests under the restricted application role."""

from uuid import uuid4
import pytest
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa:F401
from test_opt07_writeoff import make_book
from app.accounting.database import Database
import test_t12_t17_close as scenarios
import test_t21_intake_progress as intake
import test_t19_23_workbench as supplement


@pytest.mark.parametrize(
    "scenario",
    [
        supplement.test_checklist_is_atomic_and_reviewed,
        supplement.test_stock_scope_summary,
        intake.test_month_denominator_and_book_scope,
        scenarios.test_effective_contract_changes,
        scenarios.test_oa_approval_in_intake,
        scenarios.test_contract_three_periods,
        scenarios.test_role_split_for_workbook_and_stock,
        scenarios.test_five_role_depreciation,
        scenarios.test_operator_can_import_contract,
        scenarios.test_stock_previous_period_quantity,
        scenarios.test_inventory_requires_stock_account,
        scenarios.test_stock_cannot_hide_another_account_or_turnover,
        scenarios.test_signed_unposted_workbook,
    ],
)
def test_period_controls(pg_migrated, scenario):
    db = Database(APP_URL)
    try:
        scenario(make_book(db, owner_name="t12-" + uuid4().hex))
    finally:
        db.close()
