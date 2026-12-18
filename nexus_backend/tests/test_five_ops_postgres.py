from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark
from test_opt15_pilot_dual_period import _local_env
from test_shared47 import run_team


def test_shared_team_pg(tmp_path, monkeypatch, pg_migrated):
    from urllib.parse import urlsplit

    target = urlsplit(APP_URL)
    assert target.hostname in {"localhost", "127.0.0.1", "::1"} and "test" in target.path.lower()
    with _local_env(tmp_path, monkeypatch, isolated_db=APP_URL) as env:
        run_team(env, monkeypatch, independent=True)


def test_leave_pg(tmp_path, monkeypatch, pg_migrated):
    from five_leave_fixture import exercise_leave
    from urllib.parse import urlsplit

    target = urlsplit(APP_URL)
    assert target.hostname in {"localhost", "127.0.0.1", "::1"} and "test" in target.path.lower()
    with _local_env(tmp_path, monkeypatch, isolated_db=APP_URL) as env:
        exercise_leave(env, monkeypatch)
