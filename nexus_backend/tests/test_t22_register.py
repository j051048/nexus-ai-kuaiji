from test_business import business  # noqa: F401
from test_t11_formal_controls import check_word
from app.posting.service import PostingService


def verify_register(case):
    check_word(case)
    service = PostingService(case.db)
    page = service.register(case.manager, case.book["id"], 1, 0, "")
    assert page["total"] == 2
    assert page["debit_cents"] == page["credit_cents"] == 2330
    assert len(page["rows"]) == 1
    assert page["rows"][0]["maker_name"]
    filtered = service.register(case.manager, case.book["id"], 20, 0, "收-1")
    assert filtered["total"] == 1
    assert filtered["debit_cents"] == 30
    assert service.register(case.manager, case.book["id"], 1, 0, "收-3")["rows"] == []


def test_register(business):
    verify_register(business)
