"""Synthetic period ledgers: reconciling a file is distinct from recognizing income."""

import pytest
from app.accounting.domain import AccountingError
from app.accounting.catalog import CatalogService
from app.accounting.catalog_models import AccountDefinition
from app.accounting.service import AccountingService
from app.accounting.review import ReviewService
from app.accounting.review_models import ReviewConfirmRequest, ReviewPreviewRequest
from app.accounting.models import ExportRequest
from app.business.storage import AttachmentStore
from app.fsc.original_sheet import check_sheet
from app.fsc.imports import FscImportService
from app.fsc.sheet_vouchers import SheetVouchers, SheetSelection
from test_business import business  # noqa: F401
from test_sheet_voucher_flow import team

MEDIA = """日期,单号,项目编号,客户,开始月份,结束月份,金额,本期成本,本期开票,本期回款
2026-10-03,AD1,PRJ001,甲单位,2026-08,2026-10,100.00,10.00,90.00,50.00
2026-10-04,AD2,PRJ002,乙单位,2026-10,2027-01,80.00,5.00,0.00,0.00
合计,,,,,,180.00,,,"""
PREPAID = """日期,单号,小区,收费项目,收款方式,合同号,开始月份,结束月份,金额,退款
2026-10-05,S1,西区,物业费,转账,C001,2026-09,2026-11,100.00,0
合计,,,,,,,,100.00,"""
FLEET = """日期,单号,车牌号,驾驶员编号,合同号,到期日,金额,实收,代付,押金,维修,保险,折旧
2026-10-12,T01,川A12345,D01,C1,2026-08-01,100,55,5,20,7,8,9
合计,,,,,,100,,,,,,"""
CARE = """日期,科室,就诊类型,结算类型,金额,自费到账,医保申报,医保拨付,医保拒付
2026-10-12,内科,门诊,医保,150,50,100,70,20
合计,,,,150,,,,"""


def read(kind, text, period="2026-10"):
    return check_sheet(kind, period, "甲公司", "合成.csv", "text/csv", text.encode())


def test_property_refund_is_never_retroactively_spread():
    rows = []
    for month in ("09", "10", "11"):
        report = read("property_prepaid", PREPAID.replace("10-05", month + "-05"), "2026-" + month)
        assert "voucher_blocker" not in report
        rows.append(report["industry"]["totals"])
    assert [t["current"] for t in rows] == [3333, 3333, 3334]
    assert [t["remaining"] for t in rows] == [6667, 3334, 0]
    assert all(x["prior"] + x["current"] + x["remaining"] == 10000 for x in rows)
    reversed_sheet = read("property_prepaid", PREPAID.replace("100.00,0", "100.00,6"))
    assert "退款" in reversed_sheet["voucher_blocker"]
    assert reversed_sheet["industry"]["totals"]["refund"] == 600
    assert reversed_sheet["industry"]["totals"].get("current") is None


def test_utilities_are_not_revenue():
    result = read(
        "utilities",
        "日期,单号,小区,收费项目,收款方式,金额,退款,已解缴\n2026-10-01,W1,东,水费,现金,100,10,90.01\n合计,,,,,100,,",
    )
    assert result["industry"]["totals"]["unremitted"] == -1
    assert result["voucher_blocker"]


def test_taxi_aging_does_not_net_deposits_or_third_party():
    result = read("taxi_ledger", FLEET)
    totals = result["industry"]["totals"]
    assert totals["due"] == 4500 and totals["third_party"] == 500 and totals["cost"] == 2400
    assert totals["over90"] == 4500 and result["voucher_blocker"]
    assert result["industry"]["exceptions"] == 1


def test_media_current_month_ties_to_contract_not_invoice_or_collection():
    result = read("media_schedule", MEDIA)
    totals = result["industry"]["totals"]
    assert result["total_cents"] == 18000
    assert (totals["current"], totals["profit"], totals["invoiced"], totals["received"]) == (
        5334,
        3834,
        9000,
        5000,
    )
    assert result["industry"]["groups"][0]["values"]["current"] == 3334
    assert result["industry"]["groups"][1]["values"]["remaining"] == 6000
    assert "voucher_blocker" not in result
    assert read(
        "media_schedule",
        MEDIA.replace("金额,", "金额,税额,")
        .replace("00,10.00", "00,0,10.00")
        .replace("00,5.00", "00,0,5.00")
        .replace("180.00,,,", "180.00,,,,"),
    )["voucher_blocker"]


@pytest.mark.parametrize(
    "old,new",
    [
        ("2026-08", "2027-12"),
        ("2026-08", "2010-01"),
        ("2026-08", "2026-13"),
        ("2026-10,100", "2026-09,100"),
        ("本期成本", "备用"),
        ("10.00,90", "-1,90"),
        ("10.00,90", ",90"),
        ("10.00,90", "0.005,90"),
        ("AD1", "AD2"),
    ],
)
def test_invalid_period_or_ambiguous_amount(old, new):
    with pytest.raises(AccountingError):
        read("media_schedule", MEDIA.replace(old, new))


def test_hospital_rejected_not_cash_not_duplicate():
    care = read("hospital_check", CARE)
    t = care["industry"]["totals"]
    assert (t["pending"], t["denied"], t["gap"]) == (1000, 2000, 0)
    assert care["industry"]["exceptions"] == 1
    for bad in (
        CARE.replace("70,20", "95,20"),
        CARE.replace("内科", "患者姓名"),
        CARE.replace("科室", "证件号"),
        CARE.replace("内科", "李某"),
        CARE.replace("2026-10-12", "2026-10-11,隐私"),
        CARE.replace("门诊", "门诊991"),
    ):
        with pytest.raises(AccountingError) as caught:
            read("hospital_check", bad)
        assert "李某" not in str(caught.value)
    drugs = read(
        "hospital_stock",
        "日期,科室,类别,金额,期初,入库,期末\n2026-10-01,外科,耗材,38,100,10,72.01\n合计,,,38,,,",
    )
    assert drugs["industry"]["totals"]["gap"] == -1


def exercise_period(db, owner, bid, tmp_path):
    CatalogService(db).create_account(
        owner,
        bid,
        AccountDefinition(
            code="2203", name="预收账款", category="liability", normal_balance="credit"
        ),
    )
    people = team(db, owner, bid)
    d, c, b, e, a = [people[i] for i in "DCBEA"]
    store = AttachmentStore(tmp_path / "industry")
    service = FscImportService(db, storage=store)
    ledger = AccountingService(db)
    ledger.sheet_storage = store
    flow = SheetVouchers(service, ledger)
    for kind, sheet in (
        ("hospital_check", CARE),
        (
            "hospital_stock",
            "日期,科室,类别,金额,期初,入库,期末\n2026-10-01,外科,药品,1,1,0,0\n合计,,,1,,,",
        ),
    ):
        args = d, bid, kind, "sheet.csv", "text/csv", sheet.encode()
        preview = service.original_sheet(*args)
        assert not preview["can_register"]
        with pytest.raises(AccountingError):
            service.original_sheet(*args, preview["fingerprint"])
    args = d, bid, "media_schedule", "sheet.csv", "text/csv", MEDIA.encode()
    p = service.original_sheet(*args)
    row = service.original_sheet(*args, p["fingerprint"])["registration"]
    assert service.registered_sheet(c, bid, "media_schedule")["industry"] == p["industry"]
    service.confirm(e, row["id"], 1, expected_fingerprint=row["fingerprint"])
    with pytest.raises(AccountingError):
        flow.prepare(b, bid, row["id"], SheetSelection(debit="1002", credit="6001"))
    args = b, bid, row["id"], SheetSelection(debit="1122", credit="6001")
    plan = flow.prepare(*args)
    assert plan["total_cents"] == 5334
    assert [x["total_cents"] for x in plan["items"]] == [3334, 2000]
    assert all(x["date"] == "2026-10-31" for x in plan["items"])
    batch = flow.prepare(*args, plan["fingerprint"])
    ids = [r["draft_id"] for r in batch["items"]]
    first = flow.evidence(e, bid, ids[0])
    assert first["group"]["total_cents"] == first["details"][0]["amount_cents"] == 3334
    assert first["details"][0]["contract_cents"] == 10000
    with pytest.raises(AccountingError):
        flow.evidence(a, bid, ids[0])
    review = ReviewService(db, ledger)
    selected = ReviewPreviewRequest(
        items=[dict(book_id=bid, draft_id=i, expected_version=1) for i in ids]
    )
    preview = review.preview(e, selected)
    result = review.confirm(
        e, preview["id"], ReviewConfirmRequest(idempotency_key="confirm-" + row["id"])
    )
    assert result["approved_count"] == 2, result
    export = ExportRequest(draft_ids=ids, idempotency_key="handover-" + row["id"])
    frozen = ledger.export(e, bid, export, freeze_only=True)
    csv = ledger.get_export(a, bid, frozen["id"])["csv"]
    assert "33.34" in csv and "20.00" in csv and "100.00" not in csv
    assert "PRJ001" in csv and "PRJ002" in csv

    def register(kind, raw):
        args = d, bid, kind, "p1.csv", "text/csv", raw.encode()
        key = service.original_sheet(*args)["fingerprint"]
        saved = service.original_sheet(*args, key)["registration"]
        service.confirm(e, saved["id"], 1, expected_fingerprint=saved["fingerprint"])
        return saved["id"]

    prepaid = register("property_prepaid", PREPAID)
    options = service.registered_sheet(b, bid, "property_prepaid")["accounts"]
    assert {a["code"]: a.get("side") for a in options} == {"2203": "debit", "6001": "credit"}
    with pytest.raises(AccountingError):
        flow.prepare(b, bid, prepaid, SheetSelection(debit="1122", credit="6001"))
    prop = b, bid, prepaid, SheetSelection(debit="2203", credit="6001")
    plan = flow.prepare(*prop)
    assert plan["total_cents"] == 3333
    posted = flow.prepare(*prop, plan["fingerprint"])
    assert (
        flow.evidence(e, bid, posted["items"][0]["draft_id"])["details"][0]["industry"]["contract"]
        == "C001"
    )
    # Same project, changed external id and a different file shape after issuance.
    media = register("media", "日期,单号,项目编号,金额\n2026-10-31,XX,PRJ001,33.34\n合计,,,33.34")
    with pytest.raises(AccountingError, match="重复"):
        flow.prepare(b, bid, media, SheetSelection(debit="1122", credit="6001"))


def test_receipt_header_is_not_a_contract_amount():
    for title in ("实收金额", "本期金额", "交易金额"):
        with pytest.raises(AccountingError, match="合同"):
            read("media_schedule", MEDIA.replace("金额", title))
    assert read("property_prepaid", PREPAID.replace("物业费", "代收电费"))["voucher_blocker"]


def test_repeated_project_or_daily_aggregate_is_rejected():
    with pytest.raises(AccountingError, match="重复"):
        read("media_schedule", MEDIA.replace("PRJ002", "PRJ001"))
    with pytest.raises(AccountingError, match="重复"):
        read("hospital_check", CARE.replace("合计,,,,150", CARE.splitlines()[1] + "\n合计,,,,300"))
    with pytest.raises(AccountingError, match="重复"):
        read(
            "taxi_ledger",
            FLEET.replace(
                "合计,,,,,,100", FLEET.splitlines()[1].replace("T01", "T02") + "\n合计,,,,,,200"
            ),
        )


def test_period_drafts_to_authorized_export(business, tmp_path):
    exercise_period(business.db, business.manager, business.book["id"], tmp_path)
