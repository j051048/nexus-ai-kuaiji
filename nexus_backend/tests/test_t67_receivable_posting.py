"""From a real connector import to posted, reconcilable open items without pre-seeding AR."""

import pytest
from app.accounting.domain import AccountingError
from app.documents.models import (
    DocumentApprove,
    DocumentReversalRequest,
    DocumentSubmit,
    DocumentUpdate,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.ledgers.models import EntityCreate
from app.ledgers.service import LedgersService
from app.subledger.models import ControlAccountCreate, OpenItemCreate
from app.subledger.service import SubledgerService
from app.tplus.service import TplusService
from test_d1d3_tplus import _switch_payload, _outsider_actor
from test_p1_02_document_vouchers import docs, _balanced_lines  # noqa: F401
from test_t12_t17_close import load, RECEIVABLE_HEADER, CONTRACT, Income


def prepare(c, *, party=True, control=True, lines=None):
    b = c.book["id"]
    with c.db.transaction(actor=c.manager) as conn:
        ar = conn.execute(
            "SELECT a.id,a.current_version FROM ledger_accounts a "
            "JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version "
            "JOIN ledger_periods p ON p.ledger_id=a.ledger_id WHERE p.book_id=? AND v.code='1122'",
            (b,),
        ).fetchone()
    entity = None
    if party:
        entity = LedgersService(c.db).create_entity(
            c.manager, b, EntityCreate(kind="counterparty", code="CU001", name="张三")
        )
    if control:
        SubledgerService(c.db).configure_control_account(
            c.manager,
            ControlAccountCreate(
                book_id=b,
                kind="receivable",
                control_account_id=ar["id"],
                control_account_version=ar["current_version"],
                required_aux=[],
                effective_from="2026-10",
                reason="验收合成应收控制科目",
            ),
        )
    load(c, c.manager, b, "chuguan_contract", CONTRACT)
    load(
        c,
        c.manager,
        b,
        "chuguan_receivable",
        RECEIVABLE_HEADER + "\nYS-10,HT-1,张三,2026-10-15,2026-10-28,113.57,未收",
    )
    income = Income(c.db)
    item = income.pending(c.creator, b)[0]
    assert not item["problem"]
    d = income.prepare(c.creator, b, item["id"], item["fingerprint"])
    doc_id = d["id"]
    assert income.prepare(c.creator, b, item["id"], item["fingerprint"])["id"] == doc_id
    d = c.service.update(
        c.creator,
        b,
        doc_id,
        DocumentUpdate(expected_version=d["version"], lines=lines or _balanced_lines()),
    )
    d = c.service.submit(c.creator, b, doc_id, DocumentSubmit(expected_version=d["version"]))
    d = c.service.approve(
        c.reviewer, b, doc_id, DocumentApprove(expected_version=d["version"], note="合成资料确认")
    )
    c.service.generate_voucher(
        c.creator, b, doc_id, DocumentVoucherRequest(expected_version=d["version"])
    )
    return d, entity, ar


def review(c, d):
    return c.service.review_voucher(
        c.reviewer,
        c.book["id"],
        d["id"],
        DocumentVoucherReview(expected_version=d["version"], reason="独立核对出管收入原单"),
    )


def verify_post(c, d):
    b = c.book["id"]
    sub = SubledgerService(c.db)
    assert not sub.list_items(c.reviewer, b)
    posted = review(c, d)
    voucher = posted["vouchers"]["generation"]["voucher"]
    assert voucher["amount"] == "113.57" and voucher["status"] == "posted"
    assert review(c, d)["vouchers"]["generation"]["voucher"]["id"] == voucher["id"]
    rec = sub.control_reconciliation(c.reviewer, b)
    assert rec["passed"], rec["rows"]
    assert rec["rows"][0]["book_cents"] == rec["rows"][0]["subledger_cents"] == 11357
    items = sub.list_items(c.reviewer, b, "receivable")
    assert len(items) == 1
    item = items[0]
    assert item["source_kind"] == "voucher" and item["source_id"] == voucher["id"]
    assert item["due_date"] == "2026-10-28"
    assert item["remaining_cents"] == 11357
    assert sub.item_workspace(c.reviewer, b, item["id"])["source"]["verified"]
    with c.db.transaction(actor=c.reviewer) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM connector_record_links WHERE book_id=? AND entity_id=? AND engine='subledger' AND status='linked'",
                (b, item["id"]),
            ).fetchone()[0]
            == 1
        )
    return item


def reverse(c, d):
    b = c.book["id"]
    c.service.request_reversal(
        c.creator,
        b,
        d["id"],
        DocumentReversalRequest(expected_version=d["version"], reason="合成来源冲销"),
    )
    return c.service.review_reversal(
        c.reviewer,
        b,
        d["id"],
        DocumentVoucherReview(expected_version=d["version"], reason="独立复核冲销原单"),
    )


def verify_reversal(c, d, item):
    b = c.book["id"]
    sub = SubledgerService(c.db)
    assert reverse(c, d)["status"] == "reversed"
    assert sub.control_reconciliation(c.reviewer, b)["passed"]
    assert sub.list_items(c.reviewer, b)[0]["remaining_cents"] == 0
    workspace = sub.item_workspace(c.reviewer, b, item["id"])
    assert workspace["item"]["remaining_cents"] == workspace["item"]["allocated_cents"] == 0
    assert workspace["item"]["status"] == "cancelled"
    assert not workspace["can_allocate"] and not workspace["vouchers"]
    with c.db.transaction(actor=c.reviewer) as conn:
        assert (
            conn.execute(
                "SELECT cents FROM c01_item_residuals WHERE id=?", (item["id"],)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM subledger_allocations WHERE item_id=?", (item["id"],)
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("external", [False, True])
def test_fresh_receivable_replay_then_reversal(docs, external):
    if external:
        TplusService(docs.db).switch_authority(
            docs.manager, _switch_payload(docs.book["company_id"], "external", 0)
        )
    d, _, _ = prepare(docs)
    item = verify_post(docs, d)
    with pytest.raises(AccountingError) as ex:
        SubledgerService(docs.db).item_workspace(_outsider_actor(docs), docs.book["id"], item["id"])
    assert ex.value.status == 404
    verify_reversal(docs, d, item)


@pytest.mark.parametrize("missing", ["party", "control", "opening", "duplicate_name", "offset"])
def test_missing_or_conflicting_evidence_rolls_back_post(docs, missing):
    b = docs.book["id"]
    lines = _balanced_lines()
    if missing == "offset":
        lines[-1] = lines[-1].model_copy(update={"account_code": "2202"})
    d, party, ar = prepare(
        docs, party=missing != "party", control=missing != "control", lines=lines
    )
    if missing == "offset":
        with docs.db.transaction(actor=docs.manager) as conn:
            ap = conn.execute(
                "SELECT a.id FROM ledger_accounts a JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version JOIN ledger_periods p ON p.ledger_id=a.ledger_id WHERE p.book_id=? AND v.code='2202'",
                (b,),
            ).fetchone()[0]
        SubledgerService(docs.db).configure_control_account(
            docs.manager,
            ControlAccountCreate(
                book_id=b,
                kind="payable",
                control_account_id=ap,
                control_account_version=1,
                effective_from="2026-10",
                reason="合成应付控制科目",
            ),
        )
    if missing == "duplicate_name":
        LedgersService(docs.db).create_entity(
            docs.manager, b, EntityCreate(kind="counterparty", code="CU002", name="张三")
        )
    if missing == "opening":
        SubledgerService(docs.db).create_item(
            docs.reviewer,
            OpenItemCreate(
                book_id=b,
                kind="receivable",
                control_account_id=ar["id"],
                control_account_version=1,
                counterparty_id=party["id"],
                original_date="2026-10-01",
                amount="113.57",
                source_kind="opening",
                source_id="YS-10",
                reason="本地合成期初事项",
            ),
        )
    with pytest.raises(AccountingError) as ex:
        review(docs, d)
    assert ex.value.status == 409
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute("SELECT count(*) FROM vouchers WHERE book_id=?", (b,)).fetchone()[0] == 0
        )
        assert conn.execute(
            "SELECT count(*) FROM subledger_items WHERE book_id=?", (b,)
        ).fetchone()[0] == int(missing == "opening")


def test_partial_collection_requires_undo_before_reversal(docs):
    from app.documents.models import DocumentLineInput
    from app.subledger.models import AllocationCreate, AllocationPart
    from test_c2c4_connectors_business import _posted_voucher_for

    d, _, _ = prepare(docs)
    item = verify_post(docs, d)
    sub = SubledgerService(docs.db)
    b = docs.book["id"]
    for amount, remaining in [("13.57", 10000), ("100.00", 0)]:
        payment = _posted_voucher_for(
            docs,
            summary="合成收款" + amount,
            lines=[
                DocumentLineInput(
                    summary="银行到账", account_code="1002", amount=amount, direction="debit"
                ),
                DocumentLineInput(
                    summary="收回应收", account_code="1122", amount=amount, direction="credit"
                ),
            ],
        )
        payload = AllocationCreate(
            book_id=b,
            voucher_id=payment,
            parts=[AllocationPart(item_id=item["id"], amount=amount)],
            idempotency_key=payment,
            reason="合成分次收款",
        )
        sub.allocate(docs.reviewer, payload)
        sub.allocate(docs.reviewer, payload)
        assert sub.control_reconciliation(docs.reviewer, b)["passed"]
        assert sub.list_items(docs.reviewer, b)[0]["remaining_cents"] == remaining
        if remaining:
            with pytest.raises(AccountingError, match="核销"):
                reverse(docs, d)
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute("SELECT count(*) FROM vouchers WHERE book_id=?", (b,)).fetchone()[0] == 3
        )
        assert (
            conn.execute(
                "SELECT cents FROM c01_item_residuals WHERE id=?", (item["id"],)
            ).fetchone()[0]
            == 0
        )


def test_traced_ar_cannot_be_recreated_manually(docs):
    d, party, ar = prepare(docs)
    item = verify_post(docs, d)
    sub = SubledgerService(docs.db)
    for ref in (item["source_id"], "YS-10"):
        with pytest.raises(AccountingError) as err:
            sub.create_item(
                docs.reviewer,
                OpenItemCreate(
                    book_id=docs.book["id"],
                    kind="receivable",
                    control_account_id=ar["id"],
                    control_account_version=1,
                    counterparty_id=party["id"],
                    original_date="2026-10-15",
                    amount="113.57",
                    source_kind="voucher",
                    source_id=ref,
                    source_version=d["version"],
                    reason="同一应收不能重复挂账",
                ),
            )
        assert err.value.status == 409
    assert sub.control_reconciliation(docs.reviewer, docs.book["id"])["passed"]


@pytest.mark.parametrize("cancelled", [False, True])
def test_posted_source_carries_once_only_if_outstanding(docs, cancelled):
    from app.b04_close.models import CloseCommand, ClosePreflight
    from app.b04_close.service import CloseService
    from app.reports.models import ReportCommand
    from app.reports.service import ReportService
    from app.ledgers.models import PeriodCreate
    from app.subledger.models import PeriodBridgeCreate
    from app.opening.models import (
        OpeningCommand,
        OpeningImport,
        OpeningLineInput,
        OpeningPackageCreate,
    )
    from app.opening.service import OpeningService
    from app.posting.models import OpeningBind
    from app.posting.service import PostingService

    c = docs
    d, _, _ = prepare(c)
    item = verify_post(c, d)
    if cancelled:
        verify_reversal(c, d, item)
    prev, period = "2026-10", "2026-11"
    old = c.book["id"]
    report = ReportService(c.db)
    rid = report.create(c.manager, old, prev)["report"]["id"]
    report.validate(c.manager, rid)
    report.review(c.reviewer, rid, ReportCommand(expected_version=1, reason="独立复核合成报表"))
    close = CloseService(c.db)
    run = close.preflight(
        c.manager,
        ClosePreflight(
            book_id=old,
            period=prev,
            report_id=rid,
            idempotency_key="t67-month-close",
            reason="跨期应收核对",
        ),
    )
    assert run["close"]["status"] == "preflight_passed", run["checks"]
    command = CloseCommand(expected_version=1, reason="独立月末复核")
    close.review(c.reviewer, run["close"]["id"], command)
    close.lock(c.reviewer, run["close"]["id"], command)
    with c.db.transaction(actor=c.manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (old,)
        ).fetchone()[0]
        policy_id = conn.execute(
            "SELECT id FROM accounting_policies WHERE ledger_id=?", (ledger_id,)
        ).fetchone()[0]
        lines = conn.execute(
            "SELECT l.account_id,l.account_version,l.code_snapshot FROM voucher_lines l WHERE l.voucher_id=?",
            (item["source_id"],),
        ).fetchall()
    target = LedgersService(c.db).create_period(
        c.manager,
        old,
        PeriodCreate(
            period=period, name="次月核算", source_book_id=old, idempotency_key="t67-next-period"
        ),
    )["book_id"]
    opening = OpeningService(c.db)
    pack = opening.create_package(
        c.manager,
        OpeningPackageCreate(ledger_id=ledger_id, target_period=period, policy_id=policy_id),
    )
    entries = []
    for line in lines:
        code = line["code_snapshot"]
        value = {"1122": "113.57", "6001": "100.50", "2221": "13.07"}[code]
        debit = code == "1122"
        entries.append(
            OpeningLineInput(
                account_id=line["account_id"],
                account_version=line["account_version"],
                year_opening="0.00",
                ytd_debit=value if debit or cancelled else "0.00",
                ytd_credit=value if not debit or cancelled else "0.00",
                opening="0.00" if cancelled else value if debit else "-" + value,
            )
        )
    version = opening.import_version(
        c.manager,
        pack["package"]["id"],
        OpeningImport(idempotency_key="t67-freeze-opening", reason="延续前期余额", lines=entries),
    )["version"]["id"]
    opening.validate_version(c.manager, version)
    cmd = OpeningCommand(expected_version=1, reason="复核期初余额")
    opening.submit_version(c.manager, version, cmd)
    opening.approve_version(c.reviewer, version, cmd)
    opening.freeze_version(c.reviewer, version, cmd)
    PostingService(c.db).bind_opening(
        c.manager, OpeningBind(book_id=target, package_version_id=version, reason="绑定本期期初")
    )
    sub = SubledgerService(c.db)
    req = PeriodBridgeCreate(
        book_id=target,
        source_book_id=old,
        idempotency_key="t67-carry-forward",
        reason="已锁余额带入本期",
    )
    bridge = sub.create_period_bridge(c.manager, req)
    assert sub.create_period_bridge(c.manager, req) == bridge
    assert sub.control_reconciliation(c.manager, target)["passed"]
    assert len(bridge["items"]) == len(sub.list_items(c.manager, target)) == int(not cancelled)
    if not cancelled:
        assert bridge["items"][0]["source_item_id"] == item["id"]
        assert bridge["items"][0]["remaining_cents"] == 11357


def test_generic_manual_review_and_replay_also_sync_documents(docs):
    from app.accounting.review_policy_models import ManualReviewApproval, ManualReviewPost
    from app.posting.manual_review import ManualReviewService

    d, _, _ = prepare(docs)
    b = docs.book["id"]
    with docs.db.transaction(actor=docs.manager) as conn:
        req = conn.execute(
            "SELECT m.* FROM manual_review_requests m JOIN accounting_document_vouchers v ON v.review_request_id=m.id WHERE v.document_id=? AND v.kind='generation'",
            (d["id"],),
        ).fetchone()
    manual = ManualReviewService(docs.db)
    manual.approve(
        docs.reviewer,
        req["id"],
        ManualReviewApproval(
            expected_version=req["version"],
            expected_policy_version=req["policy_version"],
            reason="独立复核出管应收",
        ),
    )
    cmd = ManualReviewPost(expected_version=req["version"] + 1, command_key=req["command_key"])
    posted = manual.post(docs.reviewer, req["id"], cmd)["voucher"]
    assert manual.post(docs.reviewer, req["id"], cmd)["voucher"]["id"] == posted["id"]
    assert review(docs, d)["vouchers"]["generation"]["voucher"]["id"] == posted["id"]
    sub = SubledgerService(docs.db)
    assert sub.control_reconciliation(docs.reviewer, b)["passed"]
    assert len(sub.list_items(docs.reviewer, b)) == 1


def test_two_equal_ar_one_bank_receipt_and_unconfirmed_proxy_payment(docs):
    from app.subledger.models import BankAccountCreate
    from app.writeoff.service import WriteoffService
    from app.writeoff.models import (
        WriteoffSuggestionQuery,
        WriteoffPartInput,
        WriteoffConfirm,
        WriteoffPost,
        WriteoffReview,
        WriteoffVersionRequest,
    )
    from test_opt07_writeoff import _import_receipt, _import_statement, _create_order, _spec

    c = docs
    b = c.book["id"]
    d, party, ar = prepare(c)
    first = verify_post(c, d)
    load(
        c,
        c.manager,
        b,
        "chuguan_receivable",
        RECEIVABLE_HEADER + "\nYS-11,HT-1,张三,2026-10-15,2026-10-28,113.57,未收",
    )
    income = Income(c.db)
    other = next(x for x in income.pending(c.creator, b) if x["number"] == "YS-11")
    d = income.prepare(c.creator, b, other["id"], other["fingerprint"])
    doc_id = d["id"]
    d = c.service.update(
        c.creator, b, doc_id, DocumentUpdate(expected_version=d["version"], lines=_balanced_lines())
    )
    d = c.service.submit(c.creator, b, doc_id, DocumentSubmit(expected_version=d["version"]))
    d = c.service.approve(
        c.reviewer,
        b,
        doc_id,
        DocumentApprove(expected_version=d["version"], note="核对第二张同额应收"),
    )
    c.service.generate_voucher(
        c.creator, b, doc_id, DocumentVoucherRequest(expected_version=d["version"])
    )
    review(c, d)
    sub = SubledgerService(c.db)
    items = sub.list_items(c.manager, b)
    assert len(items) == 2 and first["id"] in [i["id"] for i in items]
    with c.db.transaction(actor=c.manager) as conn:
        bank = conn.execute(
            "SELECT a.id FROM ledger_accounts a JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version JOIN ledger_periods p ON p.ledger_id=a.ledger_id WHERE p.book_id=? AND v.code='1002'",
            (b,),
        ).fetchone()
    c.bank_account = sub.create_bank_account(
        c.manager,
        BankAccountCreate(
            book_id=b,
            name="合成基本户",
            ledger_account_id=bank["id"],
            ledger_account_version=1,
            reason="合成收款核销",
        ),
    )
    c.accounts = {"1122": ar, "1002": bank}
    c.writeoff = WriteoffService(c.db)
    c.maker = c.creator
    receipts = _import_receipt(
        c,
        "chengdu_bank",
        [
            "CD-Z,2026-10-20,收款,张三,622200001111,合成回单公司,622200009999,227.14,收款,十月合并,HT-1",
            "CD-L,2026-10-19,收款,李四,622200003333,合成回单公司,622200009999,113.57,代付,十月代付,HT-1",
        ],
        key="t67-bank-receipts",
    )["created"]["receipts"]
    line_id = _import_statement(
        c,
        "chengdu_bank",
        [
            "LS-Z,2026-10-20,合成回单公司,622200009999,张三,622200001111,贷,227.14,1800.00,收款,十月合并,HT-1,CD-Z"
        ],
        key="t67-bank-lines",
    )["created"]["statement_lines"][0]
    proposals = c.writeoff.suggestions(c.reviewer, WriteoffSuggestionQuery(book_id=b))["proposals"]
    proxy = next(p for p in proposals if p["receipt_no"] == "CD-L")
    assert not proxy["candidate_allocations"] and proxy["unallocated_cents"] == 11357
    proposal = next(p for p in proposals if p["receipt_no"] == "CD-Z")
    assert proposal["receipt_id"] in receipts and proposal["match_state"] == "unique"
    assert {p["item_id"] for p in proposal["candidate_allocations"]} == {i["id"] for i in items}
    order = _create_order(
        c,
        counterparty_name="张三",
        counterparty_id=party["id"],
        receipt_id=proposal["receipt_id"],
        bank_line_id=line_id,
        source_type="receipt",
        total="227.14",
        allocations=[WriteoffPartInput(item_id=i["id"], amount="113.57") for i in items],
        voucher_spec=_spec(c, "1002", "1122", "227.14", "合成合并收款"),
        idempotency_key="t67-confirm-merged",
    )["order"]
    oid = order["id"]
    c.writeoff.accept(c.maker, oid, WriteoffVersionRequest(expected_version=1))
    pending = c.writeoff.confirm(c.maker, oid, WriteoffConfirm(expected_version=2))
    req = pending["voucher_review"]
    c.writeoff.review(
        c.reviewer,
        oid,
        WriteoffReview(
            expected_version=3,
            expected_review_version=req["version"],
            expected_policy_version=req["policy_version"],
            reason="合成合并收款独立复核",
        ),
    )
    assert sum(i["remaining_cents"] for i in sub.list_items(c.reviewer, b)) == 22714
    posted = c.writeoff.post(
        c.reviewer,
        oid,
        WriteoffPost(expected_version=4, expected_review_version=req["version"] + 1),
    )
    assert posted["writeoff_status"] == "confirmed"
    assert not c.writeoff.overview(c.manager, b)["open_items"]
    assert sub.control_reconciliation(c.reviewer, b)["passed"]
    assert all(i["remaining_cents"] == 0 for i in sub.list_items(c.reviewer, b))


def test_reversal_removes_work_and_invalidates_bank_investigation(docs):
    from app.agent.investigation import _bank_version
    from app.subledger.models import BankAccountCreate
    from app.writeoff.service import WriteoffService
    from test_opt07_writeoff import _import_receipt

    c = docs
    b = c.book["id"]
    d, _, _ = prepare(c)
    item = verify_post(c, d)
    with c.db.transaction(actor=c.manager) as conn:
        bank = conn.execute(
            "SELECT a.id FROM ledger_accounts a JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version JOIN ledger_periods p ON p.ledger_id=a.ledger_id WHERE p.book_id=? AND v.code='1002'",
            (b,),
        ).fetchone()
    c.bank_account = SubledgerService(c.db).create_bank_account(
        c.manager,
        BankAccountCreate(
            book_id=b,
            name="合成基本户",
            ledger_account_id=bank["id"],
            ledger_account_version=1,
            reason="合成收款核销",
        ),
    )
    c.writeoff = WriteoffService(c.db)
    c.maker = c.creator
    receipt = _import_receipt(
        c,
        "chengdu_bank",
        [
            "CD-10,2026-10-20,收款,张三,622200001111,合成回单公司,622200009999,113.57,收款,十月收入,HT-1",
        ],
        key="t67-bank-reversal",
    )["created"]["receipts"][0]
    assert c.writeoff.overview(c.manager, b)["counts"]["open_items"] == 1
    with c.db.transaction(actor=c.manager) as conn:
        before = _bank_version(conn, b, receipt)
    verify_reversal(c, d, item)
    with c.db.transaction(actor=c.manager) as conn:
        assert _bank_version(conn, b, receipt) != before
    overview = c.writeoff.overview(c.manager, b)
    assert overview["counts"]["open_items"] == 0 and not overview["open_items"]
