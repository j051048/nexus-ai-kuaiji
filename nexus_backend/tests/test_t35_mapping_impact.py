import pytest
from test_business import business  # noqa: F401
from app.accounting.domain import AccountingError
from app.accounting.models import ImportRequest, SourceRow
from app.opening.foundation import Foundation
from app.opening.models import MappingCreate
from app.opening.service import OpeningService
from test_opening_service import account


def exercise_impact(c):
    opening = OpeningService(c.db)
    b = c.book["id"]
    with c.db.transaction(actor=c.manager) as conn:
        ledger = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (b,)
        ).fetchone()["ledger_id"]
    a = account(opening, c.manager, ledger)

    def read():
        return Foundation(opening).overview(c.manager, b)["mapping_impact"]["1002"]

    initial = read()
    assert initial["pending"] == 0
    c.ledger.import_sources(
        c.manager,
        b,
        ImportRequest(
            source_name="本地模拟银行流水",
            rows=[
                SourceRow(
                    external_id="t35-recheck",
                    date="2026-10-15",
                    description="办公用品",
                    counterparty="样本供应方",
                    amount="1.20",
                    direction="expense",
                    evidence_ref="本地样本",
                )
            ],
        ),
    )
    c.ledger.suggestions(c.manager, b)
    changed = read()
    assert changed["pending"] == 1
    assert changed["snapshot"] != initial["snapshot"]

    def apply(snapshot):
        opening.create_mapping(
            c.manager,
            MappingCreate(
                book_id=b,
                book_account_code="1002",
                account_id=a["id"],
                account_version=1,
                reason="核对影响范围",
                expected_mapping="",
                expected_impact=snapshot,
            ),
        )

    with pytest.raises(AccountingError, match="影响范围"):
        apply(initial["snapshot"])
    apply(changed["snapshot"])


def test_stale_impact_cannot_save(business):
    exercise_impact(business)
