from test_shared47 import run_team, local_pilot


def test_independent_team(local_pilot, monkeypatch):
    run_team(local_pilot, monkeypatch, independent=True)


def test_leave(local_pilot, monkeypatch):
    from five_leave_fixture import exercise_leave

    exercise_leave(local_pilot, monkeypatch)
