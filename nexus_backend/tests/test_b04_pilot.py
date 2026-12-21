"""B04 synthetic pilot: subledger, periodic drafts, report snapshot and close."""

from review_policy_fixtures import post_reviewed_manual

from types import SimpleNamespace

import pytest

from app.accounting.domain import AccountingError
from app.accounting.invariants import cents_to_money, signed_cents_to_money
from app.accounting.models import FirmMemberGrant
from app.b04_close.models import CloseCommand, ClosePreflight
from app.b04_close.service import CloseService
from app.ledgers.models import EntityCreate
from app.ledgers.service import LedgersService
from app.opening.models import AccountCreate
from app.opening.service import OpeningService
from app.periodic.models import (
    AccrualRule,
    ClosingGenerate,
    DepreciableAsset,
    DraftCommand,
    DraftPost,
)
from app.periodic.service import PeriodicService
from app.posting.models import ManualLine, ManualVoucher, OpeningBind
from app.posting.service import PostingService
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from app.subledger.models import (
    AllocationCreate,
    AllocationPart,
    AllocationReverse,
    BankLineCreate,
    BankMatch,
    OpenItemCreate,
)
from app.subledger.service import SubledgerService
from test_business import business
from c01_bank_fixture import verified_bank_account
from test_posting_service import admin, frozen_opening


def setup_b03(case):
    opening = frozen_opening(case)
    posting = PostingService(case.db)
    posting.bind_opening(
        case.manager,
        OpeningBind(
            book_id=case.book["id"], package_version_id=opening["version_id"], reason="B04 绑定期初"
        ),
    )
    return opening, posting


def configure_payable(case, opening):
    from app.subledger.models import ControlAccountCreate

    SubledgerService(case.db).configure_control_account(
        case.manager,
        ControlAccountCreate(
            book_id=case.book["id"],
            kind="payable",
            control_account_id=opening["payable"]["id"],
            control_account_version=1,
            effective_from="2026-01",
            reason="B04 控制科目夹具",
        ),
    )


def test_subledger_partial_payment_aging_control_and_bank(business):
    case = business
    opening, posting = setup_b03(case)
    configure_payable(case, opening)
    subledger = SubledgerService(case.db)
    party = LedgersService(case.db).create_entity(
        case.manager,
        case.book["id"],
        EntityCreate(kind="counterparty", code="B04-C001", name="B04 虚构客户"),
    )
    payment = post_reviewed_manual(
        posting,
        case.manager,
        ManualVoucher(
            command_key="b04-payment-001",
            book_id=case.book["id"],
            voucher_date="2026-10-20",
            description="支付应付账款",
            lines=[
                ManualLine(
                    account_id=opening["payable"]["id"],
                    account_version=1,
                    debit="3000.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=opening["bank"]["id"],
                    account_version=1,
                    debit="0.00",
                    credit="3000.00",
                ),
            ],
        ),
    )
    item = subledger.create_item(
        case.manager,
        OpenItemCreate(
            book_id=case.book["id"],
            kind="payable",
            counterparty_id=party["id"],
            control_account_id=opening["payable"]["id"],
            control_account_version=1,
            original_date="2026-10-01",
            due_date="2026-10-15",
            amount="10000.00",
            source_kind="opening",
            reason="B04 期初未结应付款",
        ),
    )
    allocated = subledger.allocate(
        case.manager,
        AllocationCreate(
            book_id=case.book["id"],
            voucher_id=payment["voucher"]["id"],
            parts=[AllocationPart(item_id=item["id"], amount="3000.00")],
            idempotency_key="b04-alloc-001",
            reason="部分付款",
        ),
    )
    assert allocated["allocations"][0]["amount_cents"] == 300000
    listed = subledger.list_items(case.manager, case.book["id"])
    assert listed[0]["remaining_cents"] == 700000
    aging = subledger.aging(case.manager, case.book["id"], "2026-10-31")
    assert aging["buckets"]["1_30"] == 700000
    control = subledger.control_reconciliation(case.manager, case.book["id"])
    assert control["passed"] is True
    with pytest.raises(AccountingError, match="超过"):
        subledger.allocate(
            case.manager,
            AllocationCreate(
                book_id=case.book["id"],
                voucher_id=payment["voucher"]["id"],
                parts=[AllocationPart(item_id=item["id"], amount="8000.00")],
                idempotency_key="b04-alloc-over",
                reason="超额分配",
            ),
        )
    subledger.reverse_allocation(
        case.manager,
        allocated["allocations"][0]["id"],
        AllocationReverse(idempotency_key="b04-reverse-001", reason="撤销分配"),
    )
    assert subledger.list_items(case.manager, case.book["id"])[0]["remaining_cents"] == 1000000
    line = next(
        row
        for row in payment["lines"]
        if row["code_snapshot"] == "1002" and row["credit_cents"] == 300000
    )
    account = verified_bank_account(
        case, subledger, opening["bank"]["id"], "10000.00", "7000.00", [("2026-10-20", "-3000.00")]
    )
    bank_line = subledger.add_bank_line(
        case.manager,
        BankLineCreate(
            book_id=case.book["id"],
            bank_account_id=account["id"],
            line_date="2026-10-20",
            description="银行付款",
            amount="-3000.00",
        ),
    )
    matched = subledger.match_bank_line(
        case.manager, bank_line["id"], BankMatch(voucher_line_id=line["id"])
    )
    assert matched["status"] == "matched"
    recon = subledger.bank_reconciliation(case.manager, case.book["id"])
    assert recon["unmatched_count"] == 0
    assert recon["passed"] is True


def test_report_is_stale_after_new_posting_and_reopen_is_blocked(business):
    case = business
    opening, posting = setup_b03(case)
    reports = ReportService(case.db)
    report = reports.create(case.manager, case.book["id"], "2026-10")
    report = reports.validate(case.manager, report["report"]["id"])
    report = reports.review(
        admin(case),
        report["report"]["id"],
        ReportCommand(expected_version=1, reason="复核初始报表"),
    )
    post_reviewed_manual(
        posting,
        case.manager,
        ManualVoucher(
            command_key="b04-stale-posting",
            book_id=case.book["id"],
            voucher_date="2026-10-31",
            description="报表复核后新增业务",
            lines=[
                ManualLine(
                    account_id=opening["expense"]["id"],
                    account_version=1,
                    debit="1.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=opening["bank"]["id"],
                    account_version=1,
                    debit="0.00",
                    credit="1.00",
                ),
            ],
        ),
    )
    with pytest.raises(AccountingError, match="输入已变化"):
        reports.publish(
            case.manager,
            report["report"]["id"],
            ReportCommand(expected_version=1, reason="尝试发布旧报表"),
        )
    with pytest.raises(AccountingError, match="重开"):
        CloseService(case.db).reopen(
            case.manager, "not-a-run", CloseCommand(expected_version=1, reason="尝试重开月结")
        )


def test_periodic_accrual_asset_closing_reports_and_close(business):
    case = business
    opening, posting = setup_b03(case)
    configure_payable(case, opening)
    periodic = PeriodicService(case.db)
    ledger_id = opening["ledger_id"]
    profit = OpeningService(case.db).create_account(
        case.manager,
        AccountCreate(
            ledger_id=ledger_id,
            code="4103",
            name="本年利润",
            category="equity",
            normal_balance="credit",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="B04 本年利润",
        ),
    )
    accum = OpeningService(case.db).create_account(
        case.manager,
        AccountCreate(
            ledger_id=ledger_id,
            code="1602",
            name="累计折旧",
            category="asset",
            normal_balance="credit",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="B04 累计折旧",
        ),
    )
    rule = periodic.create_accrual_rule(
        case.manager,
        AccrualRule(
            book_id=case.book["id"],
            name="月末计提",
            amount="100.00",
            debit_account_id=opening["expense"]["id"],
            debit_account_version=1,
            credit_account_id=opening["payable"]["id"],
            credit_account_version=1,
            reason="B04 合成计提",
        ),
    )
    accrual = periodic.generate_accrual(case.manager, rule["id"])
    accrual = periodic.approve(
        admin(case),
        accrual["draft"]["id"],
        DraftCommand(expected_version=accrual["draft"]["version"], reason="复核计提"),
    )
    posted_accrual = periodic.post(
        case.manager,
        accrual["draft"]["id"],
        DraftPost(
            expected_version=accrual["draft"]["version"],
            command_key="b04-accrual-post",
            voucher_date="2026-10-31",
            reason="记账计提",
        ),
    )
    assert posted_accrual["draft"]["status"] == "posted"

    asset = periodic.create_asset(
        case.manager,
        DepreciableAsset(
            book_id=case.book["id"],
            kind="fixed",
            name="B04 虚构设备",
            cost="1200.00",
            residual="0.00",
            life_months=12,
            start_period="2026-10",
            expense_account_id=opening["expense"]["id"],
            expense_account_version=1,
            accum_account_id=accum["id"],
            accum_account_version=1,
            reason="B04 合成折旧",
        ),
    )
    depreciation = periodic.generate_asset(case.manager, asset["id"])
    depreciation = periodic.approve(
        admin(case),
        depreciation["draft"]["id"],
        DraftCommand(expected_version=depreciation["draft"]["version"], reason="复核折旧"),
    )
    periodic.post(
        case.manager,
        depreciation["draft"]["id"],
        DraftPost(
            expected_version=depreciation["draft"]["version"],
            command_key="b04-dep-post",
            voucher_date="2026-10-31",
            reason="记账折旧",
        ),
    )
    # One fully matched bank movement gives the month-end bank evidence a
    # complete coverage line before closing; the opening bank balance is 10,000.
    bank_voucher = post_reviewed_manual(
        posting,
        case.manager,
        ManualVoucher(
            command_key="b04-bank-evidence",
            book_id=case.book["id"],
            voucher_date="2026-10-31",
            description="虚构银行对账证据",
            lines=[
                ManualLine(
                    account_id=opening["bank"]["id"],
                    account_version=1,
                    debit="10000.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=opening["payable"]["id"],
                    account_version=1,
                    debit="0.00",
                    credit="10000.00",
                ),
            ],
        ),
    )
    sub = SubledgerService(case.db)
    account = verified_bank_account(
        case, sub, opening["bank"]["id"], "10000.00", "20000.00", [("2026-10-31", "10000.00")]
    )
    evidence_line = sub.add_bank_line(
        case.manager,
        BankLineCreate(
            book_id=case.book["id"],
            bank_account_id=account["id"],
            line_date="2026-10-31",
            description="虚构银行对账证据",
            amount="10000.00",
        ),
    )
    bank_line_id = next(
        line["id"] for line in bank_voucher["lines"] if line["account_id"] == opening["bank"]["id"]
    )
    sub.match_bank_line(
        case.manager,
        evidence_line["id"],
        BankMatch(voucher_line_id=bank_line_id),
    )
    from test_fsc13_closing_authority import _confirm

    _confirm(case, "internal")
    closing = periodic.generate_closing(
        case.manager,
        ClosingGenerate(
            expected_basis=periodic.workspace(case.manager, case.book["id"])["closing_basis"],
            book_id=case.book["id"],
            period="2026-10",
            idempotency_key="b04-closing-generate",
            reason="B04 期末结转",
            profit_account_id=profit["id"],
            profit_account_version=1,
        ),
    )
    closing = periodic.approve(
        admin(case),
        closing["draft"]["id"],
        DraftCommand(expected_version=closing["draft"]["version"], reason="复核结转"),
    )
    periodic.post(
        case.manager,
        closing["draft"]["id"],
        DraftPost(
            expected_version=closing["draft"]["version"],
            command_key="b04-closing-post",
            voucher_date="2026-10-31",
            reason="记账结转",
        ),
    )
    trial = posting.trial_balance(case.manager, case.book["id"])
    assert trial["totals"]["closing_cents"] == 0

    reports = ReportService(case.db)
    report = reports.create(case.manager, case.book["id"], "2026-10")
    assert report["content"]["checks"]["balance_sheet_passed"] is True
    assert report["content"]["checks"]["cash_flow_passed"] is True
    assert report["content"]["checks"]["unclassified_cash_cents"] == 0
    report = reports.validate(case.manager, report["report"]["id"])
    report = reports.review(
        admin(case),
        report["report"]["id"],
        ReportCommand(expected_version=1, reason="复核报表"),
    )
    assert report["report"]["status"] == "reviewed"

    # The accrual payable now requires an explicit subledger open item;
    # otherwise the reverse reconciliation correctly blocks the close.
    party = LedgersService(case.db).create_entity(
        case.manager,
        case.book["id"],
        EntityCreate(kind="counterparty", code="B04-ACCRUAL", name="虚构计提供应商"),
    )
    SubledgerService(case.db).create_item(
        case.manager,
        OpenItemCreate(
            book_id=case.book["id"],
            kind="payable",
            counterparty_id=party["id"],
            control_account_id=opening["payable"]["id"],
            control_account_version=1,
            original_date="2026-10-01",
            amount="20100.00",
            source_kind="manual",
            reason="计提应付款、期初应付款与银行证据子账",
        ),
    )
    close = CloseService(case.db)
    run = close.preflight(
        case.manager,
        ClosePreflight(
            book_id=case.book["id"],
            period="2026-10",
            report_id=report["report"]["id"],
            idempotency_key="b04-close-preflight",
            reason="B04 月结预检",
        ),
    )
    assert run["close"]["status"] == "preflight_passed", [
        check for check in run["checks"] if check["status"] == "blocked"
    ]
    variance_check = next(c for c in run["checks"] if c["code"] == "fee_variance_pending")
    assert variance_check["status"] == "pass" and variance_check["pending_count"] == 0
    run = close.review(
        admin(case), run["close"]["id"], CloseCommand(expected_version=1, reason="复核月结")
    )
    assert run["close"]["status"] == "reviewed"
    run = close.lock(
        admin(case), run["close"]["id"], CloseCommand(expected_version=1, reason="内部锁期")
    )
    assert run["close"]["status"] == "locked"
    # T74: the month workbench must not continue to advertise an open book.
    from app.monthly.workbench import MonthlyWorkbenchService
    from app.cases.service import CaseService

    monthly = MonthlyWorkbenchService(
        case.db, case.ledger, case.service, CaseService(case.db, case.service)
    )
    rows = monthly.list(case.manager, case.book["period"])["rows"]
    assert next(row for row in rows if row["book_id"] == case.book["id"])["status"] == "closed"
    # Simulate a crash after the report publish committed but before the close
    # run moved from locked to published.
    reports.publish(
        admin(case),
        report["report"]["id"],
        ReportCommand(expected_version=1, reason="模拟报表已发布后崩溃"),
    )
    assert close.get(admin(case), run["close"]["id"])["close"]["status"] == "locked"
    run = close.publish(
        admin(case), run["close"]["id"], CloseCommand(expected_version=1, reason="恢复发布月结")
    )
    assert run["close"]["status"] == "published"
    retried = close.publish(
        admin(case), run["close"]["id"], CloseCommand(expected_version=1, reason="响应丢失后重试")
    )
    assert retried["close"]["status"] == "published"
    with case.db.transaction(actor=admin(case)) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE action='close.publish' AND object_id=?",
                (run["close"]["id"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM report_runs WHERE id=? AND status='published'",
                (run["close"]["report_run_id"],),
            ).fetchone()[0]
            == 1
        )

    # DCP03：客户简报只认已发布冻结报表，金额、版本与锁期必须同源。
    from app.accounting.service import AccountingService
    from app.monthly.briefing import BriefingService

    briefing = BriefingService(case.db, AccountingService(case.db)).briefing(
        admin(case), case.book["id"]
    )
    assert briefing["client_visible"] is True
    assert briefing["source"]["state"] == "published"
    assert briefing["source"]["reason"] == ""
    assert briefing["source"]["report"]["version"] == report["report"]["version"]
    assert briefing["source"]["close"]["status"] == "published"
    content = report["content"]
    assert briefing["flows"]["income"] == cents_to_money(
        content["profit_statement"]["revenue_cents"]
    )
    assert briefing["flows"]["net"] == signed_cents_to_money(
        content["profit_statement"]["profit_cents"]
    )
    assert briefing["balances"]["receivable"] == signed_cents_to_money(
        sum(
            item["amount_cents"]
            for item in content["balance_sheet"]["items"]
            if str(item["code"]).startswith(("1122", "1221"))
        )
    )
    assert briefing["source"]["axes"]["internal_close"]["done"] is True
    assert briefing["source"]["axes"]["tax_filing"]["done"] is False
    with pytest.raises(AccountingError, match="锁期"):
        post_reviewed_manual(
            posting,
            case.manager,
            ManualVoucher(
                command_key="b04-after-lock",
                book_id=case.book["id"],
                voucher_date="2026-10-31",
                description="锁期后尝试记账",
                lines=[
                    ManualLine(
                        account_id=opening["expense"]["id"],
                        account_version=1,
                        debit="1.00",
                        credit="0.00",
                    ),
                    ManualLine(
                        account_id=opening["bank"]["id"],
                        account_version=1,
                        debit="0.00",
                        credit="1.00",
                    ),
                ],
            ),
        )

    # PLT04-B：差异登记在真实锁期后必须被现有锁期规则拒绝。
    from app.tax.variances import FeeVarianceService

    with pytest.raises(AccountingError, match="锁期"):
        FeeVarianceService(case.db).record(
            case.manager,
            case.book["id"],
            kind="cross_period",
            expected_cents=10_000,
            actual_cents=9_500,
            evidence_ref="synthetic://b04/locked-variance",
            idempotency_key="b04-locked-variance",
        )


def test_report_requires_template_for_company_standard(business):
    case = business
    setup_b03(case)
    from app.accounting.service import now

    with case.db.transaction(write=True) as conn:
        conn.execute(
            "INSERT INTO report_templates(id,name,standard,version,effective_from,definition_json,active,created_at) "
            "VALUES('enterprise_general','企业模板','enterprise',1,'2026-01','{}',0,?)",
            (now(),),
        )
        conn.execute(
            "UPDATE accounting_policies SET standard_kind='enterprise' "
            "WHERE ledger_id=(SELECT ledger_id FROM ledger_periods WHERE book_id=?) AND status='active'",
            (case.book["id"],),
        )
    with pytest.raises(AccountingError, match="模板未启用"):
        ReportService(case.db).create(case.manager, case.book["id"], "2026-10")


def test_report_rejects_invalid_template_definition(business):
    case = business
    setup_b03(case)
    reports = ReportService(case.db)
    reports.create(case.manager, case.book["id"], "2026-10")
    with case.db.transaction(write=True) as conn:
        conn.execute(
            "UPDATE report_templates SET definition_json=? WHERE id='small_enterprise_basic'",
            ('{"currency":"CNY","sections":{"balance_sheet":[]}}',),
        )
    with pytest.raises(AccountingError, match="行定义不完整"):
        reports.create(case.manager, case.book["id"], "2026-10")


def test_enterprise_template_generates_balanced_report(business):
    case = business
    setup_b03(case)
    with case.db.transaction(write=True) as conn:
        conn.execute(
            "UPDATE accounting_policies SET standard_kind='enterprise' "
            "WHERE ledger_id=(SELECT ledger_id FROM ledger_periods WHERE book_id=?) AND status='active'",
            (case.book["id"],),
        )
    report = ReportService(case.db).create(case.manager, case.book["id"], "2026-10")
    content = report["content"]
    assert content["balance_sheet"]["label"] == "资产负债表"
    assert content["profit_statement"]["label"] == "利润表"
    assert content["checks"]["balance_sheet_passed"] is True
    assert content["checks"]["profit_statement_passed"] is True


def test_enterprise_chart_seed_is_optional_and_synthetic():
    from app.opening.enterprise_chart import enterprise_chart

    chart = enterprise_chart()
    codes = {row["code"] for row in chart}
    assert {"1001", "1002", "2202", "4001", "6001", "6602"}.issubset(codes)
    assert all(row["normal_balance"] in {"debit", "credit"} for row in chart)
    chart[0]["name"] = "changed"
    assert enterprise_chart()[0]["name"] == "库存现金"
