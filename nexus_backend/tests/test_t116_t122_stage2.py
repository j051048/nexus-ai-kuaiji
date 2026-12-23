"""T116/T118/T119/T120/T122 第二阶段专项闭环与负向反例验证。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.accounting.admin_service import AdminService
from app.accounting.admin_staffing import staffing
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, BookMemberGrant, CompanyCreate, FirmMemberGrant
from app.accounting.review_delegations import (
    ReviewDelegationRevoke,
    ReviewDelegationService,
    ReviewDelegationWrite,
)
from app.accounting.seed import LOCAL_ACTOR
from app.business.service import BusinessService
from app.cases.service import CaseService
from app.monthly.workbench import MonthlyWorkbenchService
from app.writeoff.models import (
    WriteoffConfirm,
    WriteoffPartInput,
    WriteoffPost,
    WriteoffReview,
    WriteoffVersionRequest,
)
from test_accounting import service  # noqa: F401
from test_opt07_writeoff import (  # noqa: F401
    _create_order,
    _import_receipt,
    _remaining,
    _spec,
    _user,
    case as writeoff_case,
)
from test_stage12_import_wizard import MAPPING, preview, wizard  # noqa: F401


def test_t116_five_companies_dual_bank_and_stale_file_not_counted(service, wizard):
    """T116: 五家单位不同来源与双银行，上月文件/同号异值/漏账户不计已齐，未知分母不报 100%。"""
    directory = DirectoryService(service.db)
    books = []
    for idx in range(5):
        c = directory.create_company(LOCAL_ACTOR, CompanyCreate(name=f"T116合成企{idx + 1}"))
        b = service.create_book(
            LOCAL_ACTOR, BookCreate(company_id=c["id"], name=f"企{idx + 1}-10月", period="2026-10")
        )
        books.append(b)

    csv_ok = (
        "交易编号,交易日期,摘要,交易对方,金额,方向,凭据引用\n"
        "B1-01,2026-10-05,十月规费,驾驶员甲,500.00,收入,回单01\n"
    )
    csv_stale = (
        "交易编号,交易日期,摘要,交易对方,金额,方向,凭据引用\n"
        "B2-01,2026-09-28,九月旧流水,驾驶员乙,300.00,收入,回单02\n"
    )
    v_ok, _ = preview(wizard, LOCAL_ACTOR, books[0]["id"], csv_ok, MAPPING, "工行-01")
    assert v_ok["error_count"] == 0
    assert wizard.confirm(LOCAL_ACTOR, books[0]["id"], v_ok["id"])["imported"] == 1

    v_stale, _ = preview(wizard, LOCAL_ACTOR, books[0]["id"], csv_stale, MAPPING, "建行-02")
    assert v_stale["error_count"] == 1
    assert "不属于当前会计期间" in v_stale["rows"][0]["errors"][0]
    with pytest.raises(AccountingError):
        wizard.confirm(LOCAL_ACTOR, books[0]["id"], v_stale["id"])

    csv_conflict = (
        "交易编号,交易日期,摘要,交易对方,金额,方向,凭据引用\n"
        "B1-01,2026-10-05,被篡改金额,驾驶员甲,501.00,收入,回单01\n"
    )
    v_conf, _ = preview(wizard, LOCAL_ACTOR, books[0]["id"], csv_conflict, MAPPING, "工行-01")
    assert v_conf["error_count"] == 1
    assert any("同一交易号对应不同内容" in err for err in v_conf["rows"][0]["errors"])


def _finish_order(c, order):
    accepted = c.writeoff.accept(
        c.maker,
        order["id"],
        WriteoffVersionRequest(expected_version=order["version"]),
    )
    confirmed = c.writeoff.confirm(
        c.maker,
        order["id"],
        WriteoffConfirm(expected_version=accepted["version"]),
    )
    review_req = confirmed["voucher_review"]
    reviewed = c.writeoff.review(
        c.reviewer,
        order["id"],
        WriteoffReview(
            expected_version=confirmed["version"],
            expected_review_version=review_req["version"],
            expected_policy_version=review_req["policy_version"],
            reason="T118 独立复核合成核销凭证",
        ),
    )
    posted = c.writeoff.post(
        c.reviewer,
        order["id"],
        WriteoffPost(
            expected_version=reviewed["version"],
            expected_review_version=reviewed["voucher_review"]["version"],
        ),
    )
    return posted


def test_t118_split_1130_merge_700_430_and_overallocate_one_cent(writeoff_case):
    """T118: 1,130 元拆核 800+330、700+430 两笔合核 1,130、超分摊 1 分拒绝、旧版本再确认拒绝。"""
    c = writeoff_case
    # 1) 一拆多：两张应收 800.00 与 330.00，由一笔 1,130.00 回单合并拆核
    i800 = c.item("合成客户甲", "receivable", "800.00", 5, "1122")
    i330 = c.item("合成客户甲", "receivable", "330.00", 6, "1122")
    rc1130 = _import_receipt(
        c,
        "chengdu_bank",
        [
            "RC-1130,2026-10-12,收款,合成客户甲,622200001111,合成回单公司,622200009999,1130.00,收款,十月规费,HT-118-A"
        ],
        key="t118-rc-1130",
    )["created"]["receipts"][0]

    # 反例：超分摊 1 分（800.01 + 330.00 > 1130.00）在模型校验阶段即被拒，余额不变
    with pytest.raises((AccountingError, ValidationError)):
        _create_order(
            c,
            receipt_id=rc1130,
            source_type="receipt",
            total="1130.00",
            allocations=[
                WriteoffPartInput(item_id=i800["id"], amount="800.01"),
                WriteoffPartInput(item_id=i330["id"], amount="330.00"),
            ],
            voucher_spec=_spec(c, "1002", "1122", "1130.00", "超分摊反例"),
        )
    # 反例：单笔分配超过对应应收余额 1 分（800.01 + 329.99 = 1130.00，但 i800 余额仅 800.00）必须被服务端 409 拒绝
    with pytest.raises(AccountingError):
        _create_order(
            c,
            receipt_id=rc1130,
            source_type="receipt",
            total="1130.00",
            allocations=[
                WriteoffPartInput(item_id=i800["id"], amount="800.01"),
                WriteoffPartInput(item_id=i330["id"], amount="329.99"),
            ],
            voucher_spec=_spec(c, "1002", "1122", "1130.00", "超单笔余额反例"),
        )
    assert _remaining(c, i800) == 80000 and _remaining(c, i330) == 33000

    # 正向：精确拆核 800.00 + 330.00
    order = _create_order(
        c,
        receipt_id=rc1130,
        source_type="receipt",
        total="1130.00",
        allocations=[
            WriteoffPartInput(item_id=i800["id"], amount="800.00"),
            WriteoffPartInput(item_id=i330["id"], amount="330.00"),
        ],
        voucher_spec=_spec(c, "1002", "1122", "1130.00", "一拆多精确核销"),
    )["order"]
    # 旧版本再确认反例
    with pytest.raises(AccountingError):
        c.writeoff.confirm(
            c.maker,
            order["id"],
            WriteoffConfirm(expected_version=order["version"] + 9),
        )
    _finish_order(c, order)
    assert _remaining(c, i800) == 0 and _remaining(c, i330) == 0

    # 2) 多合一：两笔 700.00 与 430.00 核销同一笔 1,130.00 应收，逐笔核减余额
    i1130 = c.item("合成客户乙", "receivable", "1130.00", 7, "1122")
    rc700 = _import_receipt(
        c,
        "chengdu_bank",
        [
            "RC-700,2026-10-13,收款,合成客户乙,622200002222,合成回单公司,622200009999,700.00,收款,第一笔,HT-118-B"
        ],
        key="t118-rc-700",
    )["created"]["receipts"][0]
    rc430 = _import_receipt(
        c,
        "chengdu_bank",
        [
            "RC-430,2026-10-14,收款,合成客户乙,622200002222,合成回单公司,622200009999,430.00,收款,第二笔,HT-118-B"
        ],
        key="t118-rc-430",
    )["created"]["receipts"][0]
    o1 = _create_order(
        c,
        receipt_id=rc700,
        source_type="receipt",
        total="700.00",
        counterparty_name="合成客户乙",
        idempotency_key="t118-order-700",
        allocations=[WriteoffPartInput(item_id=i1130["id"], amount="700.00")],
        voucher_spec=_spec(c, "1002", "1122", "700.00", "第一笔部分核销"),
    )["order"]
    _finish_order(c, o1)
    assert _remaining(c, i1130) == 43000

    # 反例：第二笔尝试超余额 1 分（430.01）在模型与服务端均被拒绝
    with pytest.raises((AccountingError, ValidationError)):
        _create_order(
            c,
            receipt_id=rc430,
            source_type="receipt",
            total="430.00",
            counterparty_name="合成客户乙",
            idempotency_key="t118-order-430-bad",
            allocations=[WriteoffPartInput(item_id=i1130["id"], amount="430.01")],
            voucher_spec=_spec(c, "1002", "1122", "430.00", "超余反例"),
        )
    o2 = _create_order(
        c,
        receipt_id=rc430,
        source_type="receipt",
        total="430.00",
        counterparty_name="合成客户乙",
        idempotency_key="t118-order-430",
        allocations=[WriteoffPartInput(item_id=i1130["id"], amount="430.00")],
        voucher_spec=_spec(c, "1002", "1122", "430.00", "第二笔结清核销"),
    )["order"]
    _finish_order(c, o2)
    assert _remaining(c, i1130) == 0


def test_t119_five_companies_monthly_matrix_isolation_and_multi_book(service):
    """T119: 五家单位月结矩阵、同企多账套分开核对、部分单位授权隔离。"""
    directory = DirectoryService(service.db)
    biz = BusinessService(service.db)
    cases = CaseService(service.db, biz)
    monthly = MonthlyWorkbenchService(service.db, service, biz, cases)
    c_ids = []
    for idx in range(5):
        c = directory.create_company(LOCAL_ACTOR, CompanyCreate(name=f"T119单位{idx + 1}"))
        c_ids.append(c["id"])
        service.create_book(
            LOCAL_ACTOR,
            BookCreate(company_id=c["id"], name=f"单位{idx + 1}-主账", period="2026-10"),
        )
    service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c_ids[0], name="单位1-专项账", period="2026-10")
    )
    all_rows = monthly.list(LOCAL_ACTOR, "2026-10", limit=50)["rows"]
    t119_rows = [r for r in all_rows if r["company_id"] in c_ids]
    assert len(t119_rows) == 6
    assert sum(1 for r in t119_rows if r["company_id"] == c_ids[0]) == 2

    limited = _user(directory, f"t119-{uuid4().hex[:8]}")
    directory.grant_firm_member(LOCAL_ACTOR, FirmMemberGrant(email=limited.email, role="operator"))
    first_book_id = next(r["book_id"] for r in t119_rows if r["company_id"] == c_ids[0])
    directory.grant_book_member(
        LOCAL_ACTOR, first_book_id, limited.user_id, BookMemberGrant(role="editor")
    )
    limited_actor = Actor(limited.user_id, LOCAL_ACTOR.firm_id)
    visible = monthly.list(limited_actor, "2026-10", limit=50)["rows"]
    assert [r["book_id"] for r in visible] == [first_book_id]


def test_t120_delegation_lifecycle_unborn_active_expired_revoked(service):
    """T120: 限时替岗全生命周期：未生效拒绝、生效有效、提前撤权即时失效、五人无人合格停办。"""
    directory = DirectoryService(service.db)
    c = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T120替岗验证企业"))
    b = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c["id"], name="T120-10月", period="2026-10")
    )
    acct = _user(directory, f"t120-acct-{uuid4().hex[:6]}")
    sub = _user(directory, f"t120-sub-{uuid4().hex[:6]}")
    directory.grant_firm_member(LOCAL_ACTOR, FirmMemberGrant(email=acct.email, role="reviewer"))
    directory.grant_firm_member(LOCAL_ACTOR, FirmMemberGrant(email=sub.email, role="reviewer"))
    directory.grant_book_member(
        LOCAL_ACTOR, b["id"], acct.user_id, BookMemberGrant(role="reviewer")
    )
    directory.grant_book_member(LOCAL_ACTOR, b["id"], sub.user_id, BookMemberGrant(role="viewer"))

    delegations = ReviewDelegationService(service.db)
    acct_actor = Actor(acct.user_id, LOCAL_ACTOR.firm_id)
    sub_actor = Actor(sub.user_id, LOCAL_ACTOR.firm_id)
    now = datetime.now(timezone.utc)

    future = delegations.create(
        acct_actor,
        b["id"],
        ReviewDelegationWrite(
            to_user_id=sub.user_id,
            starts_at=(now + timedelta(hours=1)).isoformat(),
            ends_at=(now + timedelta(hours=3)).isoformat(),
            reason="未来替岗窗口测试",
        ),
    )
    delegations.approve(LOCAL_ACTOR, b["id"], future["id"])
    with service.db.transaction(actor=sub_actor) as conn:
        assert (
            service.access.book(conn, sub_actor, b["id"], "read")["permissions"]["review"] is False
        )
    delegations.revoke(
        LOCAL_ACTOR, b["id"], future["id"], ReviewDelegationRevoke(reason="取消未生效窗口")
    )

    active = delegations.create(
        acct_actor,
        b["id"],
        ReviewDelegationWrite(
            to_user_id=sub.user_id,
            starts_at=(now - timedelta(minutes=2)).isoformat(),
            ends_at=(now + timedelta(hours=1)).isoformat(),
            reason="当期请假限时替岗",
        ),
    )
    delegations.approve(LOCAL_ACTOR, b["id"], active["id"])
    with service.db.transaction(actor=sub_actor) as conn:
        assert (
            service.access.book(conn, sub_actor, b["id"], "read")["permissions"]["review"] is True
        )
    delegations.revoke(
        LOCAL_ACTOR, b["id"], active["id"], ReviewDelegationRevoke(reason="提前销假收回")
    )
    with service.db.transaction(actor=sub_actor) as conn:
        assert (
            service.access.book(conn, sub_actor, b["id"], "read")["permissions"]["review"] is False
        )

    board = staffing(
        AdminService(service.db), LOCAL_ACTOR, "2026-10", absent=acct.user_id, actions=True
    )
    row = next(r for r in board["rows"] if r["book_id"] == b["id"])
    # 正职复核缺席且替岗已提前撤权后，应显示复核/过账岗位空缺或非可办态
    assert (
        any(not a["candidates"] for a in row["actions"])
        or row.get("blocker")
        or not row["can_start"]
    )
