import pytest
from test_month4_files import case, month_check
from test_month4_tplus import docs, TplusService, _generate_and_post, _approved_document, ExportBatchCreate, AccountingError
from test_v2_p0_01_caliber_contract import FscCaliberService, CaliberTrialRequest, _rule_payload, _valid_sample, _second_manager
from test_d4_voucher_archive import close_case,business,ready_case, archive, freeze, service


def test_required_month(case):
    c=case
    second=_second_manager(c.db,c.manager)
    s=FscCaliberService(c.db)
    evidence=["workbook","paid"]
    rid=s.create_draft(c.manager,c.book["company_id"],_rule_payload(subject="month_end",evidence_required=evidence))["id"]
    s.trial(c.manager,rid,CaliberTrialRequest(samples=[_valid_sample(evidence=evidence)]))
    s.confirm(second,rid)
    s.activate(second,rid)
    with c.db.transaction(actor=c.manager) as conn:
        check=month_check(conn,c.book)
        assert check["status"]=="blocked"
        assert check["detail"]["total"]==2


def test_preview_stale(docs):
    svc=TplusService(docs.db)
    p=ExportBatchCreate(book_id=docs.book["id"],dataset="vouchers",idempotency_key="phase47-test")
    _generate_and_post(docs,_approved_document(docs,summary="第一笔"))
    first=svc.preview_batch(docs.manager,p)
    _generate_and_post(docs,_approved_document(docs,summary="第二笔"))
    with pytest.raises(AccountingError,match="预览"):
        svc.create_batch(docs.manager,p.model_copy(update={"preview_digest":first["digest"]}))
    current=svc.preview_batch(docs.manager,p)
    assert svc.create_batch(docs.manager,p.model_copy(update={"preview_digest":current["digest"]}))["batch"]["row_count"]==current["rows"]


def test_archive_recheck(ready_case):
    c=ready_case
    freeze(c)
    a=archive(c)
    result=service(c).readiness(c.manager,c.book["id"])
    assert result["recheck"]["archive_id"]==a["id"]
    assert result["recheck"]["changed"]==0
