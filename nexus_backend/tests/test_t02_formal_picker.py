from app.opening.models import MappingCreate
from app.opening.service import OpeningService
from test_business import business  # noqa: F401
from test_opening_service import account, policy


def test_book_picker_uses_effective_formal_hierarchy(business):
    verify_formal_picker(business)


def verify_formal_picker(case):
    with case.db.transaction(actor=case.manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (case.book["id"],)
        ).fetchone()[0]
    service = OpeningService(case.db)
    policy(service, case.manager, ledger_id)
    parent = account(service, case.manager, ledger_id, is_leaf=False)
    service.create_mapping(
        case.manager,
        MappingCreate(
            book_id=case.book["id"],
            book_account_code="1002",
            account_id=parent["id"],
            account_version=1,
            reason="核验非末级不可选",
        ),
    )
    rows = case.ledger.get_book(case.manager, case.book["id"])["accounts"]
    assert next(r for r in rows if r["code"] == "1002")["is_leaf"] is False
    assert all(r.get("is_leaf") is None for r in rows if r["code"] != "1002")
