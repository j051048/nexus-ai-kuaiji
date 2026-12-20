"""T71 · 受限数据库运行身份的申报登记、更正与回执交叉核对。"""

import pytest

from app.accounting.domain import AccountingError
from app.tax.filings import record
from app.tax.workpaper import TaxWorkpaperService
from test_fix04_fund_direction_postgres import (
    _prepare_tax_state,
    business_case,  # noqa: F401
    business_postgres,  # noqa: F401
    pytestmark,  # noqa: F401
)


def test_pg_t71_filing_over_payment_and_correction(business_case):
    case = business_case
    workbench, confirmed, _ = _prepare_tax_state(case)
    filing = TaxWorkpaperService(case.db)
    facts = workbench.get_facts(case.reviewer, case.book)
    vat = facts["kinds"]["vat"]
    assert vat["handling"] == "unregistered"
    assert vat["stages"]["manual_filing"]["action"]["permission"] == "review"
    data = {
        "book_id": case.book,
        "period": facts["period"],
        "kind": "vat",
        "status": "filed",
        "amount_cents": 3000,
        "external_ref": "T71-PG-1",
        "occurred_at": confirmed["confirmed_at"][:10],
    }
    row = record(filing, case.reviewer, data)
    with pytest.raises(AccountingError):
        record(filing, case.owner, data)
    receipt = workbench.register_receipt(
        case.reviewer,
        {
            "book_id": case.book,
            "return_id": confirmed["id"],
            "receipt_type": "filing",
            "external_ref": data["external_ref"],
            "occurred_at": data["occurred_at"],
            "amount": "30.00",
            "confirmed": True,
            "note": "T71 合成申报回执",
        },
    )["receipt"]
    decision = {
        "book_id": case.book,
        "receipt_id": receipt["id"],
        "decision": "verified",
        "confirmed": True,
        "note": "T71 独立核验",
    }
    with pytest.raises(AccountingError):
        workbench.verify_receipt(case.reviewer, decision)
    workbench.verify_receipt(case.owner, decision)
    assert workbench.get_facts(case.reviewer, case.book)["kinds"]["vat"]["handling"] == "verified"
    record(
        filing,
        case.owner,
        {
            **data,
            "entry_kind": "correction",
            "supersedes_id": row["id"],
            "external_ref": "T71-PG-2",
            "correction_reason": "本期修正登记",
        },
    )
    facts = workbench.get_facts(case.reviewer, case.book)
    assert facts["kinds"]["vat"]["handling"] == "corrected"
    assert not facts["summary"]["vat_external_verified"]
