from uuid import uuid4

from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_opt16_five_entity_replication import _run_copy_scenario, _run_replication
from test_t10_candidates import Database, exercise


def test_candidate_race(pg_migrated):
    db = Database(APP_URL)
    try:
        exercise(db, race=True)
    finally:
        db.close()


def test_two_period_rollout_and_failure_recovery(pg_migrated, monkeypatch):
    db = Database(APP_URL)
    try:
        result = _run_replication(db, uuid4().hex[:8])
        assert result["new_application_pack_version"] == 2
        _run_copy_scenario(db, uuid4().hex[:8], monkeypatch)
    finally:
        db.close()
