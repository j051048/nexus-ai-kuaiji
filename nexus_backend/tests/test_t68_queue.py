"""T68. Daily checks must reach a person, not just an inspection count."""

from types import SimpleNamespace
from app.accounting.service import AccountingService
from app.business.service import BusinessService
from app.exception_pool.service import ExceptionPoolService
from app.exception_pool.models import PoolResolve
from app.exception_pool.inspections import inspections, inspect_one
from test_stage12_workspace import workspace, bank, business
from test_t63_inspections import duplicate_batch, by_code
from test_finance_continuation import next_period


def check_inbox(db, worker, actor, company, b, tmp_path):
    w = workspace(SimpleNamespace(db=db, ledger=AccountingService(db), service=BusinessService(db)))
    batch = duplicate_batch(db, actor, company, b, tmp_path)
    assert inspect_one(worker, book_id=b)
    (item,) = by_code(inspections(db, actor, b), "invoice")["pool_ids"]

    def tasks(role="tax", period="2026-10", **kw):
        return w.list(actor, perspective=role, company_id=company, period=period, book_id=b, **kw)

    for mode in [True, False]:
        view = tasks(use_projection=mode, q="重复发票", limit=1)
        assert view["pagination"]["total"] == 1
        assert view["counts"]["action"] >= 1
        assert view["tasks"][0]["ref"] == item
        assert view["tasks"][0]["kind"] == "inspection"
        assert tasks(q="重复发票", offset=1)["tasks"] == []
    assert not tasks(period="2026-11")["tasks"]
    assert all(
        item not in str(tasks(role)) for role in ["cashier", "accountant", "archive", "reviewer"]
    )
    pool = ExceptionPoolService(db)
    detail = pool.get(actor, item)
    refs = detail["traces"][0]["invoice_rows"]
    assert len(refs) == 2 and {r["duplicate"] for r in refs} == {True, False}
    assert batch["id"] in {r["batch_id"] for r in refs}
    assert "25442000000000000101" not in str(detail)
    pool.resolve(
        actor,
        item,
        PoolResolve(
            expected_version=1,
            resolution_code="duplicate",
            resolution_note="核对两批重复，保留原始记录",
        ),
    )
    assert not tasks(q="重复发票")["tasks"]
    assert by_code(inspections(db, actor, b, refresh=True), "invoice")["count"] == 0
    # A later, different file carrying the same invoice must not inherit a decision.
    from test_t59_followups import staged_invoice, UploadCreate, INVOICE_HEADER, hashlib

    service, _ = staged_invoice(db, actor, company, tmp_path)
    tax_id = "91" + hashlib.sha256(company.encode()).hexdigest()[:16].upper()
    data = (
        INVOICE_HEADER
        + "\n数电票（增值税专用发票）,,25442000000000000101,2026-10-05,合成销方企业,"
        + tax_id
        + ",合成购方企业,91320100BUYER001,2000.00,260.00,2260.00,正常\n"
    ).encode("utf-8-sig")
    upload = service.uploads.create(
        actor,
        UploadCreate(
            purpose="invoice_import",
            filename="第三批合成.csv",
            media_type="text/csv",
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        ),
    )
    service.uploads.store_content(actor, upload["id"], data)
    later = service.create(actor, b, upload["id"])
    assert later["duplicates"] == 1
    assert inspect_one(worker, book_id=b)
    (new,) = tasks(q="重复发票")["tasks"]
    assert new["ref"] != item
    assert pool.get(actor, item)["status"] == "resolved"
    assert {
        r["batch_id"]
        for r in pool.get(actor, new["ref"])["traces"][0]["invoice_rows"]
        if r["duplicate"]
    } == {later["id"]}


def test_daily_queue(business, tmp_path):
    c = business
    check_inbox(c.db, c.db, c.manager, c.company["id"], c.book["id"], tmp_path)


def test_auto_watch_on_open_and_renewal(business, monkeypatch):
    c = business
    b = c.book["id"]
    bank(c)
    monkeypatch.setattr("app.exception_pool.inspections.now", lambda: "2030-11-01T03:00:00+00:00")
    assert inspect_one(c.db, book_id=b)
    assert by_code(inspections(c.db, c.manager, b), "close")["pool_ids"]
    queue = workspace(c).list(c.manager, perspective="reviewer", book_id=b, limit=1)
    assert queue["tasks"][0]["kind"] == "review"
    assert queue["review_count"] == 1
    assert (
        workspace(c).list(c.manager, perspective="reviewer", book_id=b, q="月末关账")[
            "review_count"
        ]
        == 0
    )
    second = next_period(c, "2026-11")
    assert inspections(c.db, c.manager, second)["background_state"] == "pending"


def test_attention_not_drowned_by_completed_tasks(business):
    from app.automation.followups import enqueue

    c = business
    book = c.book["id"]
    with c.db.transaction(actor=c.manager, write=True) as conn:
        for i in range(35):
            enqueue(conn, c.manager, c.book, "invoice", "import-" + str(i), 1)
        conn.execute(
            "UPDATE automation_followups SET state=CASE WHEN source_id='import-0' THEN 'attention' ELSE 'done' END WHERE book_id=?",
            (book,),
        )
    assert inspect_one(c.db, book_id=book)
    w = workspace(c)
    checks = w.list(c.manager, perspective="tax", book_id=book, q="后台核对")
    assert checks["pagination"]["total"] == 1
    task = checks["tasks"][0]
    pool = ExceptionPoolService(c.db)
    detail = pool.get(c.manager, task["ref"])
    assert "import-0" in detail["source_ref"]
    pool.resolve(
        c.manager,
        task["ref"],
        PoolResolve(
            expected_version=1,
            resolution_code="duplicate",
            resolution_note="已核实原件重复，不再导入",
        ),
    )
    inspections(c.db, c.manager, book, refresh=True)
    assert not w.list(c.manager, perspective="tax", book_id=book, q="后台核对")["tasks"]
