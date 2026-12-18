import pytest
from app.accounting.domain import AccountingError
from app.documents.month_end import MonthEnd, HEADER, inspect_sheets, allocate
from app.documents.service import DocumentService
from app.periodic.service import PeriodicService
from app.periodic.models import DraftCommand, DraftPost
from month4_samples import sample
from test_opt07_writeoff import case  # noqa: F401


def test_policy_duplicate_across_groups_and_block_footing():
    rows = [HEADER]
    for group in ("001", "002"):
        for code, side in [("6602", "借"), ("1002", "贷")]:
            rows.append(["B1", "2026-10", group, code, side, "10.00", "保单HT01", "1/2", "20.00"])
    bad = inspect_sheets({"车辆保险": rows}, "2026-10")
    assert bad["status"] == "blocked" and "保单" in str(bad["errors"])
    good = inspect_sheets({"车辆保险": rows[:3]}, "2026-10")
    assert good["blocks_detail"][0]["credit"] == good["blocks_detail"][0]["debit"] == 1000
    assert good["rows"][0]["original_cents"] == 2000


def test_bank_is_single_amount_and_fee_needs_separate_evidence():
    items = [
        dict(
            source_ref=k + ":01",
            status="imported",
            supplier_name="甲",
            payee_account="800",
            payment_date="2026-10-05",
            amount_cents=50000,
        )
        for k in ("weaver_oa_paid", "chuguan_payment")
    ]
    slips = [
        dict(
            direction="out",
            counterparty_account="800",
            counterparty_name="甲",
            trade_date="2026-10-05",
            amount_cents=30000,
        ),
        dict(
            direction="out",
            counterparty_account="800",
            counterparty_name="甲",
            trade_date="2026-10-06",
            amount_cents=20000,
        ),
    ]
    with pytest.raises(AccountingError):
        allocate(items, slips)
    assert allocate(items, slips, split_basis="付款申请 P-01 两次清偿") == 50000
    slips[-1]["amount_cents"] += 100
    with pytest.raises(AccountingError, match="手续费"):
        allocate(items, slips, split_basis="付款申请 P-01 两次清偿")
    slips[-1].update(trade_date="2026-11-01", amount_cents=20000)
    with pytest.raises(AccountingError):
        allocate(items, slips, split_basis="付款申请 P-01 两次清偿")


def workbook_case(c):
    s = MonthEnd(DocumentService(c.db))
    b = c.book["id"]
    ready = s.submit(c.maker, b, sample(code="6602"))
    assert ready["status"] == "ready"
    with pytest.raises(AccountingError):
        s.generate(c.maker, b, 1, ready["digest"])
    signed = s.sign(c.reviewer, b, "workbook", 1)
    with pytest.raises(AccountingError):
        s.generate(c.maker, b, 2, "0" * 64)
    draft = s.generate(c.maker, b, 2, signed["digest"])
    assert len(draft["items"]) == 1
    assert draft["items"][0]["status"] == "draft"
    assert s.generate(c.maker, b, 2, signed["digest"])["items"][0]["id"] == draft["items"][0]["id"]
    with pytest.raises(AccountingError):
        s.generate(c.viewer, b, 2, signed["digest"])
    periodic = PeriodicService(c.db)
    did = draft["items"][0]["id"]
    approved = periodic.approve(
        c.reviewer,
        did,
        DraftCommand(expected_version=draft["items"][0]["version"], reason="核对原件和科目"),
    )
    result = periodic.post(
        c.reviewer,
        did,
        DraftPost(
            expected_version=approved["draft"]["version"],
            reason="期末登记",
            command_key="t07-workbook-test-command",
            voucher_date="2026-10-31",
        ),
    )
    assert result["draft"]["status"] == "posted"
    with pytest.raises(AccountingError):
        s.submit(c.maker, b, sample(revision=2))


def test_signed_workbook_draft(case):
    workbook_case(case)
