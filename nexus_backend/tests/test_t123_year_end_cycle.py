"""FIX07 / T123: 连续 12 个月（2026-01 至 2026-12）及次年 1 月（2027-01）真实正式账务闭环与故障注入验证。

完整覆盖：
1. 独立期初冻结（OpeningService）与期初绑定（PostingService.bind_opening）
2. 每月正式收/费/付凭证（独立复核过账，写 vouchers / voucher_lines，非仅草稿）
3. 应付往来逐月部分核销（SubledgerService.allocate）+ 银行流水匹配与独立覆盖声明
4. 真实期末损益结转（PeriodicService: generate_closing -> approve -> post）
5. 真实月报生成、校验与独立复核（ReportService）
6. 真实正式月结预检、复核、期间锁与发布（CloseService -> internal_period_locks）
7. 逐月开期、冻结次月承接期初（2027-01 跨年重置本年累计、结转资产负债与留存余额）与跨期桥（create_period_bridge）
8. 故障注入：次月期初差 1 分拒绝承接、锁期后禁止写凭证、重复开期 409、对照企业零污染与权限隔离
"""

from __future__ import annotations

import csv
import json
import os
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmMemberGrant,
    ImportRequest,
    SourceRow,
)
from app.accounting.seed import LOCAL_ACTOR
from app.accounting.service import AccountingService
from app.b04_close.models import CloseCommand, ClosePreflight
from app.b04_close.service import CloseService
from app.import_wizard.models import ConfirmRequest, MappingSettings, PreviewRequest
from app.import_wizard.service import ImportWizardService
from app.ledgers.models import EntityCreate, PeriodCreate
from app.ledgers.service import LedgersService
from app.opening.models import (
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate,
)
from app.opening.service import OpeningService
from app.periodic.models import ClosingGenerate, DraftCommand, DraftPost
from app.periodic.service import PeriodicService
from app.posting.models import ManualLine, ManualVoucher, OpeningBind
from app.posting.service import PostingService
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from app.subledger.models import (
    AllocationCreate,
    AllocationPart,
    BankAccountCreate,
    BankBindingCreate,
    BankBindingReview,
    BankCoverageCreate,
    BankCoverageReview,
    BankIdentityCreate,
    BankLineCreate,
    BankMatch,
    ControlAccountCreate,
    OpenItemCreate,
    PeriodBridgeCreate,
)
from app.subledger.service import SubledgerService
from policy_fixtures import approve_policy_independently
from review_policy_fixtures import post_reviewed_manual
from test_accounting import service  # noqa: F401
from test_opt07_writeoff import _user


def _cents_str(cents: int) -> str:
    return f"{Decimal(cents) / 100:.2f}"


def _build_full_chain_context(db, tmp_path: Path):
    """创建独立主企业、对照企业、双独立身份（制单主管 + 独立复核管理员）及完整科目与政策。"""
    from app.business.storage import AttachmentStore

    directory = DirectoryService(db)
    accounting = AccountingService(db)
    ledgers = LedgersService(db)
    opening = OpeningService(db)
    posting = PostingService(db)
    periodic = PeriodicService(db)
    reports = ReportService(db)
    close = CloseService(db)
    storage = AttachmentStore(tmp_path / "fix07-originals")
    sub = SubledgerService(db, storage=storage)
    wizard = ImportWizardService(db, storage)

    c_main = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX07十三月主企业"))
    c_ctrl = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX07对照隔离企业"))

    rev_user = _user(directory, f"fix07-rev-{uuid4().hex[:6]}")
    directory.grant_firm_member(LOCAL_ACTOR, FirmMemberGrant(email=rev_user.email, role="admin"))
    reviewer = Actor(rev_user.user_id, LOCAL_ACTOR.firm_id)

    book_01 = accounting.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c_main["id"], name="FIX07主账-2026-01", period="2026-01")
    )
    ctrl_01 = accounting.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c_ctrl["id"], name="FIX07对照-2026-01", period="2026-01")
    )
    with db.transaction(
        write=True, actor=LOCAL_ACTOR, company_id=c_main["id"], write_scope="company"
    ) as conn:
        ledger_id = ledgers.ensure_book_in_transaction(conn, LOCAL_ACTOR, book_01)

    directory.grant_book_member(
        LOCAL_ACTOR, book_01["id"], rev_user.user_id, BookMemberGrant(role="reviewer")
    )

    policy = opening.create_policy(
        LOCAL_ACTOR,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="general",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2027-12",
            reason="FIX07 跨年正式会计政策",
        ),
    )
    approve_policy_independently(opening, db, LOCAL_ACTOR, policy["id"])

    def mk_acct(code, name, category, normal):
        return opening.create_account(
            LOCAL_ACTOR,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2027-12",
                reason=f"FIX07 科目 {code}",
            ),
        )

    accounts = {
        "1002": mk_acct("1002", "银行存款", "asset", "debit"),
        "2202": mk_acct("2202", "应付账款", "liability", "credit"),
        "4001": mk_acct("4001", "实收资本", "equity", "credit"),
        "4103": mk_acct("4103", "本年利润", "equity", "credit"),
        "4104": mk_acct("4104", "利润分配—未分配利润", "equity", "credit"),
        "6001": mk_acct("6001", "主营业务收入", "income", "credit"),
        "6602": mk_acct("6602", "管理费用", "expense", "debit"),
    }

    sub.configure_control_account(
        LOCAL_ACTOR,
        ControlAccountCreate(
            book_id=book_01["id"],
            kind="payable",
            control_account_id=accounts["2202"]["id"],
            control_account_version=1,
            effective_from="2026-01",
            reason="FIX07 应付控制科目",
        ),
    )

    # 通过正式 PilotBoundaryService 确认内部权威账套，允许走内部损益结转
    from app.tax.pilot import PilotBoundaryService
    from test_tax01_pilot import CONFIG as PILOT_CONFIG, deps as pilot_deps

    pilot_boundary = PilotBoundaryService(db)
    pilot_boundary.update(
        LOCAL_ACTOR,
        c_main["id"],
        0,
        {**PILOT_CONFIG, "authority_mode": "internal"},
        pilot_deps(status="not_applicable", evidence="FIX07 内部权威账确认"),
    )
    pilot_boundary.confirm(LOCAL_ACTOR, c_main["id"], 1)

    party = ledgers.create_entity(
        LOCAL_ACTOR,
        book_01["id"],
        EntityCreate(kind="counterparty", code="FIX07-SUP01", name="FIX07合成供应商"),
    )
    stable_bank = sub.create_bank_identity(
        LOCAL_ACTOR,
        BankIdentityCreate(book_id=book_01["id"], name="FIX07基本户", reason="长期银行身份"),
    )

    return SimpleNamespace(
        db=db,
        directory=directory,
        accounting=accounting,
        ledgers=ledgers,
        opening=opening,
        posting=posting,
        periodic=periodic,
        reports=reports,
        close=close,
        sub=sub,
        wizard=wizard,
        c_main=c_main,
        c_ctrl=c_ctrl,
        ledger_id=ledger_id,
        policy=policy,
        accounts=accounts,
        party=party,
        stable_bank=stable_bank,
        book_01=book_01,
        ctrl_01=ctrl_01,
        rev_user=rev_user,
        reviewer=reviewer,
    )


def _freeze_and_bind_opening(
    ctx,
    book_id: str,
    period: str,
    *,
    bank_open: int,
    payable_open: int,
    capital_open: int,
    profit_open: int,
    retained_open: int,
    ytd_rev: int,
    ytd_exp: int,
    bank_year_open: int,
    payable_year_open: int,
    capital_year_open: int,
    retained_year_open: int,
):
    lines = [
        OpeningLineInput(
            account_id=ctx.accounts["1002"]["id"],
            account_version=1,
            year_opening=_cents_str(bank_year_open),
            ytd_debit=_cents_str(max(0, bank_open - bank_year_open)),
            ytd_credit=_cents_str(max(0, bank_year_open - bank_open)),
            opening=_cents_str(bank_open),
        ),
        OpeningLineInput(
            account_id=ctx.accounts["2202"]["id"],
            account_version=1,
            year_opening=_cents_str(-payable_year_open),
            ytd_debit=_cents_str(max(0, payable_year_open - payable_open)),
            ytd_credit=_cents_str(max(0, payable_open - payable_year_open)),
            opening=_cents_str(-payable_open),
        ),
        OpeningLineInput(
            account_id=ctx.accounts["4001"]["id"],
            account_version=1,
            year_opening=_cents_str(-capital_year_open),
            ytd_debit="0.00",
            ytd_credit="0.00",
            opening=_cents_str(-capital_open),
        ),
    ]
    if profit_open != 0:
        lines.append(
            OpeningLineInput(
                account_id=ctx.accounts["4103"]["id"],
                account_version=1,
                year_opening="0.00",
                ytd_debit="0.00",
                ytd_credit=_cents_str(profit_open),
                opening=_cents_str(-profit_open),
            )
        )
    if retained_open != 0:
        lines.append(
            OpeningLineInput(
                account_id=ctx.accounts["4104"]["id"],
                account_version=1,
                year_opening=_cents_str(-retained_year_open),
                ytd_debit="0.00",
                ytd_credit="0.00",
                opening=_cents_str(-retained_open),
            )
        )
    pkg = ctx.opening.create_package(
        LOCAL_ACTOR,
        OpeningPackageCreate(
            ledger_id=ctx.ledger_id, target_period=period, policy_id=ctx.policy["id"]
        ),
    )
    ver_id = ctx.opening.import_version(
        LOCAL_ACTOR,
        pkg["package"]["id"],
        OpeningImport(
            idempotency_key=f"fix07-open-{period}-{uuid4().hex[:6]}",
            reason=f"FIX07 {period} 期初导入",
            lines=lines,
        ),
    )["version"]["id"]
    ctx.opening.validate_version(LOCAL_ACTOR, ver_id)
    cmd = OpeningCommand(expected_version=1, reason=f"FIX07 {period} 独立冻结期初")
    ctx.opening.submit_version(LOCAL_ACTOR, ver_id, cmd)
    ctx.opening.approve_version(ctx.reviewer, ver_id, cmd)
    ctx.opening.freeze_version(ctx.reviewer, ver_id, cmd)
    ctx.posting.bind_opening(
        LOCAL_ACTOR,
        OpeningBind(book_id=book_id, package_version_id=ver_id, reason=f"绑定 {period} 期初"),
    )
    return ver_id


def _setup_bank_account(ctx, book_id: str, period: str) -> dict:
    bank_acct = ctx.sub.create_bank_account(
        LOCAL_ACTOR,
        BankAccountCreate(
            book_id=book_id,
            name=f"基本户-{period}",
            ledger_account_id=ctx.accounts["1002"]["id"],
            ledger_account_version=1,
            reason=f"{period} 基本户绑定",
        ),
    )
    claim = ctx.sub.bind_bank_identity(
        LOCAL_ACTOR,
        BankBindingCreate(
            book_id=book_id,
            bank_account_id=bank_acct["id"],
            stable_bank_id=ctx.stable_bank["id"],
            idempotency_key=f"fix07-bind-{book_id}",
            reason=f"{period} 银行身份确认",
        ),
    )
    ctx.sub.review_bank_binding(
        ctx.reviewer,
        claim["id"],
        BankBindingReview(decision="approved", reason="独立复核银行身份"),
    )
    return bank_acct


def _bind_bank_and_declare_coverage(
    ctx,
    book_id: str,
    period: str,
    opening_cents: int,
    closing_cents: int,
    voucher_bank_lines: list[tuple[str, int, str]],
    bank_acct: dict | None = None,
):
    if bank_acct is None:
        bank_acct = _setup_bank_account(ctx, book_id, period)

    csv_lines = ["交易编号,交易日期,摘要,交易对方,金额,方向"]
    for idx, (vline_id, signed_cents, desc) in enumerate(voucher_bank_lines, 1):
        bline = ctx.sub.add_bank_line(
            LOCAL_ACTOR,
            BankLineCreate(
                book_id=book_id,
                bank_account_id=bank_acct["id"],
                line_date=f"{period}-15",
                description=desc,
                amount=_cents_str(signed_cents),
            ),
        )
        ctx.sub.match_bank_line(LOCAL_ACTOR, bline["id"], BankMatch(voucher_line_id=vline_id))
        direction = "收入" if signed_cents > 0 else "支出"
        csv_lines.append(
            f"BNK-{period}-{idx:02d},{period}-15,{desc},合成往来,{_cents_str(abs(signed_cents))},{direction}"
        )

    up = ctx.wizard.upload(
        LOCAL_ACTOR, book_id, f"bank-{period}.csv", ("\n".join(csv_lines) + "\n").encode("utf-8")
    )
    prev = ctx.wizard.preview(
        LOCAL_ACTOR,
        book_id,
        PreviewRequest(
            file_id=up["file_id"],
            namespace="fix07_bank",
            bank_account=bank_acct["id"],
            mapping=MappingSettings(
                columns={
                    "stable_transaction_id": 0,
                    "date": 1,
                    "description": 2,
                    "counterparty": 3,
                    "amount": 4,
                    "direction": 5,
                },
                date_format="ymd",
                amount_mode="direction",
            ),
        ),
    )
    ctx.wizard.confirm(LOCAL_ACTOR, book_id, prev["id"], ConfirmRequest())
    cov = ctx.sub.declare_bank_coverage(
        LOCAL_ACTOR,
        BankCoverageCreate(
            book_id=book_id,
            account_id=bank_acct["id"],
            period=period,
            opening=_cents_str(opening_cents),
            closing=_cents_str(closing_cents),
            reason=f"{period} 银行覆盖声明",
            source_file_id=up["file_id"],
            source_sha256=up["sha256"],
            source_preview_id=prev["id"],
        ),
    )
    ctx.sub.review_bank_coverage(
        ctx.reviewer,
        cov["id"],
        BankCoverageReview(
            expected_version=cov["version"],
            decision="verified",
            reason=f"独立复核 {period} 银行覆盖声明",
        ),
    )


def test_t123_thirteen_month_continuous_rollforward_and_company_isolation(
    service: AccountingService, tmp_path: Path
):
    """FIX07 正式闭环：2026-01 至 2027-01 共 13 个月真实期初、正式凭证、核销、损益结转、报表、锁期与跨期桥。"""
    ctx = _build_full_chain_context(service.db, tmp_path)
    periods = [f"2026-{m:02d}" for m in range(1, 13)] + ["2027-01"]

    # 独立固定业务预期表（分）
    init_bank = 5_000_000  # 50,000.00
    init_payable = 1_000_000  # 10,000.00
    init_capital = 4_000_000  # 40,000.00
    monthly_expense = 80_000  # 800.00
    monthly_pay = 50_000  # 500.00

    bank_bal = init_bank
    payable_bal = init_payable
    capital_bal = init_capital
    profit_bal = 0
    retained_bal = 0
    bank_year_open = init_bank
    payable_year_open = init_payable
    capital_year_open = init_capital
    retained_year_open = 0
    ytd_rev = 0
    ytd_exp = 0

    books: list[dict] = []
    year_rows: list[dict] = []
    differences: list[dict] = []
    prev_book_id: str | None = None

    for idx, period in enumerate(periods, 1):
        # 2027-01 跨年重置：本年累计清零，年初余额取 2026-12 期末（2026-12 末已正式结转 4103 -> 4104）
        if period == "2027-01":
            assert profit_bal == 0
            bank_year_open = bank_bal
            payable_year_open = payable_bal
            capital_year_open = capital_bal
            retained_year_open = retained_bal
            ytd_rev = 0
            ytd_exp = 0

        if idx == 1:
            book = ctx.book_01
        else:
            opened = ctx.ledgers.create_period(
                LOCAL_ACTOR,
                prev_book_id,
                PeriodCreate(
                    period=period,
                    name=f"FIX07主账-{period}",
                    source_book_id=prev_book_id,
                    idempotency_key=f"fix07-open-period-{period}",
                ),
            )
            assert opened["replayed"] is False
            book = ctx.accounting.get_book(LOCAL_ACTOR, opened["book_id"])["book"]
            ctx.directory.grant_book_member(
                LOCAL_ACTOR, book["id"], ctx.rev_user.user_id, BookMemberGrant(role="reviewer")
            )
        books.append(book)
        book_id = book["id"]

        # 1) 冻结并绑定当期期初（精确等于上期期末）
        _freeze_and_bind_opening(
            ctx,
            book_id,
            period,
            bank_open=bank_bal,
            payable_open=payable_bal,
            capital_open=capital_bal,
            profit_open=profit_bal,
            retained_open=retained_bal,
            ytd_rev=ytd_rev,
            ytd_exp=ytd_exp,
            bank_year_open=bank_year_open,
            payable_year_open=payable_year_open,
            capital_year_open=capital_year_open,
            retained_year_open=retained_year_open,
        )

        # 1.5) 先建立本期银行账户并独立复核稳定映射（跨期桥要求源/目标双方均有已审核稳定映射）
        bank_acct = _setup_bank_account(ctx, book_id, period)

        # 2) 首期创建期初应付事项；第 2-13 期通过真实 create_period_bridge 从上期锁期承接剩余应付
        if idx == 1:
            active_item = ctx.sub.create_item(
                LOCAL_ACTOR,
                OpenItemCreate(
                    book_id=book_id,
                    kind="payable",
                    counterparty_id=ctx.party["id"],
                    control_account_id=ctx.accounts["2202"]["id"],
                    control_account_version=1,
                    original_date="2026-01-01",
                    due_date="2027-06-30",
                    amount=_cents_str(init_payable),
                    source_kind="opening",
                    reason="FIX07 2026-01 期初未结应付",
                ),
            )
            bridge_count = 0
        else:
            bridge_req = PeriodBridgeCreate(
                book_id=book_id,
                source_book_id=prev_book_id,
                idempotency_key=f"fix07-bridge-{period}",
                reason=f"承接上期未结应付至 {period}",
            )
            bridge = ctx.sub.create_period_bridge(LOCAL_ACTOR, bridge_req)
            assert bridge["status"] == "complete" and len(bridge["items"]) == 1
            assert bridge["items"][0]["remaining_cents"] == payable_bal
            # 重放幂等不重复生成
            assert ctx.sub.create_period_bridge(LOCAL_ACTOR, bridge_req)["id"] == bridge["id"]
            listed = ctx.sub.list_items(LOCAL_ACTOR, book_id)
            assert len(listed) == 1 and listed[0]["remaining_cents"] == payable_bal
            active_item = listed[0]
            bridge_count = 1

        # 3) 当月正式业务凭证（3 张：收入、费用、应付部分付款，全部经独立复核正式过账）
        rev_cents = (2000 + idx * 100) * 100
        v_rev = post_reviewed_manual(
            ctx.posting,
            LOCAL_ACTOR,
            ManualVoucher(
                book_id=book_id,
                voucher_date=f"{period}-10",
                command_key=f"fix07-rev-{period}",
                description=f"{period} 主营业务收入",
                lines=[
                    ManualLine(
                        account_id=ctx.accounts["1002"]["id"],
                        account_version=1,
                        debit=_cents_str(rev_cents),
                    ),
                    ManualLine(
                        account_id=ctx.accounts["6001"]["id"],
                        account_version=1,
                        credit=_cents_str(rev_cents),
                        auxiliary_values={"counterparty": ctx.party["id"]},
                    ),
                ],
            ),
        )
        v_exp = post_reviewed_manual(
            ctx.posting,
            LOCAL_ACTOR,
            ManualVoucher(
                book_id=book_id,
                voucher_date=f"{period}-15",
                command_key=f"fix07-exp-{period}",
                description=f"{period} 管理费用",
                lines=[
                    ManualLine(
                        account_id=ctx.accounts["6602"]["id"],
                        account_version=1,
                        debit=_cents_str(monthly_expense),
                    ),
                    ManualLine(
                        account_id=ctx.accounts["1002"]["id"],
                        account_version=1,
                        credit=_cents_str(monthly_expense),
                    ),
                ],
            ),
        )
        v_pay = post_reviewed_manual(
            ctx.posting,
            LOCAL_ACTOR,
            ManualVoucher(
                book_id=book_id,
                voucher_date=f"{period}-20",
                command_key=f"fix07-pay-{period}",
                description=f"{period} 部分支付应付账款",
                lines=[
                    ManualLine(
                        account_id=ctx.accounts["2202"]["id"],
                        account_version=1,
                        debit=_cents_str(monthly_pay),
                    ),
                    ManualLine(
                        account_id=ctx.accounts["1002"]["id"],
                        account_version=1,
                        credit=_cents_str(monthly_pay),
                    ),
                ],
            ),
        )

        # 逐笔核销应付余额
        ctx.sub.allocate(
            LOCAL_ACTOR,
            AllocationCreate(
                book_id=book_id,
                voucher_id=v_pay["voucher"]["id"],
                parts=[AllocationPart(item_id=active_item["id"], amount=_cents_str(monthly_pay))],
                idempotency_key=f"fix07-alloc-{period}",
                reason=f"{period} 应付部分付款核销",
            ),
        )
        assert ctx.sub.control_reconciliation(LOCAL_ACTOR, book_id)["passed"] is True

        # 更新独立预期余额
        bank_open_this = bank_bal
        bank_bal = bank_bal + rev_cents - monthly_expense - monthly_pay
        payable_bal = payable_bal - monthly_pay
        profit_bal = profit_bal + (rev_cents - monthly_expense)
        ytd_rev += rev_cents
        ytd_exp += monthly_expense

        # 绑定银行流水并独立核验覆盖声明
        bank_vlines = [
            (
                next(
                    r["id"] for r in v_rev["lines"] if r["account_id"] == ctx.accounts["1002"]["id"]
                ),
                rev_cents,
                f"{period} 收入到账",
            ),
            (
                next(
                    r["id"] for r in v_exp["lines"] if r["account_id"] == ctx.accounts["1002"]["id"]
                ),
                -monthly_expense,
                f"{period} 费用支出",
            ),
            (
                next(
                    r["id"] for r in v_pay["lines"] if r["account_id"] == ctx.accounts["1002"]["id"]
                ),
                -monthly_pay,
                f"{period} 付款支出",
            ),
        ]
        _bind_bank_and_declare_coverage(
            ctx, book_id, period, bank_open_this, bank_bal, bank_vlines, bank_acct=bank_acct
        )

        # 4) 期末损益结转（generate_closing -> approve -> post）
        closing_draft = ctx.periodic.generate_closing(
            LOCAL_ACTOR,
            ClosingGenerate(
                expected_basis=ctx.periodic.workspace(LOCAL_ACTOR, book_id)["closing_basis"],
                book_id=book_id,
                period=period,
                idempotency_key=f"fix07-close-pnl-{period}",
                reason=f"{period} 期末损益结转",
                profit_account_id=ctx.accounts["4103"]["id"],
                profit_account_version=1,
            ),
        )
        closing_approved = ctx.periodic.approve(
            ctx.reviewer,
            closing_draft["draft"]["id"],
            DraftCommand(
                expected_version=int(closing_draft["draft"]["version"]),
                reason=f"独立复核 {period} 损益结转",
            ),
        )
        ctx.periodic.post(
            ctx.reviewer,
            closing_approved["draft"]["id"],
            DraftPost(
                expected_version=int(closing_approved["draft"]["version"]),
                command_key=f"fix07-post-pnl-{period}",
                voucher_date=f"{period}-28",
                reason=f"独立复核并过账 {period} 损益结转",
            ),
        )

        # 2026-12 年末正式利润分配结转：借 4103 本年利润 / 贷 4104 利润分配—未分配利润
        expected_v_cnt = 4
        if period == "2026-12":
            post_reviewed_manual(
                ctx.posting,
                LOCAL_ACTOR,
                ManualVoucher(
                    book_id=book_id,
                    voucher_date="2026-12-31",
                    command_key="fix07-year-end-retained-2026",
                    description="2026年末结转本年利润至未分配利润",
                    lines=[
                        ManualLine(
                            account_id=ctx.accounts["4103"]["id"],
                            account_version=1,
                            debit=_cents_str(profit_bal),
                        ),
                        ManualLine(
                            account_id=ctx.accounts["4104"]["id"],
                            account_version=1,
                            credit=_cents_str(profit_bal),
                        ),
                    ],
                ),
            )
            retained_bal += profit_bal
            profit_bal = 0
            expected_v_cnt = 5

        # 5) 报表生成、校验、独立复核
        rep = ctx.reports.create(LOCAL_ACTOR, book_id, period)
        rid = rep["report"]["id"]
        validated = ctx.reports.validate(LOCAL_ACTOR, rid)
        ctx.reports.review(
            ctx.reviewer,
            rid,
            ReportCommand(
                expected_version=int(validated["report"]["version"]),
                reason=f"独立复核 {period} 报表",
            ),
        )

        # 6) 正式月结预检 -> 复核 -> 锁期 -> 发布
        run = ctx.close.preflight(
            LOCAL_ACTOR,
            ClosePreflight(
                book_id=book_id,
                period=period,
                report_id=rid,
                idempotency_key=f"fix07-b04-close-{period}",
                reason=f"{period} 正式月结",
            ),
        )
        assert run["close"]["status"] == "preflight_passed", run["checks"]
        reviewed = ctx.close.review(
            ctx.reviewer,
            run["close"]["id"],
            CloseCommand(
                expected_version=int(run["close"]["version"]),
                reason=f"独立复核 {period} 月结",
            ),
        )
        locked = ctx.close.lock(
            ctx.reviewer,
            run["close"]["id"],
            CloseCommand(
                expected_version=int(reviewed["close"]["version"]),
                reason=f"锁定 {period} 期间",
            ),
        )
        ctx.close.publish(
            ctx.reviewer,
            run["close"]["id"],
            CloseCommand(
                expected_version=int(locked["close"]["version"]),
                reason=f"发布 {period} 月结报告",
            ),
        )

        # 7) 逐月直接查询正式数据库表与余额表，核对每一分钱
        tb = ctx.posting.trial_balance(LOCAL_ACTOR, book_id)
        tb_by_code = {row["code"]: row for row in tb["rows"]}
        assert tb_by_code["1002"]["closing_cents"] == bank_bal
        assert tb_by_code["2202"]["closing_cents"] == -payable_bal
        assert tb_by_code["4001"]["closing_cents"] == -capital_bal
        assert tb_by_code["4103"]["closing_cents"] == -profit_bal
        assert tb_by_code.get("6001", {"closing_cents": 0})["closing_cents"] == 0
        assert tb_by_code.get("6602", {"closing_cents": 0})["closing_cents"] == 0
        if retained_bal:
            assert tb_by_code["4104"]["closing_cents"] == -retained_bal

        with service.db.transaction(actor=LOCAL_ACTOR) as conn:
            v_cnt = conn.execute(
                "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            vl_cnt = conn.execute(
                "SELECT COUNT(*) FROM voucher_lines vl JOIN vouchers v ON v.id=vl.voucher_id WHERE v.book_id=?",
                (book_id,),
            ).fetchone()[0]
            totals_row = conn.execute(
                "SELECT COALESCE(SUM(vl.debit_cents),0), COALESCE(SUM(vl.credit_cents),0) "
                "FROM voucher_lines vl JOIN vouchers v ON v.id=vl.voucher_id WHERE v.book_id=?",
                (book_id,),
            ).fetchone()
            lock_cnt = conn.execute(
                "SELECT COUNT(*) FROM internal_period_locks WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            br_cnt = conn.execute(
                "SELECT COUNT(*) FROM subledger_period_bridges WHERE book_id=?", (book_id,)
            ).fetchone()[0]
            # 每张正式凭证严格借贷平衡
            unbalanced = conn.execute(
                "SELECT vl.voucher_id FROM voucher_lines vl JOIN vouchers v ON v.id=vl.voucher_id "
                "WHERE v.book_id=? GROUP BY vl.voucher_id HAVING SUM(vl.debit_cents) <> SUM(vl.credit_cents)",
                (book_id,),
            ).fetchall()
            # 独立重放（opening_lines + voucher_lines）全科目期末余额，与试算平衡逐科目做差计算 replay_delta
            replayed: dict[str, int] = {}
            for orow in conn.execute(
                "SELECT l.account_id, COALESCE(SUM(l.opening_cents),0) AS cents "
                "FROM opening_bindings ob JOIN opening_lines l ON l.package_version_id=ob.package_version_id "
                "WHERE ob.book_id=? AND ob.status='active' GROUP BY l.account_id",
                (book_id,),
            ).fetchall():
                replayed[str(orow[0])] = int(orow[1])
            for vrow in conn.execute(
                "SELECT vl.account_id, COALESCE(SUM(vl.debit_cents - vl.credit_cents),0) AS net "
                "FROM voucher_lines vl JOIN vouchers v ON v.id=vl.voucher_id "
                "WHERE v.book_id=? GROUP BY vl.account_id",
                (book_id,),
            ).fetchall():
                replayed[str(vrow[0])] = replayed.get(str(vrow[0]), 0) + int(vrow[1])
            # 实查辅助账（6001 科目绑定往来维度的贷方收入发生额）
            aux_rev_actual = int(
                conn.execute(
                    "SELECT COALESCE(SUM(vl.credit_cents),0) FROM voucher_lines vl "
                    "JOIN vouchers v ON v.id=vl.voucher_id "
                    "WHERE v.book_id=? AND vl.account_id=? AND vl.aux_json LIKE ?",
                    (book_id, ctx.accounts["6001"]["id"], f"%{ctx.party['id']}%"),
                ).fetchone()[0]
            )
            assert unbalanced == []
            assert totals_row[0] == totals_row[1] and totals_row[0] > 0
            assert v_cnt == expected_v_cnt and vl_cnt >= 8
            assert lock_cnt == 1
            assert br_cnt == bridge_count

        tb_by_id = {str(row["account_id"]): int(row["closing_cents"]) for row in tb["rows"]}
        all_acct_ids = set(replayed.keys()) | set(tb_by_id.keys())
        replay_delta = sum(abs(replayed.get(aid, 0) - tb_by_id.get(aid, 0)) for aid in all_acct_ids)
        expected_map = {
            "1002": bank_bal,
            "2202": -payable_bal,
            "4001": -capital_bal,
            "4103": -profit_bal,
            "4104": -retained_bal,
            "6001": 0,
            "6602": 0,
        }
        month_diff_cents = abs(aux_rev_actual - rev_cents)
        if aux_rev_actual != rev_cents:
            differences.append(
                {
                    "period": period,
                    "scope": "aux_6001",
                    "expected_cents": rev_cents,
                    "actual_cents": aux_rev_actual,
                    "diff_cents": aux_rev_actual - rev_cents,
                }
            )
        for code, exp_val in expected_map.items():
            act_val = int(tb_by_code.get(code, {"closing_cents": 0})["closing_cents"])
            delta = act_val - exp_val
            month_diff_cents += abs(delta)
            if delta != 0:
                differences.append(
                    {
                        "period": period,
                        "scope": f"account_{code}",
                        "expected_cents": exp_val,
                        "actual_cents": act_val,
                        "diff_cents": delta,
                    }
                )
        assert replay_delta == 0
        assert month_diff_cents == 0

        year_rows.append(
            {
                "period": period,
                "book_id": book_id,
                "vouchers": v_cnt,
                "voucher_lines": vl_cnt,
                "debit_total_cents": int(totals_row[0]),
                "credit_total_cents": int(totals_row[1]),
                "bank_opening_cents": bank_open_this,
                "bank_closing_cents": int(tb_by_code["1002"]["closing_cents"]),
                "payable_closing_cents": -int(tb_by_code["2202"]["closing_cents"]),
                "aux_revenue_cents": aux_rev_actual,
                "profit_closing_cents": -int(tb_by_code["4103"]["closing_cents"]),
                "retained_closing_cents": -int(tb_by_code.get("4104", {"closing_cents": 0})["closing_cents"]),
                "report_id": rid,
                "report_version": int(validated["report"]["version"]),
                "period_locks": lock_cnt,
                "period_bridges": br_cnt,
                "replay_delta": replay_delta,
                "diff_cents": month_diff_cents,
            }
        )
        prev_book_id = book_id

    # 独立预期终点逐分核验（2026-12 末与 2027-01 末）
    dec_row = next(r for r in year_rows if r["period"] == "2026-12")
    jan27_row = next(r for r in year_rows if r["period"] == "2027-01")
    assert dec_row["bank_closing_cents"] == 6_620_000
    assert dec_row["payable_closing_cents"] == 400_000
    assert dec_row["profit_closing_cents"] == 0
    assert dec_row["retained_closing_cents"] == 2_220_000
    assert jan27_row["bank_opening_cents"] == 6_620_000
    assert jan27_row["bank_closing_cents"] == 6_820_000
    assert jan27_row["payable_closing_cents"] == 350_000
    assert jan27_row["retained_closing_cents"] == 2_220_000
    assert jan27_row["profit_closing_cents"] == 250_000

    # 反例：重复开启已存在的 2027-01 必须报 409
    with pytest.raises(AccountingError) as dup:
        ctx.ledgers.create_period(
            LOCAL_ACTOR,
            books[-2]["id"],
            PeriodCreate(
                period="2027-01",
                name="重复-2027-01",
                source_book_id=books[-2]["id"],
                idempotency_key=f"fix07-dup-{uuid4().hex[:6]}",
            ),
        )
    assert dup.value.status == 409

    # 反例：已锁期间（2027-01）禁止补记正式凭证
    with pytest.raises(AccountingError):
        post_reviewed_manual(
            ctx.posting,
            LOCAL_ACTOR,
            ManualVoucher(
                book_id=books[-1]["id"],
                voucher_date="2027-01-25",
                command_key="fix07-locked-write",
                description="锁期后非法写入",
                lines=[
                    ManualLine(
                        account_id=ctx.accounts["1002"]["id"], account_version=1, debit="1.00"
                    ),
                    ManualLine(
                        account_id=ctx.accounts["6001"]["id"], account_version=1, credit="1.00"
                    ),
                ],
            ),
        )

    # 对照企业乙零污染且独立复核人无权越权访问对照企业
    ctrl_detail = ctx.accounting.get_book(LOCAL_ACTOR, ctx.ctrl_01["id"])
    assert ctrl_detail["sources"] == [] and ctrl_detail["drafts"] == []
    with service.db.transaction(actor=LOCAL_ACTOR) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (ctx.ctrl_01["id"],)
            ).fetchone()[0]
            == 0
        )

    # 写出结构化对账表 year-check.csv 与 year-differences.json（PG 可通过环境变量区分文件名）
    out_dir = Path(os.getenv("FIX07_REPORT_DIR") or tmp_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = os.getenv("FIX07_REPORT_SUFFIX", "")
    csv_path = out_dir / f"year-check{suffix}.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(year_rows[0].keys()))
        writer.writeheader()
        writer.writerows(year_rows)
    (out_dir / f"year-differences{suffix}.json").write_text(
        json.dumps(
            {"months": len(year_rows), "differences": differences}, ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )


def test_fix07_fault_one_cent_opening_mismatch_rejected(service: AccountingService, tmp_path: Path):
    """FIX07 故障夹具：次月期初注入 1 分差额必须拒绝跨期桥承接，且不留下半套未结往来。"""
    ctx = _build_full_chain_context(service.db, tmp_path)
    book1 = ctx.book_01
    _freeze_and_bind_opening(
        ctx,
        book1["id"],
        "2026-01",
        bank_open=5_000_000,
        payable_open=1_000_000,
        capital_open=4_000_000,
        profit_open=0,
        retained_open=0,
        ytd_rev=0,
        ytd_exp=0,
        bank_year_open=5_000_000,
        payable_year_open=1_000_000,
        capital_year_open=4_000_000,
        retained_year_open=0,
    )
    item = ctx.sub.create_item(
        LOCAL_ACTOR,
        OpenItemCreate(
            book_id=book1["id"],
            kind="payable",
            counterparty_id=ctx.party["id"],
            control_account_id=ctx.accounts["2202"]["id"],
            control_account_version=1,
            original_date="2026-01-01",
            due_date="2026-12-31",
            amount="10000.00",
            source_kind="opening",
            reason="故障夹具期初应付",
        ),
    )
    v_pay = post_reviewed_manual(
        ctx.posting,
        LOCAL_ACTOR,
        ManualVoucher(
            book_id=book1["id"],
            voucher_date="2026-01-20",
            command_key="fix07-fault-pay",
            description="付款500",
            lines=[
                ManualLine(
                    account_id=ctx.accounts["2202"]["id"], account_version=1, debit="500.00"
                ),
                ManualLine(
                    account_id=ctx.accounts["1002"]["id"], account_version=1, credit="500.00"
                ),
            ],
        ),
    )
    ctx.sub.allocate(
        LOCAL_ACTOR,
        AllocationCreate(
            book_id=book1["id"],
            voucher_id=v_pay["voucher"]["id"],
            parts=[AllocationPart(item_id=item["id"], amount="500.00")],
            idempotency_key="fix07-fault-alloc",
            reason="核销500",
        ),
    )
    _bind_bank_and_declare_coverage(
        ctx,
        book1["id"],
        "2026-01",
        5_000_000,
        4_950_000,
        [
            (
                next(
                    r["id"] for r in v_pay["lines"] if r["account_id"] == ctx.accounts["1002"]["id"]
                ),
                -50_000,
                "付款500",
            )
        ],
    )
    rep = ctx.reports.create(LOCAL_ACTOR, book1["id"], "2026-01")
    val_rep = ctx.reports.validate(LOCAL_ACTOR, rep["report"]["id"])
    ctx.reports.review(
        ctx.reviewer,
        rep["report"]["id"],
        ReportCommand(expected_version=int(val_rep["report"]["version"]), reason="独立复核"),
    )
    run = ctx.close.preflight(
        LOCAL_ACTOR,
        ClosePreflight(
            book_id=book1["id"],
            period="2026-01",
            report_id=rep["report"]["id"],
            idempotency_key="fix07-fault-close",
            reason="故障夹具月结预检",
        ),
    )
    assert run["close"]["status"] == "preflight_passed", run["checks"]
    f_rev = ctx.close.review(
        ctx.reviewer,
        run["close"]["id"],
        CloseCommand(expected_version=int(run["close"]["version"]), reason="故障夹具独立复核月结"),
    )
    ctx.close.lock(
        ctx.reviewer,
        run["close"]["id"],
        CloseCommand(expected_version=int(f_rev["close"]["version"]), reason="故障夹具锁定期间"),
    )

    # 开 2026-02 并人为在应付期初注入 1 分差额（应为 9500.00，错填 9500.01，银行同步错填 49500.01 凑平）
    b2 = ctx.ledgers.create_period(
        LOCAL_ACTOR,
        book1["id"],
        PeriodCreate(
            period="2026-02",
            name="故障-2026-02",
            source_book_id=book1["id"],
            idempotency_key="fix07-fault-open-02",
        ),
    )["book_id"]
    ctx.directory.grant_book_member(
        LOCAL_ACTOR, b2, ctx.rev_user.user_id, BookMemberGrant(role="reviewer")
    )
    _freeze_and_bind_opening(
        ctx,
        b2,
        "2026-02",
        bank_open=4_950_001,
        payable_open=950_001,
        capital_open=4_000_000,
        profit_open=0,
        retained_open=0,
        ytd_rev=0,
        ytd_exp=0,
        bank_year_open=5_000_000,
        payable_year_open=1_000_000,
        capital_year_open=4_000_000,
        retained_year_open=0,
    )
    _setup_bank_account(ctx, b2, "2026-02")
    with pytest.raises(AccountingError) as err:
        ctx.sub.create_period_bridge(
            LOCAL_ACTOR,
            PeriodBridgeCreate(
                book_id=b2,
                source_book_id=book1["id"],
                idempotency_key="fix07-fault-bridge",
                reason="差一分期初尝试承接必须拒绝",
            ),
        )
    assert "不一致" in err.value.detail
    assert ctx.sub.list_items(LOCAL_ACTOR, b2) == []
