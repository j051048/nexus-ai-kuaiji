"""Archive check counts are visible without lifting material or exception permissions."""

from types import SimpleNamespace

import pytest
from app.accounting.duty_roles import DutyRoleService
from app.accounting.domain import AccountingError
from app.exception_pool.inspections import inspections, inspect_one
from app.exception_pool.service import ExceptionPoolService
from test_b7_duty_roles import _user
from test_business import business
from test_stage25_service_plans import generated, no_activity, review, ServicePlansService
from test_t63_inspections import by_code


def setup_archive(db, book, owner, archive):
    return DutyRoleService(db).grant(
        owner, book, archive.user_id, role="archive_manager", reason="核对缺件数量，不验收资料"
    )


def archive_check(db, book, actor):
    return by_code(inspections(db, actor, book), "materials")


def verify_archive(c, worker, archive, viewer):
    duty = setup_archive(c.db, c.book, c.owner, archive)
    _, item = generated(c)
    assert inspect_one(worker, book_id=c.book)
    report = inspections(c.db, archive, c.book)
    summary = by_code(report, "materials")
    assert summary["count"] == 1
    assert summary["summary_only"] and summary["pool_ids"] == []
    assert summary["owner_role"] == "核算会计"
    assert report["last_background_at"]
    editor = archive_check(c.db, c.book, c.reviewer)
    assert editor["owner_role"] == "核算会计"
    (pool_id,) = editor["pool_ids"]
    for needle in (item["id"], item["title"], pool_id):
        assert needle not in str(report)
    with pytest.raises(AccountingError):
        inspections(c.db, archive, c.book, refresh=True)
    with pytest.raises(AccountingError):
        ExceptionPoolService(c.db).get(archive, pool_id)
    with pytest.raises(AccountingError):
        c.plans.book_requests(archive, c.book)
    restricted = archive_check(c.db, c.book, viewer)
    assert not restricted.get("summary_only") and restricted["checked"] == 0
    assert restricted["pool_ids"] == [] and restricted["unexamined"]
    c.plans.submit(c.employee, item["id"], no_activity())
    with pytest.raises(AccountingError):
        c.plans.review(archive, item["id"], review())
    c.plans.review(c.reviewer, item["id"], review())
    assert inspect_one(worker, book_id=c.book)
    resolved = archive_check(c.db, c.book, archive)
    assert resolved["count"] == 0 and resolved["summary_only"]
    assert resolved["pool_ids"] == [] and not resolved["unexamined"]
    DutyRoleService(c.db).revoke(c.owner, c.book, duty["id"], reason="档案岗调离")
    removed = archive_check(c.db, c.book, archive)
    assert removed["checked"] == 0 and removed["unexamined"]
    assert not removed.get("summary_only")


def local(business):
    return SimpleNamespace(
        db=business.db,
        owner=business.manager,
        employee=business.actors["employee"],
        reviewer=business.actors["accountant"],
        book=business.book["id"],
        plans=ServicePlansService(business.db, business.ledger, business.service),
    )


def test_archive_manager_sees_only_checked_missing_material_counts(business):
    c = local(business)
    archive = _user(business, firm_role="reviewer")
    verify_archive(c, c.db, archive, business.actors["cashier"])
    with pytest.raises(AccountingError):
        inspections(c.db, archive, business.other_book["id"])


def test_archive_no_checks_do_not_look_complete(business):
    c = local(business)
    archive = _user(business, firm_role="reviewer")
    setup_archive(c.db, c.book, c.owner, archive)
    assert archive_check(c.db, c.book, archive)["count"] is None
    inspections(c.db, c.owner, c.book, refresh=True)
    assert inspect_one(c.db, book_id=c.book)
    summary = archive_check(c.db, c.book, archive)
    assert summary["count"] is None and summary["unexamined"]
    assert not summary["pool_ids"]
