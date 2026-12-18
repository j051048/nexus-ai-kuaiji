"""Actual lock, frozen opening, residual bridge, new month settlement and independent review."""

import pytest
from app.accounting.database import Database
from app.accounting.models import BookMemberGrant
from app.b04_close.models import CloseCommand, ClosePreflight
from app.b04_close.service import CloseService
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from app.ledgers.models import PeriodCreate
from app.ledgers.service import LedgersService
from app.subledger.models import OpenItemCreate, PeriodBridgeCreate, BankAccountCreate
from app.opening.models import OpeningCommand, OpeningImport, OpeningLineInput, OpeningPackageCreate
from app.posting.models import OpeningBind, ManualVoucher, ManualLine
from app.writeoff.service import WriteoffService
from app.writeoff.intake import Upload, Intake
from app.writeoff.models import (
    WriteoffSuggestionQuery,
    WriteoffOrderCreate,
    WriteoffConfirm,
    WriteoffPost,
    WriteoffReview,
    WriteoffVersionRequest,
)
from test_opt07_writeoff import make_book, CD_RECEIPT_HEADER, CD_STATEMENT_HEADER
from review_policy_fixtures import post_reviewed_manual


def run_bridge(db, prev, period):
    c = make_book(db, prev, carry=True)
    old = c.book["id"]

    def ar(book, month):
        return c.subledger.create_item(
            c.manager,
            OpenItemCreate(
                book_id=book,
                kind="receivable",
                counterparty_id=c.entities["合成客户甲"]["id"],
                control_account_id=c.accounts["1122"]["id"],
                control_account_version=1,
                original_date=month + "-01",
                due_date=month + "-28",
                amount="7200.00",
                reason="合成合同应收",
            ),
        )

    source = ar(old, prev)
    report = ReportService(db)
    rid = report.create(c.manager, old, prev)["report"]["id"]
    report.validate(c.manager, rid)
    report.review(c.reviewer, rid, ReportCommand(expected_version=1, reason="独立复核合成报表"))
    close = CloseService(db)
    review = close.preflight(
        c.manager,
        ClosePreflight(
            book_id=old,
            period=prev,
            report_id=rid,
            idempotency_key="hx-close-0001",
            reason="月末结账验证",
        ),
    )
    assert review["close"]["status"] == "preflight_passed", review["checks"]
    command = CloseCommand(expected_version=1, reason="独立月末复核")
    close.review(c.reviewer, review["close"]["id"], command)
    close.lock(c.reviewer, review["close"]["id"], command)
    ledger = LedgersService(db)
    target = ledger.create_period(
        c.manager,
        old,
        PeriodCreate(
            period=period, name="次月核算", source_book_id=old, idempotency_key="hx-next-period"
        ),
    )["book_id"]
    for person, role in [(c.reviewer, "reviewer"), (c.maker, "editor")]:
        c.directory.grant_book_member(c.manager, target, person.user_id, BookMemberGrant(role=role))
    pack = c.opening.create_package(
        c.manager,
        OpeningPackageCreate(ledger_id=c.ledger_id, target_period=period, policy_id=c.policy["id"]),
    )
    version = c.opening.import_version(
        c.manager,
        pack["package"]["id"],
        OpeningImport(
            idempotency_key="hx-freeze-opening",
            reason="延续上期未清应收",
            lines=[
                OpeningLineInput(
                    account_id=c.accounts[code]["id"],
                    account_version=1,
                    year_opening="7200.00" if code == "1122" else "-7200.00",
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening="7200.00" if code == "1122" else "-7200.00",
                )
                for code in ("1122", "2241")
            ],
        ),
    )["version"]["id"]
    c.opening.validate_version(c.manager, version)
    cmd = OpeningCommand(expected_version=1, reason="复核期初余额")
    c.opening.submit_version(c.manager, version, cmd)
    c.opening.approve_version(c.reviewer, version, cmd)
    c.opening.freeze_version(c.reviewer, version, cmd)
    c.posting.bind_opening(
        c.manager, OpeningBind(book_id=target, package_version_id=version, reason="绑定本期期初")
    )
    bridge = c.subledger.create_period_bridge(
        c.manager,
        PeriodBridgeCreate(
            book_id=target,
            source_book_id=old,
            idempotency_key="hx-carry-forward",
            reason="已锁余额带入本期",
        ),
    )
    assert bridge["items"][0]["source_item_id"] == source["id"]
    bank = c.subledger.create_bank_account(
        c.manager,
        BankAccountCreate(
            book_id=target,
            name="收款银行",
            ledger_account_id=c.accounts["1002"]["id"],
            ledger_account_version=1,
            reason="收款账户配置",
        ),
    )
    post_reviewed_manual(
        c.posting,
        c.manager,
        ManualVoucher(
            book_id=target,
            voucher_date=period + "-01",
            command_key="hx-new-income",
            description="本期确认收入",
            lines=[
                ManualLine(account_id=c.accounts["1122"]["id"], account_version=1, debit="7200.00"),
                ManualLine(
                    account_id=c.accounts["6001"]["id"], account_version=1, credit="7200.00"
                ),
            ],
        ),
    )
    current = ar(target, period)
    w = WriteoffService(db)
    service = Intake(w)
    for kind, data in [
        (
            "bank_statement",
            CD_STATEMENT_HEADER
            + "\n"
            + f"LS-01,{period}-15,合成回单公司,622200009999,合成客户甲,622200001111,贷,14400.00,14400.00,规费,两期,HT-01,HX-202612-0003",
        ),
        (
            "bank_receipt",
            CD_RECEIPT_HEADER
            + "\n"
            + f"HX-202612-0003,{period}-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,14400.00,规费,两期,HT-01",
        ),
    ]:
        upload = Upload(
            book_id=target,
            bank="chengdu_bank",
            kind=kind,
            filename="资料.csv",
            content=data,
            account="622200009999",
            bank_account_id=bank["id"],
        )
        fp = service.preview(c.maker, upload)["fingerprint"]
        task = service.submit(c.maker, upload, fp)
        service.register(c.reviewer, target, task["id"], fp)
    p = w.suggestions(c.maker, WriteoffSuggestionQuery(book_id=target))["proposals"][0]
    assert p["unallocated_cents"] == 0
    parts = p["candidate_allocations"]
    assert [i["origin_period"] for i in parts] == [prev, period]
    assert parts[0]["bridge_id"] and parts[0]["source_item_id"] == source["id"]
    assert parts[1]["item_id"] == current["id"]
    assert [i["amount_cents"] for i in parts] == [720000, 720000]
    order = w.create_order(
        c.maker,
        WriteoffOrderCreate(
            book_id=target,
            scenario="rent_multi_month",
            source_type="receipt",
            receipt_id=p["receipt_id"],
            bank_line_id=p["candidates"][0]["line_id"],
            counterparty_name="合成客户甲",
            total="14400.00",
            allocations=[{"item_id": i["item_id"], "amount": i["amount"]} for i in parts],
            voucher_spec=p["voucher_draft"],
            idempotency_key="hx-202612-0003",
            reason="人工核对两期应收",
        ),
    )["order"]["id"]
    w.accept(c.maker, order, WriteoffVersionRequest(expected_version=1))
    pending = w.confirm(c.maker, order, WriteoffConfirm(expected_version=2))

    def balances(book):
        return [
            i["remaining_cents"] for i in c.subledger.list_items(c.manager, book, kind="receivable")
        ]

    assert balances(target) == [720000, 720000]
    req = pending["voucher_review"]
    w.review(
        c.reviewer,
        order,
        WriteoffReview(
            expected_version=3,
            expected_review_version=req["version"],
            expected_policy_version=req["policy_version"],
            reason="独立复核两期分配",
        ),
    )
    posted = w.post(
        c.reviewer,
        order,
        WriteoffPost(expected_version=4, expected_review_version=req["version"] + 1),
    )
    assert posted["unallocated_cents"] == 0 and posted["voucher_status"] == "posted"
    assert balances(old) == [720000] and balances(target) == [0, 0]
    from test_d1d3_tplus import (
        TplusService,
        ExportBatchCreate,
        ReceiptSubmit,
        _receipt_csv,
        cents_to_money,
    )

    svc = TplusService(db)
    data = svc.create_batch(
        c.reviewer,
        ExportBatchCreate(book_id=target, dataset="vouchers", idempotency_key="bridge-export"),
    )
    batch = data["batch"]
    lines = [
        dict(
            key=r["item_key"],
            ref=f"记-{i}",
            debit=cents_to_money(r["debit_cents"]),
            credit=cents_to_money(r["credit_cents"]),
        )
        for i, r in enumerate(data["items"], 1)
    ]
    svc.submit_receipt(
        c.reviewer,
        batch["id"],
        ReceiptSubmit(
            receipt_ref="两期回执",
            content=_receipt_csv(batch["id"], 1, batch["content_sha256"], lines),
        ),
    )
    detail = svc.get_batch(c.reviewer, batch["id"])
    trace = next(t for t in detail["voucher_trace"] if t["receipt_no"] == "HX-202612-0003")
    assert trace["external_ref"] == next(
        r["ref"] for r in lines if r["key"] == posted["voucher_id"]
    )
    assert trace["allocations"] == [{"period": m, "amount_cents": 720000} for m in (prev, period)]
    assert sum(l["debit_cents"] for l in trace["lines"]) == 1440000
    assert not svc.get_batch(c.maker, batch["id"])["voucher_trace"]


@pytest.mark.parametrize(("prev", "period"), [("2026-11", "2026-12"), ("2026-12", "2027-01")])
def test_real_bridge(tmp_path, prev, period):
    run_bridge(Database(tmp_path / "bridge.db"), prev, period)
