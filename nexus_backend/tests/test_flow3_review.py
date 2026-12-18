import pytest
from app.accounting.domain import AccountingError
from app.writeoff.models import WriteoffPartInput, WriteoffConfirm, WriteoffVersionRequest
from test_opt07_writeoff import (
    case,
    _spec,
    _create_order,
    _import_receipt,
    _import_statement,
    _remaining,
)  # noqa: F401
from test_flow3 import data


@pytest.mark.parametrize("error", ["wrong_party", "repeat_income", "correct"])
def test_record_income_once_and_collect_720(case, error):
    item = case.item(
        "合成客户乙" if error == "wrong_party" else "合成客户甲", "receivable", "800.00", 1, "1122"
    )
    s = _import_statement(
        case, "chengdu_bank", [data(case)["content"].splitlines()[1]], key="flow3-statement-1"
    )
    r = _import_receipt(
        case,
        "chengdu_bank",
        [
            "CD-01,2026-10-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,720.00,规费,十月规费,HT-01"
        ],
        key="flow3-receipt-1",
    )

    def create():
        return _create_order(
            case,
            receipt_id=r["created"]["receipts"][0],
            source_type="receipt",
            total="720.00",
            bank_line_id=s["created"]["statement_lines"][0],
            allocations=[WriteoffPartInput(item_id=item["id"], amount="720.00")],
            voucher_spec=_spec(
                case,
                "1002",
                "6001" if error == "repeat_income" else "1122",
                "720.00",
                "收款冲减应收",
            ),
        )

    if error != "correct":
        with pytest.raises(AccountingError):
            create()
        return
    order = create()["order"]
    case.writeoff.accept(case.maker, order["id"], WriteoffVersionRequest(expected_version=1))
    pending = case.writeoff.confirm(case.maker, order["id"], WriteoffConfirm(expected_version=2))
    assert _remaining(case, item) == 80000
    from app.writeoff.models import WriteoffReview, WriteoffPost

    req = pending["voucher_review"]
    case.writeoff.review(
        case.reviewer,
        order["id"],
        WriteoffReview(
            expected_version=3,
            expected_review_version=req["version"],
            expected_policy_version=req["policy_version"],
            reason="独立核验实收",
        ),
    )
    case.writeoff.post(
        case.reviewer,
        order["id"],
        WriteoffPost(expected_version=4, expected_review_version=req["version"] + 1),
    )
    assert _remaining(case, item) == 8000
