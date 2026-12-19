import pytest
from app.accounting.admin_service import AdminService
from app.accounting.admin_staffing import IntakeUpdate, set_intake
from app.accounting.domain import AccountingError
from test_postgres_integration import case, peer, postgres  # noqa: F401
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_opt15_pilot_dual_period import _local_env
from test_t30_admin_readiness import exercise_staffing


def test_effective_five_roles_and_external_intake_postgres(tmp_path, monkeypatch, pg_migrated):
    from urllib.parse import urlsplit

    target = urlsplit(APP_URL)
    assert target.hostname in {"127.0.0.1", "::1", "localhost"} and "test" in target.path
    with _local_env(tmp_path, monkeypatch, isolated_db=APP_URL) as env:
        exercise_staffing(env)


def test_intake_native_scope_and_company_manager(case):
    admin = AdminService(case.db)
    cid = case.company
    cmd = IntakeUpdate(mode="file", expected_version=0, reason="每月提交基础数据")
    local = peer(case, company_role="admin")
    outside = peer(case, firm_role="owner", other_firm=True)
    assert set_intake(admin, case.actor, cid, cmd)["version"] == 1
    for actor in (local, outside, case.reviewer):
        with pytest.raises(AccountingError):
            set_intake(admin, actor, cid, cmd)
        with case.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT mode FROM admin_intake_modes WHERE company_id=?", (cid,)
            ).fetchone()
            assert (row is not None) == (actor == local)
        with case.db.transaction(actor=actor, write=True) as conn:
            updated = conn.execute(
                "UPDATE admin_intake_modes SET mode='internal',version=2,updated_by=? WHERE company_id=?",
                (actor.user_id, cid),
            )
            assert updated.rowcount == 0
    with case.db.transaction(actor=case.actor) as conn:
        period = conn.execute("SELECT period FROM books WHERE id=?", (case.book,)).fetchone()[
            "period"
        ]
    result = admin.onboarding(local, cid, period)
    assert result["intake_mode"] == "file" and not result["can_change_intake"]
    assert "positions" not in str(result) and case.reviewer.user_id not in str(result)
    with pytest.raises(AccountingError):
        admin.onboarding(outside, cid, period)
