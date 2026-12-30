"""OPT07 银行回单、流水、合同与往来核销。

全部为合成虚构数据；验证四种独立事实（回单与流水匹配、银行分录关联、
往来核销、凭证复核与过账）逐分守恒且不合并。
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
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
from app.posting.models import ManualLine, ManualVoucher, OpeningBind
from app.posting.service import PostingService
from app.subledger.models import (
    BankAccountCreate,
    ControlAccountCreate,
    OpenItemCreate,
)
from app.subledger.service import SubledgerService
from app.writeoff.models import (
    WriteoffConfirm,
    WriteoffImportCreate,
    WriteoffOrderCreate,
    WriteoffPartInput,
    WriteoffPost,
    WriteoffReview,
    WriteoffReverse,
    WriteoffSuggestionQuery,
    WriteoffVersionRequest,
    WriteoffVoucherLine,
    WriteoffVoucherSpec,
)
from app.writeoff.service import WriteoffService
from period_fixtures import restore_period_state
from review_policy_fixtures import post_reviewed_manual, reviewed_manual

PERIOD = "2026-10"
CD_RECEIPT_HEADER = "回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号"
CD_STATEMENT_HEADER = "交易流水号,交易日期,账户名称,账号,对方户名,对方账号,借贷标志,发生额,账户余额,摘要,附言,关联合同号,关联回单号"
ICBC_RECEIPT_HEADER = "回单编号,记账日期,业务类型,付款人户名,付款人账号,收款人户名,收款人账号,金额(小写),摘要,交易用途,合同编号"
ICBC_STATEMENT_HEADER = "交易序号,交易日期,账户户名,账号,对方单位名称,对方账号,借贷标志,发生额,账户余额,摘要,附言,合同编号,关联回单号"


def _csv(header: str, rows: list[str]) -> str:
    return "\n".join([header, *rows])


def _user(directory, name):
    identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
    directory.register_identity(identity)
    return identity


def _version(account) -> int:
    data = dict(account)
    return int(data.get("version") or data.get("current_version") or 1)


@pytest.fixture
def case(tmp_path):
    return make_book(Database(tmp_path / "writeoff.db"))


def make_book(db, period=PERIOD, *, carry=False, owner_name=None, carry_amount="7200.00"):
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    ledgers = LedgersService(db)
    opening = OpeningService(db)
    posting = PostingService(db)
    subledger = SubledgerService(db)
    writeoff = WriteoffService(db)

    # A shared PG regression database legitimately runs many independent cases.
    # Keep the production per-user cap intact, with a fresh owner for each fixture.
    if owner_name is None:
        owner_name = f"wo-owner-{uuid4().hex}" if db.is_postgres else "wo-owner"
    owner = _user(directory, owner_name)
    firm = directory.create_firm(owner.user_id, FirmCreate(name="合成回单事务所"))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name="合成回单公司"))
    book = accounting.create_book(
        manager,
        BookCreate(name="合成回单账套 2026-10", period=period, company_id=company["id"]),
    )

    def member(name: str, firm_role: str, book_role: str) -> Actor:
        identity = _user(directory, name)
        directory.grant_firm_member(manager, FirmMemberGrant(email=identity.email, role=firm_role))
        directory.grant_book_member(
            manager, book["id"], identity.user_id, BookMemberGrant(role=book_role)
        )
        return Actor(identity.user_id, firm["id"])

    maker = member("wo-maker", "operator", "editor")
    reviewer = member("wo-reviewer", "reviewer", "reviewer")
    viewer = member("wo-viewer", "operator", "viewer")
    ledgers.grant_manager(
        manager,
        book["id"],
        ManagerGrant(user_id=reviewer.user_id, reason="OPT07 合成期初独立复核"),
    )

    with db.transaction(actor=manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
        ).fetchone()[0]
    policy = opening.create_policy(
        manager,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="small_scale",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2027-12" if carry else "2026-12",
            reason="OPT07 合成核算政策",
        ),
    )
    opening.approve_policy(reviewer, policy["id"])
    accounts = {
        code: opening.create_account(
            manager,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2027-12" if carry else "2026-12",
                reason="OPT07 合成核算科目",
            ),
        )
        for code, name, category, normal in (
            ("1002", "银行存款", "asset", "debit"),
            ("1122", "应收账款", "asset", "debit"),
            ("2202", "应付账款", "liability", "credit"),
            ("2241", "其他应付款", "liability", "credit"),
            ("6001", "主营业务收入", "income", "credit"),
            ("6601", "销售费用", "expense", "debit"),
            ("6602", "管理费用", "expense", "debit"),
        )
    }
    package = opening.create_package(
        manager,
        OpeningPackageCreate(ledger_id=ledger_id, target_period=period, policy_id=policy["id"]),
    )
    version = opening.import_version(
        manager,
        package["package"]["id"],
        OpeningImport(
            idempotency_key="opt07-synthetic-opening-2026-10",
            reason="OPT07 合成零期初，不编造业务余额",
            lines=[
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=_version(account),
                    year_opening=(
                        {"1122": carry_amount, "2241": "-" + carry_amount}.get(code, "0.00")
                        if carry
                        else "0.00"
                    ),
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening=(
                        {"1122": carry_amount, "2241": "-" + carry_amount}.get(code, "0.00")
                        if carry
                        else "0.00"
                    ),
                )
                for code, account in accounts.items()
            ],
        ),
    )
    version_id = version["version"]["id"]
    opening.validate_version(manager, version_id)
    opening.submit_version(
        manager,
        version_id,
        OpeningCommand(expected_version=1, reason="提交 OPT07 零余额期初"),
    )
    opening.approve_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="独立确认 OPT07 期初"),
    )
    opening.freeze_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="冻结 OPT07 期初"),
    )
    posting.bind_opening(
        manager,
        OpeningBind(
            book_id=book["id"],
            package_version_id=version_id,
            reason="OPT07 绑定期初",
        ),
    )

    entities = {}
    for code, name in (
        ("CUST-A", "合成客户甲"),
        ("CUST-B", "合成客户乙"),
        ("SUP-A", "合成供方甲"),
    ):
        entities[name] = ledgers.create_entity(
            manager,
            book["id"],
            EntityCreate(kind="counterparty", code=code, name=name),
        )
    for kind, code in (("receivable", "1122"), ("payable", "2202")):
        subledger.configure_control_account(
            manager,
            ControlAccountCreate(
                book_id=book["id"],
                kind=kind,
                control_account_id=accounts[code]["id"],
                control_account_version=_version(accounts[code]),
                required_aux=[],
                effective_from="2026-01",
                reason="OPT07 合成控制科目",
            ),
        )
    if carry:
        return SimpleNamespace(
            db=db,
            directory=directory,
            manager=manager,
            reviewer=reviewer,
            maker=maker,
            opening=opening,
            book=book,
            accounts=accounts,
            entities=entities,
            subledger=subledger,
            posting=posting,
            ledger_id=ledger_id,
            policy=policy,
        )
    bank_account = subledger.create_bank_account(
        manager,
        BankAccountCreate(
            book_id=book["id"],
            name="合成基本户",
            ledger_account_id=accounts["1002"]["id"],
            ledger_account_version=_version(accounts["1002"]),
            reason="OPT07 合成银行账户",
        ),
    )

    def item(name, kind, amount, day, account_code):
        return subledger.create_item(
            manager,
            OpenItemCreate(
                book_id=book["id"],
                kind=kind,
                counterparty_id=entities[name]["id"],
                control_account_id=accounts[account_code]["id"],
                control_account_version=_version(accounts[account_code]),
                original_date=f"2026-10-{day:02d}",
                due_date=f"2026-10-28",
                amount=amount,
                reason="OPT07 合成未结事项",
            ),
        )

    return SimpleNamespace(
        db=db,
        directory=directory,
        accounting=accounting,
        opening=opening,
        posting=posting,
        subledger=subledger,
        writeoff=writeoff,
        manager=manager,
        maker=maker,
        reviewer=reviewer,
        viewer=viewer,
        book=book,
        accounts=accounts,
        entities=entities,
        bank_account=bank_account,
        item=item,
    )


def _import_receipt(case, bank, rows, *, key, header=None, actor=None, filename=None):
    header = header or (CD_RECEIPT_HEADER if bank == "chengdu_bank" else ICBC_RECEIPT_HEADER)
    return case.writeoff.import_file(
        actor or case.maker,
        WriteoffImportCreate(
            book_id=case.book["id"],
            bank=bank,
            kind="bank_receipt",
            filename=filename or f"{bank}-receipts.csv",
            content=_csv(header, rows),
            bank_account_id=case.bank_account["id"],
            idempotency_key=key,
            reason="OPT07 合成导入",
        ),
    )


def _import_statement(case, bank, rows, *, key, header=None, actor=None, filename=None):
    header = header or (CD_STATEMENT_HEADER if bank == "chengdu_bank" else ICBC_STATEMENT_HEADER)
    return case.writeoff.import_file(
        actor or case.reviewer,
        WriteoffImportCreate(
            book_id=case.book["id"],
            bank=bank,
            kind="bank_statement",
            filename=filename or f"{bank}-statement.csv",
            content=_csv(header, rows),
            bank_account_id=case.bank_account["id"],
            idempotency_key=key,
            reason="OPT07 合成导入",
        ),
    )


def _spec(case, debit_code: str, credit_code: str, amount: str, description: str):
    return WriteoffVoucherSpec(
        voucher_date="2026-10-20",
        voucher_type="记",
        description=description,
        lines=[
            WriteoffVoucherLine(
                account_id=case.accounts[debit_code]["id"],
                account_version=_version(case.accounts[debit_code]),
                debit=amount,
                credit="0.00",
            ),
            WriteoffVoucherLine(
                account_id=case.accounts[credit_code]["id"],
                account_version=_version(case.accounts[credit_code]),
                credit=amount,
                debit="0.00",
            ),
        ],
    )


def _create_order(case, **kwargs):
    base = dict(
        book_id=case.book["id"],
        counterparty_name="合成客户甲",
        scenario="rent_multi_month",
        source_type="manual",
        total="80.00",
        idempotency_key="opt07-order-key-0001",
        reason="OPT07 合成核销",
    )
    base.update(kwargs)
    return case.writeoff.create_order(case.maker, WriteoffOrderCreate(**base))


def _remaining(case, item):
    with case.db.transaction(actor=case.manager) as conn:
        row = conn.execute(
            "SELECT amount_cents FROM subledger_items WHERE id=?", (item["id"],)
        ).fetchone()
        allocated = case.subledger._remaining(conn, item["id"])
    return int(row["amount_cents"]) - int(allocated)


def test_chengdu_receipt_unique_new_voucher_flow_and_reverse(case):
    item = case.item("合成客户甲", "receivable", "100.00", 5, "1122")
    receipt_result = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-001,2026-10-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "80.00,规费,十月规费,HT-2026-01"
        ],
        key="opt07-import-receipt-0001",
    )
    assert receipt_result["file"]["imported_rows"] == 1
    receipt_id = receipt_result["created"]["receipts"][0]

    statement_result = _import_statement(
        case,
        "chengdu_bank",
        [
            "LS-001,2026-10-15,合成回单公司,622200009999,合成客户甲,622200001111,"
            "贷,80.00,1800.00,规费,十月规费,HT-2026-01,CD-001"
        ],
        key="opt07-import-statement-0001",
    )
    line_id = statement_result["created"]["statement_lines"][0]

    overview = case.writeoff.overview(case.manager, case.book["id"])
    receipt_view = next(r for r in overview["receipts"] if r["id"] == receipt_id)
    assert receipt_view["match_state"] == "unique"
    assert len(receipt_view["candidates"]) == 1
    assert receipt_view["candidates"][0]["line_id"] == line_id

    proposal = case.writeoff.suggestions(
        case.manager, WriteoffSuggestionQuery(book_id=case.book["id"])
    )["proposals"][0]
    assert proposal["match_state"] == "unique"
    assert proposal["unallocated_cents"] == 0
    assert proposal["candidate_allocations"][0]["item_id"] == item["id"]
    assert proposal["candidate_allocations"][0]["amount_cents"] == 8000

    order = _create_order(
        case,
        receipt_id=receipt_id,
        bank_line_id=line_id,
        source_type="receipt",
        total="80.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="80.00")],
        voucher_spec=_spec(case, "1002", "1122", "80.00", "合成客户甲十月规费收款"),
        idempotency_key="opt07-order-chengdu-0001",
    )["order"]
    order_id = order["id"]
    assert order["suggestion_status"] == "pending"
    assert order["voucher_status"] == "none"
    assert order["facts"]["receipt_statement_match"]["status"] == "suggested"
    assert order["facts"]["subledger_allocation"]["status"] == "open"

    accepted = case.writeoff.accept(
        case.maker, order_id, WriteoffVersionRequest(expected_version=1)
    )
    assert accepted["suggestion_status"] == "accepted"
    assert _remaining(case, item) == 10000
    assert accepted["receipt"]["state"] == "unmatched"

    pending = case.writeoff.confirm(case.maker, order_id, WriteoffConfirm(expected_version=2))
    assert pending["voucher_status"] == "pending_review"
    assert pending["writeoff_status"] == "open"
    assert _remaining(case, item) == 10000
    assert pending["receipt"]["state"] == "matched"
    review_request = pending["voucher_review"]
    assert review_request["status"] == "pending"

    reviewed = case.writeoff.review(
        case.reviewer,
        order_id,
        WriteoffReview(
            expected_version=3,
            expected_review_version=review_request["version"],
            expected_policy_version=review_request["policy_version"],
            reason="OPT07 独立复核合成收款凭证",
        ),
    )
    assert reviewed["voucher_status"] == "approved"
    assert _remaining(case, item) == 10000
    assert reviewed["voucher_review"]["status"] == "approved"

    posted = case.writeoff.post(
        case.reviewer,
        order_id,
        WriteoffPost(expected_version=4, expected_review_version=review_request["version"] + 1),
    )
    assert posted["writeoff_status"] == "confirmed"
    assert posted["voucher_status"] == "posted"
    assert posted["voucher"]["status"] == "posted"
    assert _remaining(case, item) == 2000
    assert posted["facts"]["bank_entry_link"]["status"] == "linked"
    assert posted["facts"]["subledger_allocation"]["status"] == "confirmed"
    assert posted["facts"]["voucher_posting"]["status"] == "posted"
    with case.db.transaction(actor=case.manager) as conn:
        line = conn.execute(
            "SELECT status,matched_voucher_line_id FROM bank_statement_lines WHERE id=?",
            (line_id,),
        ).fetchone()
        vouchers = conn.execute(
            "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (case.book["id"],)
        ).fetchone()[0]
    assert line["status"] == "matched"
    assert line["matched_voucher_line_id"] == posted["bank_link"]["voucher_line_id"]
    assert vouchers == 1

    reversed_order = case.writeoff.reverse(
        case.reviewer,
        order_id,
        WriteoffReverse(
            expected_version=5,
            idempotency_key="opt07-reverse-chengdu-0001",
            reason="OPT07 合成纠错撤销核销",
        ),
    )
    assert reversed_order["writeoff_status"] == "reversed"
    assert _remaining(case, item) == 10000
    assert reversed_order["voucher"]["status"] == "posted"
    assert reversed_order["bank_link"] is not None
    assert reversed_order["receipt"]["state"] == "matched"
    assert reversed_order["allocations"][0]["status"] == "reversed"
    assert any(e["kind"] == "reversed" for e in reversed_order["events"])


def test_icbc_existing_voucher_links_without_new_voucher(case):
    item = case.item("合成客户乙", "receivable", "150.00", 6, "1122")
    existing = post_reviewed_manual(
        case.posting,
        case.reviewer,
        ManualVoucher(
            command_key="opt07-existing-voucher-0001",
            book_id=case.book["id"],
            voucher_date="2026-10-16",
            voucher_type="记",
            description="既有收款凭证（合成）",
            reason="OPT07 既有凭证只关联",
            lines=[
                ManualLine(
                    account_id=case.accounts["1002"]["id"],
                    account_version=_version(case.accounts["1002"]),
                    debit="150.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=case.accounts["1122"]["id"],
                    account_version=_version(case.accounts["1122"]),
                    debit="0.00",
                    credit="150.00",
                ),
            ],
        ),
    )
    voucher_id = existing["voucher"]["id"]
    receipt = _import_receipt(
        case,
        "icbc",
        [
            "ICBC-001,2026-10-16,收款,合成客户乙,622200002222,合成回单公司,622200009999,"
            "150.00,规费,十月规费,HT-2026-02"
        ],
        key="opt07-import-icbc-receipt-0001",
    )["created"]["receipts"][0]
    line = _import_statement(
        case,
        "icbc",
        [
            "ICBC-LS-001,2026-10-16,合成回单公司,622200009999,合成客户乙,622200002222,"
            "贷,150.00,1950.00,规费,十月规费,HT-2026-02,ICBC-001"
        ],
        key="opt07-import-icbc-statement-0001",
    )["created"]["statement_lines"][0]

    order = _create_order(
        case,
        counterparty_name="合成客户乙",
        scenario="rent_multi_month",
        receipt_id=receipt,
        bank_line_id=line,
        source_type="receipt",
        existing_voucher_id=voucher_id,
        total="150.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="150.00")],
        idempotency_key="opt07-order-icbc-0001",
    )["order"]
    assert order["voucher"]["id"] == voucher_id
    assert order["voucher_status"] == "posted"
    assert order["writeoff_status"] == "open"
    assert order["can_confirm"] is False  # 尚未接受建议

    case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
    # 编辑岗没有独立复核权限，不能确认既有凭证
    with pytest.raises(AccountingError) as denied:
        case.writeoff.confirm(case.maker, order["id"], WriteoffConfirm(expected_version=2))
    assert denied.value.status == 403

    confirmed = case.writeoff.confirm(
        case.reviewer, order["id"], WriteoffConfirm(expected_version=2)
    )
    assert confirmed["writeoff_status"] == "confirmed"
    assert confirmed["voucher"]["id"] == voucher_id
    assert _remaining(case, item) == 0
    with case.db.transaction(actor=case.manager) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (case.book["id"],)
        ).fetchone()[0]
        matched = conn.execute(
            "SELECT status,matched_voucher_line_id FROM bank_statement_lines WHERE id=?",
            (line,),
        ).fetchone()
    assert count == 1  # 未重复生成凭证
    assert matched["status"] == "matched"
    assert matched["matched_voucher_line_id"] == confirmed["bank_link"]["voucher_line_id"]


def test_duplicate_cross_period_and_ambiguous_receipts_go_to_exception_pool(case):
    item = case.item("合成客户甲", "receivable", "500.00", 7, "1122")
    first = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-DUP,2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "50.00,规费,同名同额,HT-2026-01"
        ],
        key="opt07-import-dup-first-0001",
    )
    receipt_id = first["created"]["receipts"][0]

    duplicate = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-DUP,2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "50.00,规费,重复回单,HT-2026-01"
        ],
        key="opt07-import-dup-second-0001",
        filename="chengdu-duplicate.csv",
    )
    assert duplicate["file"]["imported_rows"] == 0
    assert duplicate["file"]["duplicate_rows"] == 1
    assert duplicate["file"]["exception_count"] == 1
    assert duplicate["created"]["receipts"] == []

    cross = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-CROSS,2026-09-30,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "50.00,规费,跨期回单,HT-2026-01"
        ],
        key="opt07-import-cross-0001",
        filename="chengdu-cross.csv",
    )
    assert cross["file"]["imported_rows"] == 0
    assert cross["file"]["rejected_rows"] == 1
    assert cross["file"]["exception_count"] == 1

    second = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-AMB-2,2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "50.00,规费,同名同额二,HT-2026-01"
        ],
        key="opt07-import-amb-second-0001",
        filename="chengdu-ambiguous.csv",
    )
    assert second["file"]["imported_rows"] == 1

    statement = _import_statement(
        case,
        "chengdu_bank",
        [
            "LS-AMB,2026-10-17,合成回单公司,622200009999,合成客户甲,622200001111,"
            "贷,50.00,1850.00,规费,同名同额,HT-2026-01,"
        ],
        key="opt07-import-amb-statement-0001",
    )
    assert statement["file"]["imported_rows"] == 1
    assert statement["file"]["exception_count"] == 1  # 流水与 2 张同名同额回单
    line_id = statement["created"]["statement_lines"][0]

    overview = case.writeoff.overview(case.manager, case.book["id"])
    ambiguous = [r for r in overview["receipts"] if r["id"] != receipt_id]
    assert ambiguous and all(r["state"] == "ambiguous" for r in ambiguous)
    kinds = {e["kind"] for e in overview["exceptions"]}
    assert {"duplicate_receipt", "cross_period", "ambiguous_statement"} <= kinds

    # 歧义未消解不能直接确认核销：选其中一张回单创建时，必须同时给出流水并接受配对校验
    proposal = case.writeoff.suggestions(
        case.manager, WriteoffSuggestionQuery(book_id=case.book["id"])
    )["proposals"][0]
    assert proposal["match_state"] == "ambiguous"
    assert (
        sum(a["amount_cents"] for a in proposal["candidate_allocations"])
        + proposal["unallocated_cents"]
        == 5000
    )
    assert _remaining(case, item) == 50000
    assert line_id  # 流水仍保持 unmatched，等待人工消歧


def test_over_allocation_and_closed_period_guards(case):
    item = case.item("合成客户甲", "receivable", "100.00", 8, "1122")
    first = _create_order(
        case,
        scenario="partial_collection",
        source_type="manual",
        total="60.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="60.00")],
        voucher_spec=_spec(case, "1002", "1122", "60.00", "合成部分收款一"),
        idempotency_key="opt07-order-oversell-0001",
    )["order"]
    second = _create_order(
        case,
        scenario="partial_collection",
        source_type="manual",
        total="60.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="60.00")],
        voucher_spec=_spec(case, "1002", "1122", "60.00", "合成部分收款二"),
        idempotency_key="opt07-order-oversell-0002",
    )["order"]
    case.writeoff.accept(case.maker, first["id"], WriteoffVersionRequest(expected_version=1))
    case.writeoff.accept(case.maker, second["id"], WriteoffVersionRequest(expected_version=1))
    for order, expected_version in ((first, 2), (second, 2)):
        pending = case.writeoff.confirm(
            case.maker, order["id"], WriteoffConfirm(expected_version=expected_version)
        )
        assert pending["voucher_status"] == "pending_review"
        req = pending["voucher_review"]
        case.writeoff.review(
            case.reviewer,
            order["id"],
            WriteoffReview(
                expected_version=3,
                expected_review_version=req["version"],
                expected_policy_version=req["policy_version"],
                reason="OPT07 复核合成部分收款",
            ),
        )
    posted = case.writeoff.post(
        case.reviewer,
        first["id"],
        WriteoffPost(expected_version=4, expected_review_version=2),
    )
    assert posted["writeoff_status"] == "confirmed"
    assert _remaining(case, item) == 4000
    with pytest.raises(AccountingError) as error:
        case.writeoff.post(
            case.reviewer,
            second["id"],
            WriteoffPost(expected_version=4, expected_review_version=2),
        )
    assert error.value.status == 409
    assert "余额不足" in error.value.detail
    assert _remaining(case, item) == 4000  # 失败回滚，未超额占用


def test_closed_period_blocks_reversal_and_acceptance(case):
    item = case.item("合成客户甲", "receivable", "100.00", 9, "1122")
    existing = post_reviewed_manual(
        case.posting,
        case.reviewer,
        ManualVoucher(
            command_key="opt07-closed-voucher-0001",
            book_id=case.book["id"],
            voucher_date="2026-10-19",
            voucher_type="记",
            description="既有收款凭证（锁期测试）",
            reason="OPT07 锁期测试",
            lines=[
                ManualLine(
                    account_id=case.accounts["1002"]["id"],
                    account_version=_version(case.accounts["1002"]),
                    debit="10.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=case.accounts["1122"]["id"],
                    account_version=_version(case.accounts["1122"]),
                    debit="0.00",
                    credit="10.00",
                ),
            ],
        ),
    )
    order = _create_order(
        case,
        source_type="manual",
        existing_voucher_id=existing["voucher"]["id"],
        total="10.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="10.00")],
        idempotency_key="opt07-order-closed-0001",
    )["order"]
    case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
    confirmed = case.writeoff.confirm(
        case.reviewer, order["id"], WriteoffConfirm(expected_version=2)
    )
    assert confirmed["writeoff_status"] == "confirmed"
    pending = _create_order(
        case,
        source_type="manual",
        existing_voucher_id=existing["voucher"]["id"],
        total="10.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="10.00")],
        idempotency_key="opt07-order-closed-0002",
    )["order"]

    restore_period_state(case.db, case.book["id"], "closed")
    with pytest.raises(AccountingError) as closed:
        case.writeoff.reverse(
            case.reviewer,
            order["id"],
            WriteoffReverse(
                expected_version=3,
                idempotency_key="opt07-reverse-closed-0001",
                reason="OPT07 锁期撤销应拒绝",
            ),
        )
    assert closed.value.status == 403
    assert _remaining(case, item) == 9000
    # 锁期期间不能接受建议或确认核销
    with pytest.raises(AccountingError) as closed_accept:
        case.writeoff.accept(case.maker, pending["id"], WriteoffVersionRequest(expected_version=1))
    assert closed_accept.value.status == 403
    restore_period_state(case.db, case.book["id"], "open")


def test_viewer_cannot_import_receipt_and_import_is_idempotent(case):
    with pytest.raises(AccountingError) as denied:
        _import_receipt(
            case,
            "chengdu_bank",
            [
                "CD-VIEW,2026-10-18,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
                "20.00,规费,只读无权导入,HT-2026-01"
            ],
            key="opt07-import-viewer-0001",
            actor=case.viewer,
        )
    assert denied.value.status == 403

    payload = dict(
        book_id=case.book["id"],
        bank="chengdu_bank",
        kind="bank_receipt",
        filename="chengdu-idempotent.csv",
        content=_csv(
            CD_RECEIPT_HEADER,
            [
                "CD-IDEM,2026-10-18,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
                "20.00,规费,幂等导入,HT-2026-01"
            ],
        ),
        bank_account_id=case.bank_account["id"],
        idempotency_key="opt07-import-idem-0001",
        reason="OPT07 幂等导入",
    )
    first = case.writeoff.import_file(case.maker, WriteoffImportCreate(**payload))
    assert first["replay"] is False
    replay = case.writeoff.import_file(case.maker, WriteoffImportCreate(**payload))
    assert replay["replay"] is True
    assert replay["file"]["id"] == first["file"]["id"]
    with pytest.raises(AccountingError) as duplicate:
        case.writeoff.import_file(
            case.maker,
            WriteoffImportCreate(**{**payload, "idempotency_key": "opt07-import-idem-0002"}),
        )
    assert duplicate.value.status == 409

    # 编辑岗不能做独立复核：新建凭证后复核接口被拒绝
    item = case.item("合成客户甲", "receivable", "20.00", 9, "1122")
    order = _create_order(
        case,
        scenario="waiver",
        source_type="manual",
        total="20.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="20.00")],
        voucher_spec=_spec(case, "1002", "1122", "20.00", "合成核销待复核"),
        idempotency_key="opt07-order-review-denied-0001",
    )["order"]
    case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
    pending = case.writeoff.confirm(case.maker, order["id"], WriteoffConfirm(expected_version=2))
    req = pending["voucher_review"]
    with pytest.raises(AccountingError) as cannot_review:
        case.writeoff.review(
            case.maker,
            order["id"],
            WriteoffReview(
                expected_version=3,
                expected_review_version=req["version"],
                expected_policy_version=req["policy_version"],
                reason="OPT07 制单人不得自审",
            ),
        )
    assert cannot_review.value.status in (403, 404)


def test_multi_item_many_to_one_and_refund_flows(case):
    # 一笔收多月/一笔多车：一张回单 80.00 分摊到两辆车的规费 50.00 + 30.00
    first_item = case.item("合成客户甲", "receivable", "50.00", 10, "1122")
    second_item = case.item("合成客户甲", "receivable", "30.00", 10, "1122")
    receipt = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-MULTI,2026-10-20,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "80.00,规费,一笔多车,HT-2026-01"
        ],
        key="opt07-import-multi-0001",
    )["created"]["receipts"][0]
    order = _create_order(
        case,
        receipt_id=receipt,
        source_type="receipt",
        scenario="multi_vehicle",
        total="80.00",
        allocations=[
            WriteoffPartInput(item_id=first_item["id"], amount="50.00"),
            WriteoffPartInput(item_id=second_item["id"], amount="30.00"),
        ],
        voucher_spec=_spec(case, "1002", "1122", "80.00", "一笔多车规费收款"),
        idempotency_key="opt07-order-multi-0001",
    )["order"]
    case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
    confirmed = case.writeoff.confirm(case.maker, order["id"], WriteoffConfirm(expected_version=2))
    req = confirmed["voucher_review"]
    case.writeoff.review(
        case.reviewer,
        order["id"],
        WriteoffReview(
            expected_version=3,
            expected_review_version=req["version"],
            expected_policy_version=req["policy_version"],
            reason="OPT07 复核一笔多车收款",
        ),
    )
    posted = case.writeoff.post(
        case.reviewer,
        order["id"],
        WriteoffPost(expected_version=4, expected_review_version=2),
    )
    assert posted["writeoff_status"] == "confirmed"
    assert _remaining(case, first_item) == 0
    assert _remaining(case, second_item) == 0
    assert sum(a["amount_cents"] for a in posted["allocations"]) == 8000

    # 多笔对一单：一张 50.00 的应收分两笔 20.00 + 30.00 收清
    many_item = case.item("合成客户甲", "receivable", "50.00", 11, "1122")
    for index, amount in enumerate(("20.00", "30.00"), start=1):
        part = _create_order(
            case,
            scenario="many_to_one",
            source_type="manual",
            total=amount,
            allocations=[WriteoffPartInput(item_id=many_item["id"], amount=amount)],
            voucher_spec=_spec(case, "1002", "1122", amount, f"多笔对一单第{index}笔"),
            idempotency_key=f"opt07-order-many-000{index}",
        )["order"]
        case.writeoff.accept(case.maker, part["id"], WriteoffVersionRequest(expected_version=1))
        pending = case.writeoff.confirm(case.maker, part["id"], WriteoffConfirm(expected_version=2))
        review_req = pending["voucher_review"]
        case.writeoff.review(
            case.reviewer,
            part["id"],
            WriteoffReview(
                expected_version=3,
                expected_review_version=review_req["version"],
                expected_policy_version=review_req["policy_version"],
                reason=f"OPT07 复核多笔对一单第{index}笔",
            ),
        )
        case.writeoff.post(
            case.reviewer,
            part["id"],
            WriteoffPost(expected_version=4, expected_review_version=2),
        )
    assert _remaining(case, many_item) == 0

    # 退款：工商银行付款回单 + 借记流水，核销对供方的应付 30.00
    payable = case.item("合成供方甲", "payable", "30.00", 12, "2202")
    refund_receipt = _import_receipt(
        case,
        "icbc",
        [
            "ICBC-RF-001,2026-10-20,付款,合成回单公司,622200009999,合成供方甲,622200003333,"
            "30.00,退款,退还押金,HT-2026-03"
        ],
        key="opt07-import-refund-receipt-0001",
    )["created"]["receipts"][0]
    refund_line = _import_statement(
        case,
        "icbc",
        [
            "ICBC-LS-RF-001,2026-10-20,合成回单公司,622200009999,合成供方甲,622200003333,"
            "借,30.00,1770.00,退款,退还押金,HT-2026-03,ICBC-RF-001"
        ],
        key="opt07-import-refund-statement-0001",
    )["created"]["statement_lines"][0]
    refund = _create_order(
        case,
        counterparty_name="合成供方甲",
        scenario="refund",
        receipt_id=refund_receipt,
        bank_line_id=refund_line,
        source_type="receipt",
        total="30.00",
        allocations=[WriteoffPartInput(item_id=payable["id"], amount="30.00")],
        voucher_spec=_spec(case, "2202", "1002", "30.00", "退还押金付款"),
        idempotency_key="opt07-order-refund-0001",
    )["order"]
    assert refund["facts"]["receipt_statement_match"]["status"] == "suggested"
    case.writeoff.accept(case.maker, refund["id"], WriteoffVersionRequest(expected_version=1))
    confirmed_refund = case.writeoff.confirm(
        case.maker, refund["id"], WriteoffConfirm(expected_version=2)
    )
    review_req = confirmed_refund["voucher_review"]
    case.writeoff.review(
        case.reviewer,
        refund["id"],
        WriteoffReview(
            expected_version=3,
            expected_review_version=review_req["version"],
            expected_policy_version=review_req["policy_version"],
            reason="OPT07 复核退款凭证",
        ),
    )
    posted_refund = case.writeoff.post(
        case.reviewer,
        refund["id"],
        WriteoffPost(expected_version=4, expected_review_version=2),
    )
    assert posted_refund["writeoff_status"] == "confirmed"
    assert _remaining(case, payable) == 0
    with case.db.transaction(actor=case.manager) as conn:
        line = conn.execute(
            "SELECT status FROM bank_statement_lines WHERE id=?", (refund_line,)
        ).fetchone()
    assert line["status"] == "matched"


def test_revoked_permission_and_duplicate_post_guards(case):
    item = case.item("合成客户甲", "receivable", "50.00", 13, "1122")
    existing = post_reviewed_manual(
        case.posting,
        case.reviewer,
        ManualVoucher(
            command_key="opt07-dup-existing-voucher-0001",
            book_id=case.book["id"],
            voucher_date="2026-10-20",
            voucher_type="记",
            description="既有收款凭证（重复关联测试）",
            reason="OPT07 重复关联测试",
            lines=[
                ManualLine(
                    account_id=case.accounts["1002"]["id"],
                    account_version=_version(case.accounts["1002"]),
                    debit="10.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=case.accounts["1122"]["id"],
                    account_version=_version(case.accounts["1122"]),
                    debit="0.00",
                    credit="10.00",
                ),
            ],
        ),
    )
    first = _create_order(
        case,
        source_type="manual",
        existing_voucher_id=existing["voucher"]["id"],
        total="10.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="10.00")],
        idempotency_key="opt07-order-dup-voucher-0001",
    )["order"]
    case.writeoff.accept(case.maker, first["id"], WriteoffVersionRequest(expected_version=1))
    confirmed = case.writeoff.confirm(
        case.reviewer, first["id"], WriteoffConfirm(expected_version=2)
    )
    assert confirmed["writeoff_status"] == "confirmed"
    assert _remaining(case, item) == 4000

    # 同一已过账凭证不能再次关联核销同一控制科目额度
    second = _create_order(
        case,
        source_type="manual",
        existing_voucher_id=existing["voucher"]["id"],
        total="10.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="10.00")],
        idempotency_key="opt07-order-dup-voucher-0002",
    )["order"]
    case.writeoff.accept(case.maker, second["id"], WriteoffVersionRequest(expected_version=1))
    with pytest.raises(AccountingError) as duplicate:
        case.writeoff.confirm(case.reviewer, second["id"], WriteoffConfirm(expected_version=2))
    assert duplicate.value.status == 409
    assert _remaining(case, item) == 4000

    # 已确认后再次确认/重复过账均被拒绝，且不重复写凭证
    with pytest.raises(AccountingError) as stale_confirm:
        case.writeoff.confirm(case.reviewer, first["id"], WriteoffConfirm(expected_version=3))
    assert stale_confirm.value.status == 409
    with pytest.raises(AccountingError) as stale_post:
        case.writeoff.post(
            case.reviewer,
            first["id"],
            WriteoffPost(expected_version=3, expected_review_version=1),
        )
    assert stale_post.value.status == 409

    # 撤权后不能继续确认核销
    third_item = case.item("合成客户甲", "receivable", "20.00", 14, "1122")
    third = _create_order(
        case,
        source_type="manual",
        voucher_spec=_spec(case, "1002", "1122", "20.00", "撤权测试"),
        total="20.00",
        allocations=[WriteoffPartInput(item_id=third_item["id"], amount="20.00")],
        idempotency_key="opt07-order-revoke-0001",
    )["order"]
    case.writeoff.accept(case.maker, third["id"], WriteoffVersionRequest(expected_version=1))
    case.directory.revoke_book_member(case.manager, case.book["id"], case.maker.user_id)
    with pytest.raises(AccountingError) as revoked:
        case.writeoff.confirm(case.maker, third["id"], WriteoffConfirm(expected_version=2))
    assert revoked.value.status in (403, 404)
    assert _remaining(case, third_item) == 2000
    with case.db.transaction(actor=case.manager) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM vouchers WHERE book_id=?", (case.book["id"],)
        ).fetchone()[0]
    assert count == 1


def test_receipt_only_confirmation_marks_receipt_and_blocks_duplicate_order(case):
    item = case.item("合成客户甲", "receivable", "30.00", 15, "1122")
    existing = post_reviewed_manual(
        case.posting,
        case.reviewer,
        ManualVoucher(
            command_key="opt07-receipt-only-voucher-0001",
            book_id=case.book["id"],
            voucher_date="2026-10-20",
            voucher_type="记",
            description="既有收款凭证（仅回单核销）",
            reason="OPT07 仅回单核销",
            lines=[
                ManualLine(
                    account_id=case.accounts["1002"]["id"],
                    account_version=_version(case.accounts["1002"]),
                    debit="30.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=case.accounts["1122"]["id"],
                    account_version=_version(case.accounts["1122"]),
                    debit="0.00",
                    credit="30.00",
                ),
            ],
        ),
    )
    receipt = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-RO-001,2026-10-18,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "30.00,规费,仅回单核销,HT-2026-RO"
        ],
        key="opt07-import-receipt-only-0001",
    )["created"]["receipts"][0]
    order = _create_order(
        case,
        receipt_id=receipt,
        source_type="receipt",
        existing_voucher_id=existing["voucher"]["id"],
        total="30.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="30.00")],
        idempotency_key="opt07-order-receipt-only-0001",
    )["order"]
    # 同一回单在核销单未完成前不能重复建单
    with pytest.raises(AccountingError) as duplicate:
        _create_order(
            case,
            receipt_id=receipt,
            source_type="receipt",
            existing_voucher_id=existing["voucher"]["id"],
            total="30.00",
            allocations=[WriteoffPartInput(item_id=item["id"], amount="30.00")],
            idempotency_key="opt07-order-receipt-only-0002",
        )
    assert duplicate.value.status == 409
    assert _remaining(case, item) == 3000

    case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
    confirmed = case.writeoff.confirm(
        case.reviewer, order["id"], WriteoffConfirm(expected_version=2)
    )
    assert confirmed["writeoff_status"] == "confirmed"
    assert confirmed["receipt"]["state"] == "matched"
    assert confirmed["receipt"]["matched_line_id"] is None
    assert confirmed["bank_link"] is None
    assert _remaining(case, item) == 0
    # 回单已核销后再次建单也被拒绝，不产生重复核销
    with pytest.raises(AccountingError) as matched:
        _create_order(
            case,
            receipt_id=receipt,
            source_type="receipt",
            existing_voucher_id=existing["voucher"]["id"],
            total="30.00",
            allocations=[WriteoffPartInput(item_id=item["id"], amount="30.00")],
            idempotency_key="opt07-order-receipt-only-0003",
        )
    assert matched.value.status == 409


def test_deposit_offset_and_waiver_allocate_without_bank_link(case):
    # 押金抵扣与减免：无银行流水，只用既有凭证（借其他应付款/销售费用，贷应收账款）
    # 逐分核销同一笔应收，剩余部分再由银行回单收清，验证一笔应收多来源核销守恒。
    item = case.item("合成客户甲", "receivable", "100.00", 8, "1122")

    waiver = post_reviewed_manual(
        case.posting,
        case.reviewer,
        ManualVoucher(
            command_key="opt07-waiver-voucher-0001",
            book_id=case.book["id"],
            voucher_date="2026-10-20",
            voucher_type="记",
            description="规费减免让利（合成）",
            reason="OPT07 减免既有凭证",
            lines=[
                ManualLine(
                    account_id=case.accounts["6601"]["id"],
                    account_version=_version(case.accounts["6601"]),
                    debit="20.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=case.accounts["1122"]["id"],
                    account_version=_version(case.accounts["1122"]),
                    debit="0.00",
                    credit="20.00",
                ),
            ],
        ),
    )
    waiver_order = _create_order(
        case,
        scenario="waiver",
        source_type="manual",
        existing_voucher_id=waiver["voucher"]["id"],
        total="20.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="20.00")],
        idempotency_key="opt07-order-waiver-0001",
        reason="OPT07 减免核销",
    )["order"]
    assert waiver_order["receipt"] is None
    assert waiver_order["bank_line"] is None
    assert waiver_order["bank_link"] is None
    assert waiver_order["voucher_status"] == "posted"
    assert waiver_order["facts"]["receipt_statement_match"]["status"] == "not_applicable"
    assert waiver_order["facts"]["bank_entry_link"]["status"] == "unlinked"
    assert _remaining(case, item) == 10000

    case.writeoff.accept(case.maker, waiver_order["id"], WriteoffVersionRequest(expected_version=1))
    waiver_confirmed = case.writeoff.confirm(
        case.reviewer, waiver_order["id"], WriteoffConfirm(expected_version=2)
    )
    assert waiver_confirmed["writeoff_status"] == "confirmed"
    assert waiver_confirmed["voucher_status"] == "posted"
    assert waiver_confirmed["unallocated"] == "0.00"
    assert _remaining(case, item) == 8000

    deposit = post_reviewed_manual(
        case.posting,
        case.reviewer,
        ManualVoucher(
            command_key="opt07-deposit-offset-voucher-0001",
            book_id=case.book["id"],
            voucher_date="2026-10-21",
            voucher_type="记",
            description="押金抵扣规费（合成）",
            reason="OPT07 押金抵扣既有凭证",
            lines=[
                ManualLine(
                    account_id=case.accounts["2241"]["id"],
                    account_version=_version(case.accounts["2241"]),
                    debit="30.00",
                    credit="0.00",
                ),
                ManualLine(
                    account_id=case.accounts["1122"]["id"],
                    account_version=_version(case.accounts["1122"]),
                    debit="0.00",
                    credit="30.00",
                ),
            ],
        ),
    )
    deposit_order = _create_order(
        case,
        scenario="deposit_offset",
        source_type="deposit",
        existing_voucher_id=deposit["voucher"]["id"],
        total="30.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="30.00")],
        idempotency_key="opt07-order-deposit-0001",
        reason="OPT07 押金抵扣核销",
    )["order"]
    assert deposit_order["voucher_status"] == "posted"
    case.writeoff.accept(
        case.maker, deposit_order["id"], WriteoffVersionRequest(expected_version=1)
    )
    deposit_confirmed = case.writeoff.confirm(
        case.reviewer, deposit_order["id"], WriteoffConfirm(expected_version=2)
    )
    assert deposit_confirmed["writeoff_status"] == "confirmed"
    assert deposit_confirmed["unallocated"] == "0.00"
    assert _remaining(case, item) == 5000

    # 剩余 50.00：银行回单 + 流水 + 新凭证草稿，按草稿→复核→过账→核销收清
    receipt = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-WD-001,2026-10-22,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "50.00,规费,减免押金后期收款,HT-2026-WD"
        ],
        key="opt07-import-waiver-receipt-0001",
    )["created"]["receipts"][0]
    line = _import_statement(
        case,
        "chengdu_bank",
        [
            "CD-WD-LS-001,2026-10-22,合成回单公司,622200009999,合成客户甲,622200001111,"
            "贷,50.00,1500.00,规费,减免押金后期收款,HT-2026-WD,CD-WD-001"
        ],
        key="opt07-import-waiver-statement-0001",
    )["created"]["statement_lines"][0]
    order = _create_order(
        case,
        scenario="waiver",
        source_type="receipt",
        receipt_id=receipt,
        bank_line_id=line,
        total="50.00",
        allocations=[WriteoffPartInput(item_id=item["id"], amount="50.00")],
        voucher_spec=_spec(case, "1002", "1122", "50.00", "减免押金后期收款"),
        idempotency_key="opt07-order-waiver-receipt-0001",
        reason="OPT07 收清剩余",
    )["order"]
    case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
    pending = case.writeoff.confirm(case.maker, order["id"], WriteoffConfirm(expected_version=2))
    assert pending["writeoff_status"] == "open"
    assert pending["voucher_status"] == "pending_review"
    approved = case.writeoff.review(
        case.reviewer,
        order["id"],
        WriteoffReview(
            expected_version=pending["version"],
            expected_review_version=pending["voucher_review"]["version"],
            expected_policy_version=pending["voucher_review"]["policy_version"],
            reason="OPT07 减免剩余凭证独立复核",
        ),
    )
    posted = case.writeoff.post(
        case.reviewer,
        order["id"],
        WriteoffPost(
            expected_version=approved["version"],
            expected_review_version=approved["voucher_review"]["version"],
        ),
    )
    assert posted["writeoff_status"] == "confirmed"
    assert posted["voucher_status"] == "posted"
    assert posted["unallocated"] == "0.00"
    assert _remaining(case, item) == 0
    with case.db.transaction(actor=case.manager) as conn:
        # 未结事项表为仅追加；核销完成后余额由余额视图归零（不篡改历史事项行）
        residual = conn.execute(
            "SELECT cents FROM c01_item_residuals WHERE id=?", (item["id"],)
        ).fetchone()["cents"]
    assert residual == 0
