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


def test_r46_parts_and_deposit_are_not_income():
    raw = FLEET.replace("保险,折旧", "保险,折旧,配件").replace(",8,9", ",8,9,6.01") + ","
    result = read("taxi_ledger", raw)
    v = result["industry"]["totals"]
    assert (v["parts"], v["cost"], v["operating_profit"], v["due"]) == (601, 3001, 6999, 4500)
    assert result["voucher_blocker"]
    with pytest.raises(AccountingError, match="配件"):
        read("taxi_ledger", raw.replace("6.01", "-1"))


def test_r30_prospective_change_reconciles_without_rewriting_the_past():
    from app.fsc.industry_period import posting_basis

    s = (
        PREPAID.replace("金额,退款", "金额,退款,期初已确认,变更依据").replace(
            "100.00,0", "100.00,6,33.33,退款协议01"
        )
        + ",,"
    )
    result = read("property_prepaid", s)
    assert "voucher_blocker" not in result
    v = result["industry"]["totals"]
    assert (v["prior"], v["refund"], v["current"], v["remaining"]) == (3333, 600, 3033, 3034)
    assert posting_basis(result)["total_cents"] == 3033
    with pytest.raises(AccountingError):
        read("property_prepaid", s.replace("33.33", "96.01"))
    assert read("property_prepaid", s.replace("退款协议01", ""))["voucher_blocker"]
    m = MEDIA.splitlines()
    raw = "\n".join(
        [
            m[0] + ",期初已确认,变更依据,补开发票",
            m[1].replace("2026-10,100", "2026-11,100") + ",66.66,改期协议01,5.01",
            "合计,,,,,,100.00,,,,,,",
        ]
    )
    media = read("media_schedule", raw)
    t = media["industry"]["totals"]
    assert (t["current"], t["profit"], t["invoiced"], t["supplement"]) == (1667, 667, 9501, 501)
    assert posting_basis(media)["total_cents"] == 1667


def test_r30b_thousand_contracts_same_project_one_group(business, tmp_path):
    from app.fsc.industry_period import posting_basis

    raw = "\n".join(
        [PREPAID.splitlines()[0] + ",期初已确认,变更依据"]
        + [
            f"2026-10-05,S{i},西区,物业费,转账,C{i},2026-10,2026-12,100.00,3.00,0,协议{i:03d}"
            for i in range(3000)
        ]
        + ["合计,,,,,,,,300000.00,,,"]
    )
    result = posting_basis(read("property_prepaid", raw))
    assert len(result["groups"]) == 1 and result["groups"][0]["count"] == 3000
    assert result["total_cents"] == 3000 * 3233
    db, owner, bid = business.db, business.manager, business.book["id"]
    CatalogService(db).create_account(
        owner,
        bid,
        AccountDefinition(
            code="2203", name="预收账款", category="liability", normal_balance="credit"
        ),
    )
    roles = team(db, owner, bid)
    svc = FscImportService(db, storage=AttachmentStore(tmp_path))
    args = roles["D"], bid, "property_prepaid", "合成.csv", "text/csv", raw.encode()
    eid = svc.original_sheet(*args, svc.original_sheet(*args)["fingerprint"])["registration"]["id"]
    svc.confirm(roles["E"], eid, 1)
    flow = SheetVouchers(svc, AccountingService(db))
    prep = roles["B"], bid, eid, SheetSelection(debit="2203", credit="6001")
    issued = flow.prepare(*prep, flow.prepare(*prep)["fingerprint"])
    (one,) = issued["items"]
    assert one["lines"] == list(range(2, 3002))
    assert one["total_cents"] == 3000 * 3233
    assert len(flow.evidence(roles["E"], bid, one["draft_id"])["details"]) == 3000


def exercise_subledger(db, owner, bid, tmp_path):
    roles = team(db, owner, bid)
    service = FscImportService(db, storage=AttachmentStore(tmp_path / "ops"))

    def save(kind, raw, append=False):
        args = roles["D"], bid, kind, "合成.csv", "text/csv", raw.encode()
        token = service.original_sheet(*args, append=append)["fingerprint"]
        return service.original_sheet(*args, token, append=append)["registration"]

    for kind, text in [
        ("taxi_ledger", FLEET),
        ("property_prepaid", PREPAID),
        ("media_schedule", MEDIA),
    ]:
        row = save(kind, text)
        service.confirm(roles["E"], row["id"], 1)

    def view(kind):
        return service.industry_ledger(roles["B"], bid, kind)["items"]

    (trip,) = view("taxi_ledger")
    from app.observability.management import fleet
    with db.transaction(actor=roles["B"]) as conn:
        b=dict(conn.execute("SELECT * FROM books WHERE id=?", (bid,)).fetchone())
        cars=fleet(conn,db,roles["B"],b,b["period"]+"-31")
        assert cars["vehicles"]==cars["attention"]==1
        assert cars["profit_cents"] is None and cars["due_cents"]==4500
        assert not any(k in cars for k in ("driver","history","key"))

    assert (trip["key"], trip["driver"], trip["contract"], trip["due"], trip["deposit"]) == (
        "川A12345",
        "D01",
        "C1",
        4500,
        2000,
    )
    assert trip["operating_profit"] is None and trip["missing_parts"]
    assert trip["history"][0]["assignment"] == "未核实"
    from app.ledgers.service import LedgersService
    from app.ledgers.models import TransportAssignmentCreate, TransportSubjectCreate

    transport = LedgersService(db)
    vehicle, driver = [
        transport.create_transport_subject(
            owner, bid, TransportSubjectCreate(kind=k, external_id=v, display_name=v)
        )
        for k, v in [("vehicle", "川A12345"), ("driver", "D01")]
    ]
    transport.create_transport_assignment(
        owner,
        bid,
        TransportAssignmentCreate(
            vehicle_id=vehicle["id"],
            driver_id=driver["id"],
            shift="full",
            contract_external_id="C1",
            valid_from="2026-10-01",
            valid_to="2026-10-16",
        ),
    )
    assert view("taxi_ledger")[0]["history"][0]["assignment"] == "已核对"
    save(
        "taxi_ledger",
        FLEET.replace("T01", "T02").replace("08-01", "09-01").replace("D01", "D02"),
        True,
    )
    (plate,) = view("taxi_ledger")
    assert plate["deposit"] == 2000 and plate["due"] == 9000 and plate["attention"]
    assert {t["assignment"] for t in plate["history"]} == {"已核对", "合同或驾驶员不符"}
    (prop,) = view("property_prepaid")
    assert prop["missing"] == ["2026-09"] and prop["posted"] is None
    assert prop["current"] == 3333 and prop["remaining"] == 3334
    project = view("media_schedule")[0]
    assert (
        project["key"] == "PRJ001"
        and project["invoice_gap"] == 1000
        and project["receipt_gap"] == 5000
    )
    assert project["profit"] == 2334 and project["posted"] is None
    with pytest.raises(AccountingError):
        service.industry_ledger(roles["A"], bid, "media_schedule")
    with pytest.raises(AccountingError, match="重复"):
        save("media_schedule", MEDIA.replace("AD1", "M01").replace("AD2", "M02"), True)
    with pytest.raises(AccountingError, match="历史"):
        bad = (
            PREPAID.replace("C001", "C002")
            .replace("S1", "S2")
            .replace("金额,退款", "金额,退款,期初已确认,变更依据")
            .replace("100.00,0", "100.00,6,33.33,退款协议01")
            + ",,"
        )
        save("property_prepaid", bad, True)


def test_r46_r30_subledger(business, tmp_path):
    exercise_subledger(business.db, business.manager, business.book["id"], tmp_path)


def test_r30b_posted_history_and_amendment(business, tmp_path):
    exercise_posted(business, tmp_path)


def exercise_posted(business, tmp_path):
    from test_b04_pilot import setup_b03
    from app.opening.models import AccountCreate, MappingCreate
    from app.opening.service import OpeningService
    from app.posting.models import PostDraft
    from app.ledgers.models import PeriodCreate
    from app.ledgers.service import LedgersService

    c = business
    db, owner, bid = c.db, c.manager, c.book["id"]
    CatalogService(db).create_account(
        owner,
        bid,
        AccountDefinition(
            code="2203", name="预收账款", category="liability", normal_balance="credit"
        ),
    )
    opening, posting = setup_b03(c)
    service = OpeningService(db)
    for code, name, category in [
        ("2203", "预收账款", "liability"),
        ("6001", "主营业务收入", "income"),
    ]:
        acc = service.create_account(
            owner,
            AccountCreate(
                ledger_id=opening["ledger_id"],
                code=code,
                name=name,
                category=category,
                normal_balance="credit",
                effective_from="2026-01",
                effective_to="2026-12",
                reason="核对已摊收入",
            ),
        )
        service.create_mapping(
            owner,
            MappingCreate(
                book_id=bid,
                book_account_code=code,
                account_id=acc["id"],
                account_version=1,
                reason="核对已摊收入",
            ),
        )
    roles = team(db, owner, bid)
    svc = FscImportService(db, storage=AttachmentStore(tmp_path))
    ledger = posting.accounting
    ledger.sheet_storage = svc.storage
    flow = SheetVouchers(svc, ledger)
    kind = "property_prepaid"
    raw = PREPAID.replace("2026-09,2026-11", "2026-10,2026-12")
    args = roles["D"], bid, kind, "首期.csv", "text/csv", raw.encode()
    r = svc.original_sheet(*args, svc.original_sheet(*args)["fingerprint"])["registration"]
    svc.confirm(roles["E"], r["id"], 1)
    prepare = roles["B"], bid, r["id"], SheetSelection(debit="2203", credit="6001")
    draft = flow.prepare(*prepare, flow.prepare(*prepare)["fingerprint"])["items"][0]["draft_id"]
    review = ReviewService(db, ledger)
    e = roles["E"]
    preview = review.preview(
        e, ReviewPreviewRequest(items=[dict(book_id=bid, draft_id=draft, expected_version=1)])
    )
    assert (
        review.confirm(e, preview["id"], ReviewConfirmRequest(idempotency_key="r30-review-first"))[
            "approved_count"
        ]
        == 1
    )
    assert svc.industry_ledger(owner, bid, kind)["items"][0]["posted"] is None
    posting.post_draft(
        e,
        bid,
        draft,
        PostDraft(
            command_key="r30-" + draft,
            expected_version=ledger.get_draft(e, bid, draft)["version"],
            voucher_date="2026-10-31",
        ),
    )
    assert svc.industry_ledger(owner, bid, kind)["items"][0]["posted"] == 3333
    target = LedgersService(db).create_period(
        owner,
        bid,
        PeriodCreate(
            period="2026-11", name="续期", source_book_id=bid, idempotency_key="r30b-next-month"
        ),
    )["book_id"]
    (pending,) = svc.industry_ledger(owner, target, kind)["items"]
    assert pending["missing_source"] and pending["expected"] == 3333 and pending["posted"] is None
    raw = (
        raw.replace("10-05", "11-02")
        .replace("金额,退款", "金额,退款,期初已确认,变更依据")
        .replace("100.00,0", "100.00,6,33.33,退款协议01")
        + ",,"
    )
    for script in (raw.replace("33.33", "33.32"), raw):
        args = owner, target, kind, "续期.csv", "text/csv", script.encode()
        token = svc.original_sheet(*args)["fingerprint"]
        if script != raw:
            with pytest.raises(AccountingError, match="历史"):
                svc.original_sheet(*args, token)
        else:
            svc.original_sheet(*args, token)
    (current,) = svc.industry_ledger(owner, target, kind)["items"]
    assert not current["missing"] and current["current"] == 3033 and current["remaining"] == 3034
    assert current["posted_total"] == 3333 and current["posted"] is None

    # The same accounting periods must also keep project costs and receipt activity separate.
    import test_posting_service

    follow_reviewer = test_posting_service.admin(c)
    media = MEDIA.splitlines()[0] + ",补开发票"
    for book_id, month, line in [(bid, 10, "11,32,5,0"), (target, 11, "9,10,25,7")]:
        raw = f"{media}\n2026-{month}-01,Z{month},P01,甲公司,2026-10,2026-12,100,{line}\n合计,,,,,,100,,,,"
        args = owner, book_id, "media_schedule", "演练.csv", "text/csv", raw.encode()
        source = svc.original_sheet(*args, svc.original_sheet(*args)["fingerprint"])
        svc.confirm(follow_reviewer, source["registration"]["id"], 1)
    (report,) = svc.industry_ledger(owner, target, "media_schedule")["items"]
    assert report["missing"] == ["2026-10"]
    later = LedgersService(db).create_period(
        owner,
        bid,
        PeriodCreate(
            period="2027-01", name="结项跟踪", source_book_id=bid, idempotency_key="r30c-after-end"
        ),
    )["book_id"]
    follow = "日期,单号,项目编号,客户,金额,补开发票,本期回款\n2027-01-05,H1,P01,甲公司,100,51,70\n合计,,,,100,,"

    def register(text):
        args = owner, later, "media_followup", "结项.csv", "text/csv", text.encode()
        p = svc.original_sheet(*args)
        assert p["voucher_blocker"]
        return svc.original_sheet(*args, p["fingerprint"])["registration"]["id"]

    with pytest.raises(AccountingError, match="项目"):
        register(follow.replace("P01", "P02"))
    eid = register(follow)
    (pending,) = svc.industry_ledger(owner, later, "media_schedule")["items"]
    assert pending["receipt_gap"] == 7000 and pending["pending_followups"] == 1
    svc.confirm(follow_reviewer, eid, 1)
    (ended,) = svc.industry_ledger(owner, later, "media_schedule")["items"]
    assert ended["posted"] is None and ended["invoice_gap"] == ended["receipt_gap"] == 0
    assert ended["profit"] == 4666 and ended["history"][-1]["followup"]
    assert ended["missing"] == ["2026-10", "2026-11", "2026-12"]
    assert (report["cost"], report["profit"], report["supplement"]) == (2000, 4666, 700)
    assert (report["invoiced"], report["invoice_gap"], report["receipt_gap"]) == (4900, 5100, 7000)


def test_r30b_resolved_refund_is_not_reported_as_unresolved():
    from app.exception_pool.sheet_checks import _observation
    from datetime import date

    raw = (
        PREPAID.replace("金额,退款", "金额,退款,期初已确认,变更依据").replace(
            "100.00,0", "100.00,6,33.33,退款协议01"
        )
        + ",,"
    )

    def warning(csv):
        result = read("property_prepaid", csv)
        raw = {"industry": result["details"][0]["industry"], "source_line": 2}
        return _observation(
            "property_prepaid", [{"raw": raw}], result, True, date(2026, 10, 30), "2026-10"
        )

    assert "退款" in warning(raw.replace("退款协议01", ""))
    assert not warning(raw)


def test_r30b_pending_refund_does_not_forecast_a_stale_month():
    from app.fsc.industry_ledger import _schedule_item

    common = dict(contract="A", keys=["小区", "服务费", "转账"], posted=None)
    ledger = _schedule_item(
        [
            dict(common, period="2026-10", start="2026-10", end="2026-12", monthly=33, last=34),
            dict(common, period="2026-11", refund=50, issue="退款未核实"),
        ],
        "2026-12",
        "property_prepaid",
        [],
    )
    assert ledger["attention"] and ledger["missing_source"]
    assert not ledger.get("expected") and ledger["posted"] is None
