import json
from decimal import Decimal

import pytest
from app.reports.xlsx import render_report_xlsx
from app.tax.profit_source import _pick_best_for_book
from test_p0_03_report_export import _read_xlsx, _amount, _cell_by_name


def _row(statement, version=1):
    return dict(
        id="r",
        period="2026-10",
        book_id="x",
        version=version,
        status="published",
        content_json=json.dumps({"profit_statement": statement}),
    )


@pytest.mark.parametrize("tax", [1000, -1000, 0])
def test_signed_tax_expense_is_added_back_once(tax):
    statement = dict(
        revenue_cents=10000,
        expense_cents=6000 + tax,
        profit_cents=4000 - tax,
        items=[
            dict(code="6001", name="收入", section="income", amount_cents=10000),
            dict(code="6401", name="成本", section="expense", amount_cents=6000),
            dict(code="680101", name="本期所得税费用", section="expense", amount_cents=tax),
        ],
    )
    xlsx = render_report_xlsx(
        {"profit_statement": statement},
        company_name="合成企业",
        period="2026-10",
        report_version=1,
        published_at="2026-12-01T00:00:00Z",
    )
    _, rows = _read_xlsx(xlsx)
    assert _amount(_cell_by_name(rows, "利润总额")) == Decimal("40")
    assert _amount(_cell_by_name(rows, "净利润")) == Decimal(4000 - tax) / 100
    assert _amount(_cell_by_name(rows, "减：所得税费用")) == Decimal(tax) / 100
    assert _pick_best_for_book([_row(statement)])["profit_cents"] == 4000


def test_same_snapshot_is_byte_identical_across_zip_clock_boundaries():
    import io
    import zipfile

    stamp = "2026-11-03T12:01:05Z"
    kwargs = dict(company_name="模拟企业", period="2026-10", report_version=3)
    data = render_report_xlsx({}, published_at=stamp, **kwargs)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert stamp.encode() in z.read("docProps/core.xml")
        assert all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in z.infolist())
    with zipfile.ZipFile(io.BytesIO(render_report_xlsx({}, **kwargs))) as z:
        assert b"dcterms:created" not in z.read("docProps/core.xml")


def test_incomplete_snapshot_cannot_silently_replace_pretax_or_use_old_version():
    old = dict(
        profit_cents=100,
        revenue_cents=100,
        expense_cents=0,
        items=[dict(section="income", code="6001", amount_cents=100)],
    )
    assert _pick_best_for_book([_row(old)])["profit_cents"] == 100
    for incomplete in [{"profit_cents": 90}, dict(old, items=[]), dict(old, profit_cents=99), {}]:
        assert _pick_best_for_book([_row(old), _row(incomplete, 2)]) is None
