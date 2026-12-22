import pytest
from app.subledger.models import BankAccountCreate
from test_opt02_ctrl01_writeoff_postgres import _build_pg_case, _version
from test_postgres_integration import case, peer, postgres, pytestmark  # noqa: F401
from test_t44_sources import (
    verify_preview,
    verify_settings,
    verify_cashier,
    verify_bank_boundary,
    verify_bank_wizard_boundary,
    verify_independent_banks,
)


@pytest.fixture
def bank_case(postgres):
    c = _build_pg_case()
    c.bank_account = c.subledger.create_bank_account(
        c.manager,
        BankAccountCreate(
            book_id=c.book["id"],
            name="合成基本户",
            ledger_account_id=c.accounts["1002"]["id"],
            ledger_account_version=_version(c.accounts["1002"]),
            reason="测试两种格式的重复登记",
        ),
    )
    return c


def test_cross_format_registration_keeps_one_line(bank_case):
    verify_bank_boundary(bank_case, "race")


@pytest.mark.parametrize("first", ["wizard", "specific"])
def test_t101_cross_wizard(bank_case, tmp_path, first):
    verify_bank_wizard_boundary(bank_case, tmp_path, first)


def test_independent_banks(bank_case):
    verify_independent_banks(bank_case)


def test_cashier_preview_and_revocation(case):
    cashier = peer(case, firm_role="operator", book_role="viewer")
    verify_cashier(case.db, case.actor, cashier, case.company, case.book)


def test_settings(case):
    verify_settings(case.db, case.actor, case.company, case.book)


def test_preview(case):
    verify_preview(case.db, case.actor, case.company, case.book)
