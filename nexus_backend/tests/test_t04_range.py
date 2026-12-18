import pytest
from app.accounting.domain import AccountingError
from app.connectors.models import ImportCreate
from app.writeoff.intake import Intake, Upload
from test_c2c4_connectors_business import CONTRACT_HEADER, _service, _company_id, docs  # noqa: F401
from test_flow3 import data, case  # noqa: F401


def verify_range(svc, actor, company, book):
    p = ImportCreate(
        company_id=company,
        book_id=book,
        channel="chuguan_contract",
        filename="合同.csv",
        content=CONTRACT_HEADER
        + "\nHT-04,张三,车辆合同,2026-10-06,2026-10-06,2026-12-31,800.00,有效",
        date_from="2026-10-01",
        date_to="2026-10-07",
    )
    result = svc.preview_import(actor, p)
    assert result["rows"][0]["date"] == "2026-10-06" and result["template_version"] == 1
    outside = p.model_copy(update={"date_to": "2026-10-05"})
    rejected = svc.preview_import(actor, outside)
    assert rejected["errors"] == 1 and rejected["rows"][0]["column"] == "签订日期"
    with pytest.raises(AccountingError):
        svc.create_import(
            actor, p.model_copy(update={"date_to": "2026-10-08"}), preview=result["fingerprint"]
        )
    with pytest.raises(AccountingError):
        svc.create_import(actor, outside)
    saved = svc.create_import(actor, p, preview=result["fingerprint"])
    assert saved["accepted_rows"] == 1
    from app.writeoff.service import WriteoffService

    batch = Intake(WriteoffService(svc.db)).history(actor, book)["items"][0]
    assert (
        batch["accepted_rows"] == 1
        and batch["date_to"] == p.date_to
        and batch["rows"][0]["external_key"] == "HT-04"
        and batch["rows"][0]["record_id"]
        and batch["created_by"] == actor.user_id
        and batch["finished_at"]
        and batch["created_by_name"]
    )
    assert svc.preview_import(actor, p)["rows"][0]["status"] == "duplicate"
    assert (
        svc.preview_import(
            actor, p.model_copy(update={"content": p.content.replace("800.", "810.")})
        )["errors"]
        == 1
    )


def test_connector_range(docs):
    verify_range(_service(docs), docs.editor, _company_id(docs), docs.book["id"])


def test_bank_range(case):
    flow = Intake(case.writeoff)
    p = Upload(**data(case), date_from="2026-10-01", date_to="2026-10-14")
    from app.writeoff.intake import RULE, _fp

    legacy = Upload(**data(case))
    old = flow.preview(case.maker, legacy)
    bookrow = case.writeoff._read_book(case.maker, p.book_id)
    with case.db.transaction(actor=case.maker) as conn:
        bank = dict(
            conn.execute(
                "SELECT * FROM bank_accounts WHERE id=?", (legacy.bank_account_id,)
            ).fetchone()
        )
    assert old["fingerprint"] == _fp(
        [
            RULE,
            bookrow["firm_id"],
            bookrow["company_id"],
            bookrow["period"],
            p.book_id,
            p.bank,
            p.kind,
            p.account,
            bank,
            old["sha256"],
            [{k: v for k, v in row.items() if k != "column"} for row in old["rows"]],
        ]
    )
    result = flow.preview(case.maker, p)
    assert result["rows"][0]["status"] == "error"
    with pytest.raises(AccountingError):
        flow.submit(case.maker, p, result["fingerprint"])
    for end in ("2026-11-01", "2026-10-32", "2026-09-01"):
        with pytest.raises(AccountingError):
            flow.preview(case.maker, p.model_copy(update={"date_to": end}))
    ok = p.model_copy(update={"date_to": "2026-10-15"})
    fp = flow.preview(case.maker, ok)["fingerprint"]
    with pytest.raises(AccountingError):
        flow.submit(case.maker, ok.model_copy(update={"date_to": "2026-10-16"}), fp)
    task = flow.submit(case.maker, ok, fp)
    reread, _ = flow.load(case.reviewer, p.book_id, task["id"])
    assert reread.date_to == ok.date_to and flow.preview(case.reviewer, reread)["fingerprint"] == fp
