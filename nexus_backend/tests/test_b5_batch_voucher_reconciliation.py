"""B5 单据凭证批处理、跨账套重试、对账报表与待审请求撤回。

全部通过真实期初、真实凭证复核记账链与现有 manual_review 撤回流程验证：
批量入口只准备待复核请求，不自动复核、不自动记账、不删除历史。
"""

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
from app.documents.models import (
    DocumentApprove,
    DocumentBatchItem,
    DocumentBatchReversal,
    DocumentBatchVoucher,
    DocumentCreate,
    DocumentCrossBookBatchRetry,
    DocumentCrossBookBatchRetryItem,
    DocumentLineInput,
    DocumentReversalRequest,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
    DocumentVoucherWithdrawal,
)
from app.documents.roles import DocumentVoucherRoleService
from app.documents.service import DocumentService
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
from app.posting.service import PostingService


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
            reason="B5 单据凭证虚构核算政策",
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
                reason="B5 单据凭证虚构核算配置",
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
            idempotency_key="b5-opening-" + uuid4().hex,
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
    db = Database(tmp_path / "b5-batch-vouchers.db")
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    service = DocumentService(db)

    def user(name):
        identity = SimpleNamespace(
            user_id=name, display_name=name, email=f"{name}@example.test"
        )
        directory.register_identity(identity)
        return identity

    owner_identity = user("owner")
    firm = directory.create_firm(
        owner_identity.user_id, FirmCreate(name="B5 凭据虚构事务所")
    )
    manager = Actor(owner_identity.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name="B5 凭据虚构企业"))
    book = accounting.create_book(
        manager,
        BookCreate(name="B5 凭据账套", period="2026-10", company_id=company["id"]),
    )
    other_company = directory.create_company(
        manager, CompanyCreate(name="B5 隔离虚构企业")
    )
    other_book = accounting.create_book(
        manager,
        BookCreate(
            name="B5 隔离账套", period="2026-10", company_id=other_company["id"]
        ),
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
        other_book=other_book,
        manager=manager,
        creator=creator,
        reviewer=reviewer,
        editor=editor,
    )


def _balanced_lines(amount="113.57", income="100.50", tax="13.07"):
    return [
        DocumentLineInput(
            summary="应收账款",
            account_code="1122",
            amount=amount,
            direction="debit",
        ),
        DocumentLineInput(
            summary="主营收入",
            account_code="6001",
            amount=income,
            direction="credit",
        ),
        DocumentLineInput(
            summary="销项税额",
            account_code="2221",
            amount=tax,
            direction="credit",
        ),
    ]


def _approved_document(docs, *, amount="113.57", summary="确认合成收入"):
    if amount == "113.57":
        lines = _balanced_lines()
    else:
        income = f"{float(amount) / 1.13:.2f}"
        tax = f"{float(amount) - float(income):.2f}"
        lines = _balanced_lines(amount, income, tax)
    created = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary=summary,
            counterparty="合成客户",
            lines=lines,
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
    posted = docs.service.review_voucher(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=document["version"], reason="凭证核对无误"),
    )
    return requested, posted


def _count(docs, sql, params):
    with docs.db.transaction(actor=docs.manager) as conn:
        return conn.execute(sql, params).fetchone()[0]


def test_batch_voucher_prepares_requests_only_and_reports_each_item(docs):
    first = _approved_document(docs, summary="批量生成一")
    second = _approved_document(docs, amount="56.78", summary="批量生成二")
    draft = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-16",
            summary="草稿不能申请凭证",
            counterparty="合成客户",
            lines=_balanced_lines(),
        ),
    )

    # 无凭证制单岗位的编辑逐项 403，不产生任何请求。
    denied = docs.service.batch_voucher(
        docs.editor,
        docs.book["id"],
        DocumentBatchVoucher(
            items=[DocumentBatchItem(document_id=first["id"], expected_version=first["version"])]
        ),
    )
    assert denied["succeeded"] == 0 and denied["failed"] == 1
    assert denied["results"][0]["status_code"] == 403
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_requests", ()) == 0

    response = docs.service.batch_voucher(
        docs.creator,
        docs.book["id"],
        DocumentBatchVoucher(
            items=[
                DocumentBatchItem(document_id=first["id"], expected_version=first["version"]),
                DocumentBatchItem(document_id=second["id"], expected_version=second["version"]),
                DocumentBatchItem(document_id=draft["id"], expected_version=draft["version"]),
                DocumentBatchItem(document_id=first["id"], expected_version=first["version"]),
            ]
        ),
    )
    assert response["action"] == "voucher"
    assert response["kind"] == "generation"
    assert response["total"] == 4
    assert response["succeeded"] == 2
    assert response["failed"] == 2
    results = response["results"]
    assert [item["success"] for item in results] == [True, True, False, False]
    assert results[0]["document_no"] == first["document_no"]
    assert results[0]["voucher_stage"] == "pending"
    assert results[0]["status"] == "approved"
    assert results[0]["version"] == first["version"]
    assert results[1]["voucher_stage"] == "pending"
    assert results[2]["status_code"] == 409
    assert results[2]["document_no"] == draft["document_no"]
    assert results[3]["status_code"] == 409
    assert "重复" in results[3]["error"]

    # 只准备待复核请求：没有凭证入账，单据版本不变，请求待复核。
    assert _count(docs, "SELECT COUNT(*) FROM vouchers", ()) == 0
    assert _count(
        docs,
        "SELECT COUNT(*) FROM manual_review_requests r WHERE r.status='pending' "
        "AND NOT EXISTS (SELECT 1 FROM manual_review_withdrawals w WHERE w.request_id=r.id)",
        (),
    ) == 2
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_withdrawals", ()) == 0
    after_first = docs.service.detail(docs.reviewer, docs.book["id"], first["id"])
    assert after_first["status"] == "approved"
    assert after_first["version"] == first["version"]
    assert after_first["vouchers"]["generation"]["status"] == "pending"
    assert after_first["vouchers"]["generation"]["attempt"] == 1
    assert after_first["vouchers"]["generation"]["prepared_by"] == docs.creator.user_id

    # 复核人不能直接通过批量入口绕过复核；由正常复核动作入账。
    reviewed = docs.service.review_voucher(
        docs.reviewer,
        docs.book["id"],
        first["id"],
        DocumentVoucherReview(expected_version=first["version"], reason="核对后入账"),
    )
    assert reviewed["vouchers"]["generation"]["status"] == "posted"
    assert _count(docs, "SELECT COUNT(*) FROM vouchers WHERE status='posted'", ()) == 1

    # 再次批量申请：已入账与待复核均在原请求上幂等返回，不重复建请求。
    repeat = docs.service.batch_voucher(
        docs.creator,
        docs.book["id"],
        DocumentBatchVoucher(
            items=[
                DocumentBatchItem(document_id=first["id"], expected_version=first["version"]),
                DocumentBatchItem(document_id=second["id"], expected_version=second["version"]),
            ]
        ),
    )
    assert repeat["succeeded"] == 2 and repeat["failed"] == 0
    assert repeat["results"][0]["voucher_stage"] == "posted"
    assert repeat["results"][0]["status_code"] == 200
    assert repeat["results"][1]["success"] is True
    assert repeat["results"][1]["voucher_stage"] == "pending"
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_requests", ()) == 2


def test_batch_reversal_stays_separated_and_reconciliation_reports_stages(docs):
    reversed_doc = _approved_document(docs, summary="将红冲单据")
    _generate_and_post(docs, reversed_doc)
    requested = docs.service.request_reversal(
        docs.creator,
        docs.book["id"],
        reversed_doc["id"],
        DocumentReversalRequest(expected_version=reversed_doc["version"], reason="客户退货"),
    )
    assert requested["vouchers"]["reversal"]["status"] == "pending"
    docs.service.review_reversal(
        docs.reviewer,
        docs.book["id"],
        reversed_doc["id"],
        DocumentVoucherReview(expected_version=reversed_doc["version"], reason="红冲核对"),
    )
    reversed_now = docs.service.detail(
        docs.reviewer, docs.book["id"], reversed_doc["id"]
    )
    assert reversed_now["status"] == "reversed"

    posted = _approved_document(docs, amount="226.00", summary="已入账待红冲")
    _generate_and_post(docs, posted)
    pending_gen = _approved_document(docs, amount="339.00", summary="待复核凭证")
    docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        pending_gen["id"],
        DocumentVoucherRequest(expected_version=pending_gen["version"]),
    )
    untouched = _approved_document(docs, amount="452.00", summary="未申请凭证")

    # 批量申请红冲：已入账单据进入待复核；未入账/已红冲/草稿状态逐项失败。
    response = docs.service.batch_reversal(
        docs.creator,
        docs.book["id"],
        DocumentBatchReversal(
            items=[
                DocumentBatchItem(document_id=posted["id"], expected_version=posted["version"]),
                DocumentBatchItem(document_id=pending_gen["id"], expected_version=pending_gen["version"]),
                DocumentBatchItem(document_id=reversed_doc["id"], expected_version=reversed_now["version"]),
            ],
            reason="批量红冲核对",
        ),
    )
    assert response["action"] == "reversal"
    assert response["reason"] == "批量红冲核对"
    assert response["succeeded"] == 2
    assert response["failed"] == 1
    assert response["results"][0]["success"] is True
    assert response["results"][0]["voucher_stage"] == "pending"
    assert response["results"][1]["status_code"] == 409
    # 已红冲单据的已有红冲记录同样幂等返回，不产生新的红冲请求。
    assert response["results"][2]["success"] is True
    assert response["results"][2]["voucher_stage"] == "posted"
    # 红冲请求只到待复核，未自动记账，也未改变单据状态。
    assert _count(
        docs, "SELECT COUNT(*) FROM vouchers WHERE status='posted'", ()
    ) == 3  # 3 posted generations (reversed doc, posted doc, reversed reversal = 2? see below)
    posted_detail = docs.service.detail(docs.reviewer, docs.book["id"], posted["id"])
    assert posted_detail["status"] == "approved"
    assert posted_detail["version"] == posted["version"]
    assert posted_detail["vouchers"]["reversal"]["status"] == "pending"
    assert posted_detail["vouchers"]["reversal"]["request_version"] == 1

    report = docs.service.voucher_reconciliation(
        docs.reviewer, docs.book["id"], period="2026-10"
    )
    assert report["book_id"] == docs.book["id"]
    assert report["period"] == "2026-10"
    assert report["total"] == 4
    summary = report["summary"]
    by_id = {item["id"]: item for item in report["items"]}

    assert by_id[reversed_doc["id"]]["stage"] == "reversed"
    assert by_id[reversed_doc["id"]]["needs_attention"] is False
    assert by_id[posted["id"]]["stage"] == "posted"
    assert by_id[posted["id"]]["reversal_pending"] is True
    assert by_id[posted["id"]]["needs_attention"] is True
    assert by_id[posted["id"]]["amount_matched"] is True
    assert by_id[pending_gen["id"]]["stage"] == "pending"
    assert by_id[pending_gen["id"]]["amount_matched"] is None
    assert by_id[untouched["id"]]["stage"] == "not_requested"
    assert by_id[untouched["id"]]["generation_status"] == "not_requested"

    assert summary["documents"] == 4
    assert summary["by_stage"] == {
        "not_requested": 1,
        "withdrawn": 0,
        "pending": 1,
        "approved": 0,
        "posted": 1,
        "reversed": 1,
    }
    total_cents = 11357 + 22600 + 33900 + 45200
    assert summary["amount_cents"] == total_cents
    assert summary["amount"] == "1130.57"
    assert summary["not_requested_amount_cents"] == 45200
    assert summary["pending_amount_cents"] == 33900
    assert summary["posted_amount_cents"] == 22600
    assert summary["reversed_amount_cents"] == 11357
    assert summary["reversal_pending"] == 1
    assert summary["needs_attention"] == 3
    assert summary["amount_mismatch"] == 0

    # 期间过滤、类型过滤与分页互不串数据。
    assert docs.service.voucher_reconciliation(
        docs.reviewer, docs.book["id"], period="2026-11"
    )["total"] == 0
    typed = docs.service.voucher_reconciliation(
        docs.reviewer, docs.book["id"], document_type="income_confirmation"
    )
    assert typed["total"] == 4
    assert docs.service.voucher_reconciliation(
        docs.reviewer, docs.book["id"], document_type="expense_reimbursement"
    )["total"] == 0
    page = docs.service.voucher_reconciliation(
        docs.reviewer, docs.book["id"], limit=2, offset=2
    )
    assert len(page["items"]) == 2 and page["has_more"] is False
    page_one = docs.service.voucher_reconciliation(
        docs.reviewer, docs.book["id"], limit=2, offset=0
    )
    assert len(page_one["items"]) == 2 and page_one["has_more"] is True

    # 批次不得绕过权限：无凭证岗位的编辑批量红冲逐项 403。
    denied = docs.service.batch_reversal(
        docs.editor,
        docs.book["id"],
        DocumentBatchReversal(
            items=[DocumentBatchItem(document_id=untouched["id"], expected_version=untouched["version"])],
            reason="越权红冲核对",
        ),
    )
    assert denied["succeeded"] == 0
    assert denied["results"][0]["status_code"] == 403

    # 跨公司账套不可读取对账报表。
    with pytest.raises(AccountingError) as error:
        docs.service.voucher_reconciliation(docs.reviewer, docs.other_book["id"])
    assert error.value.status == 404

    # 复核人完成红冲复核后，报表转为已红冲且无需关注。
    docs.service.review_reversal(
        docs.reviewer,
        docs.book["id"],
        posted["id"],
        DocumentVoucherReview(expected_version=posted["version"], reason="红冲复核通过"),
    )
    final = docs.service.voucher_reconciliation(docs.reviewer, docs.book["id"])
    final_items = {item["id"]: item for item in final["items"]}
    assert final_items[posted["id"]]["stage"] == "reversed"
    assert final_items[posted["id"]]["reversal_status"] == "posted"
    assert final_items[posted["id"]]["reversal_amount_matched"] is True
    assert final_items[posted["id"]]["needs_attention"] is False
    assert final["summary"]["by_stage"]["reversed"] == 2
    assert final["summary"]["reversal_pending"] == 0
    assert final["summary"]["reversed_amount_cents"] == 11357 + 22600


def test_withdraw_voucher_and_reversal_request_keeps_history_and_allows_new_attempt(docs):
    document = _approved_document(docs, summary="撤回后重试")
    requested = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    generation = requested["vouchers"]["generation"]
    first_request_id = generation["review_request_id"]
    assert generation["status"] == "pending"
    assert generation["request_version"] == 1

    # 只有制单责任人可撤回；版本不匹配 409；无编辑/制单资格的编辑 403。
    with pytest.raises(AccountingError) as wrong_actor:
        docs.service.withdraw_voucher_request(
            docs.reviewer,
            docs.book["id"],
            document["id"],
            "generation",
            DocumentVoucherWithdrawal(request_version=1, reason="复核人尝试撤回"),
        )
    assert wrong_actor.value.status == 403
    with pytest.raises(AccountingError) as wrong_version:
        docs.service.withdraw_voucher_request(
            docs.creator,
            docs.book["id"],
            document["id"],
            "generation",
            DocumentVoucherWithdrawal(request_version=9, reason="版本不匹配撤回"),
        )
    assert wrong_version.value.status == 409
    with pytest.raises(AccountingError) as wrong_editor:
        docs.service.withdraw_voucher_request(
            docs.editor,
            docs.book["id"],
            document["id"],
            "generation",
            DocumentVoucherWithdrawal(request_version=1, reason="非制单编辑撤回"),
        )
    assert wrong_editor.value.status == 403

    withdrawn = docs.service.withdraw_voucher_request(
        docs.creator,
        docs.book["id"],
        document["id"],
        "generation",
        DocumentVoucherWithdrawal(request_version=1, reason="金额录错需重做"),
    )
    generation = withdrawn["vouchers"]["generation"]
    assert generation["status"] == "withdrawn"
    assert generation["status_label"] == "已撤回"
    assert generation["withdrawn"] is True
    assert generation["withdrawal_reason"] == "金额录错需重做"
    assert generation["request_version"] == 1
    assert generation["review_request_id"] == first_request_id
    assert generation["attempt"] == 1
    assert withdrawn["status"] == "approved"
    assert withdrawn["version"] == document["version"]

    # 历史请求与撤回记录均保留，未删除任何请求。
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_requests", ()) == 1
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_withdrawals", ()) == 1
    with docs.db.transaction(actor=docs.manager) as conn:
        audit = conn.execute(
            "SELECT action FROM audit_events WHERE action='manual.withdraw'"
        ).fetchall()
    assert len(audit) == 1

    # 同一撤回重复提交幂等返回；变更理由被拒绝；已撤回请求不能被复核入账。
    repeated = docs.service.withdraw_voucher_request(
        docs.creator,
        docs.book["id"],
        document["id"],
        "generation",
        DocumentVoucherWithdrawal(request_version=1, reason="金额录错需重做"),
    )
    assert repeated["vouchers"]["generation"]["status"] == "withdrawn"
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_withdrawals", ()) == 1
    with pytest.raises(AccountingError) as changed:
        docs.service.withdraw_voucher_request(
            docs.creator,
            docs.book["id"],
            document["id"],
            "generation",
            DocumentVoucherWithdrawal(request_version=1, reason="更换撤回理由"),
        )
    assert changed.value.status == 409
    with pytest.raises(AccountingError):
        docs.service.review_voucher(
            docs.reviewer,
            docs.book["id"],
            document["id"],
            DocumentVoucherReview(expected_version=document["version"], reason="尝试复核已撤回"),
        )

    # 重新申请生成新尝试（attempt 2），旧请求仍保留。
    second = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    generation = second["vouchers"]["generation"]
    assert generation["status"] == "pending"
    assert generation["attempt"] == 2
    assert generation["review_request_id"] != first_request_id
    assert generation["request_version"] == 1
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_requests", ()) == 2
    posted = docs.service.review_voucher(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=document["version"], reason="重新核对无误"),
    )
    assert posted["vouchers"]["generation"]["status"] == "posted"

    # 已入账凭证请求不能撤回。
    with pytest.raises(AccountingError) as posted_withdraw:
        docs.service.withdraw_voucher_request(
            docs.creator,
            docs.book["id"],
            document["id"],
            "generation",
            DocumentVoucherWithdrawal(request_version=1, reason="尝试撤回已入账"),
        )
    assert posted_withdraw.value.status == 409

    # 红冲申请同样可撤回，单据保持已批准，可再次申请红冲并复核。
    reversal = docs.service.request_reversal(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentReversalRequest(expected_version=document["version"], reason="首次红冲申请"),
    )
    assert reversal["vouchers"]["reversal"]["status"] == "pending"
    first_reversal_id = reversal["vouchers"]["reversal"]["review_request_id"]
    removed = docs.service.withdraw_voucher_request(
        docs.creator,
        docs.book["id"],
        document["id"],
        "reversal",
        DocumentVoucherWithdrawal(request_version=1, reason="红冲原因待补充"),
    )
    assert removed["vouchers"]["reversal"]["status"] == "withdrawn"
    assert removed["vouchers"]["reversal"]["withdrawal_reason"] == "红冲原因待补充"
    assert removed["status"] == "approved"
    assert removed["vouchers"]["generation"]["status"] == "posted"
    again = docs.service.request_reversal(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentReversalRequest(expected_version=document["version"], reason="补充原因后红冲"),
    )
    assert again["vouchers"]["reversal"]["attempt"] == 2
    assert again["vouchers"]["reversal"]["review_request_id"] != first_reversal_id
    assert _count(docs, "SELECT COUNT(*) FROM manual_review_withdrawals", ()) == 2
    finished = docs.service.review_reversal(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=document["version"], reason="红冲复核通过"),
    )
    assert finished["status"] == "reversed"

    # 撤回前未申请过的单据类型给出明确冲突。
    other = _approved_document(docs, amount="226.00", summary="未申请撤回")
    with pytest.raises(AccountingError) as no_link:
        docs.service.withdraw_voucher_request(
            docs.creator,
            docs.book["id"],
            other["id"],
            "generation",
            DocumentVoucherWithdrawal(request_version=1, reason="尚未申请凭证"),
        )
    assert no_link.value.status == 409


def test_cross_book_retry_checks_scope_and_reports_failures(docs):
    first = _approved_document(docs, summary="跨账套重试一")
    second = _approved_document(docs, amount="226.00", summary="跨账套重试二")
    requests = docs.service.batch_voucher(
        docs.creator,
        docs.book["id"],
        DocumentBatchVoucher(
            items=[
                DocumentBatchItem(document_id=first["id"], expected_version=first["version"]),
                DocumentBatchItem(document_id=second["id"], expected_version=second["version"]),
            ]
        ),
    )
    assert requests["succeeded"] == 2
    # 撤回第一张的单据凭证请求，准备通过跨账套重试重新申请。
    docs.service.withdraw_voucher_request(
        docs.creator,
        docs.book["id"],
        first["id"],
        "generation",
        DocumentVoucherWithdrawal(request_version=1, reason="批量重试前撤回"),
    )
    # 另一家公司账套里由管理者创建一张草稿，仅用于确认无权读取者拿不到任何回显。
    other_company_book_doc = docs.service.create(
        docs.manager,
        docs.other_book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="隔离账套草稿",
            counterparty="隔离客户",
            lines=_balanced_lines(),
        ),
    )
    response = docs.service.retry_voucher_batch(
        docs.creator,
        DocumentCrossBookBatchRetry(
            items=[
                DocumentCrossBookBatchRetryItem(
                    book_id=docs.book["id"],
                    document_id=first["id"],
                    expected_version=first["version"],
                    kind="generation",
                ),
                DocumentCrossBookBatchRetryItem(
                    book_id=docs.book["id"],
                    document_id=second["id"],
                    expected_version=second["version"],
                    kind="generation",
                ),
                DocumentCrossBookBatchRetryItem(
                    book_id=docs.other_book["id"],
                    document_id=other_company_book_doc["id"],
                    expected_version=other_company_book_doc["version"],
                    kind="generation",
                ),
                DocumentCrossBookBatchRetryItem(
                    book_id=docs.book["id"],
                    document_id="missing-document",
                    expected_version=1,
                    kind="reversal",
                    reason="不存在的单据",
                ),
                DocumentCrossBookBatchRetryItem(
                    book_id=docs.book["id"],
                    document_id=first["id"],
                    expected_version=first["version"],
                    kind="generation",
                ),
            ]
        ),
    )
    assert response["action"] == "retry"
    assert response["total"] == 5
    assert response["succeeded"] == 2
    assert response["failed"] == 3
    results = response["results"]
    assert results[0]["success"] is True
    assert results[0]["book_id"] == docs.book["id"]
    assert results[0]["voucher_stage"] == "pending"
    assert results[0]["attempt"] == 2
    assert results[0]["document_no"] == first["document_no"]
    assert results[1]["success"] is True
    assert results[1]["status_code"] == 200
    assert results[1]["voucher_stage"] == "pending"
    assert results[1]["attempt"] == 1
    assert results[1]["document_no"] == second["document_no"]
    # 越过账套/公司边界：不泄露单据编号、金额等任何信息。
    assert results[2]["success"] is False
    assert results[2]["status_code"] == 404, results[2]
    assert "document_no" not in results[2]
    assert "voucher_stages" not in results[2]
    assert results[3]["status_code"] == 404
    assert "document_no" not in results[3]
    # 批内重复项按冲突跳过，不重复创建请求。
    assert results[4]["success"] is False
    assert results[4]["status_code"] == 409
    assert "重复" in results[4]["error"]
    assert _count(
        docs,
        "SELECT COUNT(*) FROM manual_review_requests r WHERE r.status='pending' "
        "AND NOT EXISTS (SELECT 1 FROM manual_review_withdrawals w WHERE w.request_id=r.id)",
        (),
    ) == 2


def test_http_batch_retry_reconciliation_and_withdraw(docs):
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    from app.documents.router import build_document_router, build_document_todos_router

    holder = {"actor": docs.creator}

    def actor_dependency():
        return holder["actor"]

    app = FastAPI()
    app.state.documents = docs.service
    app.include_router(build_document_router(actor_dependency))
    app.include_router(build_document_todos_router(actor_dependency))

    @app.exception_handler(AccountingError)
    def _accounting_error(_request, error: AccountingError):
        return JSONResponse(status_code=error.status, content={"detail": error.detail})

    document = _approved_document(docs, summary="HTTP 批处理")
    base = f"/api/books/{docs.book['id']}/documents"
    with TestClient(app) as client:
        # 批量生成凭证：HTTP 只准备待复核请求，不返回已记账凭证。
        created = client.post(
            f"{base}/batch/voucher",
            json={"items": [{"document_id": document["id"], "expected_version": document["version"]}]},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["succeeded"] == 1
        assert body["results"][0]["voucher_stage"] == "pending"
        assert _count(docs, "SELECT COUNT(*) FROM vouchers", ()) == 0

        # 入参边界：空批次、过短红冲原因、非法 kind 均 422。
        assert (
            client.post(f"{base}/batch/voucher", json={"items": []}).status_code == 422
        )
        assert (
            client.post(
                f"{base}/batch/reversal",
                json={
                    "items": [
                        {"document_id": document["id"], "expected_version": document["version"]}
                    ],
                    "reason": "短",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/documents/batch/retry",
                json={
                    "items": [
                        {
                            "book_id": docs.book["id"],
                            "document_id": document["id"],
                            "expected_version": document["version"],
                            "kind": "bogus",
                        }
                    ]
                },
            ).status_code
            == 422
        )

        # 对账报表：中文字段可读，指定期间返回当前单据。
        report = client.get(
            f"{base}/voucher-reconciliation",
            params={"period": "2026-10", "document_type": "income_confirmation"},
        )
        assert report.status_code == 200, report.text
        payload = report.json()
        assert payload["total"] == 1
        assert payload["items"][0]["id"] == document["id"]
        assert payload["items"][0]["stage"] == "pending"
        assert payload["items"][0]["generation_status_label"] == "待复核"
        assert payload["summary"]["pending_amount_cents"] == 11357
        assert payload["summary"]["amount"] == "113.57"

        # 撤回待复核请求后对账报表显示已撤回，且可再次申请。
        withdraw = client.post(
            f"{base}/{document['id']}/voucher/withdraw",
            json={"request_version": 1, "reason": "界面撤回重做"},
        )
        assert withdraw.status_code == 200, withdraw.text
        withdrawn = withdraw.json()
        assert withdrawn["vouchers"]["generation"]["status"] == "withdrawn"
        assert withdrawn["vouchers"]["generation"]["withdrawn"] is True
        report = client.get(f"{base}/voucher-reconciliation").json()
        assert report["items"][0]["stage"] == "withdrawn"
        assert report["summary"]["withdrawn_amount_cents"] == 11357

        # 跨账套重试接口：撤回后的单据重试成功，产生第 2 次待复核申请。
        retried = client.post(
            "/api/documents/batch/retry",
            json={
                "items": [
                    {
                        "book_id": docs.book["id"],
                        "document_id": document["id"],
                        "expected_version": document["version"],
                        "kind": "generation",
                    }
                ]
            },
        )
        assert retried.status_code == 200, retried.text
        assert retried.json()["results"][0]["attempt"] == 2
        assert retried.json()["results"][0]["voucher_stage"] == "pending"

        # 复核人不能借用制单人的撤回接口，返回 403。
        holder["actor"] = docs.reviewer
        denied = client.post(
            f"{base}/{document['id']}/voucher/withdraw",
            json={"request_version": 1, "reason": "复核人尝试撤回"},
        )
        assert denied.status_code == 403
        # 红冲申请可经 HTTP 撤回；先完成正常复核入账。
        reviewed = client.post(
            f"{base}/{document['id']}/voucher/approve",
            json={"expected_version": document["version"], "reason": "复核无误"},
        )
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["vouchers"]["generation"]["status"] == "posted"
        requested = client.post(
            f"{base}/{document['id']}/reversal",
            json={"expected_version": document["version"], "reason": "HTTP 红冲申请"},
        )
        assert requested.status_code == 200, requested.text
        removed = client.post(
            f"{base}/{document['id']}/reversal/withdraw",
            json={"request_version": 1, "reason": "HTTP 撤回红冲"},
        )
        assert removed.status_code == 200, removed.text
        assert removed.json()["vouchers"]["reversal"]["status"] == "withdrawn"
        assert removed.json()["status"] == "approved"
