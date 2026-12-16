"""H4 集团合并底稿：合成集团数据只读汇总、版本化范围与调整、独立复核与权限隔离。"""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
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
from app.documents.models import (
    DocumentApprove,
    DocumentCreate,
    DocumentLineInput,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.roles import DocumentVoucherRoleService
from app.documents.service import DocumentService
from app.group_consolidation.models import (
    ACCOUNTING_BASIS_NOTE,
    BOUNDARY_NOTE,
    SOURCE_NOTE,
    AdjustmentCreate,
    AdjustmentLineInput,
    AdjustmentSourceInput,
    GroupCreate,
    MappingCreate,
    MappingLineInput,
    ReviewRequest,
    ScopeCreate,
    ScopeEntityInput,
    WorkpaperCreate,
)
from app.group_consolidation.service import GroupConsolidationService
from app.ledgers.models import ManagerGrant
from app.ledgers.service import LedgersService
from app.main import create_app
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
from test_p1_01_document_chain import _http_auth, _http_client

ACCOUNT_SPECS = (
    ("1002", "银行存款", "asset", "debit"),
    ("1122", "应收账款", "asset", "debit"),
    ("2202", "应付账款", "liability", "credit"),
    ("2221", "应交税费", "liability", "credit"),
    ("6001", "主营业务收入", "income", "credit"),
    ("6602", "管理费用", "expense", "debit"),
)


def _formal_opening_std(db, owner, reviewer, book, standard):
    ledger = LedgersService(db)
    ledger.grant_manager(
        owner,
        book["id"],
        ManagerGrant(user_id=reviewer.user_id, reason="H4 虚构正式核算期初配置"),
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
            standard_kind=standard,
            taxpayer_kind="small_scale",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="H4 合成集团虚构核算政策",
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
                reason="H4 合成集团虚构核算配置",
            ),
        )
        for code, name, category, normal in ACCOUNT_SPECS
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
            idempotency_key="h4-opening-" + uuid4().hex,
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


def _make_company(
    db,
    directory,
    accounting,
    manager,
    *,
    slug,
    company_name,
    standard,
    revenue,
    tax,
    expense,
):
    def user(name):
        identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
        directory.register_identity(identity)
        return identity

    company = directory.create_company(manager, CompanyCreate(name=company_name))
    book = accounting.create_book(
        manager,
        BookCreate(name=f"{company_name}账套", period="2026-10", company_id=company["id"]),
    )

    def member(name, firm_role, book_role):
        identity = user(f"h4-{slug}-{name}")
        directory.grant_firm_member(
            manager, FirmMemberGrant(email=identity.email, role=firm_role)
        )
        directory.grant_book_member(
            manager,
            book["id"],
            identity.user_id,
            BookMemberGrant(role=book_role),
        )
        return Actor(identity.user_id, manager.firm_id)

    maker = member("maker", "operator", "editor")
    reviewer = member("reviewer", "reviewer", "reviewer")
    viewer = member("viewer", "viewer", "viewer")
    _formal_opening_std(db, manager, reviewer, book, standard)
    roles = DocumentVoucherRoleService(db)
    roles.grant(
        manager,
        book["id"],
        maker.user_id,
        role="voucher_maker",
        reason="H4 合成集团制单岗位",
    )
    roles.grant(
        manager,
        book["id"],
        reviewer.user_id,
        role="voucher_reviewer",
        reason="H4 合成集团复核岗位",
    )
    docs = DocumentService(db)

    def post_document(document_type, summary, counterparty, lines):
        created = docs.create(
            maker,
            book["id"],
            DocumentCreate(
                document_type=document_type,
                document_date="2026-10-15",
                summary=summary,
                counterparty=counterparty,
                lines=lines,
            ),
        )
        submitted = docs.submit(
            maker,
            book["id"],
            created["id"],
            DocumentSubmit(expected_version=created["version"]),
        )
        approved = docs.approve(
            reviewer,
            book["id"],
            created["id"],
            DocumentApprove(expected_version=submitted["version"], note="核对无误"),
        )
        requested = docs.generate_voucher(
            maker,
            book["id"],
            approved["id"],
            DocumentVoucherRequest(expected_version=approved["version"]),
        )
        assert requested["vouchers"]["generation"]["status"] == "pending"
        docs.review_voucher(
            reviewer,
            book["id"],
            approved["id"],
            DocumentVoucherReview(expected_version=approved["version"], reason="凭证核对无误"),
        )

    post_document(
        "income_confirmation",
        "确认合成收入",
        "H4 合成客户",
        [
            DocumentLineInput(
                summary="应收账款",
                account_code="1122",
                amount=str((Decimal(revenue) + Decimal(tax)).quantize(Decimal("0.01"))),
                direction="debit",
            ),
            DocumentLineInput(
                summary="主营业务收入", account_code="6001", amount=revenue, direction="credit"
            ),
            DocumentLineInput(
                summary="销项税额", account_code="2221", amount=tax, direction="credit"
            ),
        ],
    )
    post_document(
        "accrual_amortization",
        "确认合成管理费用",
        "H4 合成供应商",
        [
            DocumentLineInput(
                summary="管理费用", account_code="6602", amount=expense, direction="debit"
            ),
            DocumentLineInput(
                summary="应付账款", account_code="2202", amount=expense, direction="credit"
            ),
        ],
    )

    reports = ReportService(db)
    created_report = reports.create(manager, book["id"], "2026-10")
    report = created_report["report"]
    reports.validate(manager, report["id"])
    reports.review(
        reviewer,
        report["id"],
        ReportCommand(expected_version=1, reason="独立复核正式报表"),
    )
    return SimpleNamespace(
        company=company,
        book=book,
        maker=maker,
        reviewer=reviewer,
        viewer=viewer,
    )


@pytest.fixture
def h4(tmp_path):
    db = Database(tmp_path / "h4-consolidation.db")
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    service = GroupConsolidationService(db)

    def identity(name):
        person = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
        directory.register_identity(person)
        return person

    owner_identity = identity("h4-owner")
    firm = directory.create_firm(owner_identity.user_id, FirmCreate(name="H4 合成集团事务所"))
    manager = Actor(owner_identity.user_id, firm["id"])

    def firm_member(name, role):
        person = identity(name)
        directory.grant_firm_member(manager, FirmMemberGrant(email=person.email, role=role))
        return Actor(person.user_id, firm["id"])

    preparer = firm_member("h4-preparer", "operator")
    reviewer = firm_member("h4-reviewer", "reviewer")
    viewer = firm_member("h4-viewer", "viewer")

    other_identity = identity("h4-other-owner")
    other_firm = directory.create_firm(
        other_identity.user_id, FirmCreate(name="H4 其他合成事务所")
    )
    outsider = Actor(other_identity.user_id, other_firm["id"])

    parent = _make_company(
        db, directory, accounting, manager,
        slug="parent", company_name="H4 合成母公司", standard="small_enterprise",
        revenue="100.00", tax="13.00", expense="20.00",
    )
    sub_a = _make_company(
        db, directory, accounting, manager,
        slug="sub-a", company_name="H4 合成子公司A", standard="small_enterprise",
        revenue="200.00", tax="26.00", expense="50.00",
    )
    sub_b = _make_company(
        db, directory, accounting, manager,
        slug="sub-b", company_name="H4 合成子公司B", standard="small_enterprise",
        revenue="300.00", tax="39.00", expense="70.00",
    )
    sub_c = _make_company(
        db, directory, accounting, manager,
        slug="sub-c", company_name="H4 合成子公司C", standard="enterprise",
        revenue="150.00", tax="19.50", expense="30.00",
    )
    return SimpleNamespace(
        db=db,
        directory=directory,
        accounting=accounting,
        service=service,
        manager=manager,
        preparer=preparer,
        reviewer=reviewer,
        viewer=viewer,
        outsider=outsider,
        other_firm=other_firm,
        parent=parent,
        sub_a=sub_a,
        sub_b=sub_b,
        sub_c=sub_c,
    )


def _scope_payload(h4, *, with_c=False):
    entities = [
        ScopeEntityInput(
            company_id=h4.parent.company["id"], ownership_bp=10000, note="母公司"
        ),
        ScopeEntityInput(
            company_id=h4.sub_a.company["id"],
            parent_company_id=h4.parent.company["id"],
            ownership_bp=8000,
            note="子公司A",
        ),
        ScopeEntityInput(
            company_id=h4.sub_b.company["id"],
            parent_company_id=h4.parent.company["id"],
            ownership_bp=6000,
            note="子公司B",
        ),
    ]
    if with_c:
        entities.append(
            ScopeEntityInput(
                company_id=h4.sub_c.company["id"],
                parent_company_id=h4.parent.company["id"],
                ownership_bp=6000,
                note="子公司C",
            )
        )
    return ScopeCreate(entities=entities, note="H4 合成集团合并范围")


def _group_with_scope(h4, *, with_c=False):
    group = h4.service.create_group(
        h4.manager,
        GroupCreate(name="H4 合成集团", target_standard="small_enterprise"),
    )
    scope = h4.service.create_scope(h4.manager, group["id"], _scope_payload(h4, with_c=with_c))
    return group, scope


def _count(h4, sql, params=()):
    with h4.db.transaction(actor=h4.manager) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _first_voucher(h4, company_id):
    with h4.db.transaction(actor=h4.manager) as conn:
        rows = conn.execute(
            "SELECT id FROM vouchers WHERE company_id=? ORDER BY voucher_date, voucher_no, id",
            (company_id,),
        ).fetchall()
    assert rows
    return rows[0]["id"]


def _formal_review_ready(h4, *, with_c=False):
    group, scope = _group_with_scope(h4, with_c=with_c)
    return group, scope


def test_group_scope_versioning_validation_and_permissions(h4):
    service = h4.service

    with pytest.raises(AccountingError) as viewer_create:
        service.create_group(h4.viewer, GroupCreate(name="H4 无权集团", target_standard="small_enterprise"))
    assert viewer_create.value.status == 403
    with pytest.raises(AccountingError) as preparer_create:
        service.create_group(h4.preparer, GroupCreate(name="H4 操作员集团", target_standard="small_enterprise"))
    assert preparer_create.value.status == 403

    group = service.create_group(
        h4.manager,
        GroupCreate(name="H4 合成集团", target_standard="small_enterprise", note="仅合成演示"),
    )
    assert group["status"] == "active"
    assert group["target_standard"] == "small_enterprise"
    assert group["reporting_currency"] == "CNY"
    assert group["permissions"]["can_manage"] is True

    with pytest.raises(AccountingError) as viewer_scope:
        service.create_scope(h4.viewer, group["id"], _scope_payload(h4))
    assert viewer_scope.value.status == 403
    with pytest.raises(AccountingError) as preparer_scope:
        service.create_scope(h4.preparer, group["id"], _scope_payload(h4))
    assert preparer_scope.value.status == 403

    double_entities = [
        ScopeEntityInput(company_id=h4.parent.company["id"], ownership_bp=10000),
        ScopeEntityInput(company_id=h4.parent.company["id"], ownership_bp=10000),
    ]
    with pytest.raises(AccountingError) as duplicate:
        service.create_scope(
            h4.manager, group["id"], ScopeCreate(entities=double_entities)
        )
    assert duplicate.value.status == 422

    with pytest.raises(AccountingError) as self_parent:
        service.create_scope(
            h4.manager,
            group["id"],
            ScopeCreate(
                entities=[
                    ScopeEntityInput(
                        company_id=h4.parent.company["id"],
                        parent_company_id=h4.parent.company["id"],
                        ownership_bp=10000,
                    )
                ]
            ),
        )
    assert self_parent.value.status == 422

    with pytest.raises(AccountingError) as cycle:
        service.create_scope(
            h4.manager,
            group["id"],
            ScopeCreate(
                entities=[
                    ScopeEntityInput(
                        company_id=h4.sub_a.company["id"],
                        parent_company_id=h4.sub_b.company["id"],
                        ownership_bp=8000,
                    ),
                    ScopeEntityInput(
                        company_id=h4.sub_b.company["id"],
                        parent_company_id=h4.sub_a.company["id"],
                        ownership_bp=6000,
                    ),
                ]
            ),
        )
    assert cycle.value.status == 422
    assert "循环" in cycle.value.detail

    with pytest.raises(AccountingError) as missing_parent:
        service.create_scope(
            h4.manager,
            group["id"],
            ScopeCreate(
                entities=[
                    ScopeEntityInput(
                        company_id=h4.parent.company["id"],
                        parent_company_id=h4.sub_c.company["id"],
                        ownership_bp=10000,
                    ),
                    ScopeEntityInput(company_id=h4.sub_a.company["id"], ownership_bp=8000),
                ]
            ),
        )
    assert missing_parent.value.status == 422

    with pytest.raises(AccountingError) as outside_company:
        service.create_scope(
            h4.manager,
            group["id"],
            ScopeCreate(
                entities=[ScopeEntityInput(company_id="not-in-firm-company", ownership_bp=10000)]
            ),
        )
    assert outside_company.value.status == 422

    first = service.create_scope(h4.manager, group["id"], _scope_payload(h4))
    assert first["version"] == 1
    assert first["entity_count"] == 3
    assert first["supersedes_id"] is None
    assert first["permissions"]["can_manage"] is True
    assert {item["company_id"] for item in first["entities"]} == {
        h4.parent.company["id"],
        h4.sub_a.company["id"],
        h4.sub_b.company["id"],
    }

    second = service.create_scope(h4.manager, group["id"], _scope_payload(h4))
    assert second["version"] == 2
    assert second["supersedes_id"] == first["id"]
    assert second["content_sha256"] == first["content_sha256"]

    scopes = service.list_scopes(h4.viewer, group["id"])
    versions = [(item["version"], item["status"]) for item in scopes["scopes"]]
    assert (2, "active") in versions
    assert (1, "superseded") in versions

    overview = service.overview(h4.viewer)
    assert overview["counts"] == {"groups": 1, "mappings": 0}
    assert overview["groups"][0]["active_scope"]["version"] == 2
    assert overview["groups"][0]["active_scope"]["entity_count"] == 3
    assert overview["notes"]["boundary"] == BOUNDARY_NOTE
    assert overview["notes"]["source"] == SOURCE_NOTE
    assert overview["notes"]["accounting_basis"] == ACCOUNTING_BASIS_NOTE
    assert overview["permissions"] == {"role": "viewer", "can_manage": False, "can_prepare": False}

    events = service.list_events(h4.viewer, group["id"], limit=20)
    actions = [item["action"] for item in events["events"]]
    assert actions.count("scope.create") == 2
    assert "group.create" in actions


def test_workpaper_consolidates_formal_reports_and_reviews(h4):
    service = h4.service
    group, scope = _group_with_scope(h4)
    assert scope["version"] == 1

    with pytest.raises(ValidationError):
        WorkpaperCreate(period="2026-10", idempotency_key="short")

    workpaper = service.create_workpaper(
        h4.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-workpaper-base-0001", note="合成集团 2026-10 月合并底稿"),
    )
    content = workpaper["content"]
    balance_sheet = content["statements"]["balance_sheet"]
    profit_statement = content["statements"]["profit_statement"]
    assert workpaper["version"] == 1
    assert workpaper["status"] == "draft"
    assert workpaper["can_review"] is False
    assert workpaper["scope_version"] == 1
    assert balance_sheet["assets_cents"] == 67800
    assert balance_sheet["liabilities_cents"] == 21800
    assert balance_sheet["equity_cents"] == 0
    assert balance_sheet["unclosed_profit_cents"] == 46000
    assert balance_sheet["total_liabilities_equity_cents"] == 67800
    assert profit_statement["revenue_cents"] == 60000
    assert profit_statement["expense_cents"] == 14000
    assert profit_statement["profit_cents"] == 46000
    assert content["checks"]["balance_sheet_balanced"] is True
    assert content["checks"]["profit_statement_balanced"] is True
    assert content["checks"]["unclosed_profit_matches_profit"] is True
    assert content["checks"]["all_passed"] is True
    assert content["adjustments"] == []
    assert content["mapping"] is None
    assert content["scope"]["version"] == 1
    assert content["notes"]["boundary"] == BOUNDARY_NOTE
    assert content["notes"]["source"] == SOURCE_NOTE

    minority = {item["company_id"]: item for item in content["minority_interests"]}
    assert minority[h4.parent.company["id"]]["minority_bp"] == 0
    assert minority[h4.parent.company["id"]]["minority_net_assets_cents"] == 0
    assert minority[h4.sub_a.company["id"]]["minority_net_assets_cents"] == 3000
    assert minority[h4.sub_a.company["id"]]["minority_profit_cents"] == 3000
    assert minority[h4.sub_b.company["id"]]["minority_net_assets_cents"] == 9200
    assert minority[h4.sub_b.company["id"]]["minority_profit_cents"] == 9200
    assert content["minority_totals"] == {
        "minority_net_assets_cents": 12200,
        "minority_profit_cents": 12200,
    }
    assert workpaper["summary"]["assets_cents"] == 67800
    assert workpaper["summary"]["checks_passed"] is True
    report_company_ids = {item["company_id"] for item in content["sources"]["reports"]}
    assert report_company_ids == {
        h4.parent.company["id"],
        h4.sub_a.company["id"],
        h4.sub_b.company["id"],
    }
    assert content["sources"]["vouchers"] == []

    replay = service.create_workpaper(
        h4.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-workpaper-base-0001"),
    )
    assert replay["id"] == workpaper["id"]
    assert replay["idempotent_replay"] is True
    assert _count(
        h4, "SELECT COUNT(*) FROM group_consolidation_workpapers WHERE group_id=?", (group["id"],)
    ) == 1

    next_scope = service.create_scope(h4.manager, group["id"], _scope_payload(h4))
    assert next_scope["version"] == 2
    with pytest.raises(AccountingError) as conflict:
        service.create_workpaper(
            h4.preparer,
            group["id"],
            WorkpaperCreate(period="2026-10", idempotency_key="h4-workpaper-base-0001"),
        )
    assert conflict.value.status == 409
    assert "幂等键" in conflict.value.detail

    version_two = service.create_workpaper(
        h4.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-workpaper-base-0002"),
    )
    assert version_two["version"] == 2
    assert version_two["supersedes_id"] == workpaper["id"]
    assert version_two["scope_version"] == 2
    assert version_two["content"]["scope"]["version"] == 2
    old = service.get_workpaper(h4.manager, workpaper["id"])
    assert old["status"] == "superseded"

    with pytest.raises(AccountingError) as outdated:
        service.review_workpaper(
            h4.manager,
            workpaper["id"],
            ReviewRequest(expected_version=1, decision="approve", note="复核旧版底稿"),
        )
    assert outdated.value.status == 409

    with pytest.raises(AccountingError) as prepare_self:
        service.review_workpaper(
            h4.preparer,
            version_two["id"],
            ReviewRequest(expected_version=2, decision="approve", note="操作员尝试复核"),
        )
    assert prepare_self.value.status == 403

    with pytest.raises(AccountingError) as short_note:
        service.review_workpaper(
            h4.manager,
            version_two["id"],
            ReviewRequest(expected_version=2, decision="approve", note="好"),
        )
    assert short_note.value.status == 422

    with pytest.raises(AccountingError) as stale_version:
        service.review_workpaper(
            h4.manager,
            version_two["id"],
            ReviewRequest(expected_version=1, decision="approve", note="版本冲突复核"),
        )
    assert stale_version.value.status == 409

    reviewed = service.review_workpaper(
        h4.manager,
        version_two["id"],
        ReviewRequest(expected_version=2, decision="approve", note="与单体报表核对一致"),
    )
    assert reviewed["status"] == "reviewed"
    assert reviewed["reviewed_by"] == h4.manager.user_id
    assert reviewed["review_note"] == "与单体报表核对一致"
    assert reviewed["summary"]["assets_cents"] == 67800

    with pytest.raises(AccountingError) as reviewed_again:
        service.review_workpaper(
            h4.manager,
            version_two["id"],
            ReviewRequest(expected_version=2, decision="approve", note="再次复核已复核底稿"),
        )
    assert reviewed_again.value.status == 409

    own = service.create_workpaper(
        h4.manager,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-workpaper-base-0003"),
    )
    assert own["created_by"] == h4.manager.user_id
    with pytest.raises(AccountingError) as self_review:
        service.review_workpaper(
            h4.manager,
            own["id"],
            ReviewRequest(expected_version=3, decision="approve", note="编制人自审底稿"),
        )
    assert self_review.value.status == 403
    assert "分离" in self_review.value.detail

    events = service.list_events(h4.viewer, group["id"], limit=50)["events"]
    actions = [item["action"] for item in events]
    assert "workpaper.create" in actions
    assert "workpaper.review" in actions


def test_adjustments_require_approval_evidence_and_separation(h4):
    service = h4.service
    group, _scope = _group_with_scope(h4)
    voucher_id = _first_voucher(h4, h4.sub_a.company["id"])

    elimination_lines = [
        AdjustmentLineInput(
            statement="balance_sheet",
            section="asset",
            line_code="1122",
            line_name="应收账款",
            credit_cents=5000,
        ),
        AdjustmentLineInput(
            statement="balance_sheet",
            section="liability",
            line_code="2202",
            line_name="应付账款",
            debit_cents=5000,
        ),
    ]
    with pytest.raises(AccountingError) as unbalanced:
        service.create_adjustment(
            h4.preparer,
            group["id"],
            AdjustmentCreate(
                period="2026-10",
                kind="elimination",
                description="借贷不平衡的抵消",
                basis_type="intercompany_balance",
                basis_ref="H4-ELIM-BAD1",
                lines=[
                    AdjustmentLineInput(
                        statement="balance_sheet",
                        section="asset",
                        line_code="1122",
                        line_name="应收账款",
                        credit_cents=5000,
                    ),
                    AdjustmentLineInput(
                        statement="balance_sheet",
                        section="liability",
                        line_code="2202",
                        line_name="应付账款",
                        debit_cents=4000,
                    ),
                ],
                sources=[AdjustmentSourceInput(company_id=h4.sub_a.company["id"], voucher_id=voucher_id)],
                idempotency_key="h4-adj-elim-bad1",
            ),
        )
    assert unbalanced.value.status == 422

    with pytest.raises(AccountingError) as no_source:
        service.create_adjustment(
            h4.preparer,
            group["id"],
            AdjustmentCreate(
                period="2026-10",
                kind="elimination",
                description="缺少来源凭证的抵消",
                basis_type="intercompany_balance",
                basis_ref="H4-ELIM-NOSRC",
                lines=elimination_lines,
                sources=[],
                idempotency_key="h4-adj-elim-nosrc",
            ),
        )
    assert no_source.value.status == 422
    assert "来源凭证" in no_source.value.detail

    with pytest.raises(AccountingError) as wrong_voucher:
        service.create_adjustment(
            h4.preparer,
            group["id"],
            AdjustmentCreate(
                period="2026-10",
                kind="elimination",
                description="来源凭证与范围不匹配",
                basis_type="intercompany_balance",
                basis_ref="H4-ELIM-WRONG",
                lines=elimination_lines,
                sources=[
                    AdjustmentSourceInput(
                        company_id=h4.sub_a.company["id"],
                        voucher_id="no-such-voucher",
                    )
                ],
                idempotency_key="h4-adj-elim-wrong",
            ),
        )
    assert wrong_voucher.value.status == 422

    draft = service.create_adjustment(
        h4.preparer,
        group["id"],
        AdjustmentCreate(
            period="2026-10",
            kind="elimination",
            description="抵消内部应收应付",
            basis_type="intercompany_balance",
            basis_ref="H4-ELIM-0001",
            lines=elimination_lines,
            sources=[
                AdjustmentSourceInput(
                    company_id=h4.sub_a.company["id"],
                    voucher_id=voucher_id,
                    note="子公司A已过账凭证",
                )
            ],
            idempotency_key="h4-adj-elim-0001",
        ),
    )
    assert draft["status"] == "draft"
    assert draft["state_version"] == 1
    assert draft["debit_total_cents"] == 5000
    assert draft["credit_total_cents"] == 5000
    assert draft["source_count"] == 1
    assert draft["line_count"] == 2
    assert draft["can_review"] is False

    draft_replay = service.create_adjustment(
        h4.preparer,
        group["id"],
        AdjustmentCreate(
            period="2026-10",
            kind="elimination",
            description="抵消内部应收应付",
            basis_type="intercompany_balance",
            basis_ref="H4-ELIM-0001",
            lines=elimination_lines,
            sources=[
                AdjustmentSourceInput(
                    company_id=h4.sub_a.company["id"],
                    voucher_id=voucher_id,
                    note="子公司A已过账凭证",
                )
            ],
            idempotency_key="h4-adj-elim-0001",
        ),
    )
    assert draft_replay["id"] == draft["id"]
    assert draft_replay["idempotent_replay"] is True

    with pytest.raises(AccountingError) as key_conflict:
        service.create_adjustment(
            h4.preparer,
            group["id"],
            AdjustmentCreate(
                period="2026-10",
                kind="elimination",
                description="同幂等键不同内容",
                basis_type="intercompany_balance",
                basis_ref="H4-ELIM-0002",
                lines=elimination_lines,
                sources=[
                    AdjustmentSourceInput(
                        company_id=h4.sub_a.company["id"], voucher_id=voucher_id
                    )
                ],
                idempotency_key="h4-adj-elim-0001",
            ),
        )
    assert key_conflict.value.status == 409

    before = service.create_workpaper(
        h4.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-adj-workpaper-0001"),
    )
    assert before["content"]["adjustments"] == []
    assert before["content"]["statements"]["balance_sheet"]["assets_cents"] == 67800
    assert before["content"]["statements"]["balance_sheet"]["liabilities_cents"] == 21800

    with pytest.raises(AccountingError) as operator_review:
        service.review_adjustment(
            h4.preparer,
            draft["id"],
            ReviewRequest(expected_version=1, decision="approve", note="操作员尝试复核"),
        )
    assert operator_review.value.status == 403

    with pytest.raises(AccountingError) as short_note:
        service.review_adjustment(
            h4.manager,
            draft["id"],
            ReviewRequest(expected_version=1, decision="approve", note="好"),
        )
    assert short_note.value.status == 422

    with pytest.raises(AccountingError) as stale:
        service.review_adjustment(
            h4.manager,
            draft["id"],
            ReviewRequest(expected_version=2, decision="approve", note="版本冲突复核"),
        )
    assert stale.value.status == 409

    approved = service.review_adjustment(
        h4.manager,
        draft["id"],
        ReviewRequest(expected_version=1, decision="approve", note="补充依据齐全，同意抵消"),
    )
    assert approved["status"] == "approved"
    assert approved["state_version"] == 2
    assert approved["reviewed_by"] == h4.manager.user_id

    with pytest.raises(AccountingError) as reviewed_twice:
        service.review_adjustment(
            h4.manager,
            draft["id"],
            ReviewRequest(expected_version=2, decision="approve", note="重复复核已批准调整"),
        )
    assert reviewed_twice.value.status == 409

    equity_adjustment = service.create_adjustment(
        h4.preparer,
        group["id"],
        AdjustmentCreate(
            period="2026-10",
            kind="cross_standard",
            description="按政策调整权益列报",
            basis_type="policy_mapping",
            basis_ref="H4-POLICY-0001",
            lines=[
                AdjustmentLineInput(
                    statement="balance_sheet",
                    section="asset",
                    line_code="1122",
                    line_name="应收账款",
                    debit_cents=10000,
                    entity_company_id=h4.sub_a.company["id"],
                ),
                AdjustmentLineInput(
                    statement="balance_sheet",
                    section="equity",
                    line_code="3001",
                    line_name="实收资本",
                    credit_cents=10000,
                    entity_company_id=h4.sub_a.company["id"],
                ),
            ],
            idempotency_key="h4-adj-equity-0001",
        ),
    )
    service.review_adjustment(
        h4.manager,
        equity_adjustment["id"],
        ReviewRequest(expected_version=1, decision="approve", note="权益列报调整依据充分"),
    )

    profit_adjustment = service.create_adjustment(
        h4.preparer,
        group["id"],
        AdjustmentCreate(
            period="2026-10",
            kind="cross_standard",
            description="调整子公司A费用与负债",
            basis_type="policy_mapping",
            basis_ref="H4-POLICY-0002",
            lines=[
                AdjustmentLineInput(
                    statement="profit_statement",
                    section="expense",
                    line_code="6602",
                    line_name="管理费用",
                    debit_cents=1000,
                    entity_company_id=h4.sub_a.company["id"],
                ),
                AdjustmentLineInput(
                    statement="balance_sheet",
                    section="liability",
                    line_code="2202",
                    line_name="应付账款",
                    credit_cents=1000,
                    entity_company_id=h4.sub_a.company["id"],
                ),
            ],
            idempotency_key="h4-adj-profit-0001",
        ),
    )
    service.review_adjustment(
        h4.manager,
        profit_adjustment["id"],
        ReviewRequest(expected_version=1, decision="approve", note="费用调整依据充分"),
    )

    workpaper = service.create_workpaper(
        h4.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-adj-workpaper-0002"),
    )
    assert workpaper["version"] == 2
    assert workpaper["supersedes_id"] == before["id"]
    content = workpaper["content"]
    balance_sheet = content["statements"]["balance_sheet"]
    profit_statement = content["statements"]["profit_statement"]
    assert len(content["adjustments"]) == 3
    assert {item["kind"] for item in content["adjustments"]} == {"elimination", "cross_standard"}
    assert balance_sheet["assets_cents"] == 72800
    assert balance_sheet["liabilities_cents"] == 17800
    assert balance_sheet["equity_cents"] == 10000
    assert balance_sheet["unclosed_profit_cents"] == 45000
    assert balance_sheet["total_liabilities_equity_cents"] == 72800
    assert profit_statement["expense_cents"] == 15000
    assert profit_statement["profit_cents"] == 45000
    assert content["checks"]["all_passed"] is True

    minority = {item["company_id"]: item for item in content["minority_interests"]}
    sub_a_minority = minority[h4.sub_a.company["id"]]
    assert sub_a_minority["equity_adjustment_cents"] == 10000
    assert sub_a_minority["profit_adjustment_cents"] == -1000
    assert sub_a_minority["adjusted_net_assets_cents"] == 24000
    assert sub_a_minority["adjusted_profit_cents"] == 14000
    assert sub_a_minority["minority_net_assets_cents"] == 4800
    assert sub_a_minority["minority_profit_cents"] == 2800
    assert minority[h4.sub_b.company["id"]]["minority_net_assets_cents"] == 9200
    assert minority[h4.sub_b.company["id"]]["minority_profit_cents"] == 9200
    assert content["minority_totals"] == {
        "minority_net_assets_cents": 14000,
        "minority_profit_cents": 12000,
    }

    vouchers = content["sources"]["vouchers"]
    assert {item["voucher_id"] for item in vouchers} == {voucher_id}
    assert {item["adjustment_id"] for item in vouchers} == {draft["id"]}
    assert vouchers[0]["company_id"] == h4.sub_a.company["id"]

    listing = service.list_adjustments(h4.viewer, group["id"], period="2026-10", status="approved")
    assert len(listing["adjustments"]) == 3
    assert listing["permissions"]["can_prepare"] is False


def test_cross_standard_mapping_required_and_versioned(h4):
    service = h4.service
    group, _scope = _group_with_scope(h4, with_c=True)

    with pytest.raises(AccountingError) as missing_mapping:
        service.create_workpaper(
            h4.preparer,
            group["id"],
            WorkpaperCreate(period="2026-10", idempotency_key="h4-cross-workpaper-0001"),
        )
    assert missing_mapping.value.status == 409
    assert "科目映射" in missing_mapping.value.detail

    partial_lines = [
        MappingLineInput(
            source_standard="enterprise",
            source_section="balance_sheet",
            source_code="1122",
            source_name="应收账款",
            target_section="asset",
            target_code="1122",
            target_name="应收账款",
        ),
        MappingLineInput(
            source_standard="enterprise",
            source_section="balance_sheet",
            source_code="2221",
            source_name="应交税费",
            target_section="liability",
            target_code="2221",
            target_name="应交税费",
        ),
        MappingLineInput(
            source_standard="enterprise",
            source_section="profit_statement",
            source_code="6001",
            source_name="主营业务收入",
            target_section="income",
            target_code="6001",
            target_name="主营业务收入",
        ),
        MappingLineInput(
            source_standard="enterprise",
            source_section="profit_statement",
            source_code="6602",
            source_name="管理费用",
            target_section="expense",
            target_code="6602",
            target_name="管理费用",
        ),
    ]
    with pytest.raises(AccountingError) as viewer_mapping:
        service.create_mapping(
            h4.viewer,
            MappingCreate(target_standard="small_enterprise", lines=partial_lines),
        )
    assert viewer_mapping.value.status == 403

    mapping_v1 = service.create_mapping(
        h4.manager,
        MappingCreate(
            target_standard="small_enterprise",
            lines=partial_lines,
            note="企业会计准则转小企业会计准则映射",
        ),
    )
    assert mapping_v1["version"] == 1
    assert mapping_v1["line_count"] == 4
    assert mapping_v1["status"] == "active"

    with pytest.raises(AccountingError) as incomplete:
        service.create_workpaper(
            h4.preparer,
            group["id"],
            WorkpaperCreate(period="2026-10", idempotency_key="h4-cross-workpaper-incomplete"),
        )
    assert incomplete.value.status == 409
    assert "科目映射不完整" in incomplete.value.detail

    full_lines = partial_lines + [
        MappingLineInput(
            source_standard="enterprise",
            source_section="balance_sheet",
            source_code="2202",
            source_name="应付账款",
            target_section="liability",
            target_code="2202",
            target_name="应付账款",
        )
    ]
    mapping_v2 = service.create_mapping(
        h4.manager,
        MappingCreate(target_standard="small_enterprise", lines=full_lines),
    )
    assert mapping_v2["version"] == 2
    assert mapping_v2["supersedes_id"] == mapping_v1["id"]
    assert mapping_v2["line_count"] == 5
    stale_mapping = service.get_mapping(h4.manager, mapping_v1["id"])
    assert stale_mapping["status"] == "superseded"

    workpaper = service.create_workpaper(
        h4.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-cross-workpaper-0002"),
    )
    content = workpaper["content"]
    assert workpaper["mapping_version"] == 2
    assert content["mapping"]["version"] == 2
    assert content["mapping"]["line_count"] == 5

    entities = {item["company_id"]: item for item in content["entities"]}
    sub_c = entities[h4.sub_c.company["id"]]
    assert sub_c["standard_kind"] == "enterprise"
    assert sub_c["standard_label"] == "企业会计准则"
    assert sub_c["mapped"]["balance_sheet"]["assets_cents"] == 16950

    balance_sheet = content["statements"]["balance_sheet"]
    profit_statement = content["statements"]["profit_statement"]
    assert balance_sheet["assets_cents"] == 84750
    assert balance_sheet["liabilities_cents"] == 26750
    assert balance_sheet["equity_cents"] == 0
    assert balance_sheet["unclosed_profit_cents"] == 58000
    assert balance_sheet["total_liabilities_equity_cents"] == 84750
    assert profit_statement["revenue_cents"] == 75000
    assert profit_statement["expense_cents"] == 17000
    assert profit_statement["profit_cents"] == 58000
    assert content["checks"]["all_passed"] is True

    minority = {item["company_id"]: item for item in content["minority_interests"]}
    assert minority[h4.sub_c.company["id"]]["minority_net_assets_cents"] == 4800
    assert minority[h4.sub_c.company["id"]]["minority_profit_cents"] == 4800
    assert content["minority_totals"] == {
        "minority_net_assets_cents": 17000,
        "minority_profit_cents": 17000,
    }

    overview = service.overview(h4.viewer)
    assert overview["counts"] == {"groups": 1, "mappings": 1}
    assert overview["mappings"][0]["version"] == 2
    assert overview["mappings"][0]["line_count"] == 5


def test_permissions_isolation_readonly_and_no_statutory_writes(h4):
    service = h4.service
    group, _scope = _group_with_scope(h4)
    voucher_id = _first_voucher(h4, h4.sub_a.company["id"])
    adjustment = service.create_adjustment(
        h4.preparer,
        group["id"],
        AdjustmentCreate(
            period="2026-10",
            kind="elimination",
            description="只读性验证抵消",
            basis_type="intercompany_balance",
            basis_ref="H4-RO-0001",
            lines=[
                AdjustmentLineInput(
                    statement="balance_sheet",
                    section="asset",
                    line_code="1122",
                    line_name="应收账款",
                    credit_cents=1000,
                ),
                AdjustmentLineInput(
                    statement="balance_sheet",
                    section="liability",
                    line_code="2202",
                    line_name="应付账款",
                    debit_cents=1000,
                ),
            ],
            sources=[AdjustmentSourceInput(company_id=h4.sub_a.company["id"], voucher_id=voucher_id)],
            idempotency_key="h4-adj-readonly-0001",
        ),
    )
    with pytest.raises(AccountingError) as viewer_adjustment:
        service.create_adjustment(
            h4.viewer,
            group["id"],
            AdjustmentCreate(
                period="2026-10",
                kind="elimination",
                description="只读账号尝试新增调整",
                basis_type="intercompany_balance",
                basis_ref="H4-RO-0002",
                lines=[
                    AdjustmentLineInput(
                        statement="balance_sheet",
                        section="asset",
                        line_code="1122",
                        line_name="应收账款",
                        credit_cents=1000,
                    ),
                    AdjustmentLineInput(
                        statement="balance_sheet",
                        section="liability",
                        line_code="2202",
                        line_name="应付账款",
                        debit_cents=1000,
                    ),
                ],
                sources=[
                    AdjustmentSourceInput(company_id=h4.sub_a.company["id"], voucher_id=voucher_id)
                ],
                idempotency_key="h4-adj-readonly-0002",
            ),
        )
    assert viewer_adjustment.value.status == 403

    with pytest.raises(AccountingError) as viewer_workpaper:
        service.create_workpaper(
            h4.viewer,
            group["id"],
            WorkpaperCreate(period="2026-10", idempotency_key="h4-ro-workpaper-0001"),
        )
    assert viewer_workpaper.value.status == 403

    with pytest.raises(AccountingError) as outsider_overview:
        service.get_group(h4.outsider, group["id"])
    assert outsider_overview.value.status == 404
    outsider_view = service.overview(h4.outsider)
    assert outsider_view["groups"] == []
    assert outsider_view["mappings"] == []

    before = {
        "vouchers": _count(h4, "SELECT COUNT(*) FROM vouchers"),
        "report_runs": _count(h4, "SELECT COUNT(*) FROM report_runs"),
        "documents": _count(h4, "SELECT COUNT(*) FROM accounting_documents"),
        "accounts": _count(h4, "SELECT COUNT(*) FROM ledger_accounts"),
        "audit_events": _count(h4, "SELECT COUNT(*) FROM audit_events"),
    }
    workpaper = service.create_workpaper(
        h4.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="h4-ro-workpaper-0002"),
    )
    reviewed = service.review_workpaper(
        h4.manager,
        workpaper["id"],
        ReviewRequest(expected_version=1, decision="approve", note="只读性验证复核"),
    )
    assert reviewed["status"] == "reviewed"
    after = {
        "vouchers": _count(h4, "SELECT COUNT(*) FROM vouchers"),
        "report_runs": _count(h4, "SELECT COUNT(*) FROM report_runs"),
        "documents": _count(h4, "SELECT COUNT(*) FROM accounting_documents"),
        "accounts": _count(h4, "SELECT COUNT(*) FROM ledger_accounts"),
        "audit_events": _count(h4, "SELECT COUNT(*) FROM audit_events"),
    }
    assert before == after
    assert _count(
        h4,
        "SELECT COUNT(*) FROM group_consolidation_events WHERE firm_id=? AND group_id=?",
        (h4.manager.firm_id, group["id"]),
    ) >= 4
    assert service.get_adjustment(h4.viewer, adjustment["id"])["status"] == "draft"

    with pytest.raises(AccountingError) as foreign_adjustment:
        service.get_adjustment(h4.outsider, adjustment["id"])
    assert foreign_adjustment.value.status == 404
    with pytest.raises(AccountingError) as foreign_workpaper:
        service.get_workpaper(h4.outsider, workpaper["id"])
    assert foreign_workpaper.value.status == 404


def test_http_group_consolidation_routes(tmp_path):
    app = create_app(
        tmp_path / "h4-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        headers = _http_auth(client, "accountant")

        created = client.post(
            "/api/group-consolidation/groups",
            headers=headers,
            json={"name": "H4 HTTP 合成集团", "target_standard": "small_enterprise"},
        )
        assert created.status_code == 201, created.text
        group = created.json()
        group_id = group["id"]

        overview = client.get("/api/group-consolidation/overview", headers=headers)
        assert overview.status_code == 200, overview.text
        assert overview.json()["counts"]["groups"] == 1

        scopes = client.get(f"/api/group-consolidation/groups/{group_id}/scopes", headers=headers)
        assert scopes.status_code == 200, scopes.text
        assert scopes.json()["scopes"] == []

        invalid_scope = client.post(
            f"/api/group-consolidation/groups/{group_id}/scopes",
            headers=headers,
            json={"entities": [{"company_id": "no-such-company", "ownership_bp": 10000}]},
        )
        assert invalid_scope.status_code == 422, invalid_scope.text

        workpapers = client.get(
            f"/api/group-consolidation/groups/{group_id}/workpapers", headers=headers
        )
        assert workpapers.status_code == 200, workpapers.text
        assert workpapers.json()["workpapers"] == []

        mappings = client.get("/api/group-consolidation/mappings", headers=headers)
        assert mappings.status_code == 200, mappings.text
        assert mappings.json()["mappings"] == []

        events = client.get(f"/api/group-consolidation/groups/{group_id}/events", headers=headers)
        assert events.status_code == 200, events.text
        assert any(item["action"] == "group.create" for item in events.json()["events"])

        missing = client.get("/api/group-consolidation/groups/missing-group", headers=headers)
        assert missing.status_code == 404, missing.text

        anonymous = client.get("/api/group-consolidation/overview")
        assert anonymous.status_code == 401, anonymous.text
