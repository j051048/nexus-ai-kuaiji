from test_fsc_r10_tax_cover import exercise
from test_fix04_fund_direction_postgres import _prepare_tax_state, business_case, business_postgres  # noqa: F401
from test_fsc04_imports_postgres import pytestmark  # noqa: F401


def test_tax_coverage_postgres(business_case):
    c = business_case
    wb, ret, _ = _prepare_tax_state(c)
    tax = c.person(firm_role="operator", book_role="editor")
    exercise(
        c.db,
        c.owner,
        c.book,
        c.reviewer,
        tax,
        wb,
        ret,
        lambda: c.person(firm_role="reviewer", book_role="reviewer"),
    )


def test_independent_tplus_datasets_postgres(business_case):
    from test_fix03_tplus_postgres import _posted
    from test_fsc_r10_staffing_pickup import exercise as check_pickup

    c = business_case
    _posted(c)
    check_pickup(c.db, c.owner, c.book)
