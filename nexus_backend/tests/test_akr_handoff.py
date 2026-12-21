"""AKR04/05: follow the evidence all the way to the scoped business view."""

from urllib.parse import parse_qs, urlsplit

import pytest

from test_kernel_scenarios import (
    ExportBatchCreate,
    TplusReconService,
    TplusService,
    _approved_document,
    _generate_and_post,
    _monthly_task,
    _report_from_balance,
    _run,
    business,
    docs,
    run,
    runtime,
    settlement_case,
)
from test_p0_close_dependencies import close_case, command
from test_kernel_memory import dual
from test_monthly_delivery_package import freeze, ready_case
from app.accounting.domain import AccountingError
from app.agent_runtime import cases


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv("ACCOUNTING_KERNEL_HANDOFF", "1")


def target(c, rt, view, page):
    path = urlsplit(rt.handoff(c.manager, view["id"], view["version"])["path"])
    assert path.path == "/workspace/" + page
    query = parse_qs(path.query)
    assert query["book"] == [c.book["id"]]
    assert query["company"] == [c.book["company_id"]]
    assert query["period"] == ["2026-10"]
    if page == "formal-books":
        assert path.fragment == "formal-close"
    return query


def test_missing_close_opens_formal_workflow(business):
    c = business
    rt = runtime(c)
    view = run(rt, c, "delivery_blocker")
    assert view["finding"]["code"] == "unchecked"
    target(c, rt, view, "formal-books")


def test_unapproved_drafts_open_scoped_review_queue(business, monkeypatch):
    dual(monkeypatch)
    rt = runtime(business)
    view = run(rt, business, "delivery_blocker")
    assert view["finding"]["code"] == "pending_review"
    target(business, rt, view, "review")


def test_formal_close_stages_are_not_mistaken_for_missing_checks(close_case):
    c = close_case
    rt = runtime(c)
    close_id = c.run["close"]["id"]
    first = run(rt, c, "delivery_blocker", "before")
    c.close.review(c.reviewer, close_id, command())
    reviewed = run(rt, c, "delivery_blocker", "reviewed")
    assert reviewed["state"] == "completed"
    assert "已复核" in reviewed["finding"]["headline"]
    assert "锁期" in reviewed["finding"]["next"]
    assert "独立复核" in first["finding"]["next"]
    target(c, rt, reviewed, "formal-books")
    c.close.lock(c.reviewer, close_id, command())
    with pytest.raises(AccountingError) as stale:
        rt.handoff(c.manager, reviewed["id"], reviewed["version"])
    assert stale.value.status == 409
    locked = run(rt, c, "delivery_blocker", "locked")
    assert "发布" in locked["finding"]["next"]
    target(c, rt, locked, "formal-books")
    c.close.publish(c.reviewer, close_id, command())
    published = run(rt, c, "delivery_blocker", "published")
    assert "交付包" in published["finding"]["next"]
    target(c, rt, published, "delivery")


def test_preserves_exact_delivery_batch(ready_case):
    c = ready_case
    p = freeze(c)
    rt = runtime(c)
    v = run(rt, c, "delivery_blocker")
    assert target(c, rt, v, "delivery")["package"] == [p["id"]]


def test_preserves_actual_settlement_and_implicit_bank(settlement_case):
    c = settlement_case
    rt = runtime(c)
    v = run(rt, c, "settlement", source_id="settle-001")
    query = target(c, rt, v, "settlement")
    assert query["settlement_source"] == ["settle-001"]
    assert query["bank_source"] == ["bank-001"]


def test_missing_report_opens_recon_and_real_targets_pin_ids(docs):
    c = docs
    rt = runtime(c)
    missing = target(c, rt, run(rt, c, "tplus_report"), "documents")
    assert missing["ledger_tab"] == ["tplus"] and missing["tplus_tab"] == ["recon"]
    assert "tplus_id" not in missing
    _generate_and_post(c, _approved_document(c, summary="合成交接核查"))
    batch = TplusService(c.db).create_batch(
        c.manager,
        ExportBatchCreate(
            book_id=c.book["id"], dataset="vouchers", idempotency_key="akr", note="只读核验"
        ),
    )["batch"]
    receipt = target(c, rt, run(rt, c, "tplus_receipt", "receipt"), "documents")
    assert receipt["tplus_tab"] == ["receipts"]
    assert receipt["tplus_id"] == [batch["id"]]
    assert receipt["tplus_version"] == [str(batch["current_version"])]
    recon = TplusReconService(c.db)
    task = _monthly_task(recon, c)
    report = _run(recon, c.editor, task, "recon", _report_from_balance(c))
    v = run(rt, c, "tplus_report", "report", source_id=report["id"])
    query = target(c, rt, v, "documents")
    assert query["tplus_tab"] == ["recon"]
    assert query["tplus_id"] == [report["id"]]
    assert query["tplus_version"] == [str(report["version_no"])]
    assert "section" not in query


def test_report_exceeding_line_budget_keeps_the_exact_source(docs, monkeypatch):
    c = docs
    _generate_and_post(c, _approved_document(c, summary="超出调查上限"))
    recon = TplusReconService(c.db)
    task = _monthly_task(recon, c)
    csv = _report_from_balance(
        c,
        mutate=lambda rows: [
            {**row, "closing_cents": int(row["closing_cents"]) + 1} for row in rows
        ],
    )
    report = _run(recon, c.editor, task, "over-budget", csv)
    assert report["diff_count"] > 1
    monkeypatch.setattr(cases, "LIMIT", 1)
    rt = runtime(c)
    view = run(rt, c, "tplus_report", source_id=report["id"])
    assert view["state"] == "partial"
    query = target(c, rt, view, "documents")
    assert query["tplus_id"] == [report["id"]]
    assert query["tplus_version"] == [str(report["version_no"])]
