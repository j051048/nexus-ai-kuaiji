"""Cross-company search must never turn equal identifiers into proof of linkage."""

import json
from types import SimpleNamespace
from uuid import uuid4
import pytest
from pydantic import ValidationError
from app.accounting.directory import DirectoryService
from app.accounting.domain import Actor, AccountingError
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.invoices.models import InvoiceAccrualItem, InvoiceAccrualRequest
from test_invoice_imports import invoices, csv_bytes, upload, add_tax_accounts, row as invoice_row  # noqa: F401
from app.accounting.service import AccountingService
from app.fsc.group_query import GroupQuery, Search
from app.fsc.imports import FscImportService
from app.business.storage import AttachmentStore
from test_business import business  # noqa: F401
from test_accounting import row, import_rows
from test_sheet_voucher_flow import receive, team
from app.fsc.sheet_vouchers import SheetVouchers, SheetSelection


def exercise(db, owner, bid, second, tmp_path):
    books = (bid, second)
    service = AccountingService(db)
    directory = DirectoryService(db)
    operator = Actor(uuid4().hex, owner.firm_id)
    address = operator.user_id + "@example.test"
    directory.register_identity(
        SimpleNamespace(user_id=operator.user_id, display_name="模拟经办", email=address)
    )
    directory.grant_firm_member(owner, FirmMemberGrant(email=address, role="operator"))
    directory.grant_book_member(owner, bid, operator.user_id, BookMemberGrant(role="editor"))
    imports = FscImportService(db, storage=AttachmentStore(tmp_path))
    for index, book in enumerate(books):
        import_rows(
            service,
            book,
            [
                row(
                    external_id="业务001",
                    amount="12.01",
                    description="第" + str(index) + "单位费用",
                    counterparty="共同供应商",
                )
            ],
            owner,
        )
        receive(imports, owner, book)
    search = GroupQuery(db)
    args = Search(period="2026-10", q="共同供应商")
    result = search.run(owner, args)
    assert len(result["items"]) == 2
    assert {r["book_id"] for r in result["items"]} == set(books)
    assert len({r["identity"] for r in result["items"]}) == 2
    own = search.run(operator, args)
    plain = Search(period="2026-10", question="本月给共同供应商付了多少钱")
    restricted = search.run(operator, plain)
    assert restricted["answer"]["total_cents"] == 1201 and len(restricted["scope"]) == 1
    assert search.run(owner, plain)["answer"]["total_cents"] == 2402
    assert [r["book_id"] for r in own["items"]] == [bid]
    assert "第1单位费用" not in json.dumps(own, ensure_ascii=False)
    assert (
        search.run(operator, Search(period="2026-10", q="共同供应商", minimum=1202))["items"] == []
    )
    assert search.run(owner, Search(period="2026-10", q="共同%", kind="bank"))["items"] == []
    match = Search(period="2026-10", q="川A12345", kind="sheet", minimum=1201, maximum=1201)
    found = search.run(operator, match)["items"]
    assert len(found) == 1 and found[0]["record_no"] == "A001"
    assert "storage_key" not in json.dumps(found)
    trace = match.model_copy(update={"inspect": found[0]["identity"]})
    detail = search.run(operator, trace)["detail"]
    assert detail["line"] == 3 and not detail.get("voucher_id")
    assert "storage_key" not in json.dumps(detail)
    with pytest.raises(AccountingError):
        search.run(owner, trace)
    directory.revoke_book_member(owner, bid, operator.user_id)
    assert search.run(operator, plain)["answer"]["total_cents"] is None
    with pytest.raises(AccountingError):
        search.run(
            operator, plain.model_copy(update={"inspect": restricted["items"][0]["identity"]})
        )
    with pytest.raises(AccountingError):
        search.run(operator, trace)


def test_two_companies_and_revoke(business, tmp_path):
    exercise(
        business.db, business.manager, business.book["id"], business.other_book["id"], tmp_path
    )


@pytest.mark.parametrize(
    "value",
    [
        {"period": "2026-13", "q": "a"},
        {"period": "2026-10", "through": "2027-10", "q": "a"},
        {"period": "2026-10", "minimum": 200, "maximum": 100},
        {"period": "2026-10", "q": "  "},
        {"period": "2026-10", "minimum": True},
        {"period": "2026-10", "q": "a", "company": "unknown"},
    ],
)
def test_limits(value):
    with pytest.raises(ValidationError):
        Search(**value)


def test_company_only_role_rejected(business):
    with pytest.raises(AccountingError):
        GroupQuery(business.db).run(
            business.actors["employee"], Search(period="2026-10", q="供应商")
        )


def test_verified_sheet_draft_is_traceable(business, tmp_path):
    bid = business.book["id"]
    roles = team(business.db, business.manager, bid)
    service = FscImportService(business.db, storage=AttachmentStore(tmp_path))
    envelope = receive(service, roles["D"], bid)["id"]
    service.confirm(roles["E"], envelope, 1)
    flow = SheetVouchers(service, business.ledger)
    args = roles["B"], bid, envelope, SheetSelection(debit="1002", credit="1122")
    flow.prepare(*args, flow.prepare(*args, "")["fingerprint"])
    search = GroupQuery(business.db)
    filters = Search(period="2026-10", kind="sheet", q="川A12345")
    items = search.run(roles["B"], filters)["items"]
    assert len(items) == 2
    for item in items:
        detail = search.run(roles["B"], filters.model_copy(update={"inspect": item["identity"]}))[
            "detail"
        ]
        assert detail["group_cents"] == 1204 and detail["group_count"] == 2
        assert detail["draft_state"] == "draft"
    assert search.run(roles["A"], filters)["items"] == []


def test_industry_source_contract_driver_and_period_amounts(business, tmp_path):
    exercise_industry(business.db, business.manager, business.book["id"], tmp_path)


def exercise_industry(db, owner, bid, tmp_path):
    from test_industry_period import PREPAID, MEDIA, FLEET

    roles = team(db, owner, bid)
    service = FscImportService(db, storage=AttachmentStore(tmp_path))
    water = "日期,单号,小区,收费项目,收款方式,金额,退款,已解缴\n2026-10-01,W1,东,水费,现金,100,10,90.01\n合计,,,,,100,,"
    query = GroupQuery(db)
    for recipe, text, key, expected in (
        ("taxi_ledger", FLEET, "D01", None),
        ("media_schedule", MEDIA, "PRJ001", 3334),
        ("property_prepaid", PREPAID, "C001", 3333),
        ("utilities", water, "水费", None),
    ):
        upload_args = roles["D"], bid, recipe, "test.csv", "text/csv", text.encode()
        p = service.original_sheet(*upload_args)
        service.original_sheet(*upload_args, p["fingerprint"])
        args = Search(period="2026-10", q=key, kind="sheet", minimum=10000)
        assert query.run(roles["A"], args)["items"] == []
        (item,) = query.run(roles["E"], args)["items"]
        detail = query.run(roles["E"], args.model_copy(update={"inspect": item["identity"]}))[
            "detail"
        ]
        assert item["amount_cents"] == 10000
        assert item["contract_amount"] == (expected is not None)
        assert detail.get("current_cents") == expected
    assert len(query.run(roles["E"], Search(period="2026-10", q="C1", kind="sheet"))["items"]) == 1
    recent=Search(period="2026-10",recent=True)
    own=query.run(roles["D"],recent)
    assert {r["book_id"] for r in own["items"]}=={bid}
    assert len(own["items"])>=4 and all(r["handled_at"] for r in own["items"])
    first=own["items"][0]
    assert query.run(roles["D"],recent.model_copy(update={"inspect":first["identity"]}))["item"]==first
    assert query.run(roles["E"],recent)["items"]==[]
    assert query.run(roles["A"],recent)["items"]==[]
    with pytest.raises(ValidationError):
        Search(period="2026-10",recent=True,question="本月银行支出合计多少")



def test_invoice_evidence_requires_real_accrual(invoices):
    case = invoices
    actor = case.actors["accountant"]
    bid = case.book["id"]
    add_tax_accounts(case, actor)
    number = "25442000000000000091"
    created = upload(
        case,
        actor,
        csv_bytes(
            [
                invoice_row(number, buyer="应收客户"),
                invoice_row("25442000000000000092", buyer="其他客户"),
            ]
        ),
    )
    batch = case.invoices.create(actor, bid, created["id"])
    lines = case.invoices.get_batch(actor, bid, batch["id"])["rows"]
    first, second = sorted(r["line"] for r in lines)
    case.invoices.accrue(
        actor,
        bid,
        batch["id"],
        InvoiceAccrualRequest(
            items=[
                InvoiceAccrualItem(
                    line=first,
                    settlement_account="1122",
                    profit_account="6001",
                    tax_account="2221.01",
                )
            ],
            reason="查数测试只挂第一行",
        ),
    )
    # A pre-existing external_id that happens to look like an invoice is not a relationship.
    with case.db.transaction(write=True, actor=case.manager) as conn:
        sid = uuid4().hex
        conn.execute(
            "INSERT INTO sources(id,book_id,external_id,source_name,date,description,counterparty,amount_cents,direction,evidence_ref,fingerprint,source_kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sid,
                bid,
                f"invoice:{batch['id']}:{second}",
                "独立业务",
                "2026-10-05",
                "独立业务来源",
                "其他客户",
                113000,
                "income",
                "无发票关联",
                uuid4().hex * 2,
                "business",
            ),
        )
        conn.execute(
            "INSERT INTO drafts(id,book_id,source_id,description,explanation) VALUES(?,?,?,?,?)",
            (uuid4().hex, bid, sid, "独立业务草稿", "非挂账"),
        )
    search = GroupQuery(case.db)
    for term, expected in ((number, True), ("其他客户", False)):
        args = Search(period="2026-10", kind="invoice", q=term, minimum=113000)
        (item,) = search.run(case.manager, args)["items"]
        detail = search.run(case.manager, args.model_copy(update={"inspect": item["identity"]}))[
            "detail"
        ]
        assert ("draft_state" in detail) == expected
        assert "voucher_id" not in detail
