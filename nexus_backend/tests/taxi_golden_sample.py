"""C5 合成出租车有限公司 2026-10 完整月金样例。

全部数据为合成虚构数据，只在临时 SQLite 上通过正式的单据、独立复核、
凭证复核与报表流程运行，不连接真实 OA、银行或税控系统。
"""

from __future__ import annotations

from types import SimpleNamespace

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.invariants import money_to_cents
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.cases.oa_snapshots import OALine, OASnapshotService, OASnapshotWrite
from app.connectors.models import ErrorRetry, ImportCreate
from app.connectors.service import ConnectorService
from app.documents.accrual_ledger import (
    AccrualDictionaryCreate,
    AccrualLedgerService,
    GeneratePlanRequest,
    PlanDocumentRequest,
)
from app.documents.arrears import ArrearsCreate, ArrearsService
from app.documents.models import (
    DocumentApprove,
    DocumentCreate,
    DocumentLineInput,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.payment_ledger import (
    PaymentLedgerImport,
    PaymentLedgerDocumentRequest,
    PaymentLedgerPaymentOrderRequest,
    PaymentLedgerRow,
    PaymentLedgerService,
)
from app.documents.roles import DocumentVoucherRoleService
from app.documents.service import DocumentService
from app.ledgers.models import EntityCreate, ManagerGrant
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
from app.posting.models import OpeningBind
from app.posting.service import PostingService
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from app.subledger.models import ControlAccountCreate, OpenItemCreate
from app.subledger.service import SubledgerService
from app.tax.fees import TaxFeeService
from app.treasury.roles import PaymentRoleService
from app.treasury.service import PaymentService

PERIOD = "2026-10"
COMPANY_NAME = "合成出租车有限公司"
SECOND_COMPANY_NAME = "合成出租车二公司"
FIRM_NAME = "合成出租车金样事务所"
OUTSIDE_FIRM_NAME = "合成出租车外部事务所"

ACCOUNTS = (
    ("1002", "银行存款", "asset", "debit"),
    ("1122", "应收账款", "asset", "debit"),
    ("2202", "应付账款", "liability", "credit"),
    ("2221", "应交税费", "liability", "credit"),
    ("6001", "主营业务收入", "income", "credit"),
    ("6602", "管理费用", "expense", "debit"),
)

CONTRACT_HEADER = "合同编号,客户名称,合同名称,签订日期,开始日期,结束日期,合同金额,合同状态"
RECEIVABLE_HEADER = "应收单号,合同编号,客户名称,应收日期,到期日期,应收金额,收款状态"
RECEIPT_HEADER = "收款单号,应收单号,合同编号,客户名称,收款日期,收款金额,银行流水号,收款方式"
BANK_STATEMENT_HEADER = "账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要"
BANK_RECEIPT_HEADER = "账号,流水号,交易日期,收付方向,回单金额,对方户名,回单编号"
OA_APPROVAL_HEADER = "审批单号,申请人,部门,审批金额,提交日期,审批日期,审批状态,事由"
OA_PAID_HEADER = (
    "付款单号,审批单号,供应商名称,供应商编码,收款账户,付款金额,付款日期,发票状态,"
    "发票号码,发票金额,预算编码,预算金额,核算科目编码,对方科目编码,来源链接"
)
BANK_ACCOUNT = "622200001234"

INCOME_LINES = (("1122", "debit", 80000), ("6001", "credit", 80000))
RECEIPT_LINES = (("1002", "debit", 72000), ("1122", "credit", 72000))
ARREARS_LINES = (("1122", "debit", 8000), ("6001", "credit", 8000))
PAYMENT_MAINTENANCE_LINES = (("6602", "debit", 12000), ("1002", "credit", 12000))
PAYMENT_INSURANCE_LINES = (("6602", "debit", 8000), ("1002", "credit", 8000))
ACCRUAL_LINES = (("6602", "debit", 10000), ("2202", "credit", 10000))


def _user(directory: DirectoryService, name: str) -> SimpleNamespace:
    identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
    directory.register_identity(identity)
    return identity


def _version_of(account: dict) -> int:
    data = dict(account)
    return int(data.get("version") or data.get("current_version") or 1)


def _csv(header: str, rows: list[str]) -> str:
    return "\n".join([header, *rows])


def _formal_opening(db: Database, owner: Actor, reviewer: Actor, book: dict) -> dict[str, dict]:
    ledger = LedgersService(db)
    ledger.grant_manager(
        owner,
        book["id"],
        ManagerGrant(user_id=reviewer.user_id, reason="C5 金样虚构正式核算期初"),
    )
    with db.transaction(actor=owner) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
        ).fetchone()[0]
    opening = OpeningService(db)
    policy = opening.create_policy(
        owner,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="small_scale",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="C5 合成出租车金样虚构核算政策",
        ),
    )
    opening.approve_policy(reviewer, policy["id"])
    accounts = {
        code: opening.create_account(
            owner,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="C5 合成出租车金样虚构核算科目",
            ),
        )
        for code, name, category, normal in ACCOUNTS
    }
    package = opening.create_package(
        owner,
        OpeningPackageCreate(
            ledger_id=ledger_id,
            target_period=book["period"],
            policy_id=policy["id"],
        ),
    )
    version = opening.import_version(
        owner,
        package["package"]["id"],
        OpeningImport(
            idempotency_key="c5-taxi-golden-opening-2026-10",
            reason="C5 合成出租车金样零期初，不编造业务余额",
            lines=[
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=_version_of(account),
                    year_opening="0.00",
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening="0.00",
                )
                for account in accounts.values()
            ],
        ),
    )
    version_id = version["version"]["id"]
    opening.validate_version(owner, version_id)
    opening.submit_version(
        owner,
        version_id,
        OpeningCommand(expected_version=1, reason="提交零余额正式期初"),
    )
    opening.approve_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="独立确认期初无余额"),
    )
    opening.freeze_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="冻结独立复核期初"),
    )
    PostingService(db).bind_opening(
        owner,
        OpeningBind(
            book_id=book["id"],
            package_version_id=version_id,
            reason="C5 金样绑定正式期初",
        ),
    )
    return accounts


def _guard(action) -> int:
    try:
        action()
    except AccountingError as error:
        return int(error.status)
    raise AssertionError("期望被拒绝的操作竟然成功")


def _post_chain(service, maker, reviewer, book_id, document, note):
    submitted = service.submit(
        maker,
        book_id,
        document["id"],
        DocumentSubmit(expected_version=document["version"]),
    )
    assert submitted["status"] == "submitted"
    approved = service.approve(
        reviewer,
        book_id,
        document["id"],
        DocumentApprove(expected_version=submitted["version"], note=note),
    )
    assert approved["status"] == "approved"
    requested = service.generate_voucher(
        maker,
        book_id,
        document["id"],
        DocumentVoucherRequest(expected_version=approved["version"]),
    )
    assert requested["vouchers"]["generation"]["status"] == "pending"
    posted = service.review_voucher(
        reviewer,
        book_id,
        document["id"],
        DocumentVoucherReview(expected_version=requested["version"], reason="C5 金样凭证复核无误"),
    )
    assert posted["vouchers"]["generation"]["status"] == "posted"
    return posted


def _doc_projection(document: dict) -> dict:
    generation = document["vouchers"]["generation"]
    voucher = generation["voucher"]
    return {
        "document_no": document["document_no"],
        "document_type": document["document_type"],
        "document_date": document["document_date"],
        "summary": document["summary"],
        "status": document["status"],
        "amount_cents": int(document["total_amount_cents"]),
        "lines": [
            {
                "account_code": line["account_code"],
                "direction": line["direction"],
                "amount_cents": int(line["amount_cents"]),
            }
            for line in document["lines"]
        ],
        "voucher": {
            "voucher_no_label": voucher["voucher_no_label"],
            "voucher_date": voucher["voucher_date"],
            "status": voucher["status"],
            "amount_cents": int(voucher["amount_cents"]),
            "lines": [
                {
                    "account_code": line["account_code"],
                    "direction": "debit" if money_to_cents(line["debit"]) > 0 else "credit",
                    "amount_cents": money_to_cents(line["debit"]) or money_to_cents(line["credit"]),
                }
                for line in generation["preview"]["lines"]
            ],
        },
        "events": [
            {"action": event["action"], "from": event["from_status"], "to": event["to_status"]}
            for event in document["events"]
        ],
    }


def run_golden(db_path) -> dict:
    """Run the full synthetic taxi month and return the deterministic golden record."""
    db = Database(db_path)
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    documents = DocumentService(db)
    ledger_service = LedgersService(db)
    subledger = SubledgerService(db)
    payments = PaymentService(db)
    oa_snapshots = OASnapshotService(db)
    ledger = PaymentLedgerService(db, documents, oa_snapshots, payments)
    connector = ConnectorService(db)
    reports = ReportService(db)
    posting = PostingService(db)

    owner = _user(directory, "taxi-owner")
    firm = directory.create_firm(owner.user_id, FirmCreate(name=FIRM_NAME))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name=COMPANY_NAME))
    second_company = directory.create_company(manager, CompanyCreate(name=SECOND_COMPANY_NAME))
    book = accounting.create_book(
        manager,
        BookCreate(name="合成出租车账套 2026-10", period=PERIOD, company_id=company["id"]),
    )
    second_book = accounting.create_book(
        manager,
        BookCreate(
            name="合成出租车二公司账套 2026-10",
            period=PERIOD,
            company_id=second_company["id"],
        ),
    )

    def member(name: str, firm_role: str, book_role: str) -> Actor:
        identity = _user(directory, name)
        directory.grant_firm_member(manager, FirmMemberGrant(email=identity.email, role=firm_role))
        directory.grant_book_member(
            manager,
            book["id"],
            identity.user_id,
            BookMemberGrant(role=book_role),
        )
        return Actor(identity.user_id, firm["id"])

    maker = member("taxi-maker", "operator", "editor")
    reviewer = member("taxi-reviewer", "reviewer", "reviewer")
    cashier = member("taxi-cashier", "operator", "viewer")
    readonly = member("taxi-viewer", "operator", "viewer")

    outsider_identity = _user(directory, "taxi-outsider")
    outside_firm = directory.create_firm(
        outsider_identity.user_id, FirmCreate(name=OUTSIDE_FIRM_NAME)
    )
    outsider = Actor(outsider_identity.user_id, outside_firm["id"])
    outside_company = directory.create_company(outsider, CompanyCreate(name="合成出租车外部企业"))
    accounting.create_book(
        outsider,
        BookCreate(
            name="外部合成账套",
            period=PERIOD,
            company_id=outside_company["id"],
        ),
    )

    accounts = _formal_opening(db, manager, reviewer, book)

    voucher_roles = DocumentVoucherRoleService(db)
    voucher_roles.grant(
        manager,
        book["id"],
        maker.user_id,
        role="voucher_maker",
        reason="C5 金样制单岗",
    )
    voucher_roles.grant(
        manager,
        book["id"],
        reviewer.user_id,
        role="voucher_reviewer",
        reason="C5 金样凭证复核岗",
    )
    PaymentRoleService(db).grant(
        manager,
        book["id"],
        cashier.user_id,
        role="cashier",
        reason="C5 金样付款制单岗",
    )
    PaymentRoleService(db).grant(
        manager,
        book["id"],
        reviewer.user_id,
        role="treasury_approver",
        reason="C5 金样付款审批岗",
    )

    customer = ledger_service.create_entity(
        manager,
        book["id"],
        EntityCreate(kind="counterparty", code="CUST-TAXI-A", name="合成出租车客户甲"),
    )
    subledger.configure_control_account(
        manager,
        ControlAccountCreate(
            book_id=book["id"],
            kind="receivable",
            control_account_id=accounts["1122"]["id"],
            control_account_version=_version_of(accounts["1122"]),
            required_aux=[],
            effective_from="2026-01",
            reason="C5 金样应收控制科目",
        ),
    )
    arrears_item = subledger.create_item(
        manager,
        OpenItemCreate(
            book_id=book["id"],
            kind="receivable",
            counterparty_id=customer["id"],
            control_account_id=accounts["1122"]["id"],
            control_account_version=_version_of(accounts["1122"]),
            original_date="2026-08-15",
            due_date="2026-09-15",
            amount="80.00",
            reason="C5 金样欠费事项",
        ),
    )

    with db.transaction(actor=manager) as conn:
        company_id = conn.execute(
            "SELECT company_id FROM books WHERE id=?", (book["id"],)
        ).fetchone()[0]

    def run_import(channel: str, filename: str, header: str, rows: list[str]) -> dict:
        result = connector.create_import(
            manager,
            ImportCreate(
                company_id=company_id,
                channel=channel,
                book_id=book["id"],
                sync_mode="incremental",
                filename=filename,
                content=_csv(header, rows),
                idempotency_key=None,
                auto_run=True,
            ),
        )
        return result

    contract_import = run_import(
        "chuguan_contract",
        "c5-contracts-2026-10.csv",
        CONTRACT_HEADER,
        [
            "HT-2026-001,合成出租车客户甲,出租车承包经营合同,2026-01-01,2026-01-01,2026-12-31,1600.00,履行中",
        ],
    )
    assert contract_import["state"] == "completed"

    receivable_import = run_import(
        "chuguan_receivable",
        "c5-receivables-2026-10.csv",
        RECEIVABLE_HEADER,
        [
            "YS-202610-001,HT-2026-001,合成出租车客户甲,2026-10-05,2026-10-31,500.00,未收",
            "YS-202610-002,HT-2026-001,合成出租车客户甲,2026-10-06,2026-10-31,abc,未收",
        ],
    )
    assert receivable_import["state"] == "partial"
    import_detail = connector.get_import(manager, receivable_import["id"])
    assert len(import_detail["errors"]) == 1
    error = import_detail["errors"][0]
    retried = connector.retry_error(
        manager,
        error["id"],
        ErrorRetry(expected_version=error["version"], corrections={"amount": "300.00"}),
    )
    assert retried["resolved"] is True
    assert retried["error"]["state"] == "resolved"
    assert retried["error"]["resolution_code"] == "corrected"
    assert retried["import"]["accepted_rows"] == 2

    receipt_import = run_import(
        "chuguan_receipt",
        "c5-receipts-2026-10.csv",
        RECEIPT_HEADER,
        [
            "SK-202610-001,YS-202610-001,HT-2026-001,合成出租车客户甲,2026-10-12,500.00,BANK-STMT-001,银行转账",
            "SK-202610-002,YS-202610-002,HT-2026-001,合成出租车客户甲,2026-10-20,220.00,BANK-STMT-002,银行转账",
        ],
    )
    assert receipt_import["state"] == "completed"

    statement_import = run_import(
        "bank_statement",
        "c5-bank-statements-2026-10.csv",
        BANK_STATEMENT_HEADER,
        [
            f"{BANK_ACCOUNT},BANK-STMT-001,2026-10-12,收入,500.00,1500.00,合成出租车客户甲,承包款",
            f"{BANK_ACCOUNT},BANK-STMT-002,2026-10-20,收入,220.00,1720.00,合成出租车客户甲,承包款",
            f"{BANK_ACCOUNT},BANK-STMT-003,2026-10-18,支出,120.00,1600.00,合成维修厂,车辆维修",
            f"{BANK_ACCOUNT},BANK-STMT-004,2026-10-22,支出,80.00,1640.00,合成保险公司,车辆保险",
        ],
    )
    assert statement_import["state"] == "completed"

    bank_receipt_import = run_import(
        "bank_receipt",
        "c5-bank-receipts-2026-10.csv",
        BANK_RECEIPT_HEADER,
        [
            f"{BANK_ACCOUNT},BANK-STMT-001,2026-10-12,收入,500.00,合成出租车客户甲,HD-001",
            f"{BANK_ACCOUNT},BANK-STMT-002,2026-10-20,收入,220.00,合成出租车客户甲,HD-002",
        ],
    )
    assert bank_receipt_import["state"] == "completed"
    matches = connector.list_bank_matches(manager, company_id, book_id=book["id"], status="matched")
    assert matches["total"] == 2

    approval_import = run_import(
        "weaver_oa_approval",
        "c5-oa-approvals-2026-10.csv",
        OA_APPROVAL_HEADER,
        [
            "SP-202610-001,合成出租车管理员,运营部,120.00,2026-10-16,2026-10-17,已通过,车辆维修付款",
            "SP-202610-002,合成出租车管理员,运营部,80.00,2026-10-20,2026-10-21,已通过,车辆保险付款",
        ],
    )
    assert approval_import["state"] == "completed"

    ledger = PaymentLedgerService(db, documents, oa_snapshots, payments)
    # OPT02：OA 已付款来源不可再发起付款；金样的付款指令改用带已核准 OA 快照的
    # 付款申请来源（payable / unpaid），保证「申请→单据→付款指令→凭证」全链路可走。
    payable_entries = {}
    for key, supplier, payee_account, amount, pay_date, purpose in (
        ("FK-202610-001", "合成维修厂", "6222000055550001", "120.00", "2026-10-18", "车辆维修付款"),
        (
            "FK-202610-002",
            "合成保险公司",
            "6222000066660002",
            "80.00",
            "2026-10-22",
            "车辆保险付款",
        ),
    ):
        snapshot = oa_snapshots.register(
            manager,
            book["id"],
            OASnapshotWrite(
                oa_event_id=f"OA-EVENT-{key}",
                oa_version=1,
                period=PERIOD,
                title=f"C5 金样付款申请审批 {key}",
                approved_by="合成审批人",
                approved_at=f"{pay_date}T09:00:00+08:00",
                lines=[
                    OALine(
                        account_code="6602",
                        amount_cents=money_to_cents(amount),
                        description=purpose,
                    )
                ],
            ),
        )
        imported = ledger.import_rows(
            manager,
            book["id"],
            PaymentLedgerImport(
                source_type="payment_request",
                rows=[
                    PaymentLedgerRow(
                        source_ref=f"SQ-{key}",
                        oa_snapshot_id=snapshot["id"],
                        oa_event_id=f"OA-EVENT-{key}",
                        supplier_name=supplier,
                        supplier_code="SUP-TAXI",
                        payee_account=payee_account,
                        amount=amount,
                        payment_date=pay_date,
                        invoice_status="none",
                        invoice_no="",
                        invoice_amount="0.00",
                        account_code="6602",
                        counter_account_code="1002",
                    )
                ],
            ),
        )
        assert imported["imported"] == 1
        payable_entries[key] = imported["items"][0]["id"]

    paid_rows = [
        "FK-202610-001,SP-202610-001,合成历史维修商,SUP-202610-001,6222000055550001,120.00,2026-10-18,none,,,YS-202610-01,120.00,6602,1002,https://oa.example.test/paid/001",
        "FK-202610-002,SP-202610-002,合成历史保险商,SUP-202610-002,6222000066660002,80.00,2026-10-22,none,,,YS-202610-02,80.00,6602,1002,https://oa.example.test/paid/002",
    ]
    paid_import = run_import("weaver_oa_paid", "c5-oa-paid-2026-10.csv", OA_PAID_HEADER, paid_rows)
    assert paid_import["state"] == "completed"
    paid_records = connector.list_records(
        manager, company_id, channel="weaver_oa_paid", book_id=book["id"]
    )["records"]
    assert len(paid_records) == 2
    entries = {record["external_key"]: record["links"][0]["entity_id"] for record in paid_records}
    assert set(entries) == {"FK-202610-001", "FK-202610-002"}

    duplicate_import = connector.create_import(
        manager,
        ImportCreate(
            company_id=company_id,
            channel="weaver_oa_paid",
            book_id=book["id"],
            sync_mode="incremental",
            filename="c5-oa-paid-2026-10-duplicate.csv",
            content=_csv(OA_PAID_HEADER, paid_rows),
            idempotency_key="c5-taxi-golden-oa-paid-duplicate",
            auto_run=True,
        ),
    )
    duplicate_detail = connector.get_import(manager, duplicate_import["id"])
    assert duplicate_detail["duplicate_rows"] == 2
    assert duplicate_detail["accepted_rows"] == 0
    paid_records_after = connector.list_records(
        manager, company_id, channel="weaver_oa_paid", book_id=book["id"]
    )["records"]
    assert len(paid_records_after) == 2

    arrears = ArrearsService(db, documents, subledger, TaxFeeService(db))
    accrual = AccrualLedgerService(db, documents)

    guards = {
        "readonly_document_create": _guard(
            lambda: documents.create(
                readonly,
                book["id"],
                DocumentCreate(
                    document_type="income_confirmation",
                    document_date="2026-10-15",
                    summary="只读账号越权创建应被拒绝",
                    lines=[
                        DocumentLineInput(
                            summary="越权收入",
                            account_code="1122",
                            direction="debit",
                            amount="1.00",
                        ),
                        DocumentLineInput(
                            summary="越权收入",
                            account_code="6001",
                            direction="credit",
                            amount="1.00",
                        ),
                    ],
                ),
            )
        ),
    }

    # ① 收入确认单 800.00：借 1122 / 贷 6001
    income = documents.create(
        maker,
        book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="确认 2026-10 出租车承包经营收入",
            counterparty="合成出租车客户甲",
            lines=[
                DocumentLineInput(
                    summary="确认应收出租车承包款",
                    account_code=code,
                    direction=direction,
                    amount="800.00",
                )
                for code, direction, _ in INCOME_LINES
            ],
        ),
    )
    submitted = documents.submit(
        maker,
        book["id"],
        income["id"],
        DocumentSubmit(expected_version=income["version"]),
    )
    guards["maker_self_approve"] = _guard(
        lambda: documents.approve(
            maker,
            book["id"],
            income["id"],
            DocumentApprove(expected_version=submitted["version"], note="自审应被拒绝"),
        )
    )
    approved = documents.approve(
        reviewer,
        book["id"],
        income["id"],
        DocumentApprove(expected_version=submitted["version"], note="C5 金样独立复核收入"),
    )
    requested = documents.generate_voucher(
        maker,
        book["id"],
        income["id"],
        DocumentVoucherRequest(expected_version=approved["version"]),
    )
    guards["maker_review_own_voucher"] = _guard(
        lambda: documents.review_voucher(
            maker,
            book["id"],
            income["id"],
            DocumentVoucherReview(
                expected_version=requested["version"], reason="制单人自审凭证应被拒绝"
            ),
        )
    )
    income = documents.review_voucher(
        reviewer,
        book["id"],
        income["id"],
        DocumentVoucherReview(expected_version=requested["version"], reason="C5 金样凭证复核无误"),
    )

    # ② 收款结算单 720.00：借 1002 / 贷 1122
    receipt = documents.create(
        maker,
        book["id"],
        DocumentCreate(
            document_type="receipt_settlement",
            document_date="2026-10-20",
            summary="收到 2026-10 出租车承包经营款",
            counterparty="合成出租车客户甲",
            lines=[
                DocumentLineInput(
                    summary="收到承包经营款",
                    account_code=code,
                    direction=direction,
                    amount="720.00",
                )
                for code, direction, _ in RECEIPT_LINES
            ],
        ),
    )
    receipt = _post_chain(documents, maker, reviewer, book["id"], receipt, "C5 金样独立复核收款")

    # ③ 未收 80.00 只催收，不再确认收入
    arrears_document = arrears.create(
        maker,
        book["id"],
        ArrearsCreate(
            as_of_date="2026-10-15",
            customer_external_id="CUST-TAXI-A",
            customer_name="合成出租车客户甲",
            contract_ref="HT-2026-001",
            subledger_item_ids=[arrears_item["id"]],
            debit_account_code="1122",
            credit_account_code="6001",
            summary="结算 2026-10 欠费 合成出租车客户甲",
        ),
    )
    try:
        documents.submit(
            maker,
            book["id"],
            arrears_document["id"],
            DocumentSubmit(expected_version=arrears_document["version"]),
        )
    except AccountingError as error:
        assert error.status == 409 and "收入" in str(error)
    else:
        raise AssertionError("未收余额重复确认了收入")
    followup = documents.detail(maker, book["id"], arrears_document["id"])

    # ④⑤ 付款台账（OA 已付款导入）→ 付款单据 → 付款指令 → 凭证
    payment_documents = []
    order_count = 0
    approved_order_count = 0
    order_amount_total_cents = 0
    for key, vendor, order_amount, order_date in (
        ("FK-202610-001", "合成维修厂", 12000, "2026-10-18"),
        ("FK-202610-002", "合成保险公司", 8000, "2026-10-22"),
    ):
        created = ledger.create_document(
            maker,
            book["id"],
            payable_entries[key],
            PaymentLedgerDocumentRequest(expected_version=1),
        )
        ledger_document = created["document"]
        assert ledger_document["total_amount_cents"] == order_amount
        assert ledger_document["document_date"] == order_date
        submitted = documents.submit(
            maker,
            book["id"],
            ledger_document["id"],
            DocumentSubmit(expected_version=ledger_document["version"]),
        )
        approved = documents.approve(
            reviewer,
            book["id"],
            ledger_document["id"],
            DocumentApprove(
                expected_version=submitted["version"],
                note=f"C5 金样独立复核付款单据 {key}",
            ),
        )
        guards.setdefault(
            "readonly_payment_order",
            _guard(
                lambda: ledger.create_payment_order(
                    readonly,
                    book["id"],
                    payable_entries[key],
                    PaymentLedgerPaymentOrderRequest(expected_version=2),
                )
            ),
        )
        ordered = ledger.create_payment_order(
            cashier,
            book["id"],
            payable_entries[key],
            PaymentLedgerPaymentOrderRequest(expected_version=2),
        )
        order = ordered["payment_order"]
        assert order["status"] == "pending_approval"
        assert order["maker_user_id"] == cashier.user_id
        order_count += 1
        guards.setdefault(
            "cashier_approve_payment",
            _guard(lambda: payments.approve(cashier, order["id"])),
        )
        approved_order = payments.approve(reviewer, order["id"])
        assert approved_order["status"] == "approved"
        approved_order_count += 1
        order_amount_total_cents += int(order_amount)
        requested = documents.generate_voucher(
            maker,
            book["id"],
            ledger_document["id"],
            DocumentVoucherRequest(expected_version=approved["version"]),
        )
        assert requested["vouchers"]["generation"]["status"] == "pending"
        posted = documents.review_voucher(
            reviewer,
            book["id"],
            ledger_document["id"],
            DocumentVoucherReview(
                expected_version=requested["version"], reason="C5 金样凭证复核无误"
            ),
        )
        assert posted["vouchers"]["generation"]["status"] == "posted"
        payment_documents.append(posted)

    # ⑥ 计提摊销：车辆保险 300.00 / 3 期（2026-10..12），本期 100.00
    dictionary = accrual.create_dictionary(
        maker,
        book["id"],
        AccrualDictionaryCreate(
            code="C5-INS-2026",
            name="合成车辆保险摊销",
            category="insurance",
            method="straight_line",
            total_amount="300.00",
            period_count=3,
            effective_from="2026-10",
            effective_to="2026-12",
            debit_account_code="6602",
            credit_account_code="2202",
            description="C5 金样合成车辆保险",
        ),
    )
    dictionary_id = dictionary["dictionary"]["id"]
    accrual.change_dictionary_status(maker, book["id"], dictionary_id, "activate")
    plan_result = accrual.generate_plan(maker, book["id"], dictionary_id, GeneratePlanRequest())
    assert [item["amount_cents"] for item in plan_result["items"]] == [10000, 10000, 10000]
    october_plan = next(item for item in plan_result["items"] if item["period"] == PERIOD)
    accrual_document = accrual.create_document_from_plan(
        maker,
        book["id"],
        october_plan["id"],
        PlanDocumentRequest(),
    )["document"]
    assert accrual_document["total_amount_cents"] == 10000
    accrual_document = _post_chain(
        documents, maker, reviewer, book["id"], accrual_document, "C5 金样独立复核计提"
    )

    guards["maker_second_book"] = _guard(lambda: documents.list(maker, second_book["id"]))
    guards["outsider_book"] = _guard(lambda: documents.detail(outsider, book["id"], income["id"]))

    ordered_documents = [
        income,
        receipt,
        payment_documents[0],
        payment_documents[1],
        accrual_document,
    ]
    doc_views = [_doc_projection(document) for document in ordered_documents]
    assert [item["voucher"]["voucher_no_label"] for item in doc_views] == [
        f"记字{index}号" for index in range(1, 6)
    ]

    trial_balance = posting.trial_balance(manager, book["id"])
    trial_rows = {
        row["code"]: {
            "opening_cents": int(row["opening_cents"]),
            "debit_cents": int(row["debit_cents"]),
            "credit_cents": int(row["credit_cents"]),
            "closing_cents": int(row["closing_cents"]),
            "direction": row["direction"],
        }
        for row in trial_balance["rows"]
        if row["code"] in {code for code, *_ in ACCOUNTS}
    }

    report = reports.create(manager, book["id"], PERIOD)
    report_id = report["report"]["id"]
    reports.validate(manager, report_id)
    report_view = reports.review(
        reviewer,
        report_id,
        ReportCommand(expected_version=1, reason="C5 金样报表独立复核"),
    )
    content = report_view["content"]
    report_state = report_view["report"]

    def _records(channel: str) -> list[dict]:
        return connector.list_records(manager, company_id, channel=channel, book_id=book["id"])[
            "records"
        ]

    def _sum_amounts(records: list[dict]) -> int:
        return sum(int(item["record"].get("amount_cents", 0)) for item in records)

    contract_records = _records("chuguan_contract")
    receivable_records = _records("chuguan_receivable")
    receipt_records = _records("chuguan_receipt")
    statement_records = _records("bank_statement")
    approval_records = _records("weaver_oa_approval")
    oa_paid_records = _records("weaver_oa_paid")
    receivable_detail = connector.get_import(manager, receivable_import["id"])
    corrected_rows = sum(1 for item in receivable_detail["errors"] if item["state"] == "resolved")
    assert corrected_rows == 1
    assert len(oa_paid_records) == 2

    isolation = {
        "second_company_paid_records": len(
            connector.list_records(
                manager,
                second_company["id"],
                channel="weaver_oa_paid",
                book_id=second_book["id"],
            )["records"]
        ),
        "second_company_documents": int(documents.list(manager, second_book["id"])["total"]),
    }
    assert isolation["second_company_paid_records"] == 0
    assert isolation["second_company_documents"] == 0
    assert second_company["id"] != company_id

    statement_inflow = sum(
        int(item["record"]["amount_cents"])
        for item in statement_records
        if int(item["record"]["amount_cents"]) > 0
    )
    statement_outflow = -sum(
        int(item["record"]["amount_cents"])
        for item in statement_records
        if int(item["record"]["amount_cents"]) < 0
    )

    golden = {
        "schema": "nexus.taxi.golden/2",
        "arrears_followup": {
            "outstanding_cents": followup["total_amount_cents"],
            "status": followup["status"],
            "voucher": followup["vouchers"].get("generation"),
        },
        "synthetic": True,
        "period": PERIOD,
        "company": COMPANY_NAME,
        "opening": {
            "accounts": [code for code, *_ in ACCOUNTS],
            "all_zero": True,
        },
        "connectors": {
            "contract": {
                "records": len(contract_records),
                "amount_cents": _sum_amounts(contract_records),
            },
            "receivable": {
                "records": len(receivable_records),
                "amount_cents": _sum_amounts(receivable_records),
                "corrected_rows": corrected_rows,
            },
            "receipt": {
                "records": len(receipt_records),
                "amount_cents": _sum_amounts(receipt_records),
            },
            "bank_statement": {
                "records": len(statement_records),
                "inflow_cents": statement_inflow,
                "outflow_cents": statement_outflow,
                "net_cents": statement_inflow - statement_outflow,
            },
            "bank_receipt_matched": matches["total"],
            "oa_approval": {
                "records": len(approval_records),
            },
            "oa_paid": {
                "records": len(oa_paid_records),
                "duplicate_rows": duplicate_detail["duplicate_rows"],
            },
        },
        "isolation": isolation,
        "documents": doc_views,
        "payments": {
            "orders": order_count,
            "approved_orders": approved_order_count,
            "amount_cents": order_amount_total_cents,
        },
        "trial_balance": trial_rows,
        "trial_balance_totals": {
            "debit_cents": sum(row["debit_cents"] for row in trial_rows.values()),
            "credit_cents": sum(row["credit_cents"] for row in trial_rows.values()),
        },
        "report": {
            "status": report_state["status"],
            "mode": report_state["mode"],
            "revenue_cents": int(content["profit_statement"]["revenue_cents"]),
            "expense_cents": int(content["profit_statement"]["expense_cents"]),
            "profit_cents": int(content["profit_statement"]["profit_cents"]),
            "assets_cents": int(content["balance_sheet"]["assets"]),
            "liabilities_cents": int(content["balance_sheet"]["liabilities"]),
            "equity_cents": int(content["balance_sheet"]["equity"]),
            "unclosed_profit_cents": int(content["balance_sheet"]["unclosed_profit"]),
            "operating_cents": int(content["cash_flow"]["operating_cents"]),
            "closing_cash_cents": int(content["cash_flow"]["closing_cash_cents"]),
            "unclassified_cash_cents": int(content["checks"].get("unclassified_cash_cents", 0)),
            "checks_passed": all(
                bool(value) for key, value in content["checks"].items() if key.endswith("_passed")
            ),
        },
        "guards": guards,
    }
    db.close()
    return golden
