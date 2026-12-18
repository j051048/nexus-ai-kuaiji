"""FSC P0-04/05 — fictional bank data only."""

import pytest
from app.accounting.domain import AccountingError
from app.writeoff.models import WriteoffSuggestionQuery
from test_opt07_writeoff import (
    case,
    CD_STATEMENT_HEADER,
    CD_RECEIPT_HEADER,
    _import_statement,
    _import_receipt,
    _remaining,
)  # noqa: F401


def data(c, name="合成回单公司"):
    return dict(
        book_id=c.book["id"],
        bank="chengdu_bank",
        kind="bank_statement",
        filename="收入.csv",
        account="622200009999",
        bank_account_id=c.bank_account["id"],
        content=CD_STATEMENT_HEADER
        + "\n"
        + f"LS-01,2026-10-15,{name},622200009999,合成客户甲,622200001111,贷,720.00,1800.00,规费,十月规费,HT-01,CD-01",
    )


def test_hand_over_without_booking_and_review_once(case):
    from app.writeoff.intake import Intake, Upload

    flow = Intake(case.writeoff)
    upload = Upload(**data(case))
    with pytest.raises(AccountingError):
        flow.preview(case.viewer, upload)
    preview = flow.preview(case.maker, upload)
    assert preview["income"] == 72000 and preview["rows"][0]["line"] == 2
    assert not flow.tasks(case.reviewer, upload.book_id)["items"]
    with pytest.raises(AccountingError):
        flow.submit(
            case.maker, upload.model_copy(update={"account": "wrong"}), preview["fingerprint"]
        )
    with pytest.raises(AccountingError):
        flow.submit(
            case.maker,
            upload.model_copy(update={"content": upload.content.replace("720.", "820.")}),
            preview["fingerprint"],
        )
    task = flow.submit(case.maker, upload, preview["fingerprint"])
    assert (
        flow.submit(
            case.maker, upload.model_copy(update={"filename": "改名.csv"}), preview["fingerprint"]
        )["id"]
        == task["id"]
    )
    assert len(flow.tasks(case.reviewer, upload.book_id)["items"]) == 1
    assert not case.writeoff.overview(case.manager, upload.book_id)["statement_lines"]
    with pytest.raises(AccountingError):
        flow.register(case.maker, upload.book_id, task["id"], preview["fingerprint"])
    for replay in (False, True):
        result = flow.register(case.reviewer, upload.book_id, task["id"], preview["fingerprint"])
        assert result["replay"] is replay
    assert len(case.writeoff.overview(case.manager, upload.book_id)["statement_lines"]) == 1
    assert flow.tasks(case.maker, upload.book_id)["items"][0]["registered"]
    assert flow.preview(case.maker, upload)["rows"][0]["status"] == "duplicate"


@pytest.mark.parametrize(
    ("was", "now"),
    [("合成回单公司", "其他公司"), ("10-15", "11-15"), ("009999", "009991"), ("720.00", "-1")],
)
def test_bad_bank_file_cannot_be_submitted(case, was, now):
    from app.writeoff.intake import Intake, Upload

    p = data(case)
    p["content"] = p["content"].replace(was, now)
    flow = Intake(case.writeoff)
    upload = Upload(**p)
    check = flow.preview(case.maker, upload)
    assert check["rows"][0]["status"] == "error" and check["rows"][0]["reason"]
    with pytest.raises(AccountingError):
        flow.submit(case.maker, upload, check["fingerprint"])


def test_no_phantom_receivable_or_mismatched_account(case):
    ar = case.item("合成客户甲", "receivable", "800.00", 5, "1122")
    case.item("合成客户甲", "payable", "700.00", 1, "2202")
    _import_statement(
        case,
        "chengdu_bank",
        [data(case)["content"].splitlines()[1].replace("009999", "009998")],
        key="different-account-statement",
    )
    rid = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-01,2026-10-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,720.00,规费,十月规费,HT-01"
        ],
        key="receipt-only-0001",
    )["created"]["receipts"][0]
    p = case.writeoff.suggestions(
        case.maker, WriteoffSuggestionQuery(book_id=case.book["id"], receipt_id=rid)
    )["proposals"][0]
    assert p["match_state"] == "none"
    assert [(a["item_id"], a["remaining_after_cents"]) for a in p["candidate_allocations"]] == [
        (ar["id"], 8000)
    ]
    assert not p["voucher_draft"] and _remaining(case, ar) == 80000


def test_only_one_matching_line_cannot_back_two_suggestions(case):
    from app.writeoff.intake import Intake, Upload

    _import_statement(
        case,
        "chengdu_bank",
        [data(case)["content"].splitlines()[1].replace("CD-01", "")],
        key="single-statement-fixture",
    )
    one = "CD-01,2026-10-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,720.00,规费,十月规费,HT-01"
    upload = Upload(
        book_id=case.book["id"],
        bank="chengdu_bank",
        kind="bank_receipt",
        filename="两张回单.csv",
        account="622200009999",
        content="\n".join([CD_RECEIPT_HEADER, one, one.replace("CD-01", "CD-02")]),
    )
    result = Intake(case.writeoff).preview(case.maker, upload)
    assert [r["status"] for r in result["rows"]] == ["review", "review"]


def test_legacy_registration_cannot_bypass_handoff(case):
    from app.writeoff.intake import Intake, Upload
    from app.writeoff.models import WriteoffImportCreate

    flow = Intake(case.writeoff)
    p = Upload(**data(case))
    fp = flow.preview(case.reviewer, p)["fingerprint"]
    flow.submit(case.reviewer, p, fp)
    legacy = WriteoffImportCreate(
        **p.model_dump(exclude={"account"}),
        reason="核对原件无误",
        idempotency_key="standalone-bank-entry",
    )
    with pytest.raises(AccountingError, match="交接"):
        case.writeoff.import_file(case.reviewer, legacy)
