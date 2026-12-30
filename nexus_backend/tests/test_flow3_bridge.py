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


def run_bridge(db, prev, period, *, wrong_contract=False, partial=False):
    opening = "1000.00" if partial else "7200.00"
    c = make_book(db, prev, carry=True, carry_amount=opening)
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
                amount=opening,
                reason="合成合同应收",
            ),
        )

    source = ar(old, prev)
    if wrong_contract:
        from app.accounting.service import now
        from app.connectors.service import ConnectorService
        from test_t12_t17_close import load, RECEIVABLE_HEADER, CONTRACT

        load(c, c.manager, old, "chuguan_contract", CONTRACT.replace("张三", "合成客户甲").replace("2400.00", "7200.00"))
        load(c, c.manager, old, "chuguan_receivable", RECEIVABLE_HEADER +
             f"\nYS-01,HT-1,合成客户甲,{prev}-01,{prev}-28,7200.00,未收")
        with db.transaction(write=True, actor=c.manager) as conn:
            record = conn.execute(
                "SELECT id FROM connector_records WHERE company_id=? AND channel='chuguan_receivable'",
                (c.book["company_id"],),
            ).fetchone()
            ConnectorService(db)._persist_links(
                conn, c.manager, company_id=c.book["company_id"], book_id=old,
                channel="chuguan_receivable", record_id=record["id"], at=now(),
                result={"links": [dict(engine="subledger", entity_type="subledger_item", entity_id=source["id"], status="linked")]},
            )
    if partial:
        from app.subledger.models import BankIdentityCreate

        stable = c.subledger.create_bank_identity(
            c.manager, BankIdentityCreate(book_id=old, name="合成收款账号", reason="跨年延续同一银行账户")
        )
        old_bank = _bank(c, old, stable["id"])
        _receive_part(c, old_bank, old, prev, "600.00", 100000, source["id"], prev)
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
    amounts = {"1122": "400.00", "1002": "600.00", "2241": "-1000.00"} if partial else {
        "1122": "7200.00", "2241": "-7200.00",
    }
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
                    year_opening=amounts[code],
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening=amounts[code],
                )
                for code in amounts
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
    if partial:
        new_bank = _bank(c, target, stable["id"])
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
    if partial:
        _receive_part(c, new_bank, target, period, "400.00", 40000, source["id"], prev)
        old_summary = WriteoffService(db).overview(c.manager, old)["receivable_rollforward"]
        assert old_summary["settled_cents"] == 60000
        assert old_summary["remaining_cents"] == 40000
        return
    bank = _bank(c, target)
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
    p = _register_payment(c, w, bank, target, period, "14400.00", "14400.00", "HX-202612-0003", "LS-01")
    if wrong_contract:
        from app.accounting.domain import AccountingError
        assert p["candidate_allocations"] == []
        assert p["unallocated_cents"] == 1440000
        assert p["voucher_draft"] is None
        assert "合同" in p["voucher_draft_hint"]
        from test_opt07_writeoff import _spec
        spec = _spec(c, "1002", "1122", "14400.00", "错合同手工核销").model_copy(
            update={"voucher_date": period + "-15"}
        )
        with pytest.raises(AccountingError, match="合同"):
            w.create_order(c.maker, WriteoffOrderCreate(
                book_id=target, scenario="rent_multi_month", source_type="receipt",
                receipt_id=p["receipt_id"], bank_line_id=p["candidates"][0]["line_id"],
                counterparty_name="合成客户甲", total="14400.00",
                allocations=[{"item_id": id_, "amount": "7200.00"}
                             for id_ in (bridge["items"][0]["target_item_id"], current["id"])],
                voucher_spec=spec, idempotency_key="wrong-contract-cross-year", reason="错误合同不得核销",
            ))
        return
    def rollforward():
        summary = w.overview(c.maker, target)["receivable_rollforward"]
        assert summary["carried_cents"] == summary["added_cents"] == 720000
        assert summary["cancelled_cents"] == 0
        return summary["settled_cents"], summary["remaining_cents"]

    assert rollforward() == (0, 1440000)
    assert p["unallocated_cents"] == 0
    parts = p["candidate_allocations"]
    assert [i["origin_period"] for i in parts] == [prev, period]
    assert parts[0]["bridge_id"] and parts[0]["source_item_id"] == source["id"]
    assert parts[0]["due_date"] == prev + "-28"
    from datetime import date
    assert parts[0]["overdue_days"] == (date.fromisoformat(period + "-15") - date.fromisoformat(prev + "-28")).days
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
    assert rollforward() == (0, 1440000)
    posted = _review_and_post(c, w, order, pending)
    assert balances(old) == [720000] and balances(target) == [0, 0]
    assert rollforward() == (1440000, 0)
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
    from app.writeoff.models import WriteoffReverse

    reverse = WriteoffReverse(expected_version=5, idempotency_key="r30a-order-reverse", reason="合成跨月退回核销")
    assert w.reverse(c.reviewer, order, reverse)["writeoff_status"] == "reversed"
    assert w.reverse(c.reviewer, order, reverse)["writeoff_status"] == "reversed"
    assert balances(old) == [720000]
    assert rollforward() == (0, 1440000)


@pytest.mark.parametrize(("prev", "period"), [("2026-11", "2026-12"), ("2026-12", "2027-01")])
def test_real_bridge(tmp_path, prev, period):
    run_bridge(Database(tmp_path / "bridge.db"), prev, period)


def test_r30a_cross_year_must_preserve_contract(tmp_path):
    run_bridge(Database(tmp_path / "origin.db"), "2026-12", "2027-01", wrong_contract=True)


def _bank(c, target, stable_id=None):
    from app.subledger.models import BankBindingCreate, BankBindingReview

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
    if stable_id:
        claim = c.subledger.bind_bank_identity(
            c.manager, BankBindingCreate(
                book_id=target, bank_account_id=bank["id"], stable_bank_id=stable_id,
                idempotency_key="bind-" + target, reason="合成收款银行跨年核对",
            ),
        )
        c.subledger.review_bank_binding(
            c.reviewer, claim["id"], BankBindingReview(decision="approved", reason="独立复核银行账户")
        )
    return bank


def _receive_part(c, bank, target, period, amount, start, original, prev):
    from app.writeoff.models import WriteoffReverse

    db = c.db
    w = WriteoffService(db)
    p = _register_payment(
        c, w, bank, target, period, amount, amount if period == prev else "1000.00",
        f"HX-{period}-001", f"LS-{period}-01",
    )

    def remaining():
        totals = w.overview(c.maker, target)["receivable_rollforward"]
        assert totals["carried_cents"] == (0 if period == prev else 40000)
        return totals["remaining_cents"]

    assert remaining() == start
    parts = p["candidate_allocations"]
    assert len(parts) == 1 and parts[0]["amount"] == amount
    assert parts[0]["due_date"] == prev + "-28"
    if period != prev:
        assert parts[0]["source_item_id"] == original
    order = w.create_order(
        c.maker,
        WriteoffOrderCreate(
            book_id=target,
            scenario="other",
            source_type="receipt",
            receipt_id=p["receipt_id"],
            bank_line_id=p["candidates"][0]["line_id"],
            counterparty_name="合成客户甲",
            total=amount,
            allocations=[{"item_id": i["item_id"], "amount": i["amount"]} for i in parts],
            voucher_spec=p["voucher_draft"],
            idempotency_key="hx-receipt-"+period+"-001",
            reason="人工核对两期应收",
        ),
    )["order"]["id"]
    w.accept(c.maker, order, WriteoffVersionRequest(expected_version=1))
    pending = w.confirm(c.maker, order, WriteoffConfirm(expected_version=2))

    assert remaining() == start
    _review_and_post(c, w, order, pending)
    if period == prev:
        assert remaining() == 40000
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from app.business.storage import AttachmentStore
        from c01_bank_fixture import verify_statement

        with TemporaryDirectory() as path:
            c.subledger.storage = AttachmentStore(Path(path))
            verify_statement(c, c.subledger, bank, "0.00", amount, [(period + "-15", amount)], c.reviewer)
    else:
        assert remaining() == 0
        reverse = WriteoffReverse(expected_version=5, idempotency_key="r30a-undo-partial", reason="退回次月补收")
        assert w.reverse(c.reviewer, order, reverse)["writeoff_status"] == "reversed"
        assert remaining() == 40000


def test_r30a_partial_collection_across_year(tmp_path):
    run_bridge(Database(tmp_path / "partial.db"), "2026-12", "2027-01", partial=True)


def _register_payment(c, w, bank, target, period, amount, balance, reference, serial):
    service = Intake(w)
    for kind, data in [
        (
            "bank_statement",
            CD_STATEMENT_HEADER
            + "\n"
            + f"{serial},{period}-15,合成回单公司,622200009999,合成客户甲,622200001111,贷,{amount},{balance},规费,两期,HT-01,{reference}",
        ),
        (
            "bank_receipt",
            CD_RECEIPT_HEADER
            + "\n"
            + f"{reference},{period}-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,{amount},规费,两期,HT-01",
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
    return w.suggestions(c.maker, WriteoffSuggestionQuery(book_id=target))["proposals"][0]


def _review_and_post(c, w, order, pending):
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
    return posted
