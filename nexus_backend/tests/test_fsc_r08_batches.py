import pytest

from app.accounting.domain import AccountingError
from test_business import business  # noqa: F401
from test_fsc_r01_r02 import fixture, issue
from test_sheet_voucher_flow import SHEET


def verify_batches(f):
    imports = f.flow.imports
    first = f.make[2]
    verify_intake(f)
    another = SHEET.replace("A00", "B00")

    def save(text, **options):
        args = f.D, f.bid, "taxi", "second.csv", "text/csv", text.encode()
        token = imports.original_sheet(*args, **options)["fingerprint"]
        return imports.original_sheet(*args, token, **options)["registration"]

    with pytest.raises(AccountingError, match="已登记其他内容"):
        save(another)
    second = save(another, append=True)
    assert second["id"] != first
    assert save(another, append=True)["replayed"]
    with pytest.raises(AccountingError, match="重复"):
        save(another.replace("B003", "A003"), append=True)
    with pytest.raises(AccountingError):
        save(SHEET, append=True)
    inputs = dict(replace_id=second["id"], reason="修正源系统车牌")
    fixed = another.replace("川A12345", "川B12345")
    with pytest.raises(AccountingError):
        save(fixed, replace_id=second["id"])
    latest = save(fixed, **inputs)
    assert latest["source_version"] == 2
    assert save(fixed, **inputs)["replayed"]
    with pytest.raises(AccountingError):
        imports.confirm(f.E, second["id"], 1)
    imports.confirm(f.E, latest["id"], 2, expected_fingerprint=latest["fingerprint"])
    for row in (first, latest["id"]):
        result = imports.registered_sheet(f.B, f.bid, "taxi", row)
        assert result["registration"]["id"] == row
        assert len(result["batches"]) == 2
    assert (
        imports.registered_sheet(f.E, f.bid, "taxi", latest["id"])["revisions"][0]["reason"]
        == inputs["reason"]
    )
    d = issue(f)
    assert f.flow.evidence(f.E, f.bid, d)
    with pytest.raises(AccountingError, match="制单"):
        save(SHEET.replace("川A12345", "川C12345"), replace_id=first, reason="已制单后修正")


def test_keep_separate_monthly_batches_and_correct_before_issue_only(business, tmp_path):
    verify_batches(fixture(business, tmp_path))


def verify_intake(f):
    service = f.flow.imports

    def receive(text):
        return service.original_sheet(f.D, f.bid, "auto", "batch.csv", "text/csv", text.encode())

    with pytest.raises(AccountingError):
        receive(
            SHEET.replace("日期,", "日期,公司名称,")
            .replace(",川", ",,川")
            .replace("合计,", "合计,,")
        )
    repeat = receive(SHEET)
    assert repeat["recipe"] == "taxi"
    assert repeat["comparison"]["kind"] == "duplicate"
    assert repeat["comparison"]["matched"] == f.make[2]
    assert not repeat["can_register"]
    modified = SHEET.replace("川A12345,A001", "川B12345,A001").replace("A002", "RX002")
    delta = receive(modified)["comparison"]
    assert delta["kind"] == "revision"
    assert (delta["added"], delta["changed"], delta["removed"], delta["unchanged"]) == (1, 1, 1, 1)
    assert delta["history"] and delta["matched"] == f.make[2]
    assert receive(SHEET.replace("A00", "B00"))["comparison"]["kind"] == "additional"
    assert (
        receive("日期,部门,关联方,金额\n2026-10-04,财务部,乙单位,12.04\n合计,,,12.04")["recipe"]
        == "management"
    )
    with pytest.raises(AccountingError):
        receive(SHEET.replace("2026-10", "2026-11"))
    with pytest.raises(AccountingError):
        receive("日期,车牌号,项目编号,金额\n2026-10-02,川A12345,P01,1.00\n合计,,,1.00")
    todo = service.intake_queue(f.B, f.bid)
    assert [(x["id"], x["owner"], x["rows"]) for x in todo] == [(f.make[2], "核算会计", 3)]
    assert not todo[0]["automatic"]
    with pytest.raises(AccountingError):
        service.intake_queue(f.A, f.bid)
    with pytest.raises(AccountingError):
        f.flow.continue_authorized(f.B, f.bid, f.make[2], "0" * 64)


def test_review_followup_is_scoped_deduplicated_and_does_not_approve(
    business, tmp_path, monkeypatch
):
    check_dispatch(fixture(business, tmp_path), monkeypatch)


def check_dispatch(f, monkeypatch):
    from app.accounting.review_models import ReviewItem
    from app.exception_pool.service import ExceptionPoolService

    did = issue(f)
    pool = ExceptionPoolService(f.db)
    item = ReviewItem(book_id=f.bid, draft_id=did, expected_version=1)
    original = f.ledger._draft_json

    def follow(person):
        return pool.review_followup(person, f.review, item, "payer")

    with pytest.raises(AccountingError):
        follow(f.E)
    monkeypatch.setattr(
        f.ledger,
        "_draft_json",
        lambda *args, **kwargs: original(*args, **kwargs) | {"issues": ["疑似代付，请核对凭据"]},
    )
    with pytest.raises(AccountingError):
        follow(f.B)
    first = follow(f.E)
    assert first["id"] == follow(f.E)["id"]
    assert first["assignee_id"] == f.D.user_id
    assert pool.get(f.D, first["id"])["assignee_id"] == f.D.user_id
    assert first["status"] == "open"
    with pytest.raises(AccountingError):
        pool.review_followup(f.E, f.review, item, "invoice")
    with f.db.transaction(actor=f.E) as conn:
        assert conn.execute("SELECT status FROM drafts WHERE id=?", (did,)).fetchone()[0] == "draft"


def test_only_unchanged_reviewed_history_and_active_policy_can_continue(
    business, tmp_path, monkeypatch
):
    check_automatic(fixture(business, tmp_path), monkeypatch)


def check_automatic(f, monkeypatch):
    from test_fsc_r01_r02 import approve
    from app.accounting import decision_history

    basis = {"status": "current", "policy": {"version": 1}, "terms": [{"version": 1}]}
    monkeypatch.setattr(decision_history, "policy_basis", lambda *args: basis)
    issue(f)
    service = f.flow.imports
    args = f.D, f.bid, "taxi", "more.csv", "text/csv", SHEET.replace("A00", "C00").encode()
    row = service.original_sheet(
        *args, service.original_sheet(*args, append=True)["fingerprint"], append=True
    )["registration"]

    def target():
        return next(x for x in service.intake_queue(f.B, f.bid) if x["id"] == row["id"])

    assert not target()["automatic"]
    for v in service.registered_sheet(f.E, f.bid, "taxi", f.make[2])["vouchers"]:
        approve(f, v["draft_id"])
    pending = target()
    assert pending["intent"] and pending["pair"] == ["1002", "1122"]
    assert not pending["automatic"] and not pending["authorization"]
    assert all(not item["intent"] for item in service.intake_queue(f.D, f.bid))
    with pytest.raises(AccountingError):
        f.flow.continue_authorized(f.B, f.bid, row["id"], pending["intent"])
    service.confirm(f.E, row["id"], 1, expected_fingerprint=row["fingerprint"])
    assert target()["intent"] == pending["intent"]
    token = target()["authorization"]
    assert token
    with pytest.raises(AccountingError):
        f.flow.continue_authorized(f.D, f.bid, row["id"], token)
    basis["policy"]["version"] = 2
    with pytest.raises(AccountingError):
        f.flow.continue_authorized(f.B, f.bid, row["id"], token)
    basis["policy"]["version"] = 1
    assert f.flow.continue_authorized(f.B, f.bid, row["id"], token)["state"] == "created"
    assert not target()["automatic"]
    assert target()["phase"] == "待独立复核"
    with pytest.raises(AccountingError):
        f.flow.continue_authorized(f.B, f.bid, row["id"], token)
