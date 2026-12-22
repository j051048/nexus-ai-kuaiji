"""同一金额在两条导入路径的解释必须一致。"""

import csv
import io

import pytest

from app.import_wizard.parser import convert_money
from app.writeoff.bank_formats import BANK_FORMATS, parse_bank_file


def statement(amount, *, currency=None, day="2026-11-18"):
    f = io.StringIO()
    writer = csv.writer(f)
    writer.writerow([*BANK_FORMATS["chengdu_bank"]["formats"]["bank_statement"]["headers"], "币种"])
    writer.writerow([])
    writer.writerow(
        [
            "T0001",
            day,
            "测试一",
            "9001",
            "测试二",
            "9002",
            "贷",
            amount,
            "",
            "测试",
            "",
            "",
            "",
            currency or "CNY",
        ]
    )
    issues = []
    rows = parse_bank_file(
        "chengdu_bank", "bank_statement", "test.csv", f.getvalue().encode(), issues=issues
    )
    return rows, issues


@pytest.mark.parametrize(
    "amount",
    [
        "1,23.45",
        "1 2.34",
        "1e3",
        "1¥2.34",
        "1人民币2",
        "(120.00)",
        "￥¥1",
        "1.000",
        "1_200",
        "1.20元",
        "1　2",
    ],
)
def test_ambiguous_formats_block_both_paths(amount):
    rows, issues = statement(amount)
    assert not rows and len(issues) == 1
    with pytest.raises(ValueError):
        convert_money(amount, True)


@pytest.mark.parametrize("amount", ["¥1,234.56", "  ￥ 1,234.56  ", "1234.56", "　1234.56　"])
def test_unambiguous_amounts(amount):
    rows, issues = statement(amount)
    assert not issues
    assert rows[0]["amount_cents"] == convert_money(amount, True) == 123456


@pytest.mark.parametrize("day,currency", [("2026-W47-3", "CNY"), ("2026-11-18", "USD")])
def test_foreign_currency_and_week_dates_are_not_booked(day, currency):
    rows, errors = statement("100.00", day=day, currency=currency)
    assert not rows and errors[0]["line"] == 3


def test_true_csv_position_and_ambiguous_receipt_direction():
    rows, errors = statement("2.50")
    assert not errors and rows[0]["_line"] == 3
    f = io.StringIO()
    writer = csv.writer(f)
    writer.writerow(BANK_FORMATS["icbc"]["formats"]["bank_receipt"]["headers"])
    writer.writerow(
        [
            "ICBC-1",
            "2026-10-16",
            "收款/付款",
            "客户",
            "9001",
            "收款公司",
            "9002",
            "100",
            "测试",
            "",
            "",
        ]
    )
    issues = []
    assert not parse_bank_file(
        "icbc", "bank_receipt", "test.csv", f.getvalue().encode(), issues=issues
    )
    assert issues[0]["line"] == 2
