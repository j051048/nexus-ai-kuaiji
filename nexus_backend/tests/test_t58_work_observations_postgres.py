from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError
from app.operations.efficiency import EfficiencyService
from test_business_postgres import business_case, business_postgres, pytestmark  # noqa: F401
from test_t58_work_observations import pulse


def test_replay_under_restricted_roles_and_other_company_denied(business_case):
    c = business_case
    svc = EfficiencyService(c.db)
    request = pulse(c.book, uuid4().hex)
    with ThreadPoolExecutor(max_workers=2) as pool:
        p, q = pool.map(lambda _: svc.observe(c.reviewer, request), range(2))
    assert p == q
    assert svc.overview(c.owner, c.book)["observed"]["groups"][0]["touches"] == 1
    for who, target in [(c.reviewer, c.other_book), (c.unassigned, c.book), (c.employee, c.book)]:
        with pytest.raises(AccountingError):
            svc.observe(who, pulse(target, uuid4().hex))
    with c.db.transaction(actor=c.unassigned) as conn:
        assert not conn.execute(
            "SELECT 1 FROM human_work_observations WHERE book_id=?", (c.book,)
        ).fetchone()
    with c.db.transaction(actor=c.reviewer) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM human_work_observations WHERE book_id=?", (c.book,)
            ).fetchone()[0]
            == 1
        )


def test_one_user_two_companies_cannot_both_claim_same_foreground_seconds(business_case):
    c = business_case
    service = EfficiencyService(c.db)
    tasks = [(c.book, uuid4().hex), (c.other_book, uuid4().hex)]
    # Stable test clocks make the cross-tab overlap deterministic. Database
    # transactions, restricted runtime roles, RLS and locks are real.
    service._stamp = lambda _: "2026-10-15T00:00:00+00:00"
    for book_id, stream in tasks:
        service.observe(c.owner, pulse(book_id, stream))
    service._stamp = lambda _: "2026-10-15T00:00:20+00:00"
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(lambda t: service.observe(c.owner, pulse(t[0], t[1], 1)), tasks))
    assert sorted(r["active_ms"] for r in rows) == [0, 20_000]
