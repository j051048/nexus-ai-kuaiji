"""A registered receivable should never become two income documents."""

from app.automation.service import AutomationService
from app.automation.followups import process_one
from app.connectors.income import Income
from test_t12_t17_close import load, CONTRACT, RECEIVABLE_HEADER
from test_c7c8_automation import docs, _base_docs, _income_request  # noqa: F401
from test_t62_draft_control import prime, enable, trial_id


def check_auto(c, *, enabled=True, manual=False, tax="13.00", worker=None):
    book = c.book["id"]
    s = AutomationService(c.db)
    if enabled:
        prime(s, c.creator, c.reviewer, _income_request(book))
        s.update_settings(
            c.manager, enable(book).model_copy(update={"trial_ids": trial_id(s, c.manager, book)})
        )
    load(c, c.manager, book, "chuguan_contract", CONTRACT)
    load(
        c,
        c.manager,
        book,
        "chuguan_receivable",
        RECEIVABLE_HEADER + f",其中税额\nYS-94,HT-1,张三,2026-10-15,2026-10-28,113.00,未收,{tax}",
    )
    flow = Income(c.db)
    item = flow.pending(c.creator, book)[0]
    assert not item["document_id"]
    tasks = [r for r in s.followups(c.manager, book)["items"] if r["kind"] == "auto_draft"]
    if not enabled or not tax:
        assert not tasks
        return
    assert len(tasks) == 1
    if manual:
        original = flow.prepare(c.creator, book, item["id"], item["fingerprint"])
    worker = worker if worker is not None else c.db
    assert process_one(worker, job_id=tasks[0]["id"])
    if manual:
        assert flow.pending(c.creator, book)[0]["document_id"] == original["id"]
        assert s.followups(c.manager, book)["items"][0]["state"] == "attention"
        return
    item = flow.pending(c.creator, book)[0]
    assert item["document_id"]
    doc = flow.prepare(c.creator, book, item["id"], item["fingerprint"])
    assert doc["id"] == item["document_id"] and doc["status"] == "draft"
    assert doc["total_amount_cents"] == 11300
    assert not process_one(worker, job_id=tasks[0]["id"])


def test_registered_source_continues_to_one_linked_whitelist_draft(docs):
    check_auto(docs)


def test_default_does_not_draft(docs):
    check_auto(docs, enabled=False)


def test_manual_before_worker_does_not_create_second_document(docs):
    check_auto(docs, manual=True)


def test_unknown_tax_is_not_zero(docs):
    check_auto(docs, tax="")
