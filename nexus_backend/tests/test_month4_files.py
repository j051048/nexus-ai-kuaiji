import pytest
from test_opt07_writeoff import case, _import_receipt
from test_month4 import env, _row, make, PaymentLedgerImport
from app.documents.month_end import MonthEnd, Link, month_check
from app.documents.service import DocumentService
from app.documents.payment_ledger import PaymentLedgerService
from app.accounting.domain import AccountingError
from month4_samples import sample
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier


@pytest.mark.parametrize("kind", ["A1", "B1", "C1", "D1"])
def test_roundtrip(env, kind):
    s = MonthEnd(env.documents)
    b = env.book["id"]
    assert s.submit(env.creator, b, sample(kind, "6602", error=True))["status"] == "blocked"
    good = s.submit(env.creator, b, sample(kind, "6602", revision=1))
    assert good["status"] == "ready", good
    assert s.sign(env.reviewer, b, "workbook", 2)["status"] == "signed"
    assert s.submit(env.creator, b, sample(kind, "90000000", revision=3))["status"] == "blocked"
    assert s.history(env.creator, b, "workbook", 3)["digest"] == good["digest"]


def concurrent_sign(c):
    b = c.book["id"]
    svc = MonthEnd(DocumentService(c.db))
    upload = svc.submit(c.maker, b, sample())
    assert upload["status"] == "ready", upload
    with pytest.raises(AccountingError):
        svc.sign(c.maker, b, "workbook", 1)
    gate = Barrier(2)

    def sign(i):
        gate.wait(timeout=10)
        try:
            assert svc.sign(c.reviewer, b, "workbook", 1)["status"] == "signed"
            return 1
        except AccountingError as e:
            assert e.status == 409
            return 0

    with ThreadPoolExecutor(2) as workers:
        assert sum(workers.map(sign, range(2))) == 1
    with c.db.transaction(actor=c.manager) as conn:
        check = month_check(conn, c.book)
        assert check["status"] == "blocked"
        assert any("尚未按本版完成制单、复核和记账" in pending for pending in check["detail"]["pending"])
    assert svc.submit(c.maker, b, sample(revision=2, error=True))["status"] == "blocked"
    assert svc.history(c.reviewer, b, "workbook", 2)["digest"] == upload["digest"]
    with c.db.transaction(actor=c.manager) as conn:
        assert month_check(conn, c.book)["status"] == "blocked"


def test_reconcile_split(case):
    reconcile_split(case)


def reconcile_split(case):
    c = case
    c.creator = c.maker
    b = c.book["id"]
    svc = MonthEnd(DocumentService(c.db))
    c.payment_ledger = PaymentLedgerService(c.db, svc.docs, None, None)

    def paid(key, amount):
        row = _row(
            source_ref=key,
            account_code="1122",
            amount=amount,
            invoice_amount=amount,
            invoice_no=key,
        )
        return c.payment_ledger.import_rows(
            c.maker, b, PaymentLedgerImport(source_type="oa_paid_list", rows=[row])
        )["items"][0]

    a = paid("weaver_oa_paid:001", "120.00")
    p = paid("chuguan_payment:002", "80.00")
    q = paid("chuguan_payment:003", "40.00")
    with pytest.raises(AccountingError):
        make(c, a)
    _import_receipt(
        c,
        "icbc",
        [
            "RF-001,2026-10-08,付款,合成回单公司,622200009999,合成供应商甲,6222000011112222,120.00,合成,费用,HT-01"
        ],
        key="month4-receipt",
    )
    slips = [s["id"] for s in svc.state(c.maker, b)["slips"]]
    link = Link(revision=0, entries={r["id"]: r["version"] for r in (a, p, q)}, slips=slips)
    assert svc.link(c.maker, b, link)["amount"] == 12000
    assert svc.sign(c.reviewer, b, "paid", 1)["status"] == "signed"
    with pytest.raises(AccountingError):
        make(c, p)
    assert make(c, a)["document"]["status"] == "draft"
    from app.accounting.directory import DirectoryService

    c.book = dict(c.book, firm_id=c.manager.firm_id)
    DirectoryService(c.db).revoke_book_member(c.manager, b, c.reviewer.user_id)
    with c.db.transaction(actor=c.manager) as conn:
        assert month_check(conn, c.book)["status"] == "blocked"
    assert svc.state(c.maker, b)["resubmit_paid"] == [2]
    assert svc.reopen(c.maker, b, 2, 2)["status"] == "ready"
    with pytest.raises(AccountingError):
        svc.reopen(c.maker, b, 3, 2)
    assert svc.sign(c.manager, b, "paid", 3)["status"] == "signed"
    with c.db.transaction(actor=c.manager) as conn:
        assert month_check(conn, c.book)["status"] == "pass"
    assert not svc.state(c.maker, b)["resubmit_paid"]
    assert svc.history(c.manager, b, "paid", 2)["actor_id"] == c.reviewer.user_id
    with pytest.raises(AccountingError):
        make(c, a)
    with pytest.raises(AccountingError):
        svc.link(c.maker, b, link.model_copy(update={"revision": 4}))
    with pytest.raises(AccountingError):
        svc.link(c.maker, b, link.model_copy(update={"revision": 2}))
