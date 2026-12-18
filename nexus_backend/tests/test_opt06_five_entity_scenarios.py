"""OPT06 补充专项：五法人内部交易/部分范围、缺报表、跨期与证据分级鉴权。"""

from types import SimpleNamespace

import pytest

import test_h4_group_consolidation as h4mod
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmMemberGrant,
)
from app.group_consolidation.models import (
    AdjustmentCreate,
    AdjustmentLineInput,
    AdjustmentSourceInput,
    GroupCreate,
    MappingCreate,
    PublishRequest,
    ReviewRequest,
    ScopeCreate,
    ScopeEntityInput,
    WorkpaperCreate,
)
from app.reports.service import ReportService
from test_h4_group_consolidation import (
    _first_voucher,
    _formal_opening_std,
    _group_with_scope,
    _make_company,
    _opt06_mapping_lines,
)

h4_fixture = getattr(h4mod.h4, "__wrapped__", h4mod.h4)


def _identity(directory, name):
    person = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
    directory.register_identity(person)
    return person


@pytest.fixture
def h5(tmp_path):
    base = h4_fixture(tmp_path)
    base.sub_d = _make_company(
        base.db,
        base.directory,
        base.accounting,
        base.manager,
        slug="sub-d",
        company_name="OPT06 合成子公司D",
        standard="small_enterprise",
        revenue="400.00",
        tax="52.00",
        expense="90.00",
    )
    return base


def _scope5(h5, *, include_d=True):
    entities = [
        ScopeEntityInput(company_id=h5.parent.company["id"], ownership_bp=10000, note="母公司"),
        ScopeEntityInput(
            company_id=h5.sub_a.company["id"],
            parent_company_id=h5.parent.company["id"],
            ownership_bp=8000,
            note="子公司A",
        ),
        ScopeEntityInput(
            company_id=h5.sub_b.company["id"],
            parent_company_id=h5.parent.company["id"],
            ownership_bp=6000,
            note="子公司B",
        ),
        ScopeEntityInput(
            company_id=h5.sub_c.company["id"],
            parent_company_id=h5.parent.company["id"],
            ownership_bp=6000,
            note="子公司C",
        ),
    ]
    if include_d:
        entities.append(
            ScopeEntityInput(
                company_id=h5.sub_d.company["id"],
                parent_company_id=h5.parent.company["id"],
                ownership_bp=7000,
                note="子公司D",
            )
        )
    return ScopeCreate(entities=entities, note="OPT06 五法人合并范围")


def _create_adjustment(
    h5,
    group,
    *,
    key,
    period="2026-10",
    description,
    basis_type,
    lines,
    sources,
):
    # Grant only for preparation. Later checks must exercise a revoked preparer.
    entities = (h5.parent, h5.sub_a, h5.sub_b, h5.sub_c, h5.sub_d)
    h4mod._grant_adjustment_books(h5, *entities)
    draft = h5.service.create_adjustment(
        h5.preparer,
        group["id"],
        AdjustmentCreate(
            period=period,
            kind="elimination",
            description=description,
            basis_type=basis_type,
            basis_ref=f"OPT06-{key}",
            lines=lines,
            sources=sources,
            idempotency_key=key,
        ),
    )
    for entity in entities:
        h5.directory.revoke_book_member(h5.manager, entity.book["id"], h5.preparer.user_id)
    approved = h5.service.review_adjustment(
        h5.manager,
        draft["id"],
        ReviewRequest(expected_version=1, decision="approve", note="抵销依据充分"),
    )
    assert approved["status"] == "approved"
    return approved


def _balanced_pair(*, amount_cents, company_id=None):
    lines = [
        AdjustmentLineInput(
            statement="balance_sheet",
            section="asset",
            line_code="1122",
            line_name="应收账款",
            credit_cents=amount_cents,
            entity_company_id=company_id,
        ),
        AdjustmentLineInput(
            statement="balance_sheet",
            section="liability",
            line_code="2202",
            line_name="应付账款",
            debit_cents=amount_cents,
            entity_company_id=company_id,
        ),
    ]
    return lines


def _error_code(exc):
    return getattr(exc, "code", None)


def _count(h5, sql, params=()):
    with h5.db.transaction(actor=h5.manager) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def test_opt06_five_entity_internal_transactions_partial_scope_and_regeneration(h5):
    service = h5.service
    company_ids = {
        "parent": h5.parent.company["id"],
        "sub_a": h5.sub_a.company["id"],
        "sub_b": h5.sub_b.company["id"],
        "sub_c": h5.sub_c.company["id"],
        "sub_d": h5.sub_d.company["id"],
    }
    group = service.create_group(
        h5.manager,
        GroupCreate(name="OPT06 五法人集团", target_standard="small_enterprise"),
    )
    scope_v1 = service.create_scope(h5.manager, group["id"], _scope5(h5))
    assert scope_v1["version"] == 1
    mapping = service.create_mapping(
        h5.manager,
        MappingCreate(
            target_standard="small_enterprise",
            lines=_opt06_mapping_lines(),
            note="OPT06 五法人跨准则映射",
        ),
    )
    assert mapping["version"] == 1
    voucher_a = _first_voucher(h5, company_ids["sub_a"])
    voucher_b = _first_voucher(h5, company_ids["sub_b"])
    voucher_d = _first_voucher(h5, company_ids["sub_d"])
    vouchers_before = _count(h5, "SELECT COUNT(*) FROM vouchers")

    # E1：母子公司内部应收应付 5000 抵消
    e1 = _create_adjustment(
        h5,
        group,
        key="opt06-five-e1-0001",
        description="OPT06 内部应收应付抵消",
        basis_type="intercompany_balance",
        lines=_balanced_pair(amount_cents=5000),
        sources=[
            AdjustmentSourceInput(
                company_id=company_ids["sub_a"], voucher_id=voucher_a, note="内部往来来源凭证"
            )
        ],
    )
    # E2：内部交易收入/成本与未实现存货利润差额抵消，利润差额归属 sub_b
    e2 = _create_adjustment(
        h5,
        group,
        key="opt06-five-e2-0001",
        description="OPT06 内部交易收入成本及未实现利润抵消",
        basis_type="intercompany_transaction",
        lines=[
            AdjustmentLineInput(
                statement="profit_statement",
                section="income",
                line_code="6001",
                line_name="主营业务收入",
                debit_cents=10000,
                entity_company_id=company_ids["sub_b"],
            ),
            AdjustmentLineInput(
                statement="profit_statement",
                section="expense",
                line_code="6602",
                line_name="营业成本",
                credit_cents=8000,
                entity_company_id=company_ids["sub_b"],
            ),
            AdjustmentLineInput(
                statement="balance_sheet",
                section="asset",
                line_code="1405",
                line_name="存货",
                credit_cents=2000,
            ),
        ],
        sources=[
            AdjustmentSourceInput(
                company_id=company_ids["sub_b"], voucher_id=voucher_b, note="内部交易来源凭证"
            )
        ],
    )
    # E3：母子公司 sub_d 内部应收应付 3000 抵消（部分范围下将被排除留痕）
    e3 = _create_adjustment(
        h5,
        group,
        key="opt06-five-e3-0001",
        description="OPT06 与子公司D内部应收应付抵消",
        basis_type="intercompany_balance",
        lines=_balanced_pair(amount_cents=3000, company_id=company_ids["sub_d"]),
        sources=[
            AdjustmentSourceInput(
                company_id=company_ids["sub_d"], voucher_id=voucher_d, note="子公司D往来来源凭证"
            )
        ],
    )

    first = service.create_workpaper(
        h5.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="opt06-five-wp-0001"),
    )
    assert first["version"] == 1
    assert first["frozen"] is True
    assert first["freshness"]["fresh"] is True
    assert first["scope_complete"] is True
    assert first["full_group"] is True
    assert "全集团" in first["report_label"]
    assert "不代表全集团" not in first["disclaimer"]
    assert first["disclaimer"]
    summary = first["summary"]
    assert summary["assets_cents"] == 119950
    assert summary["liabilities_cents"] == 32950
    assert summary["equity_cents"] == 0
    assert summary["unclosed_profit_cents"] == 87000
    assert summary["revenue_cents"] == 105000
    assert summary["expense_cents"] == 18000
    assert summary["profit_cents"] == 87000
    assert summary["minority_net_assets_cents"] == 25500
    assert summary["minority_profit_cents"] == 25500
    assert summary["checks_passed"] is True
    content = first["content"]
    assert content["checks"]["all_passed"] is True
    assert content["checks"]["balance_sheet_balanced"] is True
    assert content["excluded_adjustments"] == []
    assert {item["id"] for item in content["adjustments"]} == {e1["id"], e2["id"], e3["id"]}
    assert content["notes"]["completeness"]["complete"] is True
    minority = {item["company_id"]: item for item in content["minority_interests"]}
    assert set(minority) == set(company_ids.values())
    assert minority[company_ids["sub_b"]]["mapped_profit_cents"] == 23000
    assert minority[company_ids["sub_b"]]["profit_adjustment_cents"] == -2000
    assert minority[company_ids["sub_b"]]["adjusted_profit_cents"] == 21000
    assert minority[company_ids["sub_b"]]["adjusted_net_assets_cents"] == 21000
    assert minority[company_ids["sub_b"]]["minority_profit_cents"] == 8400
    assert minority[company_ids["sub_b"]]["minority_net_assets_cents"] == 8400
    assert minority[company_ids["sub_d"]]["mapped_profit_cents"] == 31000
    assert minority[company_ids["sub_d"]]["minority_profit_cents"] == 9300
    assert minority[company_ids["sub_d"]]["minority_net_assets_cents"] == 9300
    assert minority[company_ids["sub_a"]]["minority_profit_cents"] == 3000
    assert minority[company_ids["sub_c"]]["minority_profit_cents"] == 4800

    manifest = first["manifest"]
    assert {item["company_id"] for item in manifest["reports"]} == set(company_ids.values())
    assert len(manifest["reports"]) == 5
    assert len(manifest["ledger_books"]) == 5
    assert {item["company_id"] for item in manifest["ledger_books"]} == set(company_ids.values())
    assert {item["adjustment_id"] for item in manifest["vouchers"]} == {
        e1["id"],
        e2["id"],
        e3["id"],
    }
    assert {item["voucher_id"] for item in manifest["vouchers"]} == {
        voucher_a,
        voucher_b,
        voucher_d,
    }
    assert manifest["completeness"]["complete"] is True
    assert manifest["completeness"]["excluded"] == []

    # 范围 v2：移出 sub_d，旧稿失效且历史调整仅留痕
    scope_v2 = service.create_scope(h5.manager, group["id"], _scope5(h5, include_d=False))
    assert scope_v2["version"] == 2
    stale_first = service.get_workpaper(h5.manager, first["id"])
    assert stale_first["freshness"]["fresh"] is False
    assert stale_first["freshness"]["state"] == "stale"
    codes = [item["code"] for item in stale_first["freshness"]["reasons"]]
    assert "scope_changed" in codes
    assert "adjustment_changed" not in codes
    scope_reason = next(
        item for item in stale_first["freshness"]["reasons"] if item["code"] == "scope_changed"
    )
    assert scope_reason["details"]["previous_scope_version"] == 1
    assert scope_reason["details"]["current_scope_version"] == 2
    assert scope_reason["responsible"][0]["user_id"] == h5.manager.user_id
    action = stale_first["freshness"]["action"]
    assert action["kind"] == "regenerate_workpaper"
    assert any("重新生成底稿" in step for step in action["steps"])

    with pytest.raises(AccountingError) as stale_review:
        service.review_workpaper(
            h5.manager,
            first["id"],
            ReviewRequest(expected_version=1, decision="approve", note="范围变化后尝试复核旧稿"),
        )
    assert stale_review.value.status == 409
    assert _error_code(stale_review.value) == "WORKPAPER_STALE"
    assert "重新生成底稿" in stale_review.value.detail
    assert "合并范围" in stale_review.value.detail
    assert stale_first["status"] == "draft"
    assert stale_first["reviewed_by"] is None

    second = service.create_workpaper(
        h5.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="opt06-five-wp-0002"),
    )
    assert second["version"] == 2
    assert second["scope_version"] == 2
    assert second["supersedes_id"] == first["id"]
    assert second["freshness"]["fresh"] is True
    assert second["scope_complete"] is False
    assert second["full_group"] is False
    assert "不代表全集团" in second["disclaimer"]
    assert "不代表全集团" in second["report_label"]
    partial_summary = second["summary"]
    assert partial_summary["assets_cents"] == 77750
    assert partial_summary["liabilities_cents"] == 21750
    assert partial_summary["unclosed_profit_cents"] == 56000
    assert partial_summary["revenue_cents"] == 65000
    assert partial_summary["expense_cents"] == 9000
    assert partial_summary["profit_cents"] == 56000
    assert partial_summary["minority_net_assets_cents"] == 16200
    assert partial_summary["minority_profit_cents"] == 16200
    partial_content = second["content"]
    assert {item["id"] for item in partial_content["adjustments"]} == {e1["id"], e2["id"]}
    assert len(partial_content["excluded_adjustments"]) == 1
    excluded_e3 = partial_content["excluded_adjustments"][0]
    assert excluded_e3["id"] == e3["id"]
    assert excluded_e3["reason"] == "member_out_of_scope"
    assert excluded_e3["out_of_scope_companies"] == [company_ids["sub_d"]]
    assert {item["user_id"] for item in excluded_e3["responsible"]} == {
        h5.preparer.user_id,
        h5.manager.user_id,
    }
    assert {item["role"] for item in excluded_e3["responsible"]} == {
        "调整编制人",
        "调整复核人",
        "范围版本创建人",
    }
    assert partial_content["notes"]["completeness"]["complete"] is False
    assert {
        item["company_id"] for item in partial_content["notes"]["completeness"]["excluded"]
    } == {company_ids["sub_d"]}
    partial_manifest = second["manifest"]
    assert {item["company_id"] for item in partial_manifest["reports"]} == {
        company_ids["parent"],
        company_ids["sub_a"],
        company_ids["sub_b"],
        company_ids["sub_c"],
    }
    assert {item["company_id"] for item in partial_manifest["ledger_books"]} == {
        company_ids["parent"],
        company_ids["sub_a"],
        company_ids["sub_b"],
        company_ids["sub_c"],
    }
    assert {item["id"] for item in partial_manifest["adjustments"]} == {e1["id"], e2["id"]}
    assert {item["id"] for item in partial_manifest["excluded_adjustments"]} == {e3["id"]}
    assert {item["voucher_id"] for item in partial_manifest["vouchers"]} == {
        voucher_a,
        voucher_b,
    }
    superseded_first = service.get_workpaper(h5.manager, first["id"])
    assert superseded_first["status"] == "superseded"

    reviewed_second = service.review_workpaper(
        h5.manager,
        second["id"],
        ReviewRequest(expected_version=2, decision="approve", note="部分范围底稿复核通过"),
    )
    assert reviewed_second["status"] == "reviewed"
    published_second = service.publish_workpaper(
        h5.manager,
        second["id"],
        PublishRequest(expected_version=2, note="部分范围底稿发布"),
    )
    assert published_second["published"] is True
    assert published_second["full_group"] is False
    assert "不代表全集团" in published_second["disclaimer"]

    # 部分范围底稿已发布后，若移出成员重新纳入范围，旧稿仍须失效并阻止导出
    scope_v3 = service.create_scope(h5.manager, group["id"], _scope5(h5, include_d=True))
    assert scope_v3["version"] == 3
    stale_second = service.get_workpaper(h5.manager, second["id"])
    assert stale_second["freshness"]["fresh"] is False
    assert "scope_changed" in [item["code"] for item in stale_second["freshness"]["reasons"]]
    assert stale_second["published"] is True
    with pytest.raises(AccountingError) as stale_export:
        service.export_workpaper(h5.preparer, second["id"])
    assert stale_export.value.status == 409
    assert _error_code(stale_export.value) == "WORKPAPER_STALE"
    assert "重新生成底稿" in stale_export.value.detail

    third = service.create_workpaper(
        h5.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="opt06-five-wp-0003"),
    )
    assert third["version"] == 3
    assert third["scope_version"] == 3
    assert third["supersedes_id"] == second["id"]
    assert third["freshness"]["fresh"] is True
    assert third["scope_complete"] is True
    assert third["full_group"] is True
    assert "全集团" in third["report_label"]
    assert "不代表全集团" not in third["disclaimer"]
    assert third["summary"] == first["summary"]
    assert {item["id"] for item in third["content"]["adjustments"]} == {
        e1["id"],
        e2["id"],
        e3["id"],
    }
    assert third["content"]["excluded_adjustments"] == []
    assert {item["id"] for item in third["manifest"]["adjustments"]} == {
        e1["id"],
        e2["id"],
        e3["id"],
    }
    assert {item["company_id"] for item in third["manifest"]["reports"]} == set(
        company_ids.values()
    )
    reviewed_third = service.review_workpaper(
        h5.manager,
        third["id"],
        ReviewRequest(expected_version=3, decision="approve", note="全集团底稿复核通过"),
    )
    assert reviewed_third["status"] == "reviewed"
    published_third = service.publish_workpaper(
        h5.manager,
        third["id"],
        PublishRequest(expected_version=3, note="全集团底稿发布"),
    )
    assert published_third["published"] is True
    exported = service.export_workpaper(h5.preparer, third["id"])
    assert exported["full_group"] is True
    assert exported["scope_complete"] is True
    assert "不代表全集团" not in exported["disclaimer"]
    assert exported["manifest_sha256"] == third["manifest_sha256"]
    assert _count(h5, "SELECT COUNT(*) FROM vouchers") == vouchers_before
    with h5.db.transaction(actor=h5.manager) as conn:
        statuses = {
            row["id"]: row["status"]
            for row in conn.execute(
                "SELECT id, status FROM group_consolidation_workpapers WHERE group_id=?",
                (group["id"],),
            )
        }
    assert statuses == {
        first["id"]: "superseded",
        second["id"]: "superseded",
        third["id"]: "reviewed",
    }

    # ---- 汇总 / 成员明细 / 原件下载分别鉴权 ----
    summary_view = service.get_workpaper_summary(h5.viewer, third["id"])
    assert summary_view["id"] == third["id"]
    assert summary_view["summary"] == third["summary"]
    assert summary_view["freshness"]["fresh"] is True
    assert summary_view["full_group"] is True
    for forbidden in ("content", "manifest", "entities", "adjustments"):
        assert forbidden not in summary_view
    with pytest.raises(AccountingError) as outsider_summary:
        service.get_workpaper_summary(h5.outsider, third["id"])
    assert outsider_summary.value.status in (403, 404)

    entity_detail = service.get_workpaper_entity(h5.manager, third["id"], company_ids["sub_a"])
    assert entity_detail["company_id"] == company_ids["sub_a"]
    assert entity_detail["report_version"] == 1
    assert entity_detail["freshness"]["fresh"] is True
    assert entity_detail["mapped"]["balance_sheet"]["assets_cents"] == 22600
    own_view = service.get_workpaper_entity(h5.sub_a.viewer, third["id"], company_ids["sub_a"])
    assert own_view["company_id"] == company_ids["sub_a"]
    for actor in (h5.viewer, h5.preparer, h5.reviewer):
        with pytest.raises(AccountingError) as firm_denied:
            service.get_workpaper_entity(actor, third["id"], company_ids["sub_a"])
        assert firm_denied.value.status == 403
    with pytest.raises(AccountingError) as cross_entity:
        service.get_workpaper_entity(h5.sub_a.viewer, third["id"], company_ids["sub_b"])
    assert cross_entity.value.status == 403
    with pytest.raises(AccountingError) as outsider_entity:
        service.get_workpaper_entity(h5.outsider, third["id"], company_ids["sub_a"])
    assert outsider_entity.value.status in (403, 404)
    with pytest.raises(AccountingError) as unknown_entity:
        service.get_workpaper_entity(h5.manager, third["id"], "not-a-member-company")
    assert unknown_entity.value.status == 404

    report_entries = {item["company_id"]: item for item in third["manifest"]["reports"]}
    sub_a_report_id = report_entries[company_ids["sub_a"]]["report_id"]
    sub_b_report_id = report_entries[company_ids["sub_b"]]["report_id"]
    sub_a_report = service.get_workpaper_report_original(h5.manager, third["id"], sub_a_report_id)
    assert sub_a_report["report_id"] == sub_a_report_id
    assert sub_a_report["company_id"] == company_ids["sub_a"]
    assert (
        sub_a_report["content_hash"] == report_entries[company_ids["sub_a"]]["report_content_hash"]
    )
    assert len(sub_a_report["original_sha256"]) == 64
    assert "balance_sheet" in sub_a_report["content"]
    assert "profit_statement" in sub_a_report["content"]
    own_report = service.get_workpaper_report_original(
        h5.sub_a.viewer, third["id"], sub_a_report_id
    )
    assert own_report["original_sha256"] == sub_a_report["original_sha256"]
    for actor in (h5.viewer, h5.preparer, h5.reviewer):
        with pytest.raises(AccountingError) as report_denied:
            service.get_workpaper_report_original(actor, third["id"], sub_a_report_id)
        assert report_denied.value.status == 403
    with pytest.raises(AccountingError) as cross_report:
        service.get_workpaper_report_original(h5.sub_a.viewer, third["id"], sub_b_report_id)
    assert cross_report.value.status == 403
    with pytest.raises(AccountingError) as outsider_report:
        service.get_workpaper_report_original(h5.outsider, third["id"], sub_a_report_id)
    assert outsider_report.value.status in (403, 404)
    with pytest.raises(AccountingError) as unknown_report:
        service.get_workpaper_report_original(h5.manager, third["id"], "not-a-report")
    assert unknown_report.value.status == 404

    voucher_original = service.get_workpaper_voucher_original(h5.manager, third["id"], voucher_a)
    assert voucher_original["workpaper_id"] == third["id"]
    assert voucher_original["voucher"]["id"] == voucher_a
    assert voucher_original["voucher"]["company_id"] == company_ids["sub_a"]
    assert len(voucher_original["lines"]) >= 2
    assert len(voucher_original["original_sha256"]) == 64
    assert "document" in voucher_original
    own_voucher = service.get_workpaper_voucher_original(h5.sub_a.viewer, third["id"], voucher_a)
    assert own_voucher["original_sha256"] == voucher_original["original_sha256"]
    for actor in (h5.viewer, h5.preparer, h5.reviewer):
        with pytest.raises(AccountingError) as voucher_denied:
            service.get_workpaper_voucher_original(actor, third["id"], voucher_a)
        assert voucher_denied.value.status == 403
    with pytest.raises(AccountingError) as cross_voucher:
        service.get_workpaper_voucher_original(h5.sub_a.viewer, third["id"], voucher_d)
    assert cross_voucher.value.status == 403
    sub_d_voucher = service.get_workpaper_voucher_original(h5.sub_d.viewer, third["id"], voucher_d)
    assert sub_d_voucher["voucher"]["company_id"] == company_ids["sub_d"]
    with pytest.raises(AccountingError) as cross_voucher_other:
        service.get_workpaper_voucher_original(h5.sub_d.viewer, third["id"], voucher_a)
    assert cross_voucher_other.value.status == 403
    with pytest.raises(AccountingError) as outsider_voucher:
        service.get_workpaper_voucher_original(h5.outsider, third["id"], voucher_a)
    assert outsider_voucher.value.status in (403, 404)
    with pytest.raises(AccountingError) as unknown_voucher:
        service.get_workpaper_voucher_original(h5.manager, third["id"], "not-a-voucher")
    assert unknown_voucher.value.status == 404


def _bare_company(h5, *, slug, company_name):
    company = h5.directory.create_company(h5.manager, CompanyCreate(name=company_name))
    book = h5.accounting.create_book(
        h5.manager,
        BookCreate(name=f"{company_name}账套", period="2026-10", company_id=company["id"]),
    )
    return SimpleNamespace(company=company, book=book, slug=slug)


def _draft_report_company(h5, *, slug, company_name):
    base = _bare_company(h5, slug=slug, company_name=company_name)
    person = _identity(h5.directory, f"opt06-{slug}-reviewer")
    h5.directory.grant_firm_member(h5.manager, FirmMemberGrant(email=person.email, role="reviewer"))
    h5.directory.grant_book_member(
        h5.manager, base.book["id"], person.user_id, BookMemberGrant(role="reviewer")
    )
    reviewer = Actor(person.user_id, h5.manager.firm_id)
    _formal_opening_std(h5.db, h5.manager, reviewer, base.book, "small_enterprise")
    created = ReportService(h5.db).create(h5.manager, base.book["id"], "2026-10")
    report = created["report"]
    assert report["status"] == "draft"
    base.reviewer = reviewer
    base.report = report
    return base


def test_opt06_missing_or_draft_report_blocks_workpaper_without_side_effects(h5):
    service = h5.service
    healthy_group, _ = _group_with_scope(h5)
    healthy = service.create_workpaper(
        h5.preparer,
        healthy_group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="opt06-missing-healthy-0001"),
    )
    assert healthy["freshness"]["fresh"] is True

    reportless = _bare_company(h5, slug="no-report", company_name="OPT06 缺报表公司")
    draft_only = _draft_report_company(h5, slug="draft-report", company_name="OPT06 仅草稿报表公司")
    vouchers_before = _count(h5, "SELECT COUNT(*) FROM vouchers")

    def scenario(name, member, member_note, expected_name):
        group = service.create_group(
            h5.manager,
            GroupCreate(name=name, target_standard="small_enterprise"),
        )
        scope = service.create_scope(
            h5.manager,
            group["id"],
            ScopeCreate(
                entities=[
                    ScopeEntityInput(
                        company_id=h5.parent.company["id"], ownership_bp=10000, note="母公司"
                    ),
                    ScopeEntityInput(
                        company_id=h5.sub_a.company["id"],
                        parent_company_id=h5.parent.company["id"],
                        ownership_bp=8000,
                        note="子公司A",
                    ),
                    ScopeEntityInput(
                        company_id=member.company["id"],
                        parent_company_id=h5.parent.company["id"],
                        ownership_bp=6000,
                        note=member_note,
                    ),
                ],
                note=f"{name}合并范围",
            ),
        )
        assert scope["version"] == 1
        with h5.db.transaction(actor=h5.manager) as conn:
            events_before = conn.execute(
                "SELECT COUNT(*) FROM group_consolidation_events WHERE group_id=?",
                (group["id"],),
            ).fetchone()[0]
        with pytest.raises(AccountingError) as blocked:
            service.create_workpaper(
                h5.preparer,
                group["id"],
                WorkpaperCreate(
                    period="2026-10", idempotency_key=f"opt06-missing-{member.slug}-0001"
                ),
            )
        assert blocked.value.status == 409
        assert "缺少已复核或已发布的正式报表" in blocked.value.detail
        assert expected_name in blocked.value.detail
        assert "（2026-10）" in blocked.value.detail
        with h5.db.transaction(actor=h5.manager) as conn:
            rows = conn.execute(
                "SELECT COUNT(*) FROM group_consolidation_workpapers WHERE group_id=?",
                (group["id"],),
            ).fetchone()[0]
            events_after = conn.execute(
                "SELECT COUNT(*) FROM group_consolidation_events WHERE group_id=?",
                (group["id"],),
            ).fetchone()[0]
        assert rows == 0
        assert events_after == events_before
        return group

    scenario(
        "OPT06 缺报表检验集团",
        reportless,
        "无报表公司",
        "OPT06 缺报表公司",
    )
    scenario(
        "OPT06 仅草稿报表检验集团",
        draft_only,
        "仅草稿报表公司",
        "OPT06 仅草稿报表公司",
    )

    # 失败路径不得影响其他集团的有效底稿、不得改状态、不新增凭证
    healthy_after = service.get_workpaper(h5.manager, healthy["id"])
    assert healthy_after["freshness"]["fresh"] is True
    assert healthy_after["status"] == "draft"
    assert healthy_after["version"] == 1
    assert _count(h5, "SELECT COUNT(*) FROM vouchers") == vouchers_before
    assert _count(h5, "SELECT COUNT(*) FROM group_consolidation_workpapers") == 1
    # 仅草稿报表不得当作正式报表，且草稿本身未被篡改
    with h5.db.transaction(actor=h5.manager) as conn:
        row = conn.execute(
            "SELECT status, reviewed_by FROM report_runs WHERE id=?",
            (draft_only.report["id"],),
        ).fetchone()
    assert row["status"] == "draft"
    assert row["reviewed_by"] is None
    assert h5.sub_a.reviewer.user_id != h5.manager.user_id


def test_opt06_cross_period_reports_and_adjustments_stay_period_bound(h5):
    service = h5.service
    group, _ = _group_with_scope(h5)
    first = service.create_workpaper(
        h5.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="opt06-period-wp-0001"),
    )
    assert first["freshness"]["fresh"] is True
    voucher_a = _first_voucher(h5, h5.sub_a.company["id"])
    voucher_b = _first_voucher(h5, h5.sub_b.company["id"])

    # 2026-11 的已批准抵销调整引用 2026-10 凭证：不得令 2026-10 底稿失效
    november_adjustment = _create_adjustment(
        h5,
        group,
        key="opt06-period-nov-0001",
        period="2026-11",
        description="OPT06 十一月跨期抵销调整",
        basis_type="intercompany_balance",
        lines=_balanced_pair(amount_cents=5000),
        sources=[
            AdjustmentSourceInput(
                company_id=h5.sub_a.company["id"], voucher_id=voucher_a, note="十一月调整来源"
            )
        ],
    )
    first_after_november = service.get_workpaper(h5.manager, first["id"])
    assert first_after_november["freshness"]["fresh"] is True
    assert first_after_november["status"] == "draft"
    assert all(
        item["code"] != "adjustment_changed"
        for item in first_after_november["freshness"]["reasons"]
    )

    # 2026-11 没有正式报表：不能借用 2026-10 报表生成十一月底稿
    vouchers_before = _count(h5, "SELECT COUNT(*) FROM vouchers")
    with pytest.raises(AccountingError) as november:
        service.create_workpaper(
            h5.preparer,
            group["id"],
            WorkpaperCreate(period="2026-11", idempotency_key="opt06-period-wp-0002"),
        )
    assert november.value.status == 409
    assert "缺少已复核或已发布的正式报表" in november.value.detail
    assert "（2026-11）" in november.value.detail
    assert any(
        name in november.value.detail
        for name in ("H4 合成母公司", "H4 合成子公司A", "H4 合成子公司B")
    )
    assert service.list_workpapers(h5.preparer, group["id"], period="2026-11")["workpapers"] == []
    with pytest.raises(AccountingError) as september:
        service.create_workpaper(
            h5.preparer,
            group["id"],
            WorkpaperCreate(period="2026-09", idempotency_key="opt06-period-wp-0003"),
        )
    assert september.value.status == 409
    assert "（2026-09）" in september.value.detail
    assert (
        _count(
            h5,
            "SELECT COUNT(*) FROM group_consolidation_workpapers WHERE group_id=? AND period IN ('2026-11','2026-09')",
            (group["id"],),
        )
        == 0
    )
    assert _count(h5, "SELECT COUNT(*) FROM vouchers") == vouchers_before
    still_first = service.get_workpaper(h5.manager, first["id"])
    assert still_first["status"] == "draft"
    assert still_first["freshness"]["fresh"] is True
    assert still_first["version"] == 1

    # 2026-10 的调整才会令 2026-10 底稿失效，且重生成只吸收本期调整
    october_adjustment = _create_adjustment(
        h5,
        group,
        key="opt06-period-oct-0001",
        period="2026-10",
        description="OPT06 十月抵销调整",
        basis_type="intercompany_balance",
        lines=_balanced_pair(amount_cents=3000),
        sources=[
            AdjustmentSourceInput(
                company_id=h5.sub_b.company["id"], voucher_id=voucher_b, note="十月调整来源"
            )
        ],
    )
    stale = service.get_workpaper(h5.manager, first["id"])
    assert stale["freshness"]["fresh"] is False
    adjustment_reason = next(
        item for item in stale["freshness"]["reasons"] if item["code"] == "adjustment_changed"
    )
    added_ids = {item["adjustment_id"] for item in adjustment_reason["details"]["added"]}
    assert october_adjustment["id"] in added_ids
    assert november_adjustment["id"] not in added_ids
    assert november_adjustment["id"] != october_adjustment["id"]

    second = service.create_workpaper(
        h5.preparer,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="opt06-period-wp-0004"),
    )
    assert second["version"] == 2
    assert second["period"] == "2026-10"
    assert second["supersedes_id"] == first["id"]
    assert second["freshness"]["fresh"] is True
    assert {item["id"] for item in second["content"]["adjustments"]} == {october_adjustment["id"]}
    assert second["content"]["excluded_adjustments"] == []
    assert {item["id"] for item in second["manifest"]["adjustments"]} == {october_adjustment["id"]}
    assert [item["voucher_id"] for item in second["manifest"]["vouchers"]] == [voucher_b]
    report_ids = [item["report_id"] for item in second["manifest"]["reports"]]
    with h5.db.transaction(actor=h5.manager) as conn:
        report_periods = {
            row["period"]
            for row in conn.execute(
                "SELECT period FROM report_runs WHERE id IN ("
                + ",".join("?" for _ in report_ids)
                + ")",
                tuple(report_ids),
            )
        }
    assert report_periods == {"2026-10"}
    assert second["summary"]["assets_cents"] == 67800 - 3000
    assert second["summary"]["liabilities_cents"] == 21800 - 3000
    assert second["summary"]["profit_cents"] == 46000
    # 夹具还有未纳入的 sub_c/sub_d，声明必须明确不代表全集团
    assert "不代表全集团" in second["disclaimer"]
    superseded_first = service.get_workpaper(h5.manager, first["id"])
    assert superseded_first["status"] == "superseded"
    assert first["content"]["period"] == "2026-10"
    assert {item["id"] for item in first["content"]["adjustments"]} == set()
