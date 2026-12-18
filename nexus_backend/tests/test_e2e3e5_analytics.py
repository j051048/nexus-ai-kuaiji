"""E2/E3/E5：发票池↔OA↔凭证、业务↔账面↔开票↔申报、多维经营分析与日报月报。

全部使用合成数据；三个服务只读，不修改发票、报销、凭证、申报、账簿任何状态，
金额逐分核对，可下钻原文/凭证，按公司与期间隔离。
"""

import pytest

from app.accounting.domain import AccountingError
from app.analytics.service import AnalyticsService
from app.ledgers.models import (
    EntityCreate,
    TransportAssignmentCreate,
    TransportRelationCreate,
    TransportSubjectCreate,
)
from app.ledgers.service import LedgersService
from app.main import create_app
from app.opening.models import AccountCreate, MappingCreate
from app.opening.service import OpeningService
from app.posting.models import ManualLine, ManualVoucher, OpeningBind
from app.posting.service import PostingService
from app.tax.fees import TaxFeeService
from app.tax.leases import (
    LeaseConfirmation,
    LeaseCreate,
    LeasePolicy,
    LeaseRecognition,
    LeaseService,
)
from app.tax.sources import TaxSourceAdapter
from app.tax_workbench.service import TaxWorkbenchService
from review_policy_fixtures import post_reviewed_manual
from test_business import approved, business  # noqa: F401  (pytest fixture re-export)
from test_p1_01_document_chain import _http_auth, _http_client
from test_posting_service import frozen_opening
from test_tax04_sources import xlsx
from test_tax06_fees import COLS, ROWS
from test_tax_workpaper import invoices, profile, row, tax  # noqa: F401

PERIOD = "2026-10"
AS_OF = "2026-11-20"

FEE_POLICY = {
    "version": "fee-v1",
    "driver_receivable_account": "1122",
    "vehicle_revenue_account": "6001",
}
LEASE_POLICY = LeasePolicy(version="lease-v1", revenue_account="6001")

VAT_E3_TEMPLATE = {
    "template_key": "vat-e3",
    "tax_kind": "vat",
    "name": "增值税申报表（E3 合成模板）",
    "effective_from": "2026-01",
    "total_line_code": "VAT-TOTAL",
    "lines": [
        {
            "code": "OUTPUT-NET",
            "label": "应征增值税不含税销售额（销项）",
            "source": "output_net",
            "sign": 1,
        },
        {"code": "VAT-TOTAL", "label": "本期应纳税额合计", "source": "tax", "sign": 1},
    ],
    "citation": "合成测试模板，依据内部申报口径文档",
    "reason": "建立 E3 合成增值税申报模板",
}


def _snapshot(case):
    """Read-only proof: capture every business table before/after analytics reads."""
    tables = (
        "invoice_import_batches",
        "business_events",
        "business_attachments",
        "business_mappings",
        "oa_approval_snapshots",
        "payment_ledger_entries",
        "drafts",
        "vouchers",
        "voucher_lines",
        "voucher_sources",
        "tax_return_runs",
        "tax_workpapers",
        "tax_fee_batches",
        "fee_receivable_items",
        "lease_contracts",
        "lease_plan_rows",
        "audit_events",
        "ledger_accounts",
        "ledger_account_versions",
        "ledger_account_mappings",
    )
    snapshot = {}
    with case.db.transaction() as conn:
        for table in tables:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not exists:
                continue
            snapshot[table] = [
                dict(item)
                for item in conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            ]
    return snapshot


def _invoice(number, seller, amount, tax, day, **extra):
    return {
        "date": f"2026-10-{day}",
        "direction": "input",
        "number": number,
        "seller": seller,
        "amount_cents": amount,
        "tax_cents": tax,
        "total_cents": amount + tax,
        **extra,
    }


def _masters(case):
    ledger = LedgersService(case.db)

    def mapping(subject):
        entity = ledger.create_entity(
            case.manager,
            case.book["id"],
            EntityCreate(
                kind="counterparty" if subject["kind"] == "driver" else "project",
                code="TAXI-" + subject["external_id"],
                name=subject["display_name"] + "核算主体",
            ),
        )
        ledger.create_transport_relation(
            case.manager,
            case.book["id"],
            TransportRelationCreate(
                subject_id=subject["id"],
                target_id=entity["id"],
                contract_external_id="C1",
                operating_right="E5 合成规费测试已核定映射",
                valid_from="2026-10-01",
                valid_to=None,
            ),
        )
        return entity

    driver = ledger.create_transport_subject(
        case.manager,
        case.book["id"],
        TransportSubjectCreate(kind="driver", external_id="D1", display_name="张师傅"),
    )
    vehicle = ledger.create_transport_subject(
        case.manager,
        case.book["id"],
        TransportSubjectCreate(kind="vehicle", external_id="V1", display_name="京A1"),
    )
    driver2 = ledger.create_transport_subject(
        case.manager,
        case.book["id"],
        TransportSubjectCreate(kind="driver", external_id="D2", display_name="李师傅"),
    )
    vehicle2 = ledger.create_transport_subject(
        case.manager,
        case.book["id"],
        TransportSubjectCreate(kind="vehicle", external_id="V2", display_name="京A2"),
    )
    for subject in (driver, vehicle, driver2, vehicle2):
        mapping(subject)
    for vehicle_item, driver_item, valid_from, valid_to in (
        (vehicle, driver, "2026-10-01", "2026-10-03"),
        (vehicle2, driver2, "2026-10-01", "2026-10-03"),
    ):
        ledger.create_transport_assignment(
            case.manager,
            case.book["id"],
            TransportAssignmentCreate(
                vehicle_id=vehicle_item["id"],
                driver_id=driver_item["id"],
                shift="full",
                contract_external_id="C1",
                valid_from=valid_from,
                valid_to=valid_to,
            ),
        )
    return driver, vehicle, driver2, vehicle2


def _fee_source(case):
    return TaxSourceAdapter(case.db).import_source(
        case.manager,
        case.book["id"],
        filename="规费.xlsx",
        data=xlsx({"运输明细": ROWS}),
        source_system="客户运输台账",
        external_id="S-FEE-E5",
        version=1,
        sheet_name="运输明细",
        column_map=COLS,
        rule_version="tax-source-v1",
    )


def _reviewed_fee_batch(case):
    ledger = LedgersService(case.db)
    driver, vehicle, driver2, vehicle2 = _masters(case)
    ledger.create_transport_assignment(
        case.manager,
        case.book["id"],
        TransportAssignmentCreate(
            vehicle_id=vehicle2["id"],
            driver_id=driver2["id"],
            shift="full",
            contract_external_id="C1",
            valid_from="2026-10-05",
            valid_to="2026-10-05",
        ),
    )
    source = _fee_source(case)
    service = TaxFeeService(case.db)
    batch = service.generate(
        case.manager,
        case.book["id"],
        period=PERIOD,
        source_file_ids=[source["id"]],
        policy=FEE_POLICY,
    )
    reviewed = service.review(
        case.actors["accountant"],
        case.book["id"],
        batch["id"],
        expected_version=1,
        reason="E5 独立复核",
    )
    assert reviewed["status"] == "reviewed"
    return driver, vehicle, driver2, vehicle2, reviewed


def _lease_for_vehicle(case, vehicle_external_id, *, monthly="1000.00"):
    from decimal import Decimal

    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO accounts(book_id,code,name,active) VALUES(?,?,?,1)",
            (case.book["id"], "2203", "预收账款"),
        )
    service = LeaseService(case.db)
    contract = service.create(
        case.manager,
        case.book["id"],
        LeaseCreate(
            customer_name="虚构客运客户",
            customer_external_id="CUS-LEASE-E5",
            vehicle_external_id=vehicle_external_id,
            start_period="2026-10",
            end_period="2026-12",
            monthly=monthly,
        ),
    )
    for kind, amount, reference in (
        ("receipt", str(Decimal(monthly) + 200), "BANK-E5-1"),
        ("business", monthly, "SERVICE-E5-1"),
        ("invoice", monthly, "INV-E5-1"),
    ):
        service.confirm(
            case.manager,
            case.book["id"],
            contract["id"],
            LeaseConfirmation(kind=kind, period=PERIOD, amount=amount, reference=reference),
        )
    view = service.recognize(
        case.manager,
        case.book["id"],
        contract["id"],
        LeaseRecognition(period=PERIOD, policy=LEASE_POLICY, reason="按合同与业务确认确认收入"),
    )
    october = [
        item for item in view["plan"] if item["period"] == PERIOD and item["kind"] == "revenue"
    ][0]
    assert october["status"] == "recognized" and october["advance_cents"] == int(
        Decimal(monthly) * 100
    )
    return view


def test_e2_invoice_oa_voucher_three_way_reconciliation(tax):
    case = tax
    service = AnalyticsService(case.db)
    book_id = case.book["id"]

    invoices(
        case,
        [
            _invoice("INV-001", "耗材商店", 3000, 390, "03"),
            _invoice("INV-002", "办公用品店", 2000, 260, "04"),
            _invoice("INV-001", "耗材商店", 3000, 390, "05"),
            _invoice("INV-003", "未报销供方", 1000, 130, "06"),
        ],
    )
    approved(
        case,
        description="垫付办公耗材",
        counterparty="耗材商店",
        amount="33.90",
        occurred_on="2026-10-03",
    )
    approved(
        case,
        description="报销办公用品",
        counterparty="办公用品店",
        amount="25.00",
        occurred_on="2026-10-04",
    )
    approved(
        case,
        description="报销打印耗材",
        counterparty="不存在的供方",
        amount="11.30",
        occurred_on="2026-10-06",
    )

    before = _snapshot(case)
    result = service.reimbursement_recon(case.manager, book_id, PERIOD, as_of=AS_OF)
    assert _snapshot(case) == before

    assert result["mode"] == "read_only"
    assert result["book"]["id"] == book_id
    assert result["period"] == PERIOD and result["as_of"] == AS_OF

    # 重复票号只标记后出现的一行，不逐行把所有同号发票都判为重复。
    duplicates = [item for item in result["invoices"] if item["duplicate"]]
    assert len(duplicates) == 1
    assert duplicates[0]["number"] == "INV-001" and duplicates[0]["line"] == 3
    assert duplicates[0]["duplicate_source"] == "repeated_key"
    active = [
        item
        for item in result["invoices"]
        if item["direction"] == "input"
        and item["in_period"]
        and not item["void"]
        and not item["duplicate"]
    ]
    assert [item["number"] for item in active] == ["INV-001", "INV-002", "INV-003"]
    assert result["totals"]["active_invoices"] == 3
    assert result["totals"]["active_total_cents"] == 6780

    by_number = {item["number"]: item for item in active}
    matched_invoice = by_number["INV-001"]
    assert matched_invoice["matched"] is True
    assert matched_invoice["reimbursed"] is True
    assert matched_invoice["paid"] is False
    assert matched_invoice["booked"] is False
    assert matched_invoice["age_days"] == 48
    assert matched_invoice["aging_bucket"] == "days_31_60"
    assert matched_invoice["booking"]["accrual_state"] == "not_accrued"
    assert matched_invoice["original_url"] == (
        f"/api/books/{book_id}/invoice-imports/batch-1/original"
    )
    assert by_number["INV-002"]["matched"] is True
    assert by_number["INV-003"]["matched"] is False

    records = {item["title"]: item for item in result["records"]["oa_events"]}
    assert set(records) == {"垫付办公耗材", "报销办公用品", "报销打印耗材"}
    exact = records["垫付办公耗材"]
    assert exact["links"][0]["basis"] == "composite_exact"
    assert exact["links"][0]["amount_matches"] is True
    assert exact["difference_ids"] == []
    mismatch = records["报销办公用品"]
    assert mismatch["links"][0]["basis"] == "composite_amount_mismatch"
    assert mismatch["links"][0]["amount_matches"] is False
    assert len(mismatch["difference_ids"]) == 1
    missing = records["报销打印耗材"]
    assert missing["links"] == []
    assert len(missing["difference_ids"]) == 1
    diff_types = [item["type"] for item in result["differences"]["items"]]
    assert diff_types.count("record_without_invoice") == 1
    assert diff_types.count("record_amount_mismatch") == 1
    assert diff_types.count("duplicate_invoice") == 1
    assert diff_types.count("unreimbursed_invoice") == 1
    assert diff_types.count("unbooked_invoice") == 3

    sets = {category: len(items) for category, items in result["differences"]["sets"].items()}
    assert sets == {
        "duplicate": 1,
        "unreimbursed": 1,
        "unbooked": 3,
        "amount_mismatch": 1,
        "invoice_missing": 1,
        "ambiguous": 0,
    }
    assert result["totals"]["difference_count"] == 7
    assert result["totals"]["blocking_differences"] == result["differences"]["blocking_count"] == 2
    assert result["totals"]["claims"] == 3
    assert result["totals"]["booked_invoices"] == 0
    assert result["totals"]["unbooked_invoices"] == 3
    assert result["totals"]["unbooked_total_cents"] == 6780
    assert result["totals"]["duplicate_invoices"] == 1
    assert result["totals"]["duplicate_total_cents"] == 3390
    assert result["month_end_unbooked"]["count"] == 3
    assert result["month_end_unbooked"]["total_cents"] == 6780
    aging_buckets = result["aging"]["buckets"]
    assert aging_buckets["days_31_60"]["count"] == 3
    assert aging_buckets["days_31_60"]["amount_cents"] == 6780
    assert all(result["checks"].values()), result["checks"]

    for item in result["differences"]["items"]:
        assert item["id"] and item["description"]
        assert item["blocking"] is bool(item["blocking"])
        if item["type"] == "record_amount_mismatch":
            assert item["diff_cents"] == 2500 - 2260
            assert item["amount_cents"] == 240
        if item["type"] == "duplicate_invoice":
            assert item["blocking"] is True
            assert item["invoice_number"] == "INV-001"
    # 第二客户账套按公司/账套隔离，看不到第一客户的发票与报销。
    other = service.reimbursement_recon(case.manager, case.other_book["id"], PERIOD, as_of=AS_OF)
    assert other["invoices"] == [] and other["records"]["oa_events"] == []
    assert other["differences"]["items"] == [] and other["risks"] == []
    assert other["totals"]["active_invoices"] == 0
    assert all(other["checks"].values()), other["checks"]

    # 无权限与非法参数。
    with pytest.raises(AccountingError) as error:
        service.reimbursement_recon(case.actors["employee"], book_id, PERIOD, as_of=AS_OF)
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.reimbursement_recon(case.manager, book_id, "2026-13", as_of=AS_OF)
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.reimbursement_recon(case.manager, book_id, PERIOD, as_of="2026-02-30")
    assert error.value.status == 422


def _e3_book_revenue(case, *, amount="1225.00"):
    """Freeze opening, map 6001 and post a reviewed manual voucher."""
    opening = frozen_opening(case)
    posting = PostingService(case.db)
    posting.bind_opening(
        case.manager,
        OpeningBind(
            book_id=case.book["id"],
            package_version_id=opening["version_id"],
            reason="E3 绑定期初",
        ),
    )
    opening_service = OpeningService(case.db)
    income = opening_service.create_account(
        case.manager,
        AccountCreate(
            ledger_id=opening["ledger_id"],
            code="6001",
            name="主营业务收入",
            category="income",
            normal_balance="credit",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="E3 合成测试收入科目",
        ),
    )
    opening_service.create_mapping(
        case.manager,
        MappingCreate(
            book_id=case.book["id"],
            book_account_code="6001",
            account_id=income["id"],
            account_version=1,
            reason="E3 合成测试收入科目映射",
        ),
    )
    posted = post_reviewed_manual(
        posting,
        case.manager,
        ManualVoucher(
            command_key="e3-book-revenue-001",
            book_id=case.book["id"],
            voucher_date="2026-10-16",
            description="E3 合成账面收入",
            lines=[
                ManualLine(
                    account_id=opening["bank"]["id"],
                    account_version=1,
                    debit=amount,
                    credit="0.00",
                ),
                ManualLine(
                    account_id=income["id"],
                    account_version=1,
                    debit="0.00",
                    credit=amount,
                ),
            ],
        ),
    )
    assert posted["voucher"]["status"] == "posted"
    return opening, posting, income


def test_recheck_missing_lease_evidence_on_same_book(tax):
    c = tax
    analytics = AnalyticsService(c.db)
    _e3_book_revenue(c, amount="3775.00")
    _reviewed_fee_batch(c)

    def read():
        return analytics.revenue_recon(c.manager, c.book["id"], PERIOD, as_of=AS_OF)

    before = read()
    assert before["pairs"]["business_vs_book"]["diff_cents"] == -355000
    assert sum(r["cents"] for r in before["source_rows"]["business"]) == 22500
    assert sum(r["cents"] for r in before["source_rows"]["book"]) == 377500
    _lease_for_vehicle(c, "V1", monthly="3550.00")
    after = read()
    assert before["source_rows"]["book"] == after["source_rows"]["book"]
    assert after["pairs"]["business_vs_book"]["status"] == "matched"
    assert any(r["cents"] == 355000 and r["id"] for r in after["source_rows"]["business"])
    assert after["pairs"]["business_vs_declared"]["status"] == "unavailable"
    assert not after["month_end_checklist"]["ready"]


def _e3_workpaper(case, opening, income):
    book_id = case.book["id"]
    case.tax.set_profile(case.manager, book_id, profile())
    invoices(case, [row("output", 100_000, 3_000)])
    paper = case.tax.generate(
        case.actor_accountant,
        book_id,
        PERIOD,
        "E3 合成增值税底稿",
        vat_accounts=[
            {"account_id": opening["bank"]["id"], "account_version": 1, "role": "excluded"},
            {"account_id": income["id"], "account_version": 1, "role": "excluded"},
        ],
    )
    case.tax.review(case.manager, book_id, paper["id"], "E3 已核对底稿", 1)


def _e3_return(case, confirm, setup=True):
    book_id = case.book["id"]
    workbench = TaxWorkbenchService(case.db)
    if setup:
        template = workbench.create_template(case.manager, {"book_id": book_id, **VAT_E3_TEMPLATE})[
            "template"
        ]
        workbench.create_basis(
            case.manager,
            {
                "book_id": book_id,
                "tax_kind": "vat",
                "name": "增值税月报口径",
                "filing_cycle": "monthly",
                "template_id": template["id"],
                "applicable_from": "2026-01",
                "reason": "E3 合成增值税申报口径",
                "policy_entry_ids": [],
            },
        )
    draft = workbench.generate_return(
        case.actor_accountant,
        {"book_id": book_id, "tax_kind": "vat", "reason": "生成增值税申报表草稿"},
    )["return"]
    assert draft["status"] == "draft" and draft["total_cents"] == 3_000
    if confirm:
        confirmed = workbench.confirm_return(
            case.manager,
            draft["id"],
            {
                "book_id": book_id,
                "expected_version": draft["version_no"],
                "confirmed": True,
                "note": "已核对申报表与底稿一致",
            },
        )["return"]
        assert confirmed["status"] == "confirmed"
        return confirmed
    return draft


def test_e3_business_book_invoice_declared_reconciliation(tax):
    case = tax
    book_id = case.book["id"]
    service = AnalyticsService(case.db)
    opening, _posting, income = _e3_book_revenue(case)
    _driver, _vehicle, _driver2, _vehicle2, reviewed = _reviewed_fee_batch(case)
    assert reviewed["total_cents"] == 22_500
    _lease_for_vehicle(case, "V1")
    _e3_workpaper(case, opening, income)
    _e3_return(case, confirm=False)

    before = _snapshot(case)
    pending = service.revenue_recon(case.manager, book_id, PERIOD, as_of=AS_OF)
    assert _snapshot(case) == before

    assert pending["mode"] == "read_only"
    assert pending["source_rows"]["declared"] is None
    for key in ("business", "book", "invoiced"):
        rows = pending["source_rows"][key]
        assert all(r["id"] for r in rows)
        assert sum(r["cents"] for r in rows) == pending["measures"][key]["cents"]
    assert pending["business"]["total_cents"] == 122_500
    assert pending["business"]["fee_total_cents"] == 22_500
    assert pending["business"]["lease_total_cents"] == 100_000
    assert pending["book_revenue"]["total_cents"] == 122_500
    assert pending["invoiced"]["net_amount_cents"] == 100_000
    assert pending["invoiced"]["net_tax_cents"] == 3_000
    assert pending["invoiced"]["active_count"] == 1
    assert pending["declared"]["available"] is False
    assert "不能作为申报口径" in pending["declared"]["reason"]
    assert pending["pairs"]["business_vs_book"]["status"] == "matched"
    assert pending["pairs"]["business_vs_book"]["diff_cents"] == 0
    assert pending["pairs"]["business_vs_invoice"]["status"] == "difference"
    assert pending["pairs"]["business_vs_invoice"]["diff_cents"] == 22_500
    assert pending["pairs"]["business_vs_invoice"]["categories"] == ["timing"]
    assert len(pending["pairs"]["business_vs_invoice"]["explained_by"]) == 4
    assert pending["pairs"]["book_vs_invoice"]["status"] == "difference"
    assert pending["pairs"]["book_vs_invoice"]["diff_cents"] == 22_500
    assert pending["pairs"]["book_vs_invoice"]["categories"] == ["other"]
    for key in ("business_vs_declared", "book_vs_declared", "invoiced_vs_declared"):
        assert pending["pairs"][key]["status"] == "unavailable"
        assert pending["pairs"][key]["diff_cents"] is None
    assert pending["differences"]["blocking_count"] == 0
    types = sorted(item["type"] for item in pending["differences"]["items"])
    assert types == ["fee_item_unbooked"] * 3 + ["lease_revenue_unbooked"]
    assert pending["differences"]["by_category"]["timing"] == 4
    assert pending["differences"]["by_category"]["other"] == 0
    aggregate = {item["pair"]: item for item in pending["aggregate_differences"]}
    assert set(aggregate) == {"business_vs_invoice", "book_vs_invoice"}
    assert aggregate["business_vs_invoice"]["category"] == "timing"
    assert aggregate["business_vs_invoice"]["diff_cents"] == 22_500
    assert aggregate["book_vs_invoice"]["category"] == "other"
    checklist = pending["month_end_checklist"]
    assert checklist["ready"] is False
    assert checklist["declared_available"] is False
    assert checklist["difference_count"] == 4
    assert checklist["aggregate_count"] == 2
    assert checklist["open_count"] == 7
    assert len(checklist["items"]) == 7
    assert all(pending["checks"].values()), pending["checks"]
    for item in pending["differences"]["items"]:
        assert item["id"] and item["affects"]
        assert item["affects"] == [
            "business_vs_book",
            "business_vs_invoice",
            "business_vs_declared",
        ]

    confirmed_return = _e3_return(case, confirm=True, setup=False)
    assert confirmed_return["status"] == "confirmed"
    after_confirm = service.revenue_recon(case.manager, book_id, PERIOD, as_of=AS_OF)
    # 本地确认申报表不等同于已申报：没有经独立核验的外部申报回执时，申报口径仍不可用。
    assert after_confirm["declared"]["available"] is False
    assert after_confirm["declared"]["external_state"] == "missing"
    assert "本地确认" in after_confirm["declared"]["reason"]
    assert after_confirm["pairs"]["business_vs_declared"]["status"] == "unavailable"

    workbench = TaxWorkbenchService(case.db)
    receipt = workbench.register_receipt(
        case.actor_accountant,
        {
            "book_id": book_id,
            "return_id": confirmed_return["id"],
            "receipt_type": "filing",
            "external_ref": "E3-VAT-FILING-0001",
            "occurred_at": "2026-11-05",
            "amount": "30.00",
            "note": "E3 合成外部申报回执",
            "confirmed": True,
        },
    )["receipt"]
    verified = workbench.verify_receipt(
        case.manager,
        {
            "book_id": book_id,
            "receipt_id": receipt["id"],
            "decision": "verified",
            "confirmed": True,
            "note": "E3 人工核对电子税务局回执",
        },
    )
    assert verified["facts"]["kinds"]["vat"]["external_verified"] is True

    after_external = service.revenue_recon(case.manager, book_id, PERIOD, as_of=AS_OF)
    assert after_external["declared"]["available"] is True
    assert after_external["declared"]["amount_cents"] == 100_000
    assert after_external["declared"]["run"]["status"] == "confirmed"
    assert after_external["pairs"]["business_vs_declared"]["status"] == "difference"
    assert after_external["pairs"]["business_vs_declared"]["diff_cents"] == 22_500
    assert after_external["pairs"]["business_vs_declared"]["categories"] == ["timing"]
    assert after_external["pairs"]["book_vs_declared"]["diff_cents"] == 22_500
    assert after_external["pairs"]["book_vs_declared"]["categories"] == ["other"]
    assert after_external["pairs"]["invoiced_vs_declared"]["status"] == "matched"
    assert after_external["pairs"]["invoiced_vs_declared"]["diff_cents"] == 0
    assert len(after_external["aggregate_differences"]) == 4
    checklist = after_external["month_end_checklist"]
    assert checklist["declared_available"] is True
    assert checklist["aggregate_count"] == 4
    assert checklist["open_count"] == 8
    assert all(after_external["checks"].values()), after_external["checks"]

    # 公司/账套隔离：第二客户账套没有业务、账面、开票与申报数据。
    other = service.revenue_recon(case.manager, case.other_book["id"], PERIOD, as_of=AS_OF)
    assert other["business"]["total_cents"] == 0
    assert other["book_revenue"]["total_cents"] == 0
    assert other["invoiced"]["net_amount_cents"] == 0
    assert other["differences"]["items"] == []
    assert other["month_end_checklist"]["ready"] is False

    with pytest.raises(AccountingError) as error:
        service.revenue_recon(case.actors["employee"], book_id, PERIOD, as_of=AS_OF)
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.revenue_recon(case.manager, book_id, "2026-1", as_of=AS_OF)
    assert error.value.status == 422


def test_e5_vehicle_and_driver_operating_analysis_and_drilldown(tax):
    case = tax
    book_id = case.book["id"]
    service = AnalyticsService(case.db)
    _driver, _vehicle, _driver2, _vehicle2, _reviewed = _reviewed_fee_batch(case)
    _lease_for_vehicle(case, "V1")

    before = _snapshot(case)
    vehicle = service.operating_overview(
        case.manager, book_id, PERIOD, dimension="vehicle", as_of=AS_OF
    )
    driver = service.operating_overview(
        case.manager, book_id, PERIOD, dimension="driver", as_of=AS_OF
    )
    assert _snapshot(case) == before

    assert vehicle["mode"] == "read_only"
    assert vehicle["dimension"] == "vehicle" and vehicle["dimension_label"] == "单车"
    rows = {item["key"]: item for item in vehicle["rows"]}
    assert set(rows) == {"V1", "V2"}
    assert rows["V1"]["label"] == "京A1" and rows["V1"]["registered"] is True
    assert rows["V1"]["fees_cents"] == 9_000
    assert rows["V1"]["lease_revenue_cents"] == 100_000
    assert rows["V1"]["revenue_cents"] == 109_000
    assert rows["V1"]["cost_cents"] == 0 and rows["V1"]["expense_cents"] == 0
    assert rows["V1"]["gross_profit_cents"] == 109_000
    assert rows["V1"]["arrears_cents"] == 9_000
    assert rows["V1"]["item_counts"]["fee_items"] == 1
    assert rows["V1"]["item_counts"]["lease_rows"] == 1
    assert rows["V2"]["label"] == "京A2"
    assert rows["V2"]["revenue_cents"] == 13_500
    assert rows["V2"]["fees_cents"] == 13_500
    assert rows["V2"]["arrears_cents"] == 13_500
    totals = vehicle["totals"]
    assert totals["fees_cents"] == 22_500
    assert totals["lease_revenue_cents"] == 100_000
    assert totals["revenue_cents"] == 122_500
    assert totals["arrears_cents"] == 22_500
    assert totals["net_profit_cents"] is None
    assert totals["net_profit_known"] is False
    assert totals["reason"]
    assert vehicle["unassigned"]["revenue_cents"] == 0
    assert vehicle["unassigned"]["registered"] is False
    assert all(vehicle["checks"].values()), vehicle["checks"]
    assert vehicle["scope"]["row_count"] == 2

    driver_rows = {item["key"]: item for item in driver["rows"]}
    assert set(driver_rows) == {"D1", "D2"}
    assert driver_rows["D1"]["label"] == "张师傅"
    assert driver_rows["D1"]["revenue_cents"] == 9_000
    assert driver_rows["D2"]["revenue_cents"] == 13_500
    assert driver["unassigned"]["revenue_cents"] == 100_000
    assert driver["unassigned"]["lease_revenue_cents"] == 100_000
    assert driver["unassigned"]["item_counts"]["lease_rows"] == 1
    assert driver["totals"]["revenue_cents"] == 122_500
    assert driver["totals"]["fees_cents"] == 22_500
    assert driver["totals"]["arrears_cents"] == 22_500
    assert all(driver["checks"].values()), driver["checks"]

    # 下钻：金额与汇总逐分一致，且带可追溯凭证/明细。
    drill = service.operating_drilldown(case.manager, book_id, PERIOD, "vehicle", "V1", as_of=AS_OF)
    assert drill["summary"]["revenue_cents"] == 109_000
    assert len(drill["items"]["business_revenue"]) == 2
    assert len(drill["items"]["arrears"]) == 1
    assert {item["type"] for item in drill["items"]["business_revenue"]} == {
        "fee_item",
        "lease_revenue",
    }
    for item in drill["items"]["business_revenue"]:
        assert item["voucher_state"] in {
            "no_draft",
            "draft_missing",
            "draft_pending",
            "approved_unposted",
            "posted",
            "reversed",
        }
        assert "voucher" in item
    assert drill["item_totals"]["business_revenue_cents"] == 109_000
    assert drill["item_totals"]["arrears_cents"] == 9_000
    assert drill["item_totals"]["cost_rows_cents"] == 0
    assert all(drill["checks"]["summary_matches_item_totals"].values())
    assert drill["checks"]["summary_matches_item_totals"]["arrears_reconciles"] is True

    unassigned_drill = service.operating_drilldown(
        case.manager, book_id, PERIOD, "driver", "unassigned", as_of=AS_OF
    )
    assert unassigned_drill["summary"]["revenue_cents"] == 100_000
    assert len(unassigned_drill["items"]["business_revenue"]) == 1

    with pytest.raises(AccountingError) as error:
        service.operating_drilldown(
            case.manager, book_id, PERIOD, "vehicle", "V-NOT-EXIST", as_of=AS_OF
        )
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        service.operating_overview(case.manager, book_id, PERIOD, dimension="region", as_of=AS_OF)
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.operating_overview(
            case.actors["employee"], book_id, PERIOD, dimension="vehicle", as_of=AS_OF
        )
    assert error.value.status in (403, 404)

    other = service.operating_overview(
        case.manager, case.other_book["id"], PERIOD, dimension="vehicle", as_of=AS_OF
    )
    assert other["rows"] == []
    assert other["totals"]["revenue_cents"] == 0
    assert other["unassigned"]["revenue_cents"] == 0


def _post_expense(posting, case, bank, command_key, day, description, amount, account, aux):
    return post_reviewed_manual(
        posting,
        case.manager,
        ManualVoucher(
            command_key=command_key,
            book_id=case.book["id"],
            voucher_date=f"2026-10-{day}",
            description=description,
            lines=[
                ManualLine(
                    account_id=account["id"],
                    account_version=1,
                    debit=amount,
                    credit="0.00",
                    auxiliary_values=aux,
                ),
                ManualLine(
                    account_id=bank["id"],
                    account_version=1,
                    debit="0.00",
                    credit=amount,
                ),
            ],
        ),
    )


def test_e5_department_project_and_daily_reports(tax):
    case = tax
    book_id = case.book["id"]
    service = AnalyticsService(case.db)
    opening = frozen_opening(case)
    posting = PostingService(case.db)
    posting.bind_opening(
        case.manager,
        OpeningBind(
            book_id=book_id,
            package_version_id=opening["version_id"],
            reason="E5 部门/项目测试绑定期初",
        ),
    )
    project = LedgersService(case.db).create_entity(
        case.manager,
        book_id,
        EntityCreate(kind="project", code="P1", name="项目一"),
    )

    first = _post_expense(
        posting,
        case,
        opening["bank"],
        "e5-dept-0001",
        "15",
        "业务部办公费",
        "120.00",
        opening["expense"],
        {"department": case.department["id"]},
    )
    second = _post_expense(
        posting,
        case,
        opening["bank"],
        "e5-project-001",
        "16",
        "项目一办公费",
        "80.00",
        opening["expense"],
        {"project": project["id"]},
    )
    third = _post_expense(
        posting,
        case,
        opening["bank"],
        "e5-noaux-00001",
        "17",
        "无辅助办公费",
        "50.00",
        opening["expense"],
        {},
    )
    assert (
        first["voucher"]["status"]
        == second["voucher"]["status"]
        == third["voucher"]["status"]
        == "posted"
    )

    before = _snapshot(case)
    department = service.operating_overview(
        case.manager, book_id, PERIOD, dimension="department", as_of=AS_OF
    )
    project_view = service.operating_overview(
        case.manager, book_id, PERIOD, dimension="project", as_of=AS_OF
    )
    daily = service.daily(case.manager, book_id, "2026-10-15", "2026-10-17")
    assert _snapshot(case) == before

    dept_rows = {item["key"]: item for item in department["rows"]}
    assert set(dept_rows) == {case.department["id"]}
    assert dept_rows[case.department["id"]]["label"] == "业务部"
    assert dept_rows[case.department["id"]]["expense_cents"] == 12_000
    assert dept_rows[case.department["id"]]["gross_profit_cents"] == -12_000
    assert dept_rows[case.department["id"]]["registered"] is True
    assert dept_rows[case.department["id"]]["item_counts"]["ledger_lines"] == 1
    assert department["unassigned"]["expense_cents"] == 13_000
    assert department["totals"]["expense_cents"] == 25_000
    assert department["totals"]["revenue_cents"] == 0
    # 账面收入 1225.00 属于收入类，部门维度下进入收入字段而不进入未归集支出。
    assert department["totals"]["revenue_cents"] == 0
    assert all(department["checks"].values()), department["checks"]
    assert department["checks"]["revenue_total_reconciles"] is True
    assert department["checks"]["cost_total_reconciles"] is True
    assert department["checks"]["expense_total_reconciles"] is True

    project_rows = {item["key"]: item for item in project_view["rows"]}
    assert set(project_rows) == {project["id"]}
    assert project_rows[project["id"]]["label"] == "项目一"
    assert project_rows[project["id"]]["expense_cents"] == 8_000
    assert project_view["unassigned"]["expense_cents"] == 17_000
    assert project_view["totals"]["expense_cents"] == 25_000
    assert all(project_view["checks"].values()), project_view["checks"]

    dept_drill = service.operating_drilldown(
        case.manager, book_id, PERIOD, "department", case.department["id"], as_of=AS_OF
    )
    assert dept_drill["summary"]["expense_cents"] == 12_000
    assert len(dept_drill["items"]["ledger_lines"]) == 1
    assert dept_drill["item_totals"]["ledger_expense_cents"] == 12_000
    assert all(dept_drill["checks"]["summary_matches_item_totals"].values())

    assert daily["mode"] == "read_only"
    assert daily["date_from"] == "2026-10-15" and daily["date_to"] == "2026-10-17"
    assert [item["date"] for item in daily["days"]] == [
        "2026-10-15",
        "2026-10-16",
        "2026-10-17",
    ]
    assert [item["expense_cents"] for item in daily["days"]] == [12_000, 8_000, 5_000]
    assert [item["voucher_count"] for item in daily["days"]] == [1, 1, 1]
    assert [item["line_count"] for item in daily["days"]] == [1, 1, 1]
    assert all(item["has_activity"] for item in daily["days"])
    assert daily["totals"]["expense_cents"] == 25_000
    assert daily["totals"]["voucher_count"] == 3
    assert daily["totals"]["line_count"] == 3
    assert daily["totals"]["net_profit_cents"] is None
    assert daily["totals"]["net_profit_known"] is False
    assert all(daily["checks"].values()), daily["checks"]

    with pytest.raises(AccountingError) as error:
        service.daily(case.manager, book_id, "2026-10-17", "2026-10-15")
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.daily(case.manager, book_id, "2026-10-01", "2026-12-31")
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.daily(case.actors["employee"], book_id, "2026-10-15", "2026-10-17")
    assert error.value.status in (403, 404)

    other_daily = service.daily(case.manager, case.other_book["id"], "2026-10-15", "2026-10-17")
    assert other_daily["totals"]["voucher_count"] == 0


def test_analytics_http_routes_are_read_only_and_permission_checked(tmp_path):
    app = create_app(
        tmp_path / "analytics-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]

        for path, params in (
            (
                "/api/analytics/reimbursement",
                {"book_id": book_id, "period": PERIOD, "as_of": AS_OF},
            ),
            ("/api/analytics/revenue", {"book_id": book_id, "period": PERIOD, "as_of": AS_OF}),
            ("/api/analytics/operating", {"book_id": book_id, "period": PERIOD, "as_of": AS_OF}),
            (
                "/api/analytics/operating/vehicle/unassigned",
                {"book_id": book_id, "period": PERIOD, "as_of": AS_OF},
            ),
            (
                "/api/analytics/daily",
                {"book_id": book_id, "date_from": "2026-10-01", "date_to": "2026-10-31"},
            ),
        ):
            response = client.get(path, headers=accountant, params=params)
            assert response.status_code == 200, (path, response.text)
            body = response.json()
            assert body["mode"] == "read_only"
            assert body["book"]["id"] == book_id

        bad_dimension = client.get(
            "/api/analytics/operating",
            headers=accountant,
            params={"book_id": book_id, "period": PERIOD, "dimension": "region"},
        )
        assert bad_dimension.status_code == 422
        bad_period = client.get(
            "/api/analytics/reimbursement",
            headers=accountant,
            params={"book_id": book_id, "period": "bad"},
        )
        assert bad_period.status_code == 422
        assert (
            client.get(
                "/api/analytics/revenue", params={"book_id": book_id, "period": PERIOD}
            ).status_code
            == 401
        )
        employee = _http_auth(client, "employee")
        denied = client.get(
            "/api/analytics/revenue",
            headers=employee,
            params={"book_id": book_id, "period": PERIOD},
        )
        assert denied.status_code in (403, 404)
