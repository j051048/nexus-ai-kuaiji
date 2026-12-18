from taxi_golden_sample import run_golden


def test_outstanding_is_not_additional_income(tmp_path):
    result = run_golden(tmp_path / "contract.db")
    assert result["report"]["revenue_cents"] == 80000
    assert result["trial_balance"]["1122"]["closing_cents"] == 8000
    assert result["arrears_followup"] == {
        "outstanding_cents": 8000,
        "status": "draft",
        "voucher": None,
    }
