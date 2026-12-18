from test_t12_t17_close import CONTRACT, duty, load
from test_opt07_writeoff import case  # noqa: F401
from app.writeoff.intake import Intake
from app.documents.service import DocumentService
from app.documents.month_end import MonthEnd
from month4_samples import sample


def test_month_denominator_and_book_scope(case):
    c = case
    b = c.book["id"]
    intake = Intake(c.writeoff)
    duty(c)
    for n in range(51):
        load(c, c.maker, b, "chuguan_contract", CONTRACT.replace("HT-1", "HT-" + str(n)))
    svc = MonthEnd(DocumentService(c.db))
    svc.submit(c.maker, b, sample(code="6602"))
    svc.sign(c.reviewer, b, "workbook", 1)
    first = intake.history(c.maker, b)
    assert first["total"] == 52 and len(first["items"]) == 50
    assert len(first["sources"]) == 6
    assert first["sources"]["business"]["accepted"] == 51
    assert first["sources"]["workbook"]["batches"] == 1
    assert first["sources"]["oa"] is None
    assert first["sources"]["bank"]["batches"] == 0
    second = intake.history(c.maker, b, offset=50)
    assert second["total"] == 52 and len(second["items"]) == 2
    assert first["sources"] == second["sources"]
    assert len({x["id"] for x in first["items"] + second["items"]}) == 52
    assert all(x["rows"] for x in second["items"])
    assert intake.history(c.manager, b)["sources"]["oa"]["batches"] == 0
