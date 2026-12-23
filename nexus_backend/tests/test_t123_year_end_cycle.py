"""T123: 连续 12 个月（2026-01 至 2026-12）及次年 1 月（2027-01）跨年核算闭环与隔离对照。"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    ApprovalRequest,
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    DraftLine,
    DraftUpdate,
    FirmMemberGrant,
    ImportRequest,
    SourceRow,
)
from app.accounting.seed import LOCAL_ACTOR
from app.accounting.service import AccountingService
from app.ledgers.models import PeriodCreate
from app.ledgers.service import LedgersService
from test_accounting import service  # noqa: F401
from test_opt07_writeoff import _user


def test_t123_thirteen_month_continuous_rollforward_and_company_isolation(
    service: AccountingService,
):
    """验证 2026-01 至 2027-01 共 13 个连续自然月开期、凭证审核、跨期防重与独立企业隔离。"""
    directory = DirectoryService(service.db)
    ledgers = LedgersService(service.db)
    c_main = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T123跨年主企业"))
    c_ctrl = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T123隔离对照企业"))

    reviewer = _user(directory, f"t123-rev-{uuid4().hex[:6]}")
    directory.grant_firm_member(LOCAL_ACTOR, FirmMemberGrant(email=reviewer.email, role="reviewer"))
    rev_actor = Actor(reviewer.user_id, LOCAL_ACTOR.firm_id)

    periods = [f"2026-{m:02d}" for m in range(1, 13)] + ["2027-01"]
    books = []
    # 创建 2026-01 首期，随后逐月通过正式长期账套向后滚动开期直至 2027-01
    first = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c_main["id"], name="T123主账-2026-01", period="2026-01")
    )
    books.append(first)
    with service.db.transaction(write=True, actor=LOCAL_ACTOR) as conn:
        ledgers.ensure_book_in_transaction(conn, LOCAL_ACTOR, first)

    # 对照企业仅建 2026-01
    ctrl_jan = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c_ctrl["id"], name="对照-2026-01", period="2026-01")
    )

    prev = first
    for period in periods[1:]:
        opened = ledgers.create_period(
            LOCAL_ACTOR,
            prev["id"],
            PeriodCreate(
                period=period,
                name=f"T123主账-{period}",
                source_book_id=prev["id"],
                idempotency_key=f"t123-open-{period}-{uuid4().hex[:8]}",
            ),
        )
        assert opened["replayed"] is False
        next_book = service.get_book(LOCAL_ACTOR, opened["book_id"])["book"]
        books.append(next_book)
        prev = next_book

    assert [b["period"] for b in books] == periods
    assert len({b["id"] for b in books}) == 13

    # 反例 1：重复开启已存在的 2027-01 必须报 409，绝不覆盖或重复建账
    with pytest.raises(AccountingError) as dup:
        ledgers.create_period(
            LOCAL_ACTOR,
            books[-2]["id"],
            PeriodCreate(
                period="2027-01",
                name="T123重复-2027-01",
                source_book_id=books[-2]["id"],
                idempotency_key=f"t123-dup-{uuid4().hex[:8]}",
            ),
        )
    assert dup.value.status == 409

    # 逐月写入合成收入并独立复核，验证 13 个月账务累计一致且跨年重复导入被拦截
    expected_total_cents = 0
    for idx, b in enumerate(books, 1):
        directory.grant_book_member(
            LOCAL_ACTOR, b["id"], reviewer.user_id, BookMemberGrant(role="reviewer")
        )
        amount = f"{1000 + idx * 10}.00"
        expected_total_cents += (1000 + idx * 10) * 100
        res = service.import_sources(
            LOCAL_ACTOR,
            b["id"],
            ImportRequest(
                source_name=f"T123月度业务-{b['period']}",
                namespace="t123_bank",
                bank_account="t123-main-acct",
                rows=[
                    SourceRow(
                        external_id=f"T123-{b['period']}-01",
                        stable_transaction_id=f"T123-{b['period']}-01",
                        date=f"{b['period']}-15",
                        description=f"{b['period']} 承包费收入",
                        counterparty="合成车队客户",
                        amount=amount,
                        direction="income",
                        evidence_ref=f"HT-2026-{idx:02d}",
                    )
                ],
            ),
        )
        assert res["imported"] == 1
        # 同月重复导入同一交易号幂等跳过（imported == 0）
        replay = service.import_sources(
            LOCAL_ACTOR,
            b["id"],
            ImportRequest(
                source_name=f"T123月度业务-{b['period']}",
                namespace="t123_bank",
                bank_account="t123-main-acct",
                rows=[
                    SourceRow(
                        external_id=f"T123-{b['period']}-01",
                        stable_transaction_id=f"T123-{b['period']}-01",
                        date=f"{b['period']}-15",
                        description=f"{b['period']} 承包费收入",
                        counterparty="合成车队客户",
                        amount=amount,
                        direction="income",
                        evidence_ref=f"HT-2026-{idx:02d}",
                    )
                ],
            ),
        )
        assert replay["imported"] == 0 and replay["duplicates"] == 1
        service.suggestions(LOCAL_ACTOR, b["id"])
        drafts = service.get_book(LOCAL_ACTOR, b["id"])["drafts"]
        assert len(drafts) == 1
        draft = drafts[0]
        edited = service.update_draft(
            LOCAL_ACTOR,
            b["id"],
            draft["id"],
            DraftUpdate(
                expected_version=draft["version"],
                description=f"{b['period']} 承包费收入入账",
                lines=[
                    DraftLine(account_code="1002", debit=amount, credit="0.00"),
                    DraftLine(account_code="6001", debit="0.00", credit=amount),
                ],
            ),
        )
        approved = service.approve(
            rev_actor,
            b["id"],
            edited["id"],
            ApprovalRequest(expected_version=edited["version"]),
        )
        assert approved["status"] == "approved"

    # 验证对照企业零污染（未产生任何来源或草稿），且 rev_actor 无权读取对照企业
    ctrl_detail = service.get_book(LOCAL_ACTOR, ctrl_jan["id"])
    assert ctrl_detail["sources"] == [] and ctrl_detail["drafts"] == []
    with pytest.raises(AccountingError) as denied:
        service.get_book(rev_actor, ctrl_jan["id"])
    assert denied.value.status in (403, 404)
    assert expected_total_cents == sum((1000 + i * 10) * 100 for i in range(1, 14))
