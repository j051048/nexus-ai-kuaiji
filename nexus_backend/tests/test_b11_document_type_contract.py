"""B11 文档契约一致性：已确认单据类型与文档口径一致，未确认候选不得混入代码。"""

from pathlib import Path

from app.documents.models import DOCUMENT_TYPES

ROOT = Path(__file__).resolve().parents[2]
B11_DOC = ROOT / "docs" / "B11_DOCUMENT_TYPE_CONTRACT_20261216.md"

CONFIRMED_TYPES = {
    "income_confirmation": "收入确认单",
    "receipt_settlement": "收款核销单",
    "accrual_amortization": "计提摊销单",
    "arrears_settlement": "欠费结算单",
    "payment_ledger": "付款台账",
}

UNCONFIRMED_CANDIDATES = (
    "员工报销",
    "采购 / 费用支出",
    "日常收支事项",
    "付款申请",
    "出入库单",
    "销售订单",
    "合同台账",
)


def test_document_types_match_b11_confirmed_baseline():
    assert DOCUMENT_TYPES == CONFIRMED_TYPES
    assert len(DOCUMENT_TYPES) == 5


def test_b11_document_states_authority_list_is_unconfirmed():
    text = B11_DOC.read_text(encoding="utf-8")
    assert "九种单据权威名单待产品/技术确认" in text
    assert "待产品/技术确认" in text
    assert "未确认" in text
    assert "不编造" in text
    # 口径差异必须保留：原始九种=当前 5 种 → 未实现 4 种；= P1_01 三种 → 未实现 6 种。
    assert "未实现 4 种" in text
    assert "未实现 6 种" in text
    assert "欠费结算单" in text and "付款台账" in text


def test_b11_document_lists_all_confirmed_types_with_labels():
    text = B11_DOC.read_text(encoding="utf-8")
    for code, label in CONFIRMED_TYPES.items():
        assert f"`{code}`" in text, code
        assert label in text, label


def test_b11_document_lists_candidates_as_pending_confirmation():
    text = B11_DOC.read_text(encoding="utf-8")
    for candidate in UNCONFIRMED_CANDIDATES:
        assert candidate in text, candidate
    assert text.count("待产品/技术确认") >= 6
    for candidate_id in ("reimbursement", "purchase_expense", "daily_cashflow", "payment_request"):
        assert candidate_id not in DOCUMENT_TYPES


def test_b11_document_marks_demo_menu_and_migration_boundary():
    text = B11_DOC.read_text(encoding="utf-8")
    assert "11 项" in text
    assert "migration-review.json" in text
    assert "pending_postgres_apply" in text
    assert "未 commit/push/deploy" in text
