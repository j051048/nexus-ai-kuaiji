from test_fsc_r01_r02_postgres import pg, prepare, pytestmark  # noqa: F401
from test_fsc_r08_batches import verify_batches


def test_monthly_batches_and_revision_scope(pg, tmp_path):
    verify_batches(prepare(pg, tmp_path))


def test_pg_rollout_and_review_route_by_current_book(pg, tmp_path, monkeypatch):
    from app.accounting.admin_service import AdminService
    from app.onboarding.service import OnboardingService
    from test_fsc_r01_r02_postgres import pg_case
    from test_fsc_r01_r02 import fixture
    from test_fsc_r08_batches import check_dispatch

    c = pg_case(pg)
    f = fixture(c, tmp_path)
    setup = OnboardingService(c.db, AdminService(c.db), c.ledger, None, None)
    guide = setup.setup(c.manager, c.book["company_id"], f.bid, "2026-10")["rollout"]
    steps = {s["id"]: s for s in guide["steps"]}
    assert not guide["ready"] and steps["team"]["complete"] and steps["sample"]["complete"]
    assert not steps["comparison"]["complete"] and not steps["reserve"]["complete"]
    check_dispatch(f, monkeypatch)


def test_pg_history_continuation_still_requires_independent_review(pg, tmp_path, monkeypatch):
    from test_fsc_r08_batches import check_automatic

    check_automatic(prepare(pg, tmp_path), monkeypatch)
