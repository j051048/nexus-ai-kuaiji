"""FSC-R07: reject misclassified receipts and ambiguous original exports."""

import pytest

from app.accounting.domain import AccountingError
from app.accounting.models import ApprovalRequest
from app.business.storage import AttachmentStore
from app.fsc import imports, sheet_vouchers
from app.fsc.original_sheet import check_sheet
from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers
from test_business import business  # noqa: F401
from test_sheet_voucher_flow import SHEET, team

PAYMENT = "日期,部门,关联方,方向,金额\n2026-10-03,财务部,乙单位,支出,8.01\n合计,,,,8.01"
INCOME = "日期,部门,关联方,收入金额\n2026-10-03,财务部,乙单位,8.01\n合计,,,8.01"
WATER = "日期,单号,小区,收费项目,收款方式,金额\n2026-10-01,W1,甲,代收水费,银行,10\n合计,,,,,10"


def read(kind, text):
    return check_sheet(kind, "2026-10", "甲公司", "原表.csv", "text/csv", text.encode())


@pytest.mark.parametrize("name", ["收入金额", "实收金额", "收款金额"])
def test_income_header_can_never_be_read_as_expense(name):
    with pytest.raises(AccountingError, match="第 1 行.*管理费用"):
        read("management", INCOME.replace("收入金额", name))


@pytest.mark.parametrize("direction", ["支出", "付款"])
def test_positive_expense_checks_against_positive_total(direction):
    result = read("management", PAYMENT.replace("支出", direction))
    assert result["verified"] and result["total_cents"] == 801
    assert not result.get("voucher_blocker")
    with pytest.raises(AccountingError, match="差额"):
        read("management", PAYMENT.replace("合计,,,,8.01", "合计,,,,8.02"))
    refund = read(
        "management", PAYMENT.replace("支出", "退费").replace("合计,,,,8.01", "合计,,,,-8.01")
    )
    assert refund["voucher_blocker"] and refund["total_cents"] == -801


@pytest.mark.parametrize(
    "item", ["代收水费", "电费", "保证金", "代 收 燃 气 费", "租户押金", "预收物业费"]
)
def test_property_receipts_do_not_silently_include_pass_through(item):
    result = read("property", WATER.replace("代收水费", item))
    assert result["verified"] and result["total_cents"] == 1000
    assert "第 2 行" in result["voucher_blocker"]
    assert not read("property", WATER.replace("代收水费", "物业费")).get("voucher_blocker")


def test_same_plate_on_one_day_needs_distinguishable_references_for_same_amount():
    text = "\n日期,车牌号,金额\n2026-10-03,川A12345,2.50\n\n2026/10/03,川a·12345,2.5\n合计,,5"
    with pytest.raises(AccountingError, match="第 5 行.*第 3 行.*单据号"):
        read("taxi", text)
    r = read(
        "taxi",
        SHEET.replace("10-04,川A12345,A002,0.03", "10-03,川A12345,A002,12.01").replace(
            "20.09", "32.07"
        ),
    )
    assert r["total_cents"] == 3207


@pytest.mark.parametrize(
    "title",
    ["乙公司出租车月收款表", "成都乙出租汽车有限公司 2026年10月明细", "乙公司 甲公司月度收款表"],
)
def test_an_explicit_company_in_title_cannot_be_ignored(title):
    with pytest.raises(AccountingError, match="第 1 行.*单位"):
        read("taxi", SHEET.replace("出租车月收款表", title))
    for valid in ("出租车月收款表", "甲公司出租车月收款表", "2026年10月 甲公司收款明细"):
        assert read("taxi", SHEET.replace("出租车月收款表", valid))["verified"]


def exercise_registration(c, tmp_path):
    bid = c.book["id"]
    duties = team(c.db, c.manager, bid)
    c.ledger.sheet_storage = store = AttachmentStore(tmp_path)
    service = imports.FscImportService(c.db, storage=store)

    def args(kind, sheet):
        return duties["D"], bid, kind, "test.csv", "text/csv", sheet.encode()

    for kind, sheet in [
        ("taxi", SHEET.replace("出租车月收款表", "乙公司收款明细表")),
        ("management", INCOME),
    ]:
        with pytest.raises(AccountingError, match="第 1 行"):
            service.original_sheet(*args(kind, sheet))
    water = service.original_sheet(*args("property", WATER))
    assert water["voucher_blocker"] and not water["can_register"]
    with pytest.raises(AccountingError):
        service.original_sheet(*args("property", WATER), water["fingerprint"])

    from test_industry_period import PREPAID

    refund = PREPAID.replace("100.00,0", "100.00,5")
    mixed = args("property_prepaid", refund.replace("物业费", "代收电费"))
    assert not service.original_sheet(*mixed)["can_register"]
    contract = args("property_prepaid", refund)
    preview = service.original_sheet(*contract)
    assert preview["can_register"] and "退款" in preview["voucher_blocker"]
    held = service.original_sheet(*contract, preview["fingerprint"])["registration"]
    readback = service.registered_sheet(duties["E"], bid, "property_prepaid")
    assert not readback["can_confirm"] and not readback["can_prepare"]
    from app.fsc.sheet_close import sheet_check

    with c.db.transaction(actor=duties["E"]) as conn:
        assert sheet_check(conn, c.book)["total"] == 1
    with pytest.raises(AccountingError, match="退款"):
        service.confirm(duties["E"], held["id"], 1, expected_fingerprint=held["fingerprint"])
    with pytest.raises(AccountingError):
        SheetVouchers(service, c.ledger).prepare(
            duties["B"], bid, held["id"], SheetSelection(debit="2203", credit="6001")
        )

    payment = args("management", PAYMENT)
    record = service.original_sheet(*payment, service.original_sheet(*payment)["fingerprint"])[
        "registration"
    ]
    service.confirm(duties["E"], record["id"], 1, expected_fingerprint=record["fingerprint"])
    flow = SheetVouchers(service, c.ledger)
    make = duties["B"], bid, record["id"], SheetSelection(debit="6602.02", credit="1002")
    result = flow.prepare(*make, flow.prepare(*make)["fingerprint"])
    value = c.ledger.get_draft(duties["E"], bid, result["items"][0]["draft_id"])
    assert not value["issues"] and value["lines"][0]["debit"] == "8.01"


def test_preview_and_registration_use_same_rules(business, tmp_path):
    exercise_registration(business, tmp_path)


def test_prior_drafts_issued_from_pass_through_cannot_be_approved(business, tmp_path, monkeypatch):
    c = business
    bid = c.book["id"]
    duties = team(c.db, c.manager, bid)
    c.ledger.sheet_storage = store = AttachmentStore(tmp_path)
    service = imports.FscImportService(c.db, storage=store)

    def prior_check(*args):
        report = check_sheet(*args)
        # 模拟旧版只做总额核对，尚未区分禁止登记和禁止制单。
        assert report.pop("registration_blocker") == report["voucher_blocker"]
        report.pop("voucher_blocker", None)
        return report

    with monkeypatch.context() as prior:
        prior.setattr(imports, "check_sheet", prior_check)
        prior.setattr(sheet_vouchers, "check_sheet", prior_check)
        request = duties["D"], bid, "property", "test.csv", "text/csv", WATER.encode()
        rec = service.original_sheet(*request, service.original_sheet(*request)["fingerprint"])[
            "registration"
        ]
        service.confirm(duties["E"], rec["id"], 1, expected_fingerprint=rec["fingerprint"])
        flow = SheetVouchers(service, c.ledger)
        make = duties["B"], bid, rec["id"], SheetSelection(debit="1002", credit="6001")
        draft = flow.prepare(*make, flow.prepare(*make)["fingerprint"])["items"][0]["draft_id"]
    with pytest.raises(AccountingError, match="代收"):
        c.ledger.approve(duties["E"], bid, draft, ApprovalRequest(expected_version=1))
    assert c.ledger.get_draft(duties["B"], bid, draft)["status"] == "draft"
