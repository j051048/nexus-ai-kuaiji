import pytest

from app.accounting.domain import AccountingError
from app.documents.month_end import MonthEnd
from app.documents.service import DocumentService
from app.periodic.models import DepreciableAsset
from app.periodic.service import PeriodicService
from month4_samples import sample
from test_opt07_writeoff import case  # noqa: F401


@pytest.mark.parametrize("first", ["card", "workbook"])
def test_card_and_workbook_cannot_cover_same_credit(case, first):
    c = case
    svc = PeriodicService(c.db)
    book = c.book["id"]
    sheet = MonthEnd(DocumentService(c.db))
    # Use the existing synthetic chart and match the sample's credit ID, not its text.
    card = DepreciableAsset(
        book_id=book,
        kind="intangible",
        name="测试摊销",
        cost="832.19",
        residual="0.00",
        life_months=1,
        start_period="2026-10",
        expense_account_id=c.accounts["6602"]["id"],
        expense_account_version=1,
        accum_account_id=c.accounts["1002"]["id"],
        accum_account_version=1,
        reason="合成重叠试算",
    )
    if first == "card":
        svc.create_asset(c.reviewer, card)
    result = sheet.submit(c.maker, book, sample(code="6602"))
    if first == "card":
        assert result["status"] == "blocked" and "重叠" in str(result["errors"])
        with pytest.raises(AccountingError):
            sheet.sign(c.reviewer, book, "workbook", 1)
    else:
        signed = sheet.sign(c.reviewer, book, "workbook", 1)
        sheet.generate(c.maker, book, 2, signed["digest"])
        with pytest.raises(AccountingError, match="重叠"):
            svc.create_asset(c.reviewer, card)
