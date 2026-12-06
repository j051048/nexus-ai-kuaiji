"""R01: a rate answer must match the asked tax kind and the asked month.

The fixtures are synthetic policy rows.  They only prove that the assistant
selects an existing approved basis; they never introduce a real tax rate.
"""

import pytest

from app.assistant.tax_rates import _rate, period_of
from test_intelligence_workflow import ai_case  # noqa: F401 - chat_case depends on it
from test_model_cost_workflow import cost_case  # noqa: F401 - chat_case depends on it
from test_stage15_assistant_meter import chat_case  # noqa: F401
from test_p0_02b_invoice_tax import (
    add_item,
    ask_tax_rate,
    assert_no_model_call,
    profile,
)


def _question(case, text):
    return ask_tax_rate(case, text)


def test_other_tax_kind_is_not_quoted_as_vat(chat_case):
    case = chat_case
    profile(case, "2026-09")
    add_item(
        case,
        kind="stamp_duty",
        code="STAMP-005",
        name="合成印花税依据",
        basis_kind="stamp_duty",
        rate_bp=5,
        effective_from="2026-09",
        authority="合成印花税政策，仅测试",
    )
    turn = _question(case, "2026-09 增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_missing_basis")
    answer = turn["reply"]["answer"]
    assert "增值税" in answer
    assert "税率：" not in answer, answer
    assert "印花税" not in answer, answer


def test_each_kind_answers_from_its_own_basis_without_false_conflict(chat_case):
    case = chat_case
    profile(case, "2026-09")
    add_item(
        case,
        kind="stamp_duty",
        code="STAMP-005",
        name="合成印花税依据",
        basis_kind="stamp_duty",
        rate_bp=5,
        effective_from="2026-09",
        authority="合成印花税政策，仅测试",
    )
    add_item(case, effective_from="2026-09")
    vat = _question(case, "2026-09 增值税税率是多少？")
    assert_no_model_call(case, vat, "tax_rate_grounded")
    assert "税率：6%" in vat["reply"]["answer"]
    assert "印花税" not in vat["reply"]["answer"]
    stamp = _question(case, "2026-09 印花税税率是多少？")
    assert_no_model_call(case, stamp, "tax_rate_grounded")
    assert "税率：0.05%" in stamp["reply"]["answer"]
    assert "6%" not in stamp["reply"]["answer"]


def test_month_selects_the_policy_in_force_for_that_month(chat_case):
    case = chat_case
    profile(case, "2026-01")
    add_item(
        case,
        effective_from="2026-01",
        effective_to="2026-09",
        rate_bp=600,
        authority="合成上半年依据，仅测试",
    )
    add_item(
        case,
        code="VAT-13",
        name="合成 13% 销项",
        effective_from="2026-10",
        effective_to="2026-12",
        rate_bp=1300,
        authority="合成第四季度依据，仅测试",
    )
    for month in ("10", "11", "12"):
        turn = _question(case, f"2026-{month} 增值税税率是多少？")
        assert_no_model_call(case, turn, "tax_rate_grounded")
        answer = turn["reply"]["answer"]
        assert "税率：13%" in answer
        assert "VAT-13" in answer
        assert "合成第四季度依据" in answer
    september = _question(case, "2026-09 增值税税率是多少？")
    assert_no_model_call(case, september, "tax_rate_grounded")
    assert "税率：6%" in september["reply"]["answer"]
    assert "合成上半年依据" in september["reply"]["answer"]


@pytest.mark.parametrize("month", ["00", "13", "1x"])
def test_invalid_month_is_never_truncated_into_a_valid_month(chat_case, month):
    case = chat_case
    profile(case, "2026-01")
    add_item(case, effective_from="2026-01", effective_to="2026-12")
    assert period_of(f"2026-{month} 增值税税率") is None
    turn = _question(case, f"2026-{month} 增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_missing_period")
    assert "税率：" not in turn["reply"]["answer"]


def test_one_digit_and_chinese_months_are_still_supported(chat_case):
    case = chat_case
    profile(case, "2026-08")
    add_item(case, effective_from="2026-08", effective_to="2026-12")
    for text in ("2026-9 增值税税率", "2026年9月增值税税率"):
        turn = _question(case, text)
        assert_no_model_call(case, turn, "tax_rate_grounded")
        assert "2026-09" in turn["reply"]["answer"]
        assert "税率：6%" in turn["reply"]["answer"]


@pytest.mark.parametrize(
    ("basis_points", "expected"),
    [
        (0, "0%"),
        (5, "0.05%"),
        (600, "6%"),
        (1000, "10%"),
        (1300, "13%"),
        (2000, "20%"),
    ],
)
def test_basis_points_are_rendered_as_percentages(basis_points, expected):
    assert _rate(basis_points) + "%" == expected


def test_conflicting_versions_of_the_same_basis_go_to_a_human(chat_case):
    case = chat_case
    profile(case, "2026-08")
    add_item(
        case,
        effective_from="2026-08",
        effective_to="2026-12",
        rate_bp=600,
        authority="合成冲突依据 A，仅测试",
    )
    add_item(
        case,
        effective_from="2026-10",
        effective_to="2026-12",
        rate_bp=1300,
        authority="合成冲突依据 B，仅测试",
    )
    turn = _question(case, "2026-10 增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_conflict")
    answer = turn["reply"]["answer"]
    assert "6%" in answer and "13%" in answer
    assert "唯一有效依据" in answer


def test_two_rates_of_the_same_kind_are_ambiguous_not_a_guess(chat_case):
    case = chat_case
    profile(case, "2026-08")
    add_item(case, effective_from="2026-08", effective_to="2026-12")
    add_item(
        case,
        code="VAT-13",
        name="合成 13% 销项",
        effective_from="2026-08",
        effective_to="2026-12",
        rate_bp=1300,
        authority="合成多档依据，仅测试",
    )
    turn = _question(case, "2026-08 增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_ambiguous")
    answer = turn["reply"]["answer"]
    assert "6%" in answer and "13%" in answer
    assert "多档" in answer
