from app.documents.service import DocumentService
from app.accounting.domain import AccountingError
from app.periodic.models import DraftCommand, DraftPost
from app.periodic.service import PeriodicService
from app.posting.models import ManualLine, ManualVoucher
from app.subledger.models import AllocationCreate, AllocationPart, OpenItemCreate
from review_policy_fixtures import post_reviewed_manual
from test_p0_close_upload_postgres import (
    p0_pg,
    p0_case,
    _lock,
    _match_bank,
    _reviewed_close,
    _reviewed_report,
)
from test_opt05_close_publish_postgres import reviewed_close
from app.documents.month_end import MonthEnd, Upload
import pytest


def test_close_rechecks_upload(p0_case, reviewed_close):
    c = p0_case
    prepared = reviewed_close
    s = MonthEnd(DocumentService(c.db))
    b = c.book["id"]
    failed = s.submit(c.manager, b, Upload(kind="workbook", revision=0, data="YmFk"))
    assert failed["status"] == "blocked"
    with pytest.raises(AccountingError):
        s.sign(c.reviewer, b, "workbook", 1)
    with pytest.raises(AccountingError):
        s.state(c.foreign, b)
    assert s.state(c.manager, b)["workbook"]["digest"] == failed["digest"]
    assert not s.state(c.manager, c.other_book["id"])["workbook"]
    outcome = _lock(c, prepared)
    assert isinstance(outcome, AccountingError) and outcome.status == 409, outcome


def _post_workbook_payment(c, prepared, month, signed):
    """A1 pays an existing payable. Keep both bank flows and the control ledger in scope."""
    b = c.book["id"]
    bank = prepared.accounts["1002"]["id"]
    payable = prepared.accounts["2202"]["id"]
    posting = prepared.close.posting
    sub = prepared.close.subledger
    receipt = post_reviewed_manual(
        posting,
        c.manager,
        ManualVoucher(
            book_id=b,
            command_key="month4-supplier-refund",
            voucher_date="2026-10-05",
            description="合成供应商多退货款待退回",
            lines=[
                ManualLine(account_id=bank, account_version=1, debit="832.19"),
                ManualLine(account_id=payable, account_version=1, credit="832.19"),
            ],
        ),
    )
    item = sub.create_item(
        c.manager,
        OpenItemCreate(
            book_id=b,
            kind="payable",
            counterparty_id=prepared.party["id"],
            control_account_id=payable,
            control_account_version=1,
            original_date="2026-10-05",
            amount="832.19",
            source_kind="voucher",
            source_id=receipt["voucher"]["id"],
            reason="合成往来挂账",
        ),
    )
    (draft,) = month.generate(c.manager, b, signed["revision"], signed["digest"])["items"]
    assert draft["status"] == "draft" and draft["description"] == "月末底稿 A1:001"
    periodic = PeriodicService(c.db)
    command = DraftCommand(expected_version=draft["version"], reason="逐行核验本版月末底稿")
    with pytest.raises(AccountingError, match="编制人与复核人必须分离") as denied:
        periodic.approve(c.manager, draft["id"], command)
    assert denied.value.status == 403
    approved = periodic.approve(c.reviewer, draft["id"], command)["draft"]
    posted = periodic.post(
        c.reviewer,
        draft["id"],
        DraftPost(
            expected_version=approved["version"],
            reason="月末应付退款记账",
            command_key="month4-workbook-payment",
            voucher_date="2026-10-31",
        ),
    )["draft"]
    assert posted["status"] == "posted"
    payment = posting.voucher_detail(c.manager, posted["posted_voucher_id"])
    assert payment["voucher"]["periodic_review_id"] == draft["id"]
    sub.allocate(
        c.manager,
        AllocationCreate(
            book_id=b,
            voucher_id=posted["posted_voucher_id"],
            parts=[AllocationPart(item_id=item["id"], amount="832.19")],
            idempotency_key="month4-refund-clearing",
            reason="按已记账底稿核销应付",
        ),
    )
    assert sub.list_items(c.manager, b)[0]["remaining_cents"] == 0
    _match_bank(
        c, bank, [("2026-10-05", "832.19", receipt), ("2026-10-31", "-832.19", payment)], "0.00"
    )


def test_correct_sign_close_and_external_readback(p0_case):
    import base64, json
    from month4_samples import sample
    from app.documents.month_end import HEAD, EXTERNAL, report_for
    from app.b04_close.models import ClosePreflight, CloseCommand

    c = p0_case
    b = c.book["id"]
    s = MonthEnd(DocumentService(c.db))
    prepared = _reviewed_close(c, payable=True)
    close = prepared.close
    bad = s.submit(c.manager, b, sample(code="2202", error=True))
    assert bad["status"] == "blocked"
    good = s.submit(c.manager, b, sample(code="2202", revision=1))
    assert good["status"] == "ready", good
    signed = s.sign(c.reviewer, b, "workbook", 2)
    assert signed["status"] == "signed"
    blocked = close.preflight(
        c.manager,
        ClosePreflight(
            book_id=b,
            period="2026-10",
            report_id=prepared.report_id,
            idempotency_key="month4-unposted",
            reason="签认不代表本版底稿已正式记账",
        ),
    )
    assert blocked["close"]["status"] == "preflight_failed"
    check = next(x for x in blocked["checks"] if x["code"] == "unposted_periodic")
    assert check["status"] == "blocked"
    assert check["detail"]["digest"] == signed["digest"]
    assert check["detail"]["pending"] == ["底稿 A1:001 已签认，尚未按本版完成制单、复核和记账"]
    stale = _lock(c, prepared)
    assert isinstance(stale, AccountingError) and stale.status == 409
    _post_workbook_payment(c, prepared, s, signed)
    report_id = _reviewed_report(c)
    run = close.preflight(
        c.manager,
        ClosePreflight(
            book_id=b,
            period="2026-10",
            report_id=report_id,
            idempotency_key="month4-second-close",
            reason="底稿补齐后重新预检",
        ),
    )["close"]
    assert run["status"] == "preflight_passed"
    assert run["report_run_id"] == report_id != prepared.report_id

    def step(fn, user, run):
        return fn(
            user,
            run["id"],
            CloseCommand(expected_version=run["version"], reason="合成底稿与报表核对"),
        )["close"]

    run = step(close.review, c.reviewer, run)
    run = step(close.lock, c.manager, run)
    assert run["status"] == "locked"
    with pytest.raises(AccountingError):
        s.submit(c.manager, b, sample(code="2202", revision=3))
    assert step(close.publish, c.manager, run)["status"] == "published"
    with c.db.transaction(actor=c.manager) as conn:
        content = json.loads(report_for(conn, b)["content_json"])
    company = s.state(c.manager, b)["company"]

    def external(diff, revision):
        lines = [",".join(HEAD)]
        for label, (tab, section, key) in EXTERNAL.items():
            v = content[section][key] + (diff if label == "营业收入" else 0)
            lines.append(f"{company},2026-10,{tab},{label},元,{v / 100:.2f}")
        return s.submit(
            c.manager,
            b,
            Upload(
                kind="external",
                revision=revision,
                data=base64.b64encode("\n".join(lines).encode()).decode(),
            ),
        )

    first = external(0, 0)
    assert first["status"] == "ready", first
    assert s.sign(c.reviewer, b, "external", 1)["status"] == "signed"
    mismatch = external(1, 2)
    assert mismatch["status"] == "blocked"
    assert any("营业收入 与内部快照不一致" in e for e in mismatch["errors"])
    with pytest.raises(AccountingError):
        s.sign(c.reviewer, b, "external", mismatch["revision"])
    assert s.history(c.manager, b, "external", 2)["digest"] == first["digest"]
    with pytest.raises(AccountingError):
        s.sign(c.reviewer, b, "external", 1)


def test_cannot_insert_lock_after_document_change(p0_case, reviewed_close):
    from app.accounting.service import now
    from uuid import uuid4

    c = p0_case
    b = c.book["id"]
    MonthEnd(DocumentService(c.db)).submit(
        c.manager, b, Upload(kind="workbook", revision=0, data="YmFk")
    )
    with pytest.raises(c.psycopg.Error) as error:
        with c.db.transaction(
            actor=c.manager, write=True, company_id=c.book["company_id"], write_scope="company"
        ) as conn:
            conn.execute(
                "INSERT INTO internal_period_locks(id,firm_id,company_id,ledger_id,book_id,period,close_run_id,locked_by,locked_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    c.manager.firm_id,
                    c.book["company_id"],
                    reviewed_close.ledger_id,
                    b,
                    "2026-10",
                    reviewed_close.run["id"],
                    c.manager.user_id,
                    now(),
                ),
            )
    assert error.value.sqlstate == "23514" and "month" in str(error.value)


def test_revoked_reviewer_cannot_be_used(p0_case, reviewed_close):
    c = p0_case
    with c.psycopg.connect(c.admin) as conn:
        conn.execute(
            "UPDATE accounting.memberships SET role='viewer' WHERE firm_id=%s AND user_id=%s",
            (c.manager.firm_id, c.reviewer.user_id),
        )
    outcome = _lock(c, reviewed_close)
    assert isinstance(outcome, AccountingError) and outcome.status == 409
