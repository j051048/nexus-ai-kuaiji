from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
import pytest
from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.opening.foundation import Foundation
from app.opening.service import OpeningService
from test_t01_t08_workspace_postgres import _case
from test_opt02_ctrl01_writeoff_postgres import APP_URL, pg_migrated, pytestmark  # noqa: F401
from test_t123_foundation import check_activation, options


def test_external_id_reservation(pg_migrated):
    from app.accounting.models import BookCreate, CompanyCreate
    from test_t123_foundation import check_external_id

    target = urlsplit(APP_URL)
    assert target.hostname in {"localhost", "127.0.0.1", "::1"} and "test" in target.path
    db = Database(APP_URL)
    try:
        case = _case(db)
        company = case.directory.create_company(case.manager, CompanyCreate(name="第二家本地演练"))
        second = case.ledger.create_book(
            case.manager,
            BookCreate(name="独立测试账套", period="2026-10", company_id=company["id"]),
        )
        check_external_id(case, second)
        # A matching code in an unrelated firm is neither disclosed nor reserved.
        other = _case(db)
        assert (
            Foundation(OpeningService(db)).save(
                other.manager, other.book["id"], options(source="external", external_id="TPlus-001")
            )["status"]
            == "pending"
        )
    finally:
        db.close()


def test_two_firms_setup_and_stale_save(pg_migrated):
    target = urlsplit(APP_URL)
    assert target.hostname in {"localhost", "127.0.0.1", "::1"} and "test" in target.path
    db = Database(APP_URL)
    try:
        case, other = _case(db), _case(db)
        foundation, ctx = check_activation(case)
        assert (
            foundation.overview(case.manager, case.book["id"])["impact"][ctx["bank"]["id"]][
                "opening_cents"
            ]
            == 1000000
        )
        from types import SimpleNamespace
        from uuid import uuid4
        from app.accounting.domain import Actor
        from app.accounting.models import BookMemberGrant, FirmMemberGrant
        from app.opening.foundation import active_config

        uid = uuid4().hex
        reviewer = Actor(uid, case.manager.firm_id)
        email = uid + "@example.test"
        case.directory.register_identity(
            SimpleNamespace(user_id=uid, email=email, display_name="独立复核岗")
        )
        case.directory.grant_firm_member(
            case.manager, FirmMemberGrant(email=email, role="reviewer")
        )
        case.directory.grant_book_member(
            case.manager, case.book["id"], uid, BookMemberGrant(role="reviewer")
        )
        with db.transaction(actor=reviewer) as conn:
            assert active_config(conn, case.book)["source"] == "local"
        s = Foundation(OpeningService(db))
        with pytest.raises(AccountingError):
            s.overview(other.manager, case.book["id"])
        with db.transaction(actor=other.manager) as conn:
            assert (
                conn.execute(
                    "SELECT accounting.book_setup_basis(?)", (case.book["id"],)
                ).fetchone()[0]
                is None
            )
            assert not conn.execute(
                "SELECT 1 FROM book_setup_events WHERE book_id=?", (case.book["id"],)
            ).fetchone()
        barrier = Barrier(2)

        def race(_):
            barrier.wait(timeout=10)
            try:
                s.save(other.manager, other.book["id"], options())
                return 201
            except AccountingError as exc:
                return exc.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(race, range(2))) == [201, 409]
        assert s.overview(other.manager, other.book["id"])["version"] == 1
    finally:
        db.close()
