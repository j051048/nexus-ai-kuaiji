from test_business_postgres import business_case, business_postgres  # noqa: F401
from test_desk_book_choices import check_choices


def test_only_live_authorized_choices(business_case, monkeypatch):
    c = business_case
    check_choices(c.service, [c.owner, c.viewer, c.unassigned, c.reviewer], monkeypatch)
