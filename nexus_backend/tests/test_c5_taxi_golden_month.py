"""C5 合成出租车完整月金样例验收测试。

全部数据为合成数据：租赁/承包合同、收款、银行流水、OA 审批与付款均为虚构。
测试通过真实服务入口（连接器导入、单据链、独立复核、凭证、付款指令、计提摊销、
报表）生成本期数据，并逐分核对金样例与关键约束：

* 期初正式账套（6 科目零期初并冻结绑定）；
* 供应商/客户主数据与连接器导入的失败恢复（坏行修正后不丢行）；
* 重复导入不重复入账；
* 6 张单据 → 6 张凭证（记字 1–6 号），凭证借贷与单据逐分一致；
* 付款台账 → 付款单据 → 付款指令 → 独立审批，全程岗位与双人复核分离；
* 计提摊销 300.00 / 3 期，本期 100.00；
* 试算平衡、报表 formal/reviewed 与勾稽；
* 跨公司、跨事务所与岗位权限矩阵。
"""

from __future__ import annotations

import json
from pathlib import Path

from taxi_golden_sample import ACCOUNTS, PERIOD, run_golden

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "docs" / "pilot" / "templates" / "taxi_golden_2026-10.json"

DOCUMENT_SPECS = [
    {
        "document_no": "记-202610-0001",
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "amount_cents": 80000,
        "lines": [
            {"account_code": "1122", "direction": "debit", "amount_cents": 80000},
            {"account_code": "6001", "direction": "credit", "amount_cents": 80000},
        ],
    },
    {
        "document_no": "记-202610-0002",
        "document_type": "receipt_settlement",
        "document_date": "2026-10-20",
        "amount_cents": 72000,
        "lines": [
            {"account_code": "1002", "direction": "debit", "amount_cents": 72000},
            {"account_code": "1122", "direction": "credit", "amount_cents": 72000},
        ],
    },
    {
        "document_no": "记-202610-0003",
        "document_type": "arrears_settlement",
        "document_date": "2026-10-15",
        "amount_cents": 8000,
        "lines": [
            {"account_code": "1122", "direction": "debit", "amount_cents": 8000},
            {"account_code": "6001", "direction": "credit", "amount_cents": 8000},
        ],
    },
    {
        "document_no": "记-202610-0004",
        "document_type": "payment_ledger",
        "document_date": "2026-10-18",
        "amount_cents": 12000,
        "lines": [
            {"account_code": "6602", "direction": "debit", "amount_cents": 12000},
            {"account_code": "1002", "direction": "credit", "amount_cents": 12000},
        ],
    },
    {
        "document_no": "记-202610-0005",
        "document_type": "payment_ledger",
        "document_date": "2026-10-22",
        "amount_cents": 8000,
        "lines": [
            {"account_code": "6602", "direction": "debit", "amount_cents": 8000},
            {"account_code": "1002", "direction": "credit", "amount_cents": 8000},
        ],
    },
    {
        "document_no": "记-202610-0006",
        "document_type": "accrual_amortization",
        "document_date": "2026-10-31",
        "amount_cents": 10000,
        "lines": [
            {"account_code": "6602", "direction": "debit", "amount_cents": 10000},
            {"account_code": "2202", "direction": "credit", "amount_cents": 10000},
        ],
    },
]

TRIAL_BALANCE_EXPECTED = {
    "1002": {
        "opening_cents": 0,
        "debit_cents": 72000,
        "credit_cents": 20000,
        "closing_cents": 52000,
        "direction": "debit",
    },
    "1122": {
        "opening_cents": 0,
        "debit_cents": 88000,
        "credit_cents": 72000,
        "closing_cents": 16000,
        "direction": "debit",
    },
    "2202": {
        "opening_cents": 0,
        "debit_cents": 0,
        "credit_cents": 10000,
        "closing_cents": -10000,
        "direction": "credit",
    },
    "6001": {
        "opening_cents": 0,
        "debit_cents": 0,
        "credit_cents": 88000,
        "closing_cents": -88000,
        "direction": "credit",
    },
    "6602": {
        "opening_cents": 0,
        "debit_cents": 30000,
        "credit_cents": 0,
        "closing_cents": 30000,
        "direction": "debit",
    },
}

REPORT_EXPECTED = {
    "status": "reviewed",
    "mode": "formal",
    "revenue_cents": 88000,
    "expense_cents": 30000,
    "profit_cents": 58000,
    "assets_cents": 68000,
    "liabilities_cents": 10000,
    "equity_cents": 0,
    "unclosed_profit_cents": 58000,
    "operating_cents": 52000,
    "closing_cash_cents": 52000,
    "unclassified_cash_cents": 0,
    "checks_passed": True,
}

GUARDS_EXPECTED = {
    "readonly_document_create": 403,
    "maker_self_approve": 403,
    "maker_review_own_voucher": 403,
    "readonly_payment_order": 403,
    "cashier_approve_payment": 403,
    "maker_second_book": 404,
    "outsider_book": 404,
}


def _golden(tmp_path):
    path = tmp_path / "taxi-golden.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return run_golden(path)


def test_golden_template_matches_current_full_month_run(tmp_path):
    golden = _golden(tmp_path)
    assert TEMPLATE.exists(), f"金样例模板缺失：{TEMPLATE}"
    expected = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    assert golden == expected
    assert golden["schema"] == "nexus.taxi.golden/1"
    assert golden["synthetic"] is True
    assert golden["period"] == PERIOD
    assert golden["opening"] == {
        "accounts": [code for code, *_ in ACCOUNTS],
        "all_zero": True,
    }


def test_golden_runs_are_deterministic(tmp_path):
    first = _golden(tmp_path / "first")
    second = _golden(tmp_path / "second")
    assert first == second


def test_six_documents_and_six_posted_vouchers_match_to_the_cent(tmp_path):
    golden = _golden(tmp_path)
    documents = golden["documents"]
    assert len(documents) == 6
    for index, (document, spec) in enumerate(zip(documents, DOCUMENT_SPECS), start=1):
        assert document["document_no"] == spec["document_no"]
        assert document["document_type"] == spec["document_type"]
        assert document["document_date"] == spec["document_date"]
        assert document["amount_cents"] == spec["amount_cents"]
        assert document["status"] == "approved"
        assert document["lines"] == spec["lines"]
        voucher = document["voucher"]
        assert voucher is not None
        assert voucher["voucher_no_label"] == f"记字{index}号"
        assert voucher["status"] == "posted"
        assert voucher["voucher_date"] == spec["document_date"]
        assert voucher["amount_cents"] == spec["amount_cents"]
        assert voucher["lines"] == spec["lines"]
        assert [(event["action"], event["from"], event["to"]) for event in document["events"]] == [
            ("created", None, "draft"),
            ("submitted", "draft", "submitted"),
            ("approved", "submitted", "approved"),
        ]


def test_trial_balance_and_formal_report_balance(tmp_path):
    golden = _golden(tmp_path)
    assert golden["trial_balance"] == TRIAL_BALANCE_EXPECTED
    totals = golden["trial_balance_totals"]
    assert totals == {"debit_cents": 190000, "credit_cents": 190000}
    debit = sum(item["debit_cents"] for item in TRIAL_BALANCE_EXPECTED.values())
    credit = sum(item["credit_cents"] for item in TRIAL_BALANCE_EXPECTED.values())
    assert debit == credit == 190000
    assert golden["report"] == REPORT_EXPECTED
    report = golden["report"]
    assert (
        report["assets_cents"]
        == report["liabilities_cents"] + report["equity_cents"] + report["unclosed_profit_cents"]
    )
    assert report["profit_cents"] == report["revenue_cents"] - report["expense_cents"]


def test_connectors_recovery_duplicate_import_and_isolation(tmp_path):
    golden = _golden(tmp_path)
    connectors = golden["connectors"]
    assert connectors["contract"] == {"records": 1, "amount_cents": 160000}
    # 坏行（600.00 写成 abc）修正后重试，原有 500.00 行不丢，合计 800.00。
    assert connectors["receivable"] == {
        "records": 2,
        "amount_cents": 80000,
        "corrected_rows": 1,
    }
    assert connectors["receipt"] == {"records": 2, "amount_cents": 72000}
    assert connectors["bank_statement"] == {
        "records": 4,
        "inflow_cents": 72000,
        "outflow_cents": 20000,
        "net_cents": 52000,
    }
    assert connectors["bank_receipt_matched"] == 2
    assert connectors["oa_approval"] == {"records": 2}
    # 同内容重复导入只记重复行，不重复入付款台账，也不重复生成单据/凭证。
    assert connectors["oa_paid"] == {"records": 2, "duplicate_rows": 2}
    assert golden["isolation"] == {
        "second_company_paid_records": 0,
        "second_company_documents": 0,
    }
    assert len(golden["documents"]) == 6


def test_payment_orders_and_permission_matrix(tmp_path):
    golden = _golden(tmp_path)
    assert golden["payments"] == {
        "orders": 2,
        "approved_orders": 2,
        "amount_cents": 20000,
    }
    assert golden["guards"] == GUARDS_EXPECTED
    # 6 张单据合计 1900.00：收入 800.00 + 收款 720.00 + 欠费 80.00 +
    # 付款 120.00 + 付款 80.00 + 计提摊销 100.00。
    assert sum(item["amount_cents"] for item in golden["documents"]) == 190000
