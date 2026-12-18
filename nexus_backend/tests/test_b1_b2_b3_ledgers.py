"""B1–B3：欠费结算单、付款台账与计提摊销字典台账服务/HTTP/权限回归。

全部使用合成账套与合成交易，不连接真实 OA、银行或税控系统。
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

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
from app.cases.oa_snapshots import OALine, OASnapshotService, OASnapshotWrite
from app.documents.accrual_ledger import (
    AccrualDictionaryCreate,
    AccrualDictionaryUpdate,
    AccrualDictionaryVersionCreate,
    AccrualLedgerService,
    GeneratePlanRequest,
    MappingTemplateCreate,
    MappingTemplateUpdate,
    MappingTemplateVersionCreate,
    PlanDocumentRequest,
    SourcePlanImport,
    build_accrual_ledger_router,
    build_schedule,
)
from app.documents.arrears import (
    ArrearsCreate,
    ArrearsService,
    ArrearsUpdate,
    CollectionRecord,
    build_arrears_router,
)
from app.documents.models import (
    DocumentApprove,
    DocumentReversalRequest,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.payment_ledger import (
    PaymentLedgerCheck,
    PaymentLedgerDocumentRequest,
    PaymentLedgerImport,
    PaymentLedgerPaymentOrderRequest,
    PaymentLedgerRow,
    PaymentLedgerService,
    PaymentLedgerUpdate,
    build_payment_ledger_router,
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
from app.subledger.models import ControlAccountCreate, OpenItemCreate
from app.subledger.service import SubledgerService
from app.tax.fees import TaxFeeService
from app.tax.leases import LeaseCreate, LeaseService
from app.treasury.roles import PaymentRoleService
from app.treasury.service import PaymentService


def _version_of(account) -> int:
    data = dict(account)
    return int(data.get("version") or data.get("current_version") or 1)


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
            reason="B1–B3 虚构核算政策",
        ),
    )
    opening.approve_policy(reviewer, policy["id"])
    accounts = {}
    for code, name, category, normal in (
        ("1002", "银行存款", "asset", "debit"),
        ("1122", "应收账款", "asset", "debit"),
        ("2202", "应付账款", "liability", "credit"),
        ("2221", "应交税费", "liability", "credit"),
        ("6001", "主营业务收入", "income", "credit"),
        ("6602", "管理费用", "expense", "debit"),
    ):
        accounts[code] = opening.create_account(
            owner,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="B1–B3 虚构核算配置",
            ),
        )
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
            idempotency_key="b1-b2-b3-opening-" + uuid4().hex,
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
            reason="绑定正式期初",
        ),
    )
    return accounts


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "b1-b2-b3-ledgers.db")
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    documents = DocumentService(db)

    def user(name):
        identity = SimpleNamespace(
            user_id=name, display_name=name, email=f"{name}@example.test"
        )
        directory.register_identity(identity)
        return identity

    owner_identity = user("owner")
    firm = directory.create_firm(
        owner_identity.user_id, FirmCreate(name="B1–B3 虚构事务所")
    )
    manager = Actor(owner_identity.user_id, firm["id"])
    company = directory.create_company(
        manager, CompanyCreate(name="B1–B3 虚构企业")
    )
    book = accounting.create_book(
        manager,
        BookCreate(name="B1–B3 账套", period="2026-10", company_id=company["id"]),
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
    observer = member("observer", "operator", "viewer")
    readonly = member("readonly", "operator", "viewer")
    outsider_identity = user("outsider")
    outsider = Actor(outsider_identity.user_id, firm["id"])

    accounts = _formal_opening(db, manager, reviewer, book)

    roles = DocumentVoucherRoleService(db)
    roles.grant(
        manager, book["id"], creator.user_id, role="voucher_maker", reason="B1 制单岗位"
    )
    roles.grant(
        manager,
        book["id"],
        reviewer.user_id,
        role="voucher_reviewer",
        reason="B1 独立复核岗位",
    )
    roles.grant(
        manager,
        book["id"],
        reviewer.user_id,
        role="voucher_maker",
        reason="用于验证不得自审凭证",
    )
    PaymentRoleService(db).grant(
        manager, book["id"], observer.user_id, role="cashier", reason="B2 付款制单岗位"
    )
    PaymentRoleService(db).grant(
        manager, book["id"], reviewer.user_id, role="treasury_approver", reason="B2 付款审批岗位"
    )

    subledger = SubledgerService(db)
    ledgers = LedgersService(db)
    customer_a = ledgers.create_entity(
        manager,
        book["id"],
        EntityCreate(kind="counterparty", code="CUST-A", name="合成客户甲"),
    )
    customer_b = ledgers.create_entity(
        manager,
        book["id"],
        EntityCreate(kind="counterparty", code="CUST-B", name="合成客户乙"),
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
            reason="B1 虚构应收控制科目",
        ),
    )

    def item(counterparty, original_date, due_date, amount):
        return subledger.create_item(
            manager,
            OpenItemCreate(
                book_id=book["id"],
                kind="receivable",
                counterparty_id=counterparty["id"],
                control_account_id=accounts["1122"]["id"],
                control_account_version=_version_of(accounts["1122"]),
                original_date=original_date,
                due_date=due_date,
                amount=amount,
                reason="B1 虚构欠费事项",
            ),
        )

    a1 = item(customer_a, "2026-10-01", "2026-10-20", "100.00")
    a2 = item(customer_a, "2026-08-01", "2026-09-01", "250.50")
    b1 = item(customer_b, "2026-04-01", "2026-05-01", "80.10")

    oa_snapshots = OASnapshotService(db)
    payments = PaymentService(db)
    arrears = ArrearsService(db, documents, subledger, TaxFeeService(db))
    payment_ledger = PaymentLedgerService(db, documents, oa_snapshots, payments)
    accrual = AccrualLedgerService(db, documents)
    return SimpleNamespace(
        db=db,
        directory=directory,
        accounting=accounting,
        documents=documents,
        ledgers=ledgers,
        subledger=subledger,
        oa_snapshots=oa_snapshots,
        payments=payments,
        arrears=arrears,
        payment_ledger=payment_ledger,
        accrual=accrual,
        book=book,
        company=company,
        firm=firm,
        manager=manager,
        creator=creator,
        reviewer=reviewer,
        observer=observer,
        readonly=readonly,
        outsider=outsider,
        accounts=accounts,
        customer_a=customer_a,
        customer_b=customer_b,
        a1=a1,
        a2=a2,
        b1=b1,
    )


# --------------------------------------------------------------- B1 欠费结算单
def _arrears_payload(**changes):
    payload = dict(
        as_of_date="2026-10-15",
        customer_external_id="CUST-A",
        customer_name="合成客户甲",
        contract_ref="HT-2026-001",
        subledger_item_ids=None,
        debit_account_code="1122",
        credit_account_code="6001",
    )
    payload.update(changes)
    return ArrearsCreate(**payload)


def _create_arrears(env, **changes):
    payload = _arrears_payload(
        subledger_item_ids=changes.pop("subledger_item_ids", [env.a1["id"], env.a2["id"]]),
        **changes,
    )
    return env.arrears.create(env.creator, env.book["id"], payload)


def _post_voucher(env, document):
    requested = env.documents.generate_voucher(
        env.creator,
        env.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    assert requested["vouchers"]["generation"]["status"] == "pending"
    return env.documents.review_voucher(
        env.reviewer,
        env.book["id"],
        document["id"],
        DocumentVoucherReview(
            expected_version=document["version"], reason="凭证复核无误"
        ),
    )


def test_b1_aging_buckets_customer_filters_and_sources(env):
    book_id = env.book["id"]
    aging = env.arrears.aging(env.creator, book_id, "2026-10-15")
    assert aging["as_of"] == "2026-10-15"
    assert aging["buckets"] == {
        "current": 10000,
        "1_30": 0,
        "31_60": 25050,
        "61_90": 0,
        "over_90": 8010,
    }
    assert aging["total_cents"] == 43060
    by_id = {item["item_id"]: item for item in aging["items"]}
    assert by_id[env.a1["id"]]["bucket"] == "current"
    assert by_id[env.a1["id"]]["remaining_cents"] == 10000
    assert by_id[env.a1["id"]]["customer_name"] == "合成客户甲"
    assert by_id[env.a1["id"]]["customer_external_id"] == "CUST-A"
    assert by_id[env.a2["id"]]["bucket"] == "31_60"
    assert by_id[env.a2["id"]]["age_days"] == 44
    assert by_id[env.b1["id"]]["bucket"] == "over_90"

    only_a = env.arrears.aging(env.creator, book_id, "2026-10-15", customer="CUST-A")
    assert {item["item_id"] for item in only_a["items"]} == {
        env.a1["id"],
        env.a2["id"],
    }
    assert only_a["total_cents"] == 35050
    assert only_a["buckets"]["current"] == 10000
    assert only_a["buckets"]["31_60"] == 25050
    only_a_name = env.arrears.aging(env.creator, book_id, "2026-10-15", customer="合成客户甲")
    assert only_a_name["total_cents"] == 35050
    over = env.arrears.aging(
        env.creator, book_id, "2026-10-15", customer="合成客户乙", bucket="over_90"
    )
    assert [item["item_id"] for item in over["items"]] == [env.b1["id"]]
    assert over["buckets"]["over_90"] == 8010
    with pytest.raises(AccountingError) as invalid:
        env.arrears.aging(env.creator, book_id, "2026-10-15", bucket="bogus")
    assert invalid.value.status == 422

    sources = env.arrears.sources(env.creator, book_id, "2026-10-15")
    assert sources["fee_receivables"] == []
    assert sources["fee_total_cents"] == 0
    customers = {
        item["customer_external_id"]: item for item in sources["customers"]
    }
    assert customers["CUST-A"]["customer_name"] == "合成客户甲"
    assert customers["CUST-A"]["subledger_total_cents"] == 35050
    assert customers["CUST-A"]["buckets"]["current"] == 10000
    assert customers["CUST-A"]["buckets"]["31_60"] == 25050
    assert customers["CUST-B"]["subledger_total_cents"] == 8010
    filtered = env.arrears.sources(env.creator, book_id, "2026-10-15", customer="CUST-B")
    assert [item["customer_external_id"] for item in filtered["customers"]] == ["CUST-B"]


def test_b1_create_update_and_collection_records(env):
    book_id = env.book["id"]
    created = _create_arrears(
        env,
        collection_records=[
            CollectionRecord(
                record_date="2026-10-12",
                channel="phone",
                contact="甲财务",
                note="首次电话催收",
                promise_date="2026-10-30",
                promise_amount="350.50",
            )
        ],
    )
    assert created["document_type"] == "arrears_settlement"
    assert created["status"] == "draft"
    assert created["summary"] == "欠费结算 合成客户甲 2026-10-15"
    assert created["counterparty"] == "合成客户甲"
    assert created["document_date"] == "2026-10-15"
    assert created["period"] == "2026-10"
    assert created["document_no"]
    assert created["total_amount_cents"] == 35050
    assert created["total_amount"] == "350.50"
    assert [
        (line["account_code"], line["direction"], line["amount"])
        for line in created["lines"]
    ] == [
        ("1122", "debit", "100.00"),
        ("1122", "debit", "250.50"),
        ("6001", "credit", "350.50"),
    ]
    profile = created["arrears"]
    assert profile["document_id"] == created["id"]
    assert profile["as_of_date"] == "2026-10-15"
    assert profile["customer_external_id"] == "CUST-A"
    assert profile["customer_name"] == "合成客户甲"
    assert profile["contract_ref"] == "HT-2026-001"
    assert profile["source_kind"] == "subledger"
    assert profile["bucket_current_cents"] == 10000
    assert profile["bucket_31_60_cents"] == 25050
    assert profile["total_outstanding_cents"] == 35050
    assert profile["subledger_item_ids"] == [env.a1["id"], env.a2["id"]]
    assert profile["fee_receivable_ids"] == []
    assert profile["aging_snapshot"]["as_of_date"] == "2026-10-15"
    assert profile["aging_snapshot"]["total_outstanding_cents"] == 35050
    assert [item["item_id"] for item in profile["aging_snapshot"]["subledger_items"]] == [
        env.a1["id"],
        env.a2["id"],
    ]
    assert len(profile["collection_records"]) == 1
    assert profile["collection_records"][0]["channel"] == "phone"
    assert profile["collection_records"][0]["promise_amount"] == "350.50"
    assert [event["action"] for event in created["ledger_events"]] == ["created"]
    assert created["ledger_events"][0]["actor_id"] == env.creator.user_id

    updated = env.arrears.update(
        env.creator,
        book_id,
        created["id"],
        ArrearsUpdate(
            expected_version=created["version"],
            summary="更新后的欠费结算说明",
            collection_records=[
                CollectionRecord(
                    record_date="2026-10-13",
                    channel="letter",
                    contact="甲财务",
                    note="寄送催款函",
                )
            ],
        ),
    )
    assert updated["summary"] == "更新后的欠费结算说明"
    assert updated["version"] == created["version"] + 1
    assert updated["arrears"]["collection_records"][0]["channel"] == "letter"
    assert [event["action"] for event in updated["ledger_events"]] == [
        "created",
        "updated",
        "collections_updated",
    ] or [event["action"] for event in updated["ledger_events"]][-1] == "collections_updated"

    added = env.arrears.add_collection(
        env.creator,
        book_id,
        created["id"],
        CollectionRecord(
            record_date="2026-10-14",
            channel="visit",
            contact="甲财务",
            note="上门沟通回款计划",
        ),
    )
    assert len(added["arrears"]["collection_records"]) == 2
    assert added["arrears"]["collection_records"][1]["channel"] == "visit"
    assert added["version"] == updated["version"]
    assert added["ledger_events"][-1]["action"] == "collection_added"
    assert added["ledger_events"][-1]["actor_id"] == env.creator.user_id
    detail = env.arrears.detail(env.creator, book_id, created["id"])
    assert detail["arrears"]["collection_records"] == added["arrears"]["collection_records"]
    # 账龄快照在创建时固化，后续子账变动不会篡改既有单据。
    assert detail["arrears"]["bucket_current_cents"] == 10000

    # 非草稿状态禁止修改与追加催收记录
    submitted = env.documents.submit(
        env.creator,
        book_id,
        created["id"],
        DocumentSubmit(expected_version=added["version"]),
    )
    with pytest.raises(AccountingError) as update_locked:
        env.arrears.update(
            env.creator,
            book_id,
            created["id"],
            ArrearsUpdate(expected_version=submitted["version"], summary="不应成功"),
        )
    assert update_locked.value.status == 409
    with pytest.raises(AccountingError) as collection_locked:
        env.arrears.add_collection(
            env.creator,
            book_id,
            created["id"],
            CollectionRecord(record_date="2026-10-16", channel="message", note="不应成功"),
        )
    assert collection_locked.value.status == 409


def test_b1_document_chain_voucher_reversal_and_list_filters(env):
    book_id = env.book["id"]
    created = _create_arrears(env)
    submitted = env.documents.submit(
        env.creator,
        book_id,
        created["id"],
        DocumentSubmit(expected_version=created["version"]),
    )
    assert submitted["status"] == "submitted"
    with pytest.raises(AccountingError) as self_approve:
        env.documents.approve(
            env.creator,
            book_id,
            created["id"],
            DocumentApprove(expected_version=submitted["version"], note="自审应被拒绝"),
        )
    assert self_approve.value.status == 403
    approved = env.documents.approve(
        env.reviewer,
        book_id,
        created["id"],
        DocumentApprove(expected_version=submitted["version"], note="独立核对账龄与金额"),
    )
    assert approved["status"] == "approved"
    posted = _post_voucher(env, approved)
    generation = posted["vouchers"]["generation"]
    assert generation["status"] == "posted"
    assert generation["voucher"]["voucher_no_label"].startswith("记字")
    assert generation["voucher"]["amount"] == "350.50"
    assert posted["status"] == "approved"

    requested = env.documents.request_reversal(
        env.creator,
        book_id,
        created["id"],
        DocumentReversalRequest(expected_version=posted["version"], reason="虚构业务退回"),
    )
    assert requested["vouchers"]["reversal"]["status"] == "pending"
    assert requested["status"] == "approved"
    reversed_document = env.documents.review_reversal(
        env.reviewer,
        book_id,
        created["id"],
        DocumentVoucherReview(expected_version=posted["version"], reason="红冲复核无误"),
    )
    assert reversed_document["status"] == "reversed"
    assert reversed_document["vouchers"]["reversal"]["status"] == "posted"
    assert reversed_document["vouchers"]["reversal"]["voucher"]["voucher_no_label"].startswith(
        "记字"
    )
    assert reversed_document["vouchers"]["reversal"]["voucher"]["amount"] == "350.50"

    listed = env.arrears.list_documents(env.creator, book_id, customer="合成客户甲")
    assert listed["total"] == 1
    item = listed["items"][0]
    assert item["document_id"] == created["id"]
    assert item["document_type_label"] == "欠费结算单"
    assert item["document_no"] == created["document_no"]
    assert item["total_amount_cents"] == 35050
    assert item["total_outstanding_cents"] == 35050
    assert item["total_outstanding"] == "350.50"
    assert item["customer_name"] == "合成客户甲"
    assert item["customer_external_id"] == "CUST-A"
    assert item["contract_ref"] == "HT-2026-001"
    assert item["as_of_date"] == "2026-10-15"
    assert item["buckets"] == {
        "current": 10000,
        "1_30": 0,
        "31_60": 25050,
        "61_90": 0,
        "over_90": 0,
    }
    assert item["collection_count"] == 0
    assert item["status"] == "reversed"
    assert item["version"] == reversed_document["version"]

    def total(**filters):
        return env.arrears.list_documents(env.creator, book_id, **filters)["total"]

    assert total(customer="CUST-A") == 1
    assert total(customer="CUST-B") == 0
    assert total(contract_ref="HT-2026") == 1
    assert total(contract_ref="HT-2025") == 0
    assert total(aging_bucket="current") == 1
    assert total(aging_bucket="over_90") == 0
    assert total(status="draft") == 0
    assert total(status="reversed") == 1
    assert total(period="2026-10") == 1
    assert total(period="2026-09") == 0
    with pytest.raises(AccountingError) as invalid_bucket:
        env.arrears.list_documents(env.creator, book_id, aging_bucket="bogus")
    assert invalid_bucket.value.status == 422

    # 账套隔离：未获授权的用户不可见、不可操作
    with pytest.raises(AccountingError) as hidden:
        env.arrears.list_documents(env.outsider, book_id)
    assert hidden.value.status in (403, 404)
    with pytest.raises(AccountingError) as hidden_detail:
        env.arrears.detail(env.outsider, book_id, created["id"])
    assert hidden_detail.value.status in (403, 404)
    assert env.arrears.list_documents(env.observer, book_id)["total"] == 1


def test_b1_validation_and_permission_guards(env):
    book_id = env.book["id"]
    with pytest.raises(AccountingError) as empty:
        env.arrears.create(
            env.creator,
            book_id,
            _arrears_payload(subledger_item_ids=[]),
        )
    assert empty.value.status == 422
    assert "至少选择" in empty.value.detail
    with pytest.raises(AccountingError) as missing_fee:
        env.arrears.create(
            env.creator,
            book_id,
            _arrears_payload(
                subledger_item_ids=[], fee_receivable_ids=["missing-fee"]
            ),
        )
    assert missing_fee.value.status == 422
    assert "费用应收 missing-fee 不存在或未复核" in missing_fee.value.detail
    with pytest.raises(AccountingError) as wrong_customer:
        env.arrears.create(
            env.creator,
            book_id,
            _arrears_payload(
                customer_external_id="CUST-A",
                customer_name="合成客户甲",
                subledger_item_ids=[env.b1["id"]],
            ),
        )
    assert wrong_customer.value.status == 422
    assert "不属于该客户" in wrong_customer.value.detail
    with pytest.raises(AccountingError) as wrong_period:
        env.arrears.create(
            env.creator,
            book_id,
            _arrears_payload(
                subledger_item_ids=[env.a1["id"]],
                document_date="2026-09-30",
            ),
        )
    assert wrong_period.value.status == 422
    assert "同一会计期间" in wrong_period.value.detail
    with pytest.raises(ValidationError):
        _arrears_payload(subledger_item_ids=[env.a1["id"], env.a1["id"]])

    with pytest.raises(AccountingError) as observer_denied:
        env.arrears.create(
            env.observer, book_id, _arrears_payload(subledger_item_ids=[env.a1["id"]])
        )
    assert observer_denied.value.status == 403
    with pytest.raises(AccountingError) as outsider_denied:
        env.arrears.create(
            env.outsider, book_id, _arrears_payload(subledger_item_ids=[env.a1["id"]])
        )
    assert outsider_denied.value.status in (403, 404)


# --------------------------------------------------------------- B2 付款台账
def _row(**changes):
    data = dict(
        source_ref="OA-PAY-20261008-001",
        supplier_name="合成供应商甲",
        supplier_code="SUP-A",
        payee_account="6222000011112222",
        amount="120.00",
        payment_date="2026-10-08",
        invoice_status="verified",
        invoice_no="INV-0001",
        invoice_amount="120.00",
        budget_code="BUD-01",
        budget_amount="120.00",
        account_code="6602",
        counter_account_code="1002",
        source_url="https://oa.example.test/events/OA-PAY-20261008-001",
    )
    data.update(changes)
    return PaymentLedgerRow(**data)


def test_b2_import_duplicates_exceptions_and_check(env):
    book_id = env.book["id"]
    ledger = env.payment_ledger
    rows = [
        _row(),
        _row(
            source_ref="OA-PAY-20261008-002",
            supplier_name="合成供应商乙",
            supplier_code="SUP-B",
            amount="80.00",
            payment_date="2026-10-09",
            invoice_status="none",
            invoice_no="",
            invoice_amount="0.00",
            budget_code="",
            budget_amount="0.00",
            account_code="",
            counter_account_code="",
            source_url="https://oa.example.test/events/OA-PAY-20261008-002",
        ),
        _row(
            source_ref="OA-PAY-20261008-003",
            supplier_name="合成供应商丙",
            amount="50.00",
            payment_date="2026-10-09",
            invoice_no="INV-0003",
            invoice_amount="40.00",
            source_url="https://oa.example.test/events/OA-PAY-20261008-003",
        ),
        _row(
            source_ref="",
            supplier_name="合成供应商丁",
            amount="30.00",
            payment_date="2026-10-09",
            invoice_status="none",
            invoice_no="",
            invoice_amount="0.00",
        ),
        _row(),
        _row(
            source_ref="",
            oa_snapshot_id="missing-snapshot",
            supplier_name="合成供应商戊",
            amount="10.00",
            payment_date="2026-10-09",
            invoice_status="none",
            invoice_no="",
            invoice_amount="0.00",
        ),
    ]
    imported = ledger.import_rows(
        env.creator,
        book_id,
        PaymentLedgerImport(source_type="oa_paid_list", rows=rows),
    )
    assert imported["source_type"] == "oa_paid_list"
    assert imported["imported"] == 1
    assert imported["exception"] == 5
    assert imported["duplicates"] == 1
    assert imported["total_cents"] == 41000
    assert len(imported["items"]) == 6
    items = imported["items"]
    first = items[0]
    assert first["status"] == "imported"
    assert first["exception_reason"] == ""
    assert first["duplicate_of"] is None
    assert first["source_ref"] == "OA-PAY-20261008-001"
    assert first["amount"] == "120.00"
    assert first["period"] == "2026-10"
    assert first["invoice_status"] == "verified"
    assert first["invoice_amount"] == "120.00"
    assert first["budget_amount"] == "120.00"
    assert first["oa_link"] == {
        "snapshot_id": None,
        "oa_event_id": "",
        "source_url": "https://oa.example.test/events/OA-PAY-20261008-001",
    }

    assert items[1]["status"] == "exception"
    assert items[1]["exception_reason"] == "缺少核算科目映射"
    assert items[1]["supplier_name"] == "合成供应商乙"
    assert items[2]["status"] == "exception"
    assert items[2]["exception_reason"] == "已核验发票金额与付款金额不一致"
    assert items[3]["status"] == "exception"
    assert items[3]["exception_reason"] == "缺少 OA 来源引用（事件号或快照）"
    assert items[3]["source_ref"] == "oa_paid_list:row-4"
    assert items[4]["status"] == "exception"
    assert items[4]["exception_reason"] == "疑似重复：与本次导入第 1 行相同"
    assert items[4]["duplicate_of"] is None
    assert items[5]["status"] == "exception"
    assert items[5]["oa_snapshot_id"] is None
    assert items[5]["exception_reason"] == (
        "OA 快照不存在或不属于当前账套；缺少 OA 来源引用（事件号或快照）"
    )

    detail = ledger.detail(env.creator, book_id, first["id"])
    assert [event["action"] for event in detail["events"]] == ["imported"]
    assert detail["events"][0]["actor_id"] == env.creator.user_id
    assert detail["events"][0]["details"]["status"] == "imported"

    checked = ledger.check_duplicates(
        env.creator,
        book_id,
        PaymentLedgerCheck(
            source_type="oa_paid_list",
            rows=[
                _row(),
                _row(
                    source_ref="OA-PAY-NEW-1",
                    supplier_name="合成供应商己",
                    amount="60.00",
                    payment_date="2026-10-10",
                    invoice_no="INV-0006",
                    invoice_amount="60.00",
                ),
                _row(
                    source_ref="OA-PAY-NEW-1",
                    supplier_name="合成供应商己",
                    amount="60.00",
                    payment_date="2026-10-10",
                    invoice_no="INV-0006",
                    invoice_amount="60.00",
                ),
            ],
        ),
    )
    checked_items = checked["items"]
    assert checked_items[0]["duplicate"] is True
    assert checked_items[0]["duplicate_of"] == first["id"]
    assert checked_items[0]["duplicate_in_batch"] is False
    assert checked_items[1]["duplicate"] is False
    assert checked_items[1]["duplicate_of"] is None
    assert checked_items[1]["duplicate_in_batch"] is False
    assert checked_items[1]["reasons"] == []
    assert checked_items[2]["duplicate"] is True
    assert checked_items[2]["duplicate_of"] is None
    assert checked_items[2]["duplicate_in_batch"] is True
    assert "与本次导入第 2 行相同" in checked_items[2]["reasons"][0]

    second = ledger.import_rows(
        env.creator, book_id, PaymentLedgerImport(source_type="oa_paid_list", rows=[_row()])
    )
    assert second["imported"] == 0
    assert second["exception"] == 1
    assert second["duplicates"] == 1
    assert second["items"][0]["duplicate_of"] == first["id"]
    assert second["items"][0]["exception_reason"] == (
        f"疑似重复，已关联台账记录 {first['id']}"
    )


def test_b2_update_mapping_invoice_and_list_filters(env):
    book_id = env.book["id"]
    ledger = env.payment_ledger
    imported = ledger.import_rows(
        env.creator,
        book_id,
        PaymentLedgerImport(
            source_type="oa_paid_list",
            rows=[
                _row(),
                _row(
                    source_ref="OA-PAY-20261009-002",
                    supplier_name="合成供应商乙",
                    supplier_code="",
                    payee_account="",
                    amount="80.00",
                    payment_date="2026-10-09",
                    invoice_status="none",
                    invoice_no="",
                    invoice_amount="0.00",
                    budget_code="",
                    budget_amount="0.00",
                    account_code="",
                    counter_account_code="",
                    source_url="https://oa.example.test/events/OA-PAY-20261009-002",
                ),
            ],
        ),
    )
    valid_entry = imported["items"][0]
    missing_entry = imported["items"][1]
    assert imported["imported"] == 1
    assert imported["exception"] == 1

    exceptions = ledger.list(env.creator, book_id, exception_only=True)
    assert exceptions["total"] == 1
    assert exceptions["items"][0]["id"] == missing_entry["id"]

    fixed = ledger.update(
        env.creator,
        book_id,
        missing_entry["id"],
        PaymentLedgerUpdate(
            expected_version=1,
            supplier_code="SUP-B",
            payee_account="6222000022223333",
            account_code="6602",
            counter_account_code="1002",
            budget_code="BUD-02",
            budget_amount="80.00",
            invoice_status="pending",
        ),
    )
    assert fixed["entry"]["status"] == "imported"
    assert fixed["entry"]["exception_reason"] == ""
    assert fixed["entry"]["version"] == 2
    assert fixed["entry"]["supplier_code"] == "SUP-B"
    assert fixed["entry"]["payee_account"] == "6222000022223333"
    assert fixed["entry"]["budget_amount"] == "80.00"
    assert fixed["entry"]["account_code"] == "6602"
    assert fixed["events"][-1]["action"] == "updated"
    assert fixed["events"][-1]["details"]["status"] == "imported"

    with pytest.raises(AccountingError) as stale:
        ledger.update(
            env.creator,
            book_id,
            missing_entry["id"],
            PaymentLedgerUpdate(expected_version=1, invoice_no="STALE"),
        )
    assert stale.value.status == 409
    assert "已被更新" in stale.value.detail

    mismatched = ledger.update(
        env.creator,
        book_id,
        missing_entry["id"],
        PaymentLedgerUpdate(
            expected_version=2,
            invoice_status="verified",
            invoice_no="INV-0002",
            invoice_amount="70.00",
        ),
    )
    assert mismatched["entry"]["status"] == "exception"
    assert mismatched["entry"]["exception_reason"] == "已核验发票金额与付款金额不一致"
    assert mismatched["entry"]["version"] == 3

    resolved = ledger.update(
        env.creator,
        book_id,
        missing_entry["id"],
        PaymentLedgerUpdate(expected_version=3, invoice_amount="80.00"),
    )
    assert resolved["entry"]["status"] == "imported"
    assert resolved["entry"]["exception_reason"] == ""
    assert resolved["entry"]["version"] == 4
    assert resolved["entry"]["invoice_amount"] == "80.00"

    with pytest.raises(ValidationError):
        PaymentLedgerUpdate(expected_version=4)
    with pytest.raises(ValidationError):
        PaymentLedgerUpdate(expected_version=4, account_code=None)

    assert ledger.list(env.creator, book_id, period="2026-10")["total"] == 2
    assert ledger.list(env.creator, book_id, period="2026-09")["total"] == 0
    by_supplier = ledger.list(env.creator, book_id, supplier="合成供应商乙")
    assert by_supplier["total"] == 1
    assert by_supplier["items"][0]["id"] == missing_entry["id"]
    assert ledger.list(env.creator, book_id, supplier="SUP-B")["total"] == 1
    assert ledger.list(env.creator, book_id, status="imported")["total"] == 2
    assert ledger.list(env.creator, book_id, status="exception")["total"] == 0
    assert ledger.list(env.creator, book_id, invoice_status="verified")["total"] == 2
    assert ledger.list(env.creator, book_id, source_type="oa_paid_list")["total"] == 2
    assert ledger.list(env.creator, book_id, source_type="manual")["total"] == 0
    assert ledger.list(env.creator, book_id, exception_only=True)["total"] == 0

    firm_list = ledger.list_firm(
        env.manager,
        company_id=env.company["id"],
        period="2026-10",
        supplier="合成供应商乙",
    )
    assert firm_list["total"] == 1
    assert firm_list["items"][0]["company_name"] == "B1–B3 虚构企业"
    assert firm_list["items"][0]["id"] == missing_entry["id"]
    assert ledger.list_firm(env.manager, company_id=env.company["id"])["total"] == 2

    with pytest.raises(AccountingError) as observer_denied:
        ledger.update(
            env.observer,
            book_id,
            valid_entry["id"],
            PaymentLedgerUpdate(expected_version=1, invoice_no="NOPE"),
        )
    assert observer_denied.value.status == 403
    with pytest.raises(AccountingError) as hidden:
        ledger.detail(env.outsider, book_id, valid_entry["id"])
    assert hidden.value.status in (403, 404)
    with pytest.raises(AccountingError) as hidden_list:
        ledger.list(env.outsider, book_id)
    assert hidden_list.value.status in (403, 404)


def test_b2_oa_snapshot_document_approval_and_payment_order(env):
    book_id = env.book["id"]
    ledger = env.payment_ledger
    snapshot = env.oa_snapshots.register(
        env.manager,
        book_id,
        OASnapshotWrite(
            oa_event_id="OA-EVENT-20261010-777",
            oa_version=1,
            period="2026-10",
            title="十月合成付款审批",
            approved_by="合成审批人",
            approved_at="2026-10-10T09:30:00+08:00",
            lines=[OALine(account_code="6602", amount_cents=20000, description="合成咨询服务费")],
        ),
    )
    imported = ledger.import_rows(
        env.creator,
        book_id,
        PaymentLedgerImport(
            source_type="oa_paid_list",
            source_url="https://oa.example.test/pay/1",
            rows=[
                _row(
                    source_ref="",
                    oa_snapshot_id=snapshot["id"],
                    supplier_name="合成供应商丁",
                    supplier_code="SUP-D",
                    payee_account="6222000033334444",
                    amount="200.00",
                    payment_date="2026-10-10",
                    invoice_status="none",
                    invoice_no="",
                    invoice_amount="0.00",
                    source_url="",
                )
            ],
        ),
    )
    entry = imported["items"][0]
    assert imported["imported"] == 1
    assert entry["status"] == "imported"
    assert entry["exception_reason"] == ""
    assert entry["source_ref"] == "OA-EVENT-20261010-777"
    assert entry["oa_event_id"] == "OA-EVENT-20261010-777"
    assert entry["oa_snapshot_id"] == snapshot["id"]
    assert entry["period"] == "2026-10"
    assert entry["oa_link"] == {
        "snapshot_id": snapshot["id"],
        "oa_event_id": "OA-EVENT-20261010-777",
        "source_url": "https://oa.example.test/pay/1",
    }

    created = ledger.create_document(
        env.creator,
        book_id,
        entry["id"],
        PaymentLedgerDocumentRequest(expected_version=1),
    )
    document = created["document"]
    assert document["document_type"] == "payment_ledger"
    assert document["status"] == "draft"
    assert document["document_date"] == "2026-10-10"
    assert document["period"] == "2026-10"
    assert document["summary"] == "付款 合成供应商丁"
    assert document["counterparty"] == "合成供应商丁"
    assert document["total_amount_cents"] == 20000
    assert document["total_amount"] == "200.00"
    assert [
        (line["account_code"], line["direction"], line["amount"])
        for line in document["lines"]
    ] == [("6602", "debit", "200.00"), ("1002", "credit", "200.00")]
    assert created["entry"]["status"] == "document_created"
    assert created["entry"]["document_id"] == document["id"]
    assert created["entry"]["version"] == 2
    assert created["entry"]["document"]["document_no"] == document["document_no"]
    after_document = ledger.detail(env.creator, book_id, entry["id"])
    assert after_document["events"][-1]["action"] == "document_created"

    with pytest.raises(AccountingError) as duplicate_document:
        ledger.create_document(
            env.creator,
            book_id,
            entry["id"],
            PaymentLedgerDocumentRequest(expected_version=2),
        )
    assert duplicate_document.value.status == 409
    assert "已生成单据" in duplicate_document.value.detail
    with pytest.raises(AccountingError) as frozen_mapping:
        ledger.update(
            env.creator,
            book_id,
            entry["id"],
            PaymentLedgerUpdate(expected_version=2, account_code="6001"),
        )
    assert frozen_mapping.value.status == 409
    assert "核算映射" in frozen_mapping.value.detail

    # OPT02 付款来源与资金授权：已付来源不得重新发起付款指令。
    with pytest.raises(AccountingError) as not_approved:
        ledger.create_payment_order(
            env.observer,
            book_id,
            entry["id"],
            PaymentLedgerPaymentOrderRequest(expected_version=2),
        )
    assert not_approved.value.status == 409
    assert "独立复核批准" in not_approved.value.detail

    submitted = env.documents.submit(
        env.creator,
        book_id,
        document["id"],
        DocumentSubmit(expected_version=document["version"]),
    )
    assert submitted["status"] == "submitted"
    with pytest.raises(AccountingError) as self_approve:
        env.documents.approve(
            env.creator,
            book_id,
            document["id"],
            DocumentApprove(expected_version=submitted["version"], note="自审应被拒绝"),
        )
    assert self_approve.value.status == 403
    approved = env.documents.approve(
        env.reviewer,
        book_id,
        document["id"],
        DocumentApprove(expected_version=submitted["version"], note="独立复核付款单据"),
    )
    assert approved["status"] == "approved"

    with pytest.raises(AccountingError) as paid_source:
        ledger.create_payment_order(
            env.observer,
            book_id,
            entry["id"],
            PaymentLedgerPaymentOrderRequest(expected_version=2),
        )
    assert paid_source.value.status == 409
    assert "已付款" in paid_source.value.detail
    with env.db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM payment_orders").fetchone()["n"] == 0
        source = conn.execute(
            "SELECT * FROM payment_sources WHERE id=?", (entry["funding_source_id"],)
        ).fetchone()
        assert source["source_status"] == "already_paid"
        assert source["settlement_status"] == "paid"

    # 未付审批应付来源：须取得已核准快照，经制单/复核后生成唯一付款指令。
    unpaid_snapshot = env.oa_snapshots.register(
        env.manager,
        book_id,
        OASnapshotWrite(
            oa_event_id="OA-EVENT-20261010-888",
            oa_version=1,
            period="2026-10",
            title="十月合成未付付款审批",
            approved_by="合成审批人",
            approved_at="2026-10-10T10:00:00+08:00",
            lines=[OALine(account_code="6602", amount_cents=30000, description="合成服务费")],
        ),
    )
    unpaid = ledger.import_rows(
        env.creator,
        book_id,
        PaymentLedgerImport(
            source_type="payment_request",
            rows=[
                _row(
                    source_ref="",
                    oa_snapshot_id=unpaid_snapshot["id"],
                    supplier_name="合成供应商丁",
                    supplier_code="SUP-D",
                    payee_account="6222000033334444",
                    amount="300.00",
                    payment_date="2026-10-10",
                    invoice_status="none",
                    invoice_no="",
                    invoice_amount="0.00",
                    budget_code="",
                    budget_amount="0.00",
                    source_url="",
                )
            ],
        ),
    )
    unpaid_entry = unpaid["items"][0]
    assert unpaid_entry["status"] == "imported"
    assert unpaid_entry["funding_source_id"]
    with env.db.transaction() as conn:
        ps = conn.execute(
            "SELECT * FROM payment_sources WHERE id=?", (unpaid_entry["funding_source_id"],)
        ).fetchone()
        assert ps["source_status"] == "payable"
        assert ps["settlement_status"] == "unpaid"
        assert ps["approval_status"] == "approved"
        assert ps["approved_period"] == "2026-10"
    unpaid_document = ledger.create_document(
        env.creator,
        book_id,
        unpaid_entry["id"],
        PaymentLedgerDocumentRequest(expected_version=1),
    )["document"]
    unpaid_submitted = env.documents.submit(
        env.creator,
        book_id,
        unpaid_document["id"],
        DocumentSubmit(expected_version=unpaid_document["version"]),
    )
    unpaid_approved = env.documents.approve(
        env.reviewer,
        book_id,
        unpaid_document["id"],
        DocumentApprove(expected_version=unpaid_submitted["version"], note="独立复核"),
    )
    assert unpaid_approved["status"] == "approved"
    ordered = ledger.create_payment_order(
        env.observer,
        book_id,
        unpaid_entry["id"],
        PaymentLedgerPaymentOrderRequest(expected_version=2),
    )
    order = ordered["payment_order"]
    assert order["id"].startswith("po-")
    assert order["status"] == "pending_approval"
    assert order["maker_user_id"] == env.observer.user_id
    assert order["funding_source_id"] == unpaid_entry["funding_source_id"]
    assert order["amount_cents"] == 30000
    assert order["payee"] == "合成供应商丁"
    assert order["payee_account"] == "6222000033334444"
    assert order["period"] == "2026-10"
    assert ordered["entry"]["status"] == "payment_created"
    assert ordered["entry"]["payment_order_id"] == order["id"]
    assert ordered["entry"]["version"] == 3
    assert ordered["entry"]["payment_order"]["id"] == order["id"]
    after_order = ledger.detail(env.creator, book_id, unpaid_entry["id"])
    assert after_order["events"][-1]["action"] == "payment_order_created"

    # 同一入口重放：按台账已绑定指令幂等恢复，不再创建第二笔。
    replayed = ledger.create_payment_order(
        env.observer,
        book_id,
        unpaid_entry["id"],
        PaymentLedgerPaymentOrderRequest(expected_version=3),
    )
    assert replayed["payment_order"]["id"] == order["id"]
    assert replayed.get("recovered") is True
    with env.db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM payment_orders").fetchone()["n"] == 1

    with pytest.raises(AccountingError) as cashier_cannot_approve:
        env.payments.approve(env.observer, order["id"])
    assert cashier_cannot_approve.value.status == 403
    approved_order = env.payments.approve(env.reviewer, order["id"])
    assert approved_order["status"] == "approved"
    assert approved_order["approver_user_id"] == env.reviewer.user_id
    assert approved_order["maker_user_id"] != approved_order["approver_user_id"]

    # 未授付款制单岗位的复核人不能制单；未授任何资金岗位的查看者同样被拒。
    with pytest.raises(AccountingError) as reviewer_cannot_make:
        ledger.create_payment_order(
            env.reviewer,
            book_id,
            unpaid_entry["id"],
            PaymentLedgerPaymentOrderRequest(expected_version=3),
        )
    assert reviewer_cannot_make.value.status == 403
    with pytest.raises(AccountingError) as no_pay_role:
        ledger.create_payment_order(
            env.readonly,
            book_id,
            unpaid_entry["id"],
            PaymentLedgerPaymentOrderRequest(expected_version=3),
        )
    assert no_pay_role.value.status == 403


# ------------------------------------------------------- B3 计提摊销字典台账
def _basis(**changes):
    data = dict(
        method="straight_line",
        total_amount="1000.00",
        period_count=3,
        effective_from="2026-10",
        effective_to="2026-12",
        debit_account_code="6602",
        credit_account_code="2202",
    )
    data.update(changes)
    return data


def _dictionary(**changes):
    data = dict(
        code="D-BASE",
        name="合成计提字典",
        category="lease",
        **_basis(),
    )
    data.update(changes)
    return AccrualDictionaryCreate(**data)


def _dictionary_version(**changes):
    data = dict(**_basis(), note="合成版本说明")
    data.update(changes)
    return AccrualDictionaryVersionCreate(**data)


def _template(**changes):
    data = dict(
        code="T-LEASE",
        name="租赁映射模板",
        source_kind="lease",
        debit_account_code="6602",
        credit_account_code="2202",
    )
    data.update(changes)
    return MappingTemplateCreate(**data)


def test_b3_schedule_and_basis_validation(env):
    accrual = env.accrual
    schedule = build_schedule(100000, 3, "2026-10")
    assert [row["amount_cents"] for row in schedule] == [33333, 33333, 33334]
    assert [row["period"] for row in schedule] == ["2026-10", "2026-11", "2026-12"]
    assert [row["seq"] for row in schedule] == [1, 2, 3]
    assert sum(row["amount_cents"] for row in schedule) == 100000
    short = build_schedule(100, 3, "2026-11")
    assert [row["amount_cents"] for row in short] == [33, 33, 34]
    assert [row["period"] for row in short] == ["2026-11", "2026-12", "2027-01"]

    with pytest.raises(ValidationError):
        _dictionary(code="D-BAD-1", period_count=4, effective_to="2026-12")
    with pytest.raises(ValidationError):
        _dictionary(code="D-BAD-2", total_amount="0.02", period_count=3)
    with pytest.raises(ValidationError):
        _dictionary(code="D-BAD-3", effective_from="2026-12", effective_to="2026-10")
    with pytest.raises(ValidationError):
        _dictionary(code="bad code!")
    with pytest.raises(ValidationError):
        _dictionary(code="D-BAD-4", method="double_declining")
    with pytest.raises(ValidationError):
        _dictionary(code="D-BAD-5", category="salary")
    with pytest.raises(ValidationError):
        _dictionary(code="D-BAD-6", effective_to="2026/12")
    with pytest.raises(ValidationError):
        AccrualDictionaryUpdate()
    with pytest.raises(ValidationError):
        MappingTemplateUpdate()
    with pytest.raises(ValidationError):
        _template(source_kind="salary")
    with pytest.raises(ValidationError):
        SourcePlanImport(source_kind="manual", source_id="x", dictionary_id="y")


def test_b3_dictionary_activation_versions_and_plan_generation(env):
    book_id = env.book["id"]
    accrual = env.accrual
    created = accrual.create_dictionary(
        env.creator, book_id, _dictionary(code="D-LEASE")
    )["dictionary"]
    dictionary_id = created["id"]
    assert created["status"] == "draft"
    assert created["category"] == "lease"
    assert created["category_label"]
    assert created["current_version"] == 1
    assert created["current_version_detail"]["total_amount"] == "1000.00"
    assert created["current_version_detail"]["period_count"] == 3
    assert created["versions"][0]["effective_from"] == "2026-10"
    assert created["versions"][0]["effective_to"] == "2026-12"

    with pytest.raises(AccountingError) as duplicate_code:
        accrual.create_dictionary(env.creator, book_id, _dictionary(code="D-LEASE"))
    assert duplicate_code.value.status == 409
    assert "已存在" in duplicate_code.value.detail

    with pytest.raises(AccountingError) as draft_generate:
        accrual.generate_plan(env.creator, book_id, dictionary_id, GeneratePlanRequest())
    assert draft_generate.value.status == 409
    assert "已启用" in draft_generate.value.detail

    activated = accrual.change_dictionary_status(
        env.creator, book_id, dictionary_id, "activate"
    )["dictionary"]
    assert activated["status"] == "active"
    with pytest.raises(AccountingError) as active_activate:
        accrual.change_dictionary_status(env.creator, book_id, dictionary_id, "activate")
    assert active_activate.value.status == 409

    generated = accrual.generate_plan(
        env.creator, book_id, dictionary_id, GeneratePlanRequest()
    )
    assert generated["created"] == 3
    assert generated["skipped"] == 0
    assert generated["total_cents"] == 100000
    assert [item["amount_cents"] for item in generated["items"]] == [33333, 33333, 33334]
    assert [item["amount"] for item in generated["items"]] == ["333.33", "333.33", "333.34"]
    assert [item["period"] for item in generated["items"]] == ["2026-10", "2026-11", "2026-12"]
    assert [item["seq"] for item in generated["items"]] == [1, 2, 3]
    assert all(item["status"] == "planned" for item in generated["items"])
    assert all(item["source_kind"] == "dictionary" for item in generated["items"])
    assert all(item["dictionary_version"] == 1 for item in generated["items"])

    regenerated = accrual.generate_plan(
        env.creator, book_id, dictionary_id, GeneratePlanRequest(version=1)
    )
    assert regenerated["created"] == 0
    assert regenerated["skipped"] == 3

    with pytest.raises(AccountingError) as bad_start:
        accrual.generate_plan(
            env.creator,
            book_id,
            dictionary_id,
            GeneratePlanRequest(start_period="2027-01"),
        )
    assert bad_start.value.status == 422
    assert "有效期" in bad_start.value.detail

    # 新版本：开始期间必须晚于上一版本结束期间，历史版本保持不变
    with pytest.raises(AccountingError) as floor:
        accrual.add_dictionary_version(
            env.creator,
            book_id,
            dictionary_id,
            _dictionary_version(effective_from="2026-12", effective_to="2027-02"),
        )
    assert floor.value.status == 422
    assert "晚于上一版本结束期间 2026-12" in floor.value.detail

    versioned = accrual.add_dictionary_version(
        env.creator,
        book_id,
        dictionary_id,
        _dictionary_version(
            total_amount="300.00",
            period_count=3,
            effective_from="2027-01",
            effective_to="2027-03",
            debit_account_code="6602",
            credit_account_code="1122",
            auxiliary={"dept": "二期"},
            note="二期新版本",
        ),
    )["dictionary"]
    assert versioned["current_version"] == 2
    assert len(versioned["versions"]) == 2
    first_version = versioned["versions"][0]
    assert first_version["total_amount"] == "1000.00"
    assert first_version["credit_account_code"] == "2202"
    assert first_version["note"] == ""
    second_version = versioned["versions"][1]
    assert second_version["note"] == "二期新版本"
    assert second_version["total_amount"] == "300.00"
    assert second_version["credit_account_code"] == "1122"
    assert second_version["auxiliary"] == {"dept": "二期"}

    new_plans = accrual.generate_plan(
        env.creator, book_id, dictionary_id, GeneratePlanRequest(version=2)
    )
    assert new_plans["created"] == 3
    assert new_plans["total_cents"] == 30000
    assert [item["amount"] for item in new_plans["items"]] == ["100.00", "100.00", "100.00"]
    assert [item["period"] for item in new_plans["items"]] == [
        "2027-01",
        "2027-02",
        "2027-03",
    ]
    assert all(item["dictionary_version"] == 2 for item in new_plans["items"])

    all_plans = accrual.list_plans(env.creator, book_id, dictionary_id=dictionary_id)
    assert all_plans["total"] == 6
    october = accrual.list_plans(
        env.creator, book_id, dictionary_id=dictionary_id, period="2026-10"
    )
    assert october["total"] == 1
    assert october["items"][0]["dictionary_version"] == 1
    assert october["items"][0]["amount_cents"] == 33333
    status_planned = accrual.list_plans(
        env.creator, book_id, dictionary_id=dictionary_id, status="planned"
    )
    assert status_planned["total"] == 6
    assert accrual.list_plans(
        env.creator, book_id, dictionary_id=dictionary_id, status="document_created"
    )["total"] == 0
    assert accrual.list_plans(
        env.creator, book_id, dictionary_id=dictionary_id, source_kind="dictionary"
    )["total"] == 6

    renamed = accrual.update_dictionary(
        env.creator, book_id, dictionary_id, AccrualDictionaryUpdate(name="更新后的字典名称")
    )
    assert renamed["dictionary"]["name"] == "更新后的字典名称"
    assert renamed["dictionary"]["versions"][0]["total_amount"] == "1000.00"
    with pytest.raises(AccountingError) as missing_dictionary:
        accrual.get_dictionary(env.creator, book_id, "acd-missing")
    assert missing_dictionary.value.status == 404

    retired = accrual.change_dictionary_status(
        env.creator, book_id, dictionary_id, "retire"
    )["dictionary"]
    assert retired["status"] == "retired"
    with pytest.raises(AccountingError) as add_after_retire:
        accrual.add_dictionary_version(
            env.creator,
            book_id,
            dictionary_id,
            _dictionary_version(
                effective_from="2027-04", effective_to="2027-06", total_amount="90.00"
            ),
        )
    assert add_after_retire.value.status == 409
    with pytest.raises(AccountingError) as generate_after_retire:
        accrual.generate_plan(env.creator, book_id, dictionary_id, GeneratePlanRequest())
    assert generate_after_retire.value.status == 409
    with pytest.raises(AccountingError) as retire_again:
        accrual.change_dictionary_status(env.creator, book_id, dictionary_id, "retire")
    assert retire_again.value.status == 409
    detail = accrual.get_dictionary(env.creator, book_id, dictionary_id)
    assert len(detail["plans"]) == 6
    assert [event["action"] for event in detail["events"]][0] == "created"
    assert "retired" in [event["action"] for event in detail["events"]] or "status_changed" in [
        event["action"] for event in detail["events"]
    ]

    # 权限：观察者只读，创建与计划生成均被拒绝
    with pytest.raises(AccountingError) as observer_create:
        accrual.create_dictionary(
            env.observer, book_id, _dictionary(code="D-OBSERVER")
        )
    assert observer_create.value.status == 403
    assert accrual.list_dictionaries(env.observer, book_id)["total"] == 1
    with pytest.raises(AccountingError) as observer_generate:
        accrual.generate_plan(env.observer, book_id, dictionary_id, GeneratePlanRequest())
    assert observer_generate.value.status == 403


def test_b3_mapping_templates_plan_documents_versions_and_vouchers(env):
    book_id = env.book["id"]
    accrual = env.accrual
    # 映射模板：基础版本与二期版本（科目辅助映射版本化）
    template = accrual.create_mapping_template(
        env.creator,
        book_id,
        _template(
            code="T-INS",
            name="保险映射模板",
            source_kind="insurance",
            debit_account_code="6602",
            credit_account_code="2202",
            auxiliary={"dept": "运营"},
            description="保险费用映射",
        ),
    )["template"]
    template_id = template["id"]
    assert template["status"] == "active"
    assert template["current_version"] == 1
    assert template["source_kind"] == "insurance"
    assert template["source_kind_label"]
    assert template["current_version_detail"]["debit_account_code"] == "6602"
    assert template["current_version_detail"]["credit_account_code"] == "2202"
    assert template["current_version_detail"]["auxiliary"] == {"dept": "运营"}
    with pytest.raises(AccountingError) as duplicate_template:
        accrual.create_mapping_template(
            env.creator, book_id, _template(code="T-INS", name="重复模板")
        )
    assert duplicate_template.value.status == 409
    with pytest.raises(AccountingError) as missing_template_version:
        accrual.add_mapping_template_version(
            env.reviewer, book_id, "tpl-missing", MappingTemplateVersionCreate(
                debit_account_code="6602", credit_account_code="2202"
            )
        )
    assert missing_template_version.value.status == 409 or missing_template_version.value.status == 404

    template_v2 = accrual.add_mapping_template_version(
        env.creator,
        book_id,
        template_id,
        MappingTemplateVersionCreate(
            debit_account_code="6602",
            credit_account_code="1122",
            auxiliary={"dept": "财务"},
            note="二期科目调整",
        ),
    )["template"]
    assert template_v2["current_version"] == 2
    assert len(template_v2["versions"]) == 2
    assert template_v2["versions"][0]["credit_account_code"] == "2202"
    assert template_v2["versions"][1]["credit_account_code"] == "1122"
    assert template_v2["versions"][1]["auxiliary"] == {"dept": "财务"}
    updated_template = accrual.update_mapping_template(
        env.creator, book_id, template_id, MappingTemplateUpdate(description="更新说明")
    )
    assert updated_template["template"]["description"] == "更新说明"
    assert accrual.list_mapping_templates(env.creator, book_id, source_kind="insurance")[
        "total"
    ] == 1
    assert accrual.list_mapping_templates(env.creator, book_id, source_kind="lease")[
        "total"
    ] == 0

    # 字典在创建时必须引用启用的映射模板
    with pytest.raises(AccountingError) as template_missing:
        accrual.create_dictionary(
            env.creator,
            book_id,
            _dictionary(
                code="D-NO-TEMPLATE",
                category="insurance",
                total_amount="500.00",
                period_count=1,
                effective_to="2026-10",
                mapping_template_code="T-MISSING",
            ),
        )
    assert template_missing.value.status == 422
    assert "映射模板不存在" in template_missing.value.detail

    # D1：直接科目字典，2026-10 生成单据并走通凭证与红冲
    d1 = accrual.create_dictionary(
        env.creator,
        book_id,
        _dictionary(
            code="D-LEASE",
            name="租赁计提字典",
            category="lease",
            auxiliary={"vehicle": "V1"},
        ),
    )["dictionary"]
    d1_id = d1["id"]
    accrual.change_dictionary_status(env.creator, book_id, d1_id, "activate")
    d1_plans = accrual.generate_plan(
        env.creator, book_id, d1_id, GeneratePlanRequest()
    )["items"]
    oct_plan = d1_plans[0]
    assert oct_plan["period"] == "2026-10"
    assert oct_plan["amount"] == "333.33"

    with pytest.raises(AccountingError) as wrong_date:
        accrual.create_document_from_plan(
            env.creator,
            book_id,
            oct_plan["id"],
            PlanDocumentRequest(document_date="2026-11-01"),
        )
    assert wrong_date.value.status == 422
    assert "计提计划期间" in wrong_date.value.detail

    plan_document = accrual.create_document_from_plan(
        env.creator,
        book_id,
        oct_plan["id"],
        PlanDocumentRequest(),
    )
    document = plan_document["document"]
    assert document["document_type"] == "accrual_amortization"
    assert document["status"] == "draft"
    assert document["document_date"] == "2026-10-31"
    assert document["period"] == "2026-10"
    assert document["summary"] == "计提摊销 租赁计提字典 2026-10"
    assert document["total_amount_cents"] == 33333
    assert document["total_amount"] == "333.33"
    assert [
        (line["account_code"], line["direction"], line["amount"])
        for line in document["lines"]
    ] == [("6602", "debit", "333.33"), ("2202", "credit", "333.33")]
    line_payload = document["lines"][0]["payload"]
    assert line_payload["source"] == "accrual_plan"
    assert line_payload["plan_id"] == oct_plan["id"]
    assert line_payload["dictionary_version"] == 1
    assert line_payload["auxiliary"] == {"vehicle": "V1"}
    assert line_payload["mapping_template_code"] == ""
    assert line_payload["mapping_template_version"] is None
    assert plan_document["plan"]["status"] == "document_created"
    assert plan_document["plan"]["document_id"] == document["id"]
    assert plan_document["events"][-1]["action"] == "document_created"
    assert plan_document["plan"]["document"]["document_no"] == document["document_no"]

    with pytest.raises(AccountingError) as duplicate_plan_document:
        accrual.create_document_from_plan(
            env.creator, book_id, oct_plan["id"], PlanDocumentRequest()
        )
    assert duplicate_plan_document.value.status == 409
    assert "不可重复生成" in duplicate_plan_document.value.detail
    with pytest.raises(AccountingError) as missing_plan:
        accrual.create_document_from_plan(
            env.creator, book_id, "acp-missing", PlanDocumentRequest()
        )
    assert missing_plan.value.status == 404

    # 计提单据复用既有单据链：提交、独立复核、生成凭证、复核入账、红冲
    submitted = env.documents.submit(
        env.creator,
        book_id,
        document["id"],
        DocumentSubmit(expected_version=document["version"]),
    )
    with pytest.raises(AccountingError) as self_approve:
        env.documents.approve(
            env.creator,
            book_id,
            document["id"],
            DocumentApprove(expected_version=submitted["version"], note="自审应被拒绝"),
        )
    assert self_approve.value.status == 403
    approved = env.documents.approve(
        env.reviewer,
        book_id,
        document["id"],
        DocumentApprove(expected_version=submitted["version"], note="核对计提依据"),
    )
    assert approved["status"] == "approved"
    posted = _post_voucher(env, approved)
    assert posted["vouchers"]["generation"]["status"] == "posted"
    assert posted["vouchers"]["generation"]["voucher"]["amount"] == "333.33"
    requested = env.documents.request_reversal(
        env.creator,
        book_id,
        document["id"],
        DocumentReversalRequest(expected_version=posted["version"], reason="虚构冲回计提"),
    )
    assert requested["vouchers"]["reversal"]["status"] == "pending"
    reversed_document = env.documents.review_reversal(
        env.reviewer,
        book_id,
        document["id"],
        DocumentVoucherReview(expected_version=posted["version"], reason="红冲复核"),
    )
    assert reversed_document["status"] == "reversed"
    assert reversed_document["vouchers"]["reversal"]["voucher"]["amount"] == "333.33"
    refreshed = accrual.get_plan(env.creator, book_id, oct_plan["id"])
    assert refreshed["plan"]["status"] == "document_created"

    # D2：使用映射模板 1 版生成单据（覆盖科目并合并辅助核算）
    d2 = accrual.create_dictionary(
        env.creator,
        book_id,
        _dictionary(
            code="D-INSURANCE",
            name="保险计提字典",
            category="insurance",
            method="prepaid",
            total_amount="500.00",
            period_count=1,
            effective_to="2026-10",
            credit_account_code="2202",
            mapping_template_code="T-INS",
            auxiliary={"vehicle": "V2"},
        ),
    )["dictionary"]
    d2_id = d2["id"]
    accrual.change_dictionary_status(env.creator, book_id, d2_id, "activate")
    d2_plan = accrual.generate_plan(
        env.creator, book_id, d2_id, GeneratePlanRequest()
    )["items"][0]
    assert d2_plan["amount"] == "500.00"
    d2_document = accrual.create_document_from_plan(
        env.creator,
        book_id,
        d2_plan["id"],
        PlanDocumentRequest(mapping_template_version=1),
    )["document"]
    assert [
        (line["account_code"], line["direction"], line["amount"])
        for line in d2_document["lines"]
    ] == [("6602", "debit", "500.00"), ("2202", "credit", "500.00")]
    assert d2_document["lines"][0]["payload"]["auxiliary"] == {
        "vehicle": "V2",
        "dept": "运营",
    }
    assert d2_document["lines"][0]["payload"]["mapping_template_version"] == 1
    assert d2_document["lines"][0]["payload"]["mapping_template_code"] == "T-INS"

    # D3：同一模板 2 版生成单据（贷方科目与辅助核算随版本变化）
    d3 = accrual.create_dictionary(
        env.creator,
        book_id,
        _dictionary(
            code="D-REPAIR",
            name="维修计提字典",
            category="repair",
            total_amount="300.00",
            period_count=1,
            effective_to="2026-10",
            credit_account_code="2202",
            mapping_template_code="T-INS",
            auxiliary={"vehicle": "V3"},
        ),
    )["dictionary"]
    d3_id = d3["id"]
    accrual.change_dictionary_status(env.creator, book_id, d3_id, "activate")
    d3_plan = accrual.generate_plan(
        env.creator, book_id, d3_id, GeneratePlanRequest()
    )["items"][0]
    d3_document = accrual.create_document_from_plan(
        env.creator,
        book_id,
        d3_plan["id"],
        PlanDocumentRequest(mapping_template_version=2, summary="维修计提 2026-10"),
    )["document"]
    assert d3_document["summary"] == "维修计提 2026-10"
    assert [
        (line["account_code"], line["direction"], line["amount"])
        for line in d3_document["lines"]
    ] == [("6602", "debit", "300.00"), ("1122", "credit", "300.00")]
    assert d3_document["lines"][0]["payload"]["auxiliary"] == {
        "vehicle": "V3",
        "dept": "财务",
    }
    assert d3_document["lines"][0]["payload"]["mapping_template_version"] == 2

    # D4：模板版本不存在 → 422；模板停用后已计划单据不能生成
    d4 = accrual.create_dictionary(
        env.creator,
        book_id,
        _dictionary(
            code="D-CHARGING",
            name="充电计提字典",
            category="charging",
            total_amount="200.00",
            period_count=1,
            effective_to="2026-10",
            mapping_template_code="T-INS",
        ),
    )["dictionary"]
    d4_id = d4["id"]
    accrual.change_dictionary_status(env.creator, book_id, d4_id, "activate")
    d4_plan = accrual.generate_plan(
        env.creator, book_id, d4_id, GeneratePlanRequest()
    )["items"][0]
    with pytest.raises(AccountingError) as bad_template_version:
        accrual.create_document_from_plan(
            env.creator,
            book_id,
            d4_plan["id"],
            PlanDocumentRequest(mapping_template_version=99),
        )
    assert bad_template_version.value.status == 422
    assert "映射模板版本不存在" in bad_template_version.value.detail
    retired_template = accrual.retire_mapping_template(
        env.creator, book_id, template_id
    )["template"]
    assert retired_template["status"] == "retired"
    with pytest.raises(AccountingError) as retired_template_error:
        accrual.create_document_from_plan(
            env.creator, book_id, d4_plan["id"], PlanDocumentRequest()
        )
    assert retired_template_error.value.status == 409
    assert "映射模板不存在或已停用" in retired_template_error.value.detail
    with pytest.raises(AccountingError) as add_version_retired:
        accrual.add_mapping_template_version(
            env.creator,
            book_id,
            template_id,
            MappingTemplateVersionCreate(
                debit_account_code="6602", credit_account_code="2202"
            ),
        )
    assert add_version_retired.value.status == 409
    with pytest.raises(AccountingError) as retire_again_template:
        accrual.retire_mapping_template(env.creator, book_id, template_id)
    assert retire_again_template.value.status == 409

    # D5：字典停用后，已生成未制单的计提计划不能生成单据
    d5 = accrual.create_dictionary(
        env.creator,
        book_id,
        _dictionary(
            code="D-OTHER",
            name="其他计提字典",
            category="other",
            total_amount="100.00",
            period_count=1,
            effective_to="2026-10",
        ),
    )["dictionary"]
    d5_id = d5["id"]
    accrual.change_dictionary_status(env.creator, book_id, d5_id, "activate")
    d5_plan = accrual.generate_plan(
        env.creator, book_id, d5_id, GeneratePlanRequest()
    )["items"][0]
    accrual.change_dictionary_status(env.creator, book_id, d5_id, "retire")
    with pytest.raises(AccountingError) as retired_dictionary_error:
        accrual.create_document_from_plan(
            env.creator, book_id, d5_plan["id"], PlanDocumentRequest()
        )
    assert retired_dictionary_error.value.status == 409
    assert "计提字典已停用" in retired_dictionary_error.value.detail

    overview = accrual.overview(env.creator, book_id, period="2026-10")
    assert overview["period"] == "2026-10"
    assert overview["dictionaries"]["total"] == 5
    assert overview["dictionaries"]["active"] == 4  # D1–D4 启用，D5 停用
    assert overview["dictionaries"]["retired"] == 1
    assert overview["templates"]["retired"] == 1
    assert overview["plans"]["period"] == "2026-10"
    assert overview["plans"]["planned_count"] + overview["plans"]["document_created_count"] >= 4
    values = {
        item["amount_cents"] for item in overview["period_plans"]
    }
    assert 33333 in values

    with pytest.raises(AccountingError) as observer_template:
        accrual.create_mapping_template(
            env.observer, book_id, _template(code="T-OBSERVER")
        )
    assert observer_template.value.status == 403
    assert accrual.list_mapping_templates(env.observer, book_id)["total"] == 1
    assert accrual.list_plans(env.observer, book_id)["total"] >= 4
    with pytest.raises(AccountingError) as hidden:
        accrual.list_plans(env.outsider, book_id)
    assert hidden.value.status in (403, 404)


def test_b3_lease_and_asset_source_plan_import(env):
    book_id = env.book["id"]
    accrual = env.accrual
    lease = LeaseService(env.db).create(
        env.manager,
        book_id,
        LeaseCreate(
            customer_name="合成租赁客户",
            customer_external_id="CUST-L1",
            vehicle_external_id="VIN-LEASE-1",
            start_period="2026-10",
            end_period="2026-12",
            monthly="1000.00",
        ),
    )
    contract_id = lease["id"]
    assert len(lease["plan"]) == 3

    import_dict = accrual.create_dictionary(
        env.creator,
        book_id,
        _dictionary(
            code="D-LEASE-IMPORT",
            name="租赁来源导入字典",
            category="lease",
            total_amount="3000.00",
            period_count=3,
            effective_from="2026-10",
            effective_to="2026-12",
        ),
    )["dictionary"]
    dict_id = import_dict["id"]
    with pytest.raises(AccountingError) as draft_import:
        accrual.import_source_plan(
            env.creator,
            book_id,
            SourcePlanImport(source_kind="lease", source_id=contract_id, dictionary_id=dict_id),
        )
    assert draft_import.value.status == 409
    assert "已启用" in draft_import.value.detail

    accrual.change_dictionary_status(env.creator, book_id, dict_id, "activate")
    imported = accrual.import_source_plan(
        env.creator,
        book_id,
        SourcePlanImport(source_kind="lease", source_id=contract_id, dictionary_id=dict_id),
    )
    assert imported["created"] == 3
    assert imported["skipped"] == 0
    assert imported["total_cents"] == 300000
    assert [item["period"] for item in imported["items"]] == [
        "2026-10",
        "2026-11",
        "2026-12",
    ]
    assert [item["amount"] for item in imported["items"]] == ["1000.00", "1000.00", "1000.00"]
    assert all(item["source_kind"] == "lease" for item in imported["items"])
    assert all(item["source_ref"] == contract_id for item in imported["items"])
    assert all(item["status"] == "planned" for item in imported["items"])

    again = accrual.import_source_plan(
        env.creator,
        book_id,
        SourcePlanImport(source_kind="lease", source_id=contract_id, dictionary_id=dict_id),
    )
    assert again["created"] == 0
    assert again["skipped"] == 3
    assert again["total_cents"] == 300000

    with pytest.raises(AccountingError) as missing_contract:
        accrual.import_source_plan(
            env.creator,
            book_id,
            SourcePlanImport(
                source_kind="lease", source_id="lease-missing", dictionary_id=dict_id
            ),
        )
    assert missing_contract.value.status == 404
    with pytest.raises(AccountingError) as missing_asset:
        accrual.import_source_plan(
            env.creator,
            book_id,
            SourcePlanImport(
                source_kind="asset", source_id="asset-missing", dictionary_id=dict_id
            ),
        )
    assert missing_asset.value.status == 404

    listed = accrual.list_plans(
        env.creator, book_id, dictionary_id=dict_id, source_kind="lease"
    )
    assert listed["total"] == 3
    assert {
        item["document"]["status"] if item.get("document") else None
        for item in listed["items"]
    } == {None}


# ---------------------------------------------------------------- HTTP 契约
@pytest.fixture
def client(env):
    holder = {"actor": env.creator}
    app = FastAPI()

    @app.exception_handler(AccountingError)
    async def _handle_accounting_error(request, error):
        return JSONResponse({"detail": error.detail}, status_code=error.status)

    app.state.arrears = env.arrears
    app.state.payment_ledger = env.payment_ledger
    app.state.accrual_ledger = env.accrual
    app.include_router(build_arrears_router(lambda: holder["actor"]))
    app.include_router(build_payment_ledger_router(lambda: holder["actor"]))
    app.include_router(build_accrual_ledger_router(lambda: holder["actor"]))
    return SimpleNamespace(
        client=TestClient(app), holder=holder, env=env
    )


def test_http_b1_arrears_endpoints(client):
    http = client.client
    env = client.env
    book_id = env.book["id"]
    aging = http.get(
        f"/api/books/{book_id}/arrears/aging", params={"as_of": "2026-10-15"}
    )
    assert aging.status_code == 200, aging.text
    assert aging.json()["buckets"]["current"] == 10000
    assert aging.json()["total_cents"] == 43060
    filtered = http.get(
        f"/api/books/{book_id}/arrears/aging",
        params={"as_of": "2026-10-15", "customer": "CUST-A", "bucket": "31_60"},
    )
    assert filtered.status_code == 200
    assert filtered.json()["total_cents"] == 25050
    invalid = http.get(
        f"/api/books/{book_id}/arrears/aging",
        params={"as_of": "2026-10-15", "bucket": "bogus"},
    )
    assert invalid.status_code == 422

    sources = http.get(
        f"/api/books/{book_id}/arrears/sources", params={"as_of": "2026-10-15"}
    )
    assert sources.status_code == 200
    assert len(sources.json()["customers"]) == 2
    assert sources.json()["fee_total_cents"] == 0

    created = http.post(
        f"/api/books/{book_id}/arrears/documents",
        json={
            "as_of_date": "2026-10-15",
            "customer_external_id": "CUST-A",
            "customer_name": "合成客户甲",
            "contract_ref": "HT-2026-001",
            "subledger_item_ids": [env.a1["id"], env.a2["id"]],
            "debit_account_code": "1122",
            "credit_account_code": "6001",
            "collection_records": [
                {
                    "record_date": "2026-10-12",
                    "channel": "phone",
                    "contact": "甲财务",
                    "note": "电话催收",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    document_id = created.json()["id"]
    assert created.json()["document_no"]
    assert created.json()["total_amount"] == "350.50"

    submitted = http.post(
        f"/api/books/{book_id}/arrears/documents/{document_id}/submit",
        json={"expected_version": 1},
    )
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "submitted"
    denied = http.post(
        f"/api/books/{book_id}/arrears/documents/{document_id}/approve",
        json={"expected_version": 2, "note": "自审应被拒绝"},
    )
    assert denied.status_code == 403
    client.holder["actor"] = env.reviewer
    approved = http.post(
        f"/api/books/{book_id}/arrears/documents/{document_id}/approve",
        json={"expected_version": 2, "note": "独立复核"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    detail = http.get(f"/api/books/{book_id}/arrears/documents/{document_id}")
    assert detail.status_code == 200
    assert detail.json()["arrears"]["as_of_date"] == "2026-10-15"
    listed = http.get(
        f"/api/books/{book_id}/arrears/documents",
        params={"customer": "合成客户甲", "aging_bucket": "current"},
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["document_id"] == document_id
    bad_bucket = http.get(
        f"/api/books/{book_id}/arrears/documents",
        params={"aging_bucket": "bogus"},
    )
    assert bad_bucket.status_code == 422

    client.holder["actor"] = env.observer
    observer_create = http.post(
        f"/api/books/{book_id}/arrears/documents",
        json={
            "as_of_date": "2026-10-15",
            "customer_external_id": "CUST-A",
            "customer_name": "合成客户甲",
            "subledger_item_ids": [env.a1["id"]],
            "debit_account_code": "1122",
            "credit_account_code": "6001",
        },
    )
    assert observer_create.status_code == 403


def test_http_b2_payment_ledger_endpoints(client):
    http = client.client
    env = client.env
    book_id = env.book["id"]
    imported = http.post(
        f"/api/books/{book_id}/payment-ledger/import",
        json={
            "source_type": "oa_paid_list",
            "source_url": "https://oa.example.test/pay/http",
            "rows": [
                {
                    "source_ref": "OA-HTTP-001",
                    "supplier_name": "合成供应商甲",
                    "supplier_code": "SUP-A",
                    "payee_account": "6222000011112222",
                    "amount": "120.00",
                    "payment_date": "2026-10-08",
                    "invoice_status": "verified",
                    "invoice_no": "INV-HTTP-1",
                    "invoice_amount": "120.00",
                    "budget_code": "BUD-01",
                    "budget_amount": "120.00",
                    "account_code": "6602",
                    "counter_account_code": "1002",
                },
                {
                    "source_ref": "OA-HTTP-002",
                    "supplier_name": "合成供应商乙",
                    "amount": "80.00",
                    "payment_date": "2026-10-09",
                    "invoice_status": "none",
                    "account_code": "",
                    "counter_account_code": "",
                },
            ],
        },
    )
    assert imported.status_code == 201, imported.text
    body = imported.json()
    assert body["imported"] == 1
    assert body["exception"] == 1
    assert body["duplicates"] == 0
    assert body["total_cents"] == 20000
    entry_id = body["items"][0]["id"]
    missing_id = body["items"][1]["id"]

    listed = http.get(
        f"/api/books/{book_id}/payment-ledger",
        params={"period": "2026-10", "supplier": "合成供应商甲"},
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == entry_id
    exceptions = http.get(
        f"/api/books/{book_id}/payment-ledger", params={"exception_only": "true"}
    )
    assert exceptions.status_code == 200
    assert exceptions.json()["total"] == 1
    assert exceptions.json()["items"][0]["id"] == missing_id

    checked = http.post(
        f"/api/books/{book_id}/payment-ledger/check-duplicates",
        json={
            "source_type": "oa_paid_list",
            "rows": [
                {
                    "source_ref": "OA-HTTP-001",
                    "supplier_name": "合成供应商甲",
                    "amount": "120.00",
                    "payment_date": "2026-10-08",
                    "invoice_status": "verified",
                    "invoice_no": "INV-HTTP-1",
                    "invoice_amount": "120.00",
                }
            ],
        },
    )
    assert checked.status_code == 200
    assert checked.json()["items"][0]["duplicate"] is True
    assert checked.json()["items"][0]["duplicate_of"] == entry_id

    patched = http.patch(
        f"/api/books/{book_id}/payment-ledger/{missing_id}",
        json={
            "expected_version": 1,
            "account_code": "6602",
            "counter_account_code": "1002",
            "invoice_status": "pending",
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["entry"]["status"] == "imported"
    assert patched.json()["entry"]["version"] == 2
    stale = http.patch(
        f"/api/books/{book_id}/payment-ledger/{missing_id}",
        json={"expected_version": 1, "invoice_no": "STALE"},
    )
    assert stale.status_code == 409

    detail = http.get(f"/api/books/{book_id}/payment-ledger/{entry_id}")
    assert detail.status_code == 200
    assert detail.json()["entry"]["id"] == entry_id
    assert detail.json()["events"][0]["action"] == "imported"

    firm = http.get(
        "/api/payment-ledger",
        params={"company_id": env.company["id"], "period": "2026-10"},
    )
    assert firm.status_code == 200
    assert firm.json()["total"] == 2
    assert {item["company_name"] for item in firm.json()["items"]} == {"B1–B3 虚构企业"}

    client.holder["actor"] = env.observer
    denied = http.patch(
        f"/api/books/{book_id}/payment-ledger/{entry_id}",
        json={"expected_version": 1, "invoice_no": "NOPE"},
    )
    assert denied.status_code == 403


def test_http_b3_accrual_ledger_endpoints(client):
    http = client.client
    env = client.env
    book_id = env.book["id"]
    template = http.post(
        f"/api/books/{book_id}/accrual-ledger/mapping-templates",
        json={
            "code": "T-HTTP",
            "name": "HTTP 映射模板",
            "source_kind": "charging",
            "debit_account_code": "6602",
            "credit_account_code": "2202",
            "auxiliary": {"station": "S1"},
        },
    )
    assert template.status_code == 201, template.text
    template_id = template.json()["template"]["id"]
    assert template.json()["template"]["current_version"] == 1

    dictionary = http.post(
        f"/api/books/{book_id}/accrual-ledger/dictionaries",
        json={
            "code": "D-HTTP",
            "name": "HTTP 充电计提字典",
            "category": "charging",
            "method": "straight_line",
            "total_amount": "300.00",
            "period_count": 3,
            "effective_from": "2026-10",
            "effective_to": "2026-12",
            "debit_account_code": "6602",
            "credit_account_code": "2202",
            "mapping_template_code": "T-HTTP",
            "auxiliary": {"station": "S2", "route": "R1"},
        },
    )
    assert dictionary.status_code == 201, dictionary.text
    dictionary_id = dictionary.json()["dictionary"]["id"]
    assert dictionary.json()["dictionary"]["status"] == "draft"

    generated_before_active = http.post(
        f"/api/books/{book_id}/accrual-ledger/dictionaries/{dictionary_id}/generate-plan",
        json={},
    )
    assert generated_before_active.status_code == 409
    activated = http.post(
        f"/api/books/{book_id}/accrual-ledger/dictionaries/{dictionary_id}/activate"
    )
    assert activated.status_code == 200
    assert activated.json()["dictionary"]["status"] == "active"
    generated = http.post(
        f"/api/books/{book_id}/accrual-ledger/dictionaries/{dictionary_id}/generate-plan",
        json={},
    )
    assert generated.status_code == 201, generated.text
    assert generated.json()["created"] == 3
    assert generated.json()["total_cents"] == 30000
    oct_plan = generated.json()["items"][0]
    assert oct_plan["amount"] == "100.00"
    assert oct_plan["period"] == "2026-10"

    plans = http.get(
        f"/api/books/{book_id}/accrual-ledger/plans",
        params={"period": "2026-10", "dictionary_id": dictionary_id},
    )
    assert plans.status_code == 200
    assert plans.json()["total"] == 1
    assert plans.json()["items"][0]["id"] == oct_plan["id"]
    plan_detail = http.get(
        f"/api/books/{book_id}/accrual-ledger/plans/{oct_plan['id']}"
    )
    assert plan_detail.status_code == 200
    assert plan_detail.json()["plan"]["id"] == oct_plan["id"]

    created = http.post(
        f"/api/books/{book_id}/accrual-ledger/plans/{oct_plan['id']}/document",
        json={"summary": "HTTP 充电计提 2026-10"},
    )
    assert created.status_code == 201, created.text
    document = created.json()["document"]
    assert document["document_type"] == "accrual_amortization"
    assert document["summary"] == "HTTP 充电计提 2026-10"
    assert [
        (line["account_code"], line["direction"], line["amount"])
        for line in document["lines"]
    ] == [("6602", "debit", "100.00"), ("2202", "credit", "100.00")]
    # 字典辅助核算与模板辅助核算合并，冲突键以生成时指定的模板版本为准。
    assert document["lines"][0]["payload"]["auxiliary"] == {
        "station": "S1",
        "route": "R1",
    }
    assert created.json()["plan"]["status"] == "document_created"
    duplicate = http.post(
        f"/api/books/{book_id}/accrual-ledger/plans/{oct_plan['id']}/document",
        json={},
    )
    assert duplicate.status_code == 409

    # 模板版本化与字典版本化通过 HTTP 可用
    versioned_template = http.post(
        f"/api/books/{book_id}/accrual-ledger/mapping-templates/{template_id}/versions",
        json={
            "debit_account_code": "6602",
            "credit_account_code": "1122",
            "auxiliary": {"station": "S3"},
        },
    )
    assert versioned_template.status_code == 201, versioned_template.text
    assert versioned_template.json()["template"]["current_version"] == 2
    versioned_dictionary = http.post(
        f"/api/books/{book_id}/accrual-ledger/dictionaries/{dictionary_id}/versions",
        json={
            "method": "straight_line",
            "total_amount": "600.00",
            "period_count": 3,
            "effective_from": "2027-01",
            "effective_to": "2027-03",
            "debit_account_code": "6602",
            "credit_account_code": "2202",
            "mapping_template_code": "T-HTTP",
        },
    )
    assert versioned_dictionary.status_code == 201, versioned_dictionary.text
    assert versioned_dictionary.json()["dictionary"]["current_version"] == 2

    overview = http.get(
        f"/api/books/{book_id}/accrual-ledger/overview",
        params={"period": "2026-10"},
    )
    assert overview.status_code == 200
    assert overview.json()["period"] == "2026-10"
    assert overview.json()["dictionaries"]["active"] == 1
    assert overview.json()["templates"]["active"] == 1
    assert overview.json()["plans"]["document_created_count"] == 1
    assert overview.json()["plans"]["document_created_cents"] == 10000

    client.holder["actor"] = env.observer
    denied = http.post(
        f"/api/books/{book_id}/accrual-ledger/dictionaries",
        json={
            "code": "D-OBSERVER-HTTP",
            "name": "观察者不应创建",
            "category": "lease",
            "method": "straight_line",
            "total_amount": "100.00",
            "period_count": 1,
            "effective_from": "2026-10",
            "effective_to": "2026-10",
            "debit_account_code": "6602",
            "credit_account_code": "2202",
        },
    )
    assert denied.status_code == 403
    allowed = http.get(f"/api/books/{book_id}/accrual-ledger/overview")
    assert allowed.status_code == 200
