import pytest

from app.accounting.domain import AccountingError
from test_business import business  # noqa: F401
from test_fsc_r01_r02 import fixture, issue
from test_sheet_voucher_flow import SHEET


def verify_batches(f):
    imports = f.flow.imports
    first = f.make[2]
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
