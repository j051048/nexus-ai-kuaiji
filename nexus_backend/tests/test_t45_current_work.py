"""T45: count actionable objects once, preserving the original audit records."""

from app.accounting.admin_operations import operations
from app.accounting.admin_service import AdminService
from app.accounting.models import ApprovalRequest, BookMemberGrant, DraftUpdate
from app.observability.closing import ClosingRadarService
from app.observability.insights import FirmInsightsService
from app.operations.efficiency import EfficiencyService
from app.tax.readiness import filing_readiness
from test_intelligence_workflow import ai_case, review_original  # noqa: F401
from test_n02_voucher_snapshot import _generate, _mapping, _post, _review, formal_tax  # noqa: F401
from test_stage10_fact_revisions import prepare, propose, review_request
from test_tax_workpaper import business, invoices, profile, row, tax  # noqa: F401

MONTH = "2026-10"


def current_counts(db, actor, company_id, book_id):
    tasks = operations(AdminService(db), actor, MONTH, company_id)["tasks"]
    pending = sum(
        r["total"]
        for r in tasks
        if r["kind"] == "voucher" and r["status"] == "draft" and r["book_id"] == book_id
    )
    item = EfficiencyService(db).workload(actor, MONTH, company_id=company_id)["items"][0]
    overview = FirmInsightsService(db).overview(actor, MONTH)
    matrix = next(r for r in overview["close_matrix"] if r["book_id"] == book_id)
    radar = ClosingRadarService(db).radar(actor, MONTH)
    book = next(r for r in radar["books"] if r["book_id"] == book_id)
    blocked = sum(x["count"] for x in book["blockers"] if x["code"] == "drafts_pending")
    return {
        "admin": pending,
        "workload": item["roles"]["accounting"],
        "matrix": matrix["review_pending"],
        "radar": blocked,
    }


def test_current_work_after_fact_revision_and_independent_review(ai_case):
    exercise_revision(ai_case)


def exercise_revision(c):
    event, original = prepare(c)
    book_id = original["book_id"]
    actor = c.actors["accountant"]

    def check(n):
        assert current_counts(c.db, c.manager, c.company["id"], book_id) == {
            "admin": n,
            "workload": {"volume": 1, "pending": n},
            "matrix": n,
            "radar": n,
        }

    check(1)
    change, _ = propose(c, event["id"])
    updated = c.revisions.review(actor, change["id"], review_request(change))
    assert updated["state"] == "replaced"
    check(1)
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM drafts WHERE book_id=?", (book_id,)).fetchone()[0]
            == 2
        )
    current = c.business.get_event(actor, event["id"])
    assert current["payload"]["amount"] == "80.00"
    review_original(c, current)
    for issue in c.intelligence.reconcile(actor, current["id"])["findings"]:
        if issue["code"].startswith("ocr_missing_") and not issue["resolved"]:
            c.intelligence.resolve(
                actor, issue["id"], "本地合成样本未启用识别，已人工核对原件与更正后金额"
            )
    draft_id = updated["lineage"]["new_draft_id"]
    draft = c.ledger.get_draft(actor, book_id, draft_id)
    saved = c.ledger.update_draft(
        actor,
        book_id,
        draft_id,
        DraftUpdate(
            expected_version=draft["version"],
            description="更正后核对办公耗材",
            lines=[
                {"account_code": "6602.02", "debit": "80.00", "credit": "0.00"},
                {"account_code": "2241", "debit": "0.00", "credit": "80.00"},
            ],
        ),
    )
    c.ledger.approve(
        c.manager, book_id, draft_id, ApprovalRequest(expected_version=saved["version"])
    )
    check(0)


def test_changed_invoices_reopen_one_review_for_both_tax_kinds(tax):
    c = tax
    bid = c.book["id"]
    c.tax.set_profile(c.manager, bid, profile())
    invoices(c, [row("output", 100_000, 3_000)])

    def check(expected, pending):
        ready = filing_readiness(c.tax, c.manager, bid, MONTH)
        assert [v["readiness"] for v in ready["kinds"]] == [expected, expected]
        item = EfficiencyService(c.db).workload(c.manager, MONTH, company_id=c.company["id"])[
            "items"
        ][0]
        assert item["roles"]["tax"] == {"volume": 1, "pending": pending}
        assert item["books"][0]["roles"]["tax"] == item["roles"]["tax"]

    for version in (1, 2):
        paper = c.tax.generate(c.actor_accountant, bid, MONTH)
        check("unreviewed", 1)
        c.tax.review(c.manager, bid, paper["id"], "账表差异已说明", version)
        check("ready", 0)
        if version == 1:
            invoices(c, [row("output", 50_000, 1_500)], tag="2")
            check("stale", 1)


def test_workload_rechecks_multiple_companies_in_one_batch(tax):
    c = tax
    c.directory.grant_book_member(
        c.manager, c.other_book["id"], c.actor_accountant.user_id, BookMemberGrant(role="reviewer")
    )
    for i, book in enumerate((c.book, c.other_book)):
        c.tax.set_profile(c.manager, book["id"], profile())
        invoices(c, [row("output", 100_000, 3_000)], book=book, tag=f"book{i}")
        paper = c.tax.generate(c.actor_accountant, book["id"], MONTH)
        c.tax.review(c.manager, book["id"], paper["id"], "核对原始凭证", 1)
    c.tax.set_profile(c.manager, c.book["id"], profile(effective_from=MONTH))
    with c.db.transaction(actor=c.manager) as conn:
        from app.tax.workload import current_papers

        queries = []
        conn.set_trace_callback(queries.append)
        try:
            books = {b["id"]: b["company_id"] for b in (c.book, c.other_book)}
            rows = current_papers(conn, c.manager.firm_id, MONTH, books)
        finally:
            conn.set_trace_callback(None)
    assert rows == {c.book["id"]: True, c.other_book["id"]: False}
    assert sum("FROM invoice_import_batches" in q for q in queries) == 1
    assert sum("FROM tax_workpapers" in q for q in queries) == 1
    result = EfficiencyService(c.db).workload(c.manager, MONTH)
    assert {item["company_id"]: item["roles"]["tax"]["pending"] for item in result["items"]} == {
        c.book["company_id"]: 1,
        c.other_book["company_id"]: 0,
    }


def test_reviewed_formal_vat_mapping_is_used_until_posted_facts_change(formal_tax):
    c = formal_tax.case
    _post(formal_tax, "t45-vat-mapped-voucher")
    paper = _generate(formal_tax, _mapping(formal_tax))
    _review(formal_tax, paper)

    def check(state, pending):
        result = EfficiencyService(c.db).workload(c.manager, MONTH, company_id=c.company["id"])
        assert result["items"][0]["roles"]["tax"] == {"volume": 1, "pending": pending}
        ready = filing_readiness(c.tax, c.manager, c.book["id"], MONTH)
        assert [kind["readiness"] for kind in ready["kinds"]] == [state, state]

    check("ready", 0)
    _post(formal_tax, "t45-vat-mapped-after-review")
    check("stale", 1)
