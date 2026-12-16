"""P1 单据生成凭证与红冲：使用真实期初、独立复核和正式记账链。"""

from types import SimpleNamespace
from uuid import uuid4
import sqlite3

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
from app.documents.models import (
    DocumentApprove,
    DocumentCreate,
    DocumentLineInput,
    DocumentReversalRequest,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.service import DocumentService
from app.documents.roles import DocumentVoucherRoleService
from app.ledgers.models import ManagerGrant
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
from app.posting.manual_review import ManualReviewService
from app.posting.service import PostingService
from app.accounting.review_policy_models import ManualReviewWithdrawal


def _formal_opening(db, owner, reviewer, book):
    ledger = LedgersService(db)
    ledger.grant_manager(
        owner,
        book["id"],
        ManagerGrant(user_id=reviewer.user_id, reason="制造虚构正式核算期初"),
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
            reason="P1 单据凭证虚构核算政策",
        ),
    )
    opening.approve_policy(reviewer, policy["id"])
    accounts = [
        opening.create_account(
            owner,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="P1 单据凭证虚构核算配置",
            ),
        )
        for code, name, category, normal in (
            ("1002", "银行存款", "asset", "debit"),
            ("1122", "应收账款", "asset", "debit"),
            ("2202", "应付账款", "liability", "credit"),
            ("2221", "应交税费", "liability", "credit"),
            ("6001", "主营业务收入", "income", "credit"),
            ("6602", "管理费用", "expense", "debit"),
        )
    ]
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
            idempotency_key="p1-voucher-opening-" + uuid4().hex,
            reason="虚构企业零期初，不编造业务余额",
            lines=[
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=1,
                    year_opening="0.00",
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening="0.00",
                )
                for account in accounts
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
            reason="绑定正式期初",
        ),
    )


@pytest.fixture
def docs(tmp_path):
    db = Database(tmp_path / "document-vouchers.db")
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    service = DocumentService(db)

    def user(name):
        identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
        directory.register_identity(identity)
        return identity

    owner_identity = user("owner")
    firm = directory.create_firm(
        owner_identity.user_id, FirmCreate(name="P1 凭证虚构事务所")
    )
    manager = Actor(owner_identity.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name="P1 凭证虚构企业"))
    book = accounting.create_book(
        manager,
        BookCreate(name="P1 凭证账套", period="2026-10", company_id=company["id"]),
    )

    def member(name, firm_role, book_role):
        identity = user(name)
        directory.grant_firm_member(
            manager, FirmMemberGrant(email=identity.email, role=firm_role)
        )
        directory.grant_book_member(
            manager,
            book["id"],
            identity.user_id,
            BookMemberGrant(role=book_role),
        )
        return Actor(identity.user_id, firm["id"])

    creator = member("creator", "operator", "editor")
    reviewer = member("reviewer", "reviewer", "reviewer")
    editor = member("editor2", "operator", "editor")
    _formal_opening(db, manager, reviewer, book)
    roles = DocumentVoucherRoleService(db)
    roles.grant(
        manager,
        book["id"],
        creator.user_id,
        role="voucher_maker",
        reason="制单人获得单据生成凭证岗位",
    )
    roles.grant(
        manager,
        book["id"],
        reviewer.user_id,
        role="voucher_reviewer",
        reason="复核人获得单据凭证复核岗位",
    )
    roles.grant(
        manager,
        book["id"],
        reviewer.user_id,
        role="voucher_maker",
        reason="复核人同时具备制单岗位，用于验证不得自审",
    )
    return SimpleNamespace(
        db=db,
        service=service,
        book=book,
        manager=manager,
        creator=creator,
        reviewer=reviewer,
        editor=editor,
    )


def _balanced_lines():
    return [
        DocumentLineInput(
            summary="应收账款",
            account_code="1122",
            amount="113.57",
            direction="debit",
        ),
        DocumentLineInput(
            summary="主营收入", account_code="6001", amount="100.50", direction="credit"
        ),
        DocumentLineInput(
            summary="销项税额", account_code="2221", amount="13.07", direction="credit"
        ),
    ]


def _approved_document(docs, *, lines=None, summary="确认合成收入"):
    created = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary=summary,
            counterparty="合成客户",
            lines=lines or _balanced_lines(),
        ),
    )
    submitted = docs.service.submit(
        docs.creator,
        docs.book["id"],
        created["id"],
        DocumentSubmit(expected_version=created["version"]),
    )
    return docs.service.approve(
        docs.reviewer,
        docs.book["id"],
        created["id"],
        DocumentApprove(expected_version=submitted["version"], note="核对无误"),
    )


def _generate_and_post(docs, document):
    requested = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    assert requested["vouchers"]["generation"]["status"] == "pending"
    assert requested["vouchers"]["generation"]["attempt"] == 1
    assert len(requested["vouchers"]["generation"]["preview"]["lines"]) == 3
    posted = docs.service.review_voucher(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=document["version"], reason="凭证核对无误"),
    )
    return requested, posted


def test_balanced_document_totals_debit_and_generates_posted_voucher(docs):
    document = _approved_document(docs)
    assert document["total_amount"] == "113.57"
    assert [line["direction"] for line in document["lines"]] == [
        "debit",
        "credit",
        "credit",
    ]
    assert [line["direction_label"] for line in document["lines"]] == ["借", "贷", "贷"]

    requested = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    generation = requested["vouchers"]["generation"]
    assert generation["status"] == "pending"
    assert generation["kind_label"] == "生成凭证"
    assert generation["prepared_by"] == docs.creator.user_id
    assert generation["preview"]["voucher_type"] == "记"
    assert generation["preview"]["description"].startswith("收入确认单 记-202610-")
    assert [line["debit"] for line in generation["preview"]["lines"]] == [
        "113.57",
        "0.00",
        "0.00",
    ]
    assert [line["credit"] for line in generation["preview"]["lines"]] == [
        "0.00",
        "100.50",
        "13.07",
    ]

    repeated = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    assert repeated["vouchers"]["generation"]["review_request_id"] == generation[
        "review_request_id"
    ]
    with docs.db.transaction(actor=docs.creator) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM manual_review_requests WHERE book_id=?",
            (docs.book["id"],),
        ).fetchone()[0] == 1

    posted = docs.service.review_voucher(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=document["version"], reason="凭证核对无误"),
    )
    generation = posted["vouchers"]["generation"]
    assert generation["status"] == "posted"
    assert generation["voucher"]["voucher_no_label"].startswith("记字")
    assert generation["voucher"]["amount"] == "113.57"
    assert generation["voucher"]["status"] == "posted"
    assert posted["status"] == "approved"
    assert posted["version"] == document["version"]
    assert posted["events"][-1]["action"] == "approved"

    with docs.db.transaction(actor=docs.creator) as conn:
        voucher = conn.execute(
            "SELECT * FROM vouchers WHERE id=?",
            (generation["voucher"]["id"],),
        ).fetchone()
        lines = conn.execute(
            "SELECT * FROM voucher_lines WHERE voucher_id=? ORDER BY line_no",
            (voucher["id"],),
        ).fetchall()
        assert voucher["source_kind"] == "manual"
        assert voucher["review_request_id"] == generation["review_request_id"]
        assert voucher["status"] == "posted"
        assert [(line["debit_cents"], line["credit_cents"]) for line in lines] == [
            (11357, 0),
            (0, 10050),
            (0, 1307),
        ]


def test_review_requires_independent_reviewer_and_version(docs):
    document = _approved_document(docs)
    with pytest.raises(AccountingError) as draft:
        docs.service.generate_voucher(
            docs.creator,
            docs.book["id"],
            document["id"],
            DocumentVoucherRequest(expected_version=99),
        )
    assert draft.value.status == 409

    requested = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    assert "generation" in requested["vouchers"]
    generation_request = requested["vouchers"]["generation"]["review_request_id"]
    # 重复申请不会制造第二个待复核请求。
    repeated = docs.service.generate_voucher(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    assert repeated["vouchers"]["generation"]["review_request_id"] == generation_request
    with pytest.raises(AccountingError) as no_review:
        docs.service.review_voucher(
            docs.creator,
            docs.book["id"],
            document["id"],
            DocumentVoucherReview(expected_version=document["version"], reason="无复核权"),
        )
    assert no_review.value.status == 403
    with pytest.raises(AccountingError) as self_review:
        docs.service.review_voucher(
            docs.reviewer,
            docs.book["id"],
            document["id"],
            DocumentVoucherReview(expected_version=99, reason="旧版本复核"),
        )
    assert self_review.value.status == 409

    # 具备编辑与复核权限的用户，也不能复核自己准备的凭证申请。
    other = _approved_document(docs, summary="确认第二笔合成收入")
    docs.service.generate_voucher(
        docs.reviewer,
        docs.book["id"],
        other["id"],
        DocumentVoucherRequest(expected_version=other["version"]),
    )
    with pytest.raises(AccountingError) as self_prepared:
        docs.service.review_voucher(
            docs.reviewer,
            docs.book["id"],
            other["id"],
            DocumentVoucherReview(expected_version=other["version"], reason="本人复核"),
        )
    assert self_prepared.value.status == 403


def test_reversal_posts_red_voucher_and_marks_document_reversed(docs):
    document = _approved_document(docs)
    _, posted = _generate_and_post(docs, document)
    generation_voucher = posted["vouchers"]["generation"]["voucher"]

    requested = docs.service.request_reversal(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentReversalRequest(expected_version=posted["version"], reason="重复入账红冲"),
    )
    reversal = requested["vouchers"]["reversal"]
    assert reversal["status"] == "pending"
    assert reversal["preview"]["relation_kind"] == "reversal"
    assert reversal["preview"]["original_voucher_id"] == generation_voucher["id"]
    assert [
        (line["debit"], line["credit"]) for line in reversal["preview"]["lines"]
    ] == [("0.00", "113.57"), ("100.50", "0.00"), ("13.07", "0.00")]
    assert requested["status"] == "approved"

    released = docs.service.review_reversal(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=posted["version"], reason="红冲核对无误"),
    )
    assert released["status"] == "reversed"
    assert released["version"] == posted["version"] + 1
    reversal = released["vouchers"]["reversal"]
    assert reversal["status"] == "posted"
    assert reversal["voucher"]["voucher_no_label"].startswith("记字")
    assert reversal["voucher"]["amount"] == "113.57"
    assert released["events"][-1]["action"] == "reversed"
    assert released["events"][-1]["from_status"] == "approved"
    assert released["events"][-1]["to_status"] == "reversed"
    assert "红冲凭证" in released["events"][-1]["note"]

    with docs.db.transaction(actor=docs.creator) as conn:
        relation = conn.execute(
            "SELECT kind FROM voucher_relations WHERE original_voucher_id=?",
            (generation_voucher["id"],),
        ).fetchone()
        assert relation["kind"] == "reversal"
        original_lines = conn.execute(
            "SELECT debit_cents,credit_cents FROM voucher_lines WHERE voucher_id=? "
            "ORDER BY line_no",
            (generation_voucher["id"],),
        ).fetchall()
        assert [(line["debit_cents"], line["credit_cents"]) for line in original_lines] == [
            (11357, 0),
            (0, 10050),
            (0, 1307),
        ]

    repeated = docs.service.request_reversal(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentReversalRequest(
            expected_version=released["version"], reason="重复申请红冲"
        ),
    )
    assert repeated["status"] == "reversed"
    assert (
        repeated["vouchers"]["reversal"]["review_request_id"]
        == reversal["review_request_id"]
    )


def test_unbalanced_lines_block_voucher_generation_but_not_document_approval(docs):
    unbalanced = _approved_document(
        docs,
        lines=[
            DocumentLineInput(summary="收入", account_code="6001", amount="100.50"),
            DocumentLineInput(summary="税额", account_code="2221", amount="13.07"),
        ],
        summary="借贷不平衡单据",
    )
    with pytest.raises(AccountingError) as blocked:
        docs.service.generate_voucher(
            docs.creator,
            docs.book["id"],
            unbalanced["id"],
            DocumentVoucherRequest(expected_version=unbalanced["version"]),
        )
    assert blocked.value.status == 422
    assert "借贷不平衡" in blocked.value.detail

    unknown = _approved_document(
        docs,
        lines=[
            DocumentLineInput(summary="收入", account_code="6001", amount="10.00", direction="credit"),
            DocumentLineInput(
                summary="借方对应",
                account_code="1122",
                amount="10.00",
                direction="debit",
            ),
            DocumentLineInput(summary="坏科目", account_code="9999", amount="10.00"),
        ],
        summary="科目不存在单据",
    )
    with pytest.raises(AccountingError) as missing:
        docs.service.generate_voucher(
            docs.creator,
            docs.book["id"],
            unknown["id"],
            DocumentVoucherRequest(expected_version=unknown["version"]),
        )
    assert missing.value.status == 422
    assert "9999" in missing.value.detail


def test_voucher_link_is_database_guarded(docs):
    document = _approved_document(docs)
    _, posted = _generate_and_post(docs, document)
    voucher_id = posted["vouchers"]["generation"]["voucher"]["id"]
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(write=True, system=True) as conn:
            conn.execute(
                "UPDATE accounting_document_vouchers SET voucher_id=? WHERE document_id=?",
                ("another-voucher", document["id"]),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(write=True, system=True) as conn:
            conn.execute(
                "DELETE FROM accounting_document_vouchers WHERE document_id=?",
                (document["id"],),
            )
    with docs.db.transaction(actor=docs.creator) as conn:
        link = conn.execute(
            "SELECT voucher_id FROM accounting_document_vouchers WHERE document_id=?",
            (document["id"],),
        ).fetchone()
        assert link["voucher_id"] == voucher_id


def test_withdrawn_request_can_be_reissued_and_posted(docs):
    document = _approved_document(docs)
    requested = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    generation = requested["vouchers"]["generation"]
    first_request_id = generation["review_request_id"]
    assert generation["attempt"] == 1

    ManualReviewService(docs.db).withdraw(
        docs.creator,
        first_request_id,
        ManualReviewWithdrawal(expected_version=1, reason="重新生成凭证"),
    )
    with docs.db.transaction(actor=docs.creator) as conn:
        withdrawn = conn.execute(
            "SELECT COUNT(*) FROM manual_review_withdrawals WHERE request_id=?",
            (first_request_id,),
        ).fetchone()[0]
    assert withdrawn == 1

    reissued = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    generation = reissued["vouchers"]["generation"]
    assert generation["status"] == "pending"
    assert generation["attempt"] == 2
    assert generation["review_request_id"] != first_request_id

    posted = docs.service.review_voucher(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=document["version"], reason="复核通过"),
    )
    generation = posted["vouchers"]["generation"]
    assert generation["status"] == "posted"
    assert generation["attempt"] == 2
    assert generation["voucher"]["voucher_no_label"].startswith("记字")
    with docs.db.transaction(actor=docs.creator) as conn:
        link = conn.execute(
            "SELECT attempt,review_request_id,voucher_id FROM accounting_document_vouchers WHERE document_id=?",
            (document["id"],),
        ).fetchone()
        old_request = conn.execute(
            "SELECT COUNT(*) FROM manual_review_requests WHERE id=?",
            (first_request_id,),
        ).fetchone()[0]
    assert link["attempt"] == 2
    assert link["review_request_id"] == generation["review_request_id"]
    assert link["voucher_id"] == generation["voucher"]["id"]
    assert old_request == 1
