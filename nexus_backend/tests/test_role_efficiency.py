"""Five desk measurements use the real authorization interval, never clicks or roster size."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError
from app.accounting.duty_roles import DutyRoleService
from app.accounting.directory import DirectoryService
from app.accounting.models import BookMemberGrant
from app.operations.efficiency import EfficiencyService
from test_p1_01_document_chain import docs  # noqa: F401
from test_stage10_efficiency import command, start
from test_t58_work_observations import pulse


def _measure(db):
    stamp = [datetime.now(timezone.utc) + timedelta(minutes=1)]
    service = EfficiencyService(db, clock=lambda: stamp[0])

    def advance():
        stamp[0] += timedelta(seconds=20)

    return service, advance


def _capture(service, advance, actor, bid, seconds=18):
    stream = uuid4().hex
    service.observe(actor, pulse(bid, stream))
    advance()
    req = pulse(bid, stream, sequence=1, active_ms=seconds * 1000, wait_ms=2000)
    assert service.observe(actor, req) == service.observe(actor, req)


def test_distinct_across_companies_and_books_replay_no_unmeasured_savings(docs):
    svc, advance = _measure(docs.db)
    duties = DutyRoleService(docs.db)
    for book in (docs.book, docs.book_b, docs.other_book):
        bid = book["id"]
        if book != docs.book:
            DirectoryService(docs.db).grant_book_member(
                docs.manager, bid, docs.creator.user_id, BookMemberGrant(role="editor")
            )
        duties.grant(
            docs.manager, bid, docs.creator.user_id, role="funds_operator", reason="本月资金经办"
        )
        _capture(svc, advance, docs.creator, bid)
    _capture(svc, advance, docs.boss, docs.other_tenant_book["id"])
    page = svc.workload(docs.manager, "2026-10")
    stats = page["role_measurement"]
    assert (
        stats["cashier"]
        == stats["total"]
        == {
            "operators": 1,
            "sample_books": 3,
            "active_ms": 54000,
            "wait_ms": 6000,
            "credited_seconds": None,
            "offline_minutes": None,
        }
    )
    assert stats["accounting"]["active_ms"] is None
    assert sum(i["role_measurement"]["total"]["operators"] for i in page["items"]) == 2
    sample = svc.workload(docs.manager, "2026-10", company_id=docs.book["company_id"])
    assert sample["role_measurement"]["cashier"]["active_ms"] == 36000
    assert "user_id" not in str(page) and docs.creator.user_id not in str(page)
    assert "savings" not in str(stats)
    with pytest.raises(AccountingError) as exc:
        svc.workload(docs.reviewer, "2026-10")
    assert exc.value.status == 403
    with pytest.raises(AccountingError) as exc:
        svc.workload(docs.manager, "2026-10", company_id=docs.other_tenant_book["company_id"])
    assert exc.value.status == 404


def test_unknown_role_ambiguous_assignment_and_wait_only_stay_separate(docs):
    service, advance = _measure(docs.db)
    duties = DutyRoleService(docs.db)
    book = docs.book["id"]
    for role in ("accounting_operator", "tax_operator"):
        duties.grant(docs.manager, book, docs.creator.user_id, role=role, reason="兼岗不重复计时")
    _capture(service, advance, docs.creator, book)
    duties.grant(
        docs.manager, book, docs.editor.user_id, role="tax_operator", reason="月度税务办理"
    )
    _capture(service, advance, docs.editor, book, seconds=0)
    service.observe(docs.manager, pulse(book, uuid4().hex))
    stats = service.workload(docs.manager, "2026-10")["role_measurement"]
    assert stats["unassigned"]["active_ms"] == 18000
    assert stats["tax"]["wait_ms"] == 2000 and stats["tax"]["active_ms"] == 0
    assert stats["tax"]["operators"] == stats["tax"]["sample_books"] == 0
    assert stats["accounting"]["active_ms"] is None
    assert stats["total"]["operators"] == stats["total"]["sample_books"] == 1
    assert stats["total"]["active_ms"] == 18000


def test_role_change_cannot_reattribute_prior_manual_or_offline_time(docs, monkeypatch):
    stamp = [datetime(2026, 10, 30, tzinfo=timezone.utc)]
    monkeypatch.setattr("app.accounting.duty_roles._now", lambda: stamp[0].isoformat())
    service = EfficiencyService(docs.db, clock=lambda: stamp[0])
    book = docs.book["id"]
    duties = DutyRoleService(docs.db)
    old = duties.grant(
        docs.manager, book, docs.creator.user_id, role="funds_operator", reason="当月出纳授权"
    )
    stamp[0] += timedelta(seconds=30)
    note = pulse(book, uuid4().hex, offline_minutes=8, touches=0, basis="人工登记簿编号")
    service.observe(docs.creator, note)
    stamp[0] += timedelta(seconds=10)
    duties.revoke(docs.manager, book, old["id"], reason="出纳已离岗")
    duties.grant(docs.manager, book, docs.creator.user_id, role="tax_operator", reason="改任税务岗")
    DirectoryService(docs.db).grant_book_member(
        docs.manager, book, docs.reviewer.user_id, BookMemberGrant(role="viewer")
    )
    duties.grant(
        docs.manager, book, docs.reviewer.user_id, role="review_supervisor", reason="指定财务主管"
    )
    row = service.start(docs.reviewer, start(book))
    stamp[0] += timedelta(seconds=16)
    service.command(docs.reviewer, row["id"], command(row, "complete"))
    result = service.workload(docs.manager, "2026-10")
    stats = result["role_measurement"]
    assert stats["tax"]["offline_minutes"] is None
    assert stats["cashier"]["offline_minutes"] == 8
    assert stats["supervisor"]["credited_seconds"] == 16
    assert stats["total"]["operators"] == 2 and stats["total"]["active_ms"] is None
    assert "人工登记簿编号" not in str(result)
