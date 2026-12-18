"""A single team must handle ten live, non-empty local periods."""
from test_opt15_pilot_dual_period import (
    local_pilot, _prepare_matrix, _run_flows, _assert_matrix_and_isolation,
    _assert_separation_and_leave, uuid4,
)


def test_shared_five(local_pilot, monkeypatch):
    run_team(local_pilot,monkeypatch)


def run_team(env,monkeypatch):
    matrix = _prepare_matrix(env, uuid4().hex[:8], shared=True)
    assert len({p.id for c in matrix.companies.values() for p in c.team.values()}) == 5
    _run_flows(env, matrix, monkeypatch)
    for data in matrix.companies.values():
        first, second = data.states
        assert first["bank_closing_cents"] == 973190
        assert second["coverage_payload"]["opening"] == "9731.90"
        assert second["bank_closing_cents"] == 946380
        assert first["payable_remaining_cents"] == second["payable_remaining_cents"] == 1000000
        assert first["batch_id"] != second["batch_id"]
    _assert_matrix_and_isolation(env, matrix)
    _assert_separation_and_leave(env, matrix)


def test_true_year_rollover():
    import p02_business_fixture as flow
    assert flow.opening_terms("2027-01", prior_close=973190)["3104"]==26810
    import pytest
    with pytest.raises(ValueError):
        flow.opening_terms("2027-01",prior_close=1000000)
