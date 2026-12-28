"""FSC-R03: a reviewed report cannot hide unhandled, postable monthly originals."""

from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError
from app.b04_close.models import ClosePreflight
from app.b04_close.period_end import require_posted_sources
from app.business.storage import AttachmentStore
from app.fsc.imports import FscImportService
from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers
from test_business import business  # noqa: F401
from test_industry_period import FLEET
from test_p0_close_dependencies import close_case, command  # noqa: F401
from test_sheet_voucher_flow import SHEET, receive, team


def preflight(c, close, report_id):
    return close.preflight(
        c.manager,
        ClosePreflight(
            book_id=c.book["id"],
            period=c.book["period"],
            report_id=report_id,
            idempotency_key="fsc-r03-" + uuid4().hex,
            reason="本月原表交接完整性",
        ),
    )


def sheet_check(run):
    return next(q for q in run["checks"] if q["code"] == "unposted_periodic")


def check_orphan(c, close, report_id, svc):
    bid = c.book["id"]
    saved = receive(svc, c.manager, bid)
    run = preflight(c, close, report_id)
    assert run["close"]["status"] == "preflight_failed"
    check = sheet_check(run)
    assert check["status"] == "blocked"
    assert "出租车收款" in str(check["detail"]["pending"])
    assert "待独立确认" in str(check["detail"]["pending"])
    assert check["action_target"]["kind"] == "industry_sheet"
    assert "川A" not in str(check)
    with c.db.transaction(actor=c.manager) as conn, pytest.raises(AccountingError, match="原表"):
        require_posted_sources(conn, c.book)
    svc.confirm(c.reviewer, saved["id"], 1)
    rerun = preflight(c, close, report_id)
    assert rerun["close"]["status"] == "preflight_failed"
    assert "待制单" in str(sheet_check(rerun)["detail"]["pending"])


def test_new_original_needs_confirmation_and_posting(close_case, tmp_path):
    c = close_case
    svc = FscImportService(c.db, storage=AttachmentStore(tmp_path / "files"))
    check_orphan(c, c.close, c.report["report"]["id"], svc)


@pytest.mark.parametrize("stage", ["review", "lock"])
def test_late_original_stales_earlier_preflight(close_case, tmp_path, stage):
    c = close_case
    svc = FscImportService(c.db, storage=AttachmentStore(tmp_path / "files"))
    run = c.run["close"]["id"]
    if stage == "lock":
        c.close.review(c.reviewer, run, command())
    receive(svc, c.manager, c.book["id"])
    with pytest.raises(AccountingError, match="预检已变化"):
        getattr(c.close, stage)(c.reviewer, run, command())


def check_locked(c, svc, original, preview, args):
    assert not svc.original_sheet(*args)["can_register"]
    with pytest.raises(AccountingError, match="锁期") as err:
        svc.original_sheet(*args, preview["fingerprint"])
    assert err.value.status == 409
    view = svc.registered_sheet(c.reviewer, c.book["id"], "taxi_ledger")
    assert not view["can_confirm"]
    with pytest.raises(AccountingError, match="锁期") as err:
        svc.confirm(c.reviewer, original["id"], 1)
    assert err.value.status == 409
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute(
                "SELECT status FROM fsc_import_envelopes WHERE book_id=?", (c.book["id"],)
            ).fetchall()[0]["status"]
            == "draft"
        )


def register_reference(c, svc):
    bid = c.book["id"]
    ref = c.manager, bid, "taxi_ledger", "辅助.csv", "text/csv", FLEET.encode()
    original = svc.original_sheet(*ref, svc.original_sheet(*ref)["fingerprint"])["registration"]
    args = c.manager, bid, "taxi", "收款.csv", "text/csv", SHEET.encode()
    preview = svc.original_sheet(*args)
    assert preview["can_register"]
    return original, preview, args


def test_only_postable_sources_block_and_locked_book_refuses_changes(close_case, tmp_path):
    c = close_case
    svc = FscImportService(c.db, storage=AttachmentStore(tmp_path / "files"))
    original, preview, args = register_reference(c, svc)
    run = c.run["close"]["id"]
    c.close.review(c.reviewer, run, command())
    assert c.close.lock(c.reviewer, run, command())["close"]["status"] == "locked"
    check_locked(c, svc, original, preview, args)


def test_drafts_not_equivalent_to_posting(business, tmp_path):
    c = business
    svc = FscImportService(c.db, storage=AttachmentStore(tmp_path / "files"))
    bid = c.book["id"]
    people = team(c.db, c.manager, bid)
    saved = receive(svc, people["D"], bid)
    svc.confirm(people["E"], saved["id"], 1)
    c.ledger.sheet_storage = svc.storage
    flow = SheetVouchers(svc, c.ledger)
    args = people["B"], bid, saved["id"], SheetSelection(debit="1002", credit="1122")
    plan = flow.prepare(*args)
    assert len(flow.prepare(*args, plan["fingerprint"])["items"]) == 2
    from app.b04_close.period_end import posting_check

    with c.db.transaction(actor=c.manager) as conn:
        _, _, _, month = posting_check(conn, c.book)
        assert month and month["status"] == "blocked"
        assert "2 组未记账" in str(month["detail"]["pending"])
