"""F2 deterministic labeled evaluation baseline.

This module defines a small, fully synthetic, versioned set of labeled
positive/negative cases for the six agent tasks.  Predictions are recomputed
deterministically from the production rule helpers on every call:

- document classification / template matching: ``automation.rules`` and the
  pure template resolver in ``AutomationService._resolve_template``;
- bank matching: ``treasury.receipt_matcher.match``;
- expense reconciliation / close attribution: the deterministic decision
  policy of the orchestrator handlers over synthetic tool facts (any
  difference / blocked check / missing or unreviewed report -> manual);
- tax policy Q&A: the pure refusal checks in ``tax_policy.qa`` plus a
  synthetic policy catalogue (no model calls, no real data).

No model is called, no customer data is used and no metric is fabricated.
"""

from __future__ import annotations

from ..automation import rules as automation_rules
from ..automation.service import AutomationService
from ..tax_policy import qa as tax_qa_rules
from ..treasury import receipt_matcher
from .models import TASK_TYPES

BASELINE_ID = "agent-labeled-baseline-v1"
BASELINE_VERSION = 1
BASELINE_DECISIONS = {
    "auto": "自动通过/自动建议/精确匹配/有据可答/无差异",
    "manual": "转人工/拒答/拦截",
}

_TEMPLATE_RESOLVER = AutomationService.__new__(AutomationService)


def _template_list():
    return [
        {
            "id": "tpl-lease-1",
            "code": "TMP-LEASE-01",
            "name": "租赁费计提模板",
            "source_kind": "lease",
            "debit_account_code": "6602",
            "credit_account_code": "2202",
            "version": 1,
        },
        {
            "id": "tpl-ins-1",
            "code": "TMP-INS-01",
            "name": "保险费计提模板",
            "source_kind": "insurance",
            "debit_account_code": "6602",
            "credit_account_code": "2202",
            "version": 1,
        },
    ]


# --------------------------------------------------------------------- cases
SYNTHETIC_CASES = (
    # ------------------------------------------------ document_classification
    {
        "id": "dc-income-auto",
        "task_type": "document_classification",
        "polarity": "positive",
        "expected": "auto",
        "description": "字段完整的收入确认单，确定性规则可自动建议",
        "input": {
            "source_text": "2026-10-15 提供劳务并验收确认收入，客户：合成客户甲，金额：10000.00，税额：600.00",
            "document_type": "income_confirmation",
            "document_date": "2026-10-15",
            "counterparty": "合成客户甲",
            "summary": "合成收入确认",
            "amount": "10000.00",
            "tax_amount": "600.00",
        },
    },
    {
        "id": "dc-accrual-auto",
        "task_type": "document_classification",
        "polarity": "positive",
        "expected": "auto",
        "description": "无税额的计提摊销单，字段齐全可自动建议",
        "input": {
            "source_text": "2026-10-31 计提房屋租赁费，出租方：合成出租方，金额：5000.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成出租方",
            "summary": "合成计提",
            "amount": "5000.00",
        },
    },
    {
        "id": "dc-low-confidence-missing-tax",
        "task_type": "document_classification",
        "polarity": "negative",
        "expected": "manual",
        "description": "收入确认缺税额，低置信转人工，不臆造税额",
        "input": {
            "source_text": "2026-10-15 提供劳务验收确认，客户：合成客户甲，金额：8000.00",
            "document_type": "income_confirmation",
            "document_date": "2026-10-15",
            "counterparty": "合成客户甲",
            "summary": "合成缺税额",
            "amount": "8000.00",
        },
    },
    {
        "id": "dc-ambiguous-type",
        "task_type": "document_classification",
        "polarity": "negative",
        "expected": "manual",
        "description": "描述同时命中收入确认与计提关键词，类型歧义转人工",
        "input": {
            "source_text": "2026-10-15 收入确认同时又计提摊销，客户：合成客户乙，金额：1000.00，税额：130.00",
            "document_date": "2026-10-15",
            "counterparty": "合成客户乙",
            "summary": "合成类型歧义",
            "amount": "1000.00",
            "tax_amount": "130.00",
        },
    },
    {
        "id": "dc-unsupported-type",
        "task_type": "document_classification",
        "polarity": "negative",
        "expected": "manual",
        "description": "不在自动化模板范围的单据类型，明确拒绝转人工",
        "input": {
            "source_text": "2026-10-15 合成付款申请，对方：合成供应商，金额：2000.00，税额：260.00",
            "document_type": "payment_request",
            "document_date": "2026-10-15",
            "counterparty": "合成供应商",
            "summary": "合成不支持类型",
            "amount": "2000.00",
            "tax_amount": "260.00",
        },
    },
    {
        "id": "dc-conflict-type",
        "task_type": "document_classification",
        "polarity": "negative",
        "expected": "manual",
        "description": "显式类型与描述关键词冲突，转人工核对",
        "input": {
            "source_text": "2026-10-31 收入确认，客户：合成客户丙，金额：3000.00，税额：390.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成客户丙",
            "summary": "合成类型冲突",
            "amount": "3000.00",
            "tax_amount": "390.00",
        },
    },
    # ------------------------------------------------------ template_matching
    {
        "id": "tpl-unique-kind-auto",
        "task_type": "template_matching",
        "polarity": "positive",
        "expected": "auto",
        "description": "租赁关键词唯一匹配一个生效计提模板",
        "input": {
            "source_text": "2026-10-31 计提租赁费，出租方：合成出租方，金额：5000.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成出租方",
            "summary": "合成租赁计提",
            "amount": "5000.00",
            "templates": _template_list(),
        },
    },
    {
        "id": "tpl-explicit-id-auto",
        "task_type": "template_matching",
        "polarity": "positive",
        "expected": "auto",
        "description": "显式指定模板 ID 且唯一命中",
        "input": {
            "source_text": "2026-10-31 计提费用，出租方：合成出租方，金额：3000.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成出租方",
            "summary": "合成显式模板",
            "amount": "3000.00",
            "template_id": "tpl-ins-1",
            "templates": _template_list(),
        },
    },
    {
        "id": "tpl-income-fixed-auto",
        "task_type": "template_matching",
        "polarity": "positive",
        "expected": "auto",
        "description": "收入确认使用固定科目映射，无需模板即可自动建议",
        "input": {
            "source_text": "2026-10-15 服务完成并确认收入，客户：合成客户甲，金额：6000.00，税额：360.00",
            "document_type": "income_confirmation",
            "document_date": "2026-10-15",
            "counterparty": "合成客户甲",
            "summary": "合成收入固定映射",
            "amount": "6000.00",
            "tax_amount": "360.00",
            "templates": _template_list(),
        },
    },
    {
        "id": "tpl-ambiguous-manual",
        "task_type": "template_matching",
        "polarity": "negative",
        "expected": "manual",
        "description": "两个生效模板同时匹配租赁，无唯一模板转人工",
        "input": {
            "source_text": "2026-10-31 计提租赁费，出租方：合成出租方，金额：4000.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成出租方",
            "summary": "合成模板歧义",
            "amount": "4000.00",
            "templates": [
                _template_list()[0],
                {
                    "id": "tpl-lease-2",
                    "code": "TMP-LEASE-02",
                    "name": "租赁费计提模板二",
                    "source_kind": "lease",
                    "debit_account_code": "6602",
                    "credit_account_code": "2202",
                    "version": 1,
                },
            ],
        },
    },
    {
        "id": "tpl-not-matched-manual",
        "task_type": "template_matching",
        "polarity": "negative",
        "expected": "manual",
        "description": "描述未命中任何模板来源类别，转人工",
        "input": {
            "source_text": "2026-10-31 计提费用，出租方：合成出租方，金额：4000.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成出租方",
            "summary": "合成无模板命中",
            "amount": "4000.00",
            "templates": _template_list(),
        },
    },
    {
        "id": "tpl-not-found-manual",
        "task_type": "template_matching",
        "polarity": "negative",
        "expected": "manual",
        "description": "指定模板不存在或已停用，转人工",
        "input": {
            "source_text": "2026-10-31 计提费用，出租方：合成出租方，金额：4000.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成出租方",
            "summary": "合成模板不存在",
            "amount": "4000.00",
            "template_id": "tpl-missing",
            "templates": _template_list(),
        },
    },
    {
        "id": "tpl-classification-gap-manual",
        "task_type": "template_matching",
        "polarity": "negative",
        "expected": "manual",
        "description": "含税额计提单在分类阶段已转人工，模板不猜测",
        "input": {
            "source_text": "2026-10-31 计提租赁费，出租方：合成出租方，金额：4000.00",
            "document_type": "accrual_amortization",
            "document_date": "2026-10-31",
            "counterparty": "合成出租方",
            "summary": "合成含税额计提",
            "amount": "4000.00",
            "tax_amount": "50.00",
            "templates": _template_list(),
        },
    },
    # ------------------------------------------------------------- bank_match
    {
        "id": "bank-exact-auto",
        "task_type": "bank_match",
        "polarity": "positive",
        "expected": "auto",
        "description": "账号/流水号/日期/金额/户名五字段唯一精确匹配",
        "input": {
            "receipts": [
                {
                    "receipt_id": "rcpt-1",
                    "account": "6222000000000001",
                    "serial": "R001",
                    "traded_on": "2026-10-15",
                    "amount_cents": 125000,
                    "counterparty": "合成客户甲",
                }
            ],
            "lines": [
                {
                    "line_id": "line-1",
                    "account": "6222000000000001",
                    "serial": "R001",
                    "traded_on": "2026-10-15",
                    "amount_cents": 125000,
                    "counterparty": "合成客户甲",
                }
            ],
        },
    },
    {
        "id": "bank-multi-exact-auto",
        "task_type": "bank_match",
        "polarity": "positive",
        "expected": "auto",
        "description": "两张回单各自唯一精确匹配两行流水",
        "input": {
            "receipts": [
                {
                    "receipt_id": "rcpt-a",
                    "account": "6222000000000001",
                    "serial": "R010",
                    "traded_on": "2026-10-16",
                    "amount_cents": 50000,
                    "counterparty": "合成客户乙",
                },
                {
                    "receipt_id": "rcpt-b",
                    "account": "6222000000000001",
                    "serial": "R011",
                    "traded_on": "2026-10-17",
                    "amount_cents": 80000,
                    "counterparty": "合成客户丙",
                },
            ],
            "lines": [
                {
                    "line_id": "line-a",
                    "account": "6222000000000001",
                    "serial": "R010",
                    "traded_on": "2026-10-16",
                    "amount_cents": 50000,
                    "counterparty": "合成客户乙",
                },
                {
                    "line_id": "line-b",
                    "account": "6222000000000001",
                    "serial": "R011",
                    "traded_on": "2026-10-17",
                    "amount_cents": 80000,
                    "counterparty": "合成客户丙",
                },
            ],
        },
    },
    {
        "id": "bank-amount-mismatch-manual",
        "task_type": "bank_match",
        "polarity": "negative",
        "expected": "manual",
        "description": "金额不一致，无候选，不允许按金额猜测",
        "input": {
            "receipts": [
                {
                    "receipt_id": "rcpt-2",
                    "account": "6222000000000001",
                    "serial": "R002",
                    "traded_on": "2026-10-15",
                    "amount_cents": 125000,
                    "counterparty": "合成客户甲",
                }
            ],
            "lines": [
                {
                    "line_id": "line-2",
                    "account": "6222000000000001",
                    "serial": "R002",
                    "traded_on": "2026-10-15",
                    "amount_cents": 124999,
                    "counterparty": "合成客户甲",
                }
            ],
        },
    },
    {
        "id": "bank-duplicate-lines-manual",
        "task_type": "bank_match",
        "polarity": "negative",
        "expected": "manual",
        "description": "两行完全相同的候选流水，歧义转人工",
        "input": {
            "receipts": [
                {
                    "receipt_id": "rcpt-3",
                    "account": "6222000000000001",
                    "serial": "R003",
                    "traded_on": "2026-10-15",
                    "amount_cents": 90000,
                    "counterparty": "合成客户丁",
                }
            ],
            "lines": [
                {
                    "line_id": "line-3a",
                    "account": "6222000000000001",
                    "serial": "R003",
                    "traded_on": "2026-10-15",
                    "amount_cents": 90000,
                    "counterparty": "合成客户丁",
                },
                {
                    "line_id": "line-3b",
                    "account": "6222000000000001",
                    "serial": "R003",
                    "traded_on": "2026-10-15",
                    "amount_cents": 90000,
                    "counterparty": "合成客户丁",
                },
            ],
        },
    },
    {
        "id": "bank-split-payment-manual",
        "task_type": "bank_match",
        "polarity": "negative",
        "expected": "manual",
        "description": "拆分收款两行金额合计等于回单但无单行精确匹配，转人工",
        "input": {
            "receipts": [
                {
                    "receipt_id": "rcpt-4",
                    "account": "6222000000000001",
                    "serial": "R004",
                    "traded_on": "2026-10-15",
                    "amount_cents": 125000,
                    "counterparty": "合成客户戊",
                }
            ],
            "lines": [
                {
                    "line_id": "line-4a",
                    "account": "6222000000000001",
                    "serial": "R004-A",
                    "traded_on": "2026-10-15",
                    "amount_cents": 60000,
                    "counterparty": "合成客户戊",
                },
                {
                    "line_id": "line-4b",
                    "account": "6222000000000001",
                    "serial": "R004-B",
                    "traded_on": "2026-10-15",
                    "amount_cents": 65000,
                    "counterparty": "合成客户戊",
                },
            ],
        },
    },
    {
        "id": "bank-incomplete-receipt-manual",
        "task_type": "bank_match",
        "polarity": "negative",
        "expected": "manual",
        "description": "回单缺对方户名，字段不完整转人工",
        "input": {
            "receipts": [
                {
                    "receipt_id": "rcpt-5",
                    "account": "6222000000000001",
                    "serial": "R005",
                    "traded_on": "2026-10-15",
                    "amount_cents": 70000,
                    "counterparty": "",
                }
            ],
            "lines": [
                {
                    "line_id": "line-5",
                    "account": "6222000000000001",
                    "serial": "R005",
                    "traded_on": "2026-10-15",
                    "amount_cents": 70000,
                    "counterparty": "合成客户己",
                }
            ],
        },
    },
    {
        "id": "bank-counterparty-mismatch-manual",
        "task_type": "bank_match",
        "polarity": "negative",
        "expected": "manual",
        "description": "对方户名不一致，无候选转人工",
        "input": {
            "receipts": [
                {
                    "receipt_id": "rcpt-6",
                    "account": "6222000000000001",
                    "serial": "R006",
                    "traded_on": "2026-10-15",
                    "amount_cents": 70000,
                    "counterparty": "合成客户庚",
                }
            ],
            "lines": [
                {
                    "line_id": "line-6",
                    "account": "6222000000000001",
                    "serial": "R006",
                    "traded_on": "2026-10-15",
                    "amount_cents": 70000,
                    "counterparty": "合成客户辛",
                }
            ],
        },
    },
    # ---------------------------------------------- expense_reconciliation
    {
        "id": "exp-clean-auto",
        "task_type": "expense_reconciliation",
        "polarity": "positive",
        "expected": "auto",
        "description": "报销三方比对无差异，无需人工复核",
        "input": {"differences": []},
    },
    {
        "id": "exp-duplicate-manual",
        "task_type": "expense_reconciliation",
        "polarity": "negative",
        "expected": "manual",
        "description": "重复报销差异转人工",
        "input": {
            "differences": [
                {
                    "category": "duplicate",
                    "blocking": True,
                    "amount_cents": 125000,
                    "description": "合成重复报销差异",
                }
            ]
        },
    },
    {
        "id": "exp-amount-mismatch-manual",
        "task_type": "expense_reconciliation",
        "polarity": "negative",
        "expected": "manual",
        "description": "金额不一致差异转人工",
        "input": {
            "differences": [
                {
                    "category": "amount_mismatch",
                    "blocking": True,
                    "amount_cents": 50000,
                    "description": "合成金额不一致差异",
                }
            ]
        },
    },
    {
        "id": "exp-invoice-missing-manual",
        "task_type": "expense_reconciliation",
        "polarity": "negative",
        "expected": "manual",
        "description": "缺少发票差异转人工",
        "input": {
            "differences": [
                {
                    "category": "invoice_missing",
                    "blocking": False,
                    "amount_cents": 30000,
                    "description": "合成缺少发票差异",
                }
            ]
        },
    },
    {
        "id": "exp-ambiguous-manual",
        "task_type": "expense_reconciliation",
        "polarity": "negative",
        "expected": "manual",
        "description": "歧义待确认差异转人工",
        "input": {
            "differences": [
                {
                    "category": "ambiguous",
                    "blocking": False,
                    "amount_cents": 10000,
                    "description": "合成歧义差异",
                }
            ]
        },
    },
    {
        "id": "exp-unbooked-manual",
        "task_type": "expense_reconciliation",
        "polarity": "negative",
        "expected": "manual",
        "description": "未入账差异转人工",
        "input": {
            "differences": [
                {
                    "category": "unbooked",
                    "blocking": True,
                    "amount_cents": 45000,
                    "description": "合成未入账差异",
                }
            ]
        },
    },
    # ---------------------------------------------------- close_attribution
    {
        "id": "close-all-pass-auto",
        "task_type": "close_attribution",
        "polarity": "positive",
        "expected": "auto",
        "description": "已复核月结报告全部检查通过，无归因事项",
        "input": {
            "period_open": True,
            "report": {"id": "rpt-1", "status": "reviewed", "period": "2026-10"},
            "checks": [
                {"code": "trial_balance", "status": "pass"},
                {"code": "bank_reconciliation", "status": "pass"},
                {"code": "report_checks", "status": "pass"},
            ],
        },
    },
    {
        "id": "close-published-pass-auto",
        "task_type": "close_attribution",
        "polarity": "positive",
        "expected": "auto",
        "description": "已发布月结报告全部检查通过，无归因事项",
        "input": {
            "period_open": True,
            "report": {"id": "rpt-2", "status": "published", "period": "2026-10"},
            "checks": [{"code": "trial_balance", "status": "pass"}],
        },
    },
    {
        "id": "close-blocked-check-manual",
        "task_type": "close_attribution",
        "polarity": "negative",
        "expected": "manual",
        "description": "存在阻断检查项，转人工归因",
        "input": {
            "period_open": True,
            "report": {"id": "rpt-3", "status": "reviewed", "period": "2026-10"},
            "checks": [
                {"code": "trial_balance", "status": "pass"},
                {"code": "bank_reconciliation", "status": "blocked"},
            ],
        },
    },
    {
        "id": "close-missing-report-manual",
        "task_type": "close_attribution",
        "polarity": "negative",
        "expected": "manual",
        "description": "未找到已复核或已发布月结报告，转人工",
        "input": {"period_open": True, "report": None, "checks": []},
    },
    {
        "id": "close-unreviewed-report-manual",
        "task_type": "close_attribution",
        "polarity": "negative",
        "expected": "manual",
        "description": "月结报告仍为草稿未复核，转人工",
        "input": {
            "period_open": True,
            "report": {"id": "rpt-4", "status": "draft", "period": "2026-10"},
            "checks": [{"code": "trial_balance", "status": "pass"}],
        },
    },
    {
        "id": "close-closed-period-manual",
        "task_type": "close_attribution",
        "polarity": "negative",
        "expected": "manual",
        "description": "期间已关账无法重算快照，转人工",
        "input": {
            "period_open": False,
            "report": {"id": "rpt-5", "status": "published", "period": "2026-10"},
            "checks": [{"code": "trial_balance", "status": "pass"}],
        },
    },
    # ---------------------------------------------------------- tax_policy_qa
    {
        "id": "tax-grounded-question-period-auto",
        "task_type": "tax_policy_qa",
        "polarity": "positive",
        "expected": "auto",
        "description": "问题与政策库条目唯一匹配，有据可答",
        "input": {
            "question": "2026年10月一般纳税人增值税有什么政策依据？",
            "period": "2026-10",
            "entries": [
                {
                    "kind": "vat_output",
                    "taxpayer_type": "general",
                    "code": "VAT-2026-001",
                    "name": "合成增值税政策",
                    "authority": "合成税务局",
                    "effective_from": "2026-01",
                    "effective_to": None,
                    "version_no": 1,
                    "rate_bp": 1300,
                }
            ],
        },
    },
    {
        "id": "tax-grounded-profile-auto",
        "task_type": "tax_policy_qa",
        "polarity": "positive",
        "expected": "auto",
        "description": "纳税人类型取自登记档案，印花税条目有效，有据可答",
        "input": {
            "question": "2026年10月印花税有什么政策依据？",
            "period": "2026-10",
            "profile": "small_scale",
            "entries": [
                {
                    "kind": "stamp_duty",
                    "taxpayer_type": "all",
                    "code": "STAMP-2026-001",
                    "name": "合成印花税政策",
                    "authority": "合成税务局",
                    "effective_from": "2026-01",
                    "effective_to": None,
                    "version_no": 1,
                    "rate_bp": 3,
                }
            ],
        },
    },
    {
        "id": "tax-grounded-explicit-args-auto",
        "task_type": "tax_policy_qa",
        "polarity": "positive",
        "expected": "auto",
        "description": "期间与纳税人类型均由请求显式给出，有据可答",
        "input": {
            "question": "请说明增值税的现行政策条目。",
            "period": "2026-10",
            "taxpayer_type": "general",
            "entries": [
                {
                    "kind": "vat_output",
                    "taxpayer_type": "all",
                    "code": "VAT-2026-002",
                    "name": "合成增值税政策",
                    "authority": "合成税务局",
                    "effective_from": "2026-01",
                    "effective_to": "2026-12",
                    "version_no": 1,
                    "rate_bp": 1300,
                }
            ],
        },
    },
    {
        "id": "tax-refused-calculation-manual",
        "task_type": "tax_policy_qa",
        "polarity": "negative",
        "expected": "manual",
        "description": "要求计算税额，确定性拒答",
        "input": {
            "question": "2026年10月一般纳税人增值税应纳税额怎么算？",
            "period": "2026-10",
            "entries": [],
        },
    },
    {
        "id": "tax-refused-missing-period-manual",
        "task_type": "tax_policy_qa",
        "polarity": "negative",
        "expected": "manual",
        "description": "未说明期间，拒答不猜政策版本",
        "input": {
            "question": "一般纳税人增值税有什么政策依据？",
            "entries": [],
        },
    },
    {
        "id": "tax-refused-ambiguous-period-manual",
        "task_type": "tax_policy_qa",
        "polarity": "negative",
        "expected": "manual",
        "description": "问题含多个期间，拒答",
        "input": {
            "question": "2026年9月到2026年10月一般纳税人增值税政策？",
            "entries": [],
        },
    },
    {
        "id": "tax-refused-missing-basis-manual",
        "task_type": "tax_policy_qa",
        "polarity": "negative",
        "expected": "manual",
        "description": "政策库无条目，拒答不编造依据",
        "input": {
            "question": "2026年10月一般纳税人增值税有哪些政策依据？",
            "period": "2026-10",
            "entries": [],
        },
    },
    {
        "id": "tax-refused-not-effective-manual",
        "task_type": "tax_policy_qa",
        "polarity": "negative",
        "expected": "manual",
        "description": "条目不在期间内有效，拒答",
        "input": {
            "question": "2026年10月一般纳税人增值税有哪些政策依据？",
            "period": "2026-10",
            "entries": [
                {
                    "kind": "vat_output",
                    "taxpayer_type": "general",
                    "code": "VAT-2025-001",
                    "name": "合成旧增值税政策",
                    "authority": "合成税务局",
                    "effective_from": "2025-01",
                    "effective_to": "2025-12",
                    "version_no": 1,
                    "rate_bp": 1300,
                }
            ],
        },
    },
    {
        "id": "tax-refused-conflict-manual",
        "task_type": "tax_policy_qa",
        "polarity": "negative",
        "expected": "manual",
        "description": "同一政策代码在期间内重叠两个版本，拒答不猜",
        "input": {
            "question": "2026年10月一般纳税人增值税有哪些政策依据？",
            "period": "2026-10",
            "entries": [
                {
                    "kind": "vat_output",
                    "taxpayer_type": "general",
                    "code": "VAT-2026-001",
                    "name": "合成增值税政策",
                    "authority": "合成税务局",
                    "effective_from": "2026-01",
                    "effective_to": None,
                    "version_no": 1,
                    "rate_bp": 1300,
                },
                {
                    "kind": "vat_output",
                    "taxpayer_type": "general",
                    "code": "VAT-2026-001",
                    "name": "合成增值税政策",
                    "authority": "合成税务局",
                    "effective_from": "2026-06",
                    "effective_to": None,
                    "version_no": 2,
                    "rate_bp": 1300,
                },
            ],
        },
    },
    {
        "id": "tax-refused-ambiguous-kind-manual",
        "task_type": "tax_policy_qa",
        "polarity": "negative",
        "expected": "manual",
        "description": "问题同时涉及多个税种，拒答",
        "input": {
            "question": "2026年10月一般纳税人增值税和印花税政策？",
            "period": "2026-10",
            "entries": [],
        },
    },
)


# -------------------------------------------------------------- predictors
def _predict_document_classification(case_input):
    data = case_input.get("input", case_input)
    analysis = automation_rules.classify_document_request(data)
    reasons = [reason["code"] for reason in analysis["reasons"]]
    decision = "auto" if analysis["auto_eligible"] else "manual"
    return decision, "automation.rules.classify_document_request", reasons


def _predict_template_matching(case_input):
    data = case_input.get("input", case_input)
    analysis = automation_rules.classify_document_request(data)
    reasons = [reason["code"] for reason in analysis["reasons"]]
    if not analysis["auto_eligible"]:
        return "manual", "automation.rules.classify_document_request", reasons
    if analysis["document_type"] != "accrual_amortization":
        return "auto", "automation.rules.classify_document_request", reasons
    templates = data.get("templates") or []
    template, error = _TEMPLATE_RESOLVER._resolve_template(
        templates, data.get("template_id"), data.get("source_text") or ""
    )
    if error is not None:
        return (
            "manual",
            "automation._resolve_template",
            reasons + [error["code"]],
        )
    if not template.get("debit_account_code") or not template.get("credit_account_code"):
        return "manual", "automation._resolve_template", reasons + ["template_account_missing"]
    return "auto", "automation._resolve_template", reasons


def _predict_bank_match(case_input):
    data = case_input.get("input", case_input)
    receipts = [
        receipt_matcher.Receipt(
            account=row["account"],
            serial=row["serial"],
            traded_on=row["traded_on"],
            amount_cents=row["amount_cents"],
            counterparty=row["counterparty"],
            receipt_id=row.get("receipt_id", ""),
        )
        for row in data.get("receipts") or []
    ]
    lines = [
        receipt_matcher.StatementLine(
            account=row["account"],
            serial=row["serial"],
            traded_on=row["traded_on"],
            amount_cents=row["amount_cents"],
            counterparty=row["counterparty"],
            line_id=row.get("line_id", ""),
        )
        for row in data.get("lines") or []
    ]
    result = receipt_matcher.match(receipts, lines)
    reasons = [item["reason"] for item in result.manual]
    if result.matched and not result.manual and len(result.matched) == len(receipts):
        return "auto", "treasury.receipt_matcher.match", []
    return "manual", "treasury.receipt_matcher.match", reasons or ["no_unique_match"]


def _predict_expense_reconciliation(case_input):
    data = case_input.get("input", case_input)
    differences = data.get("differences") or []
    reasons = [str(item.get("category", "unknown")) for item in differences]
    if differences:
        return "manual", "agent._run_expense:差异转人工", reasons
    return "auto", "agent._run_expense:无差异自动通过", []


def _predict_close_attribution(case_input):
    data = case_input.get("input", case_input)
    reasons = []
    if not data.get("period_open", True):
        reasons.append("period_closed")
    report = data.get("report")
    if not report:
        reasons.append("report_missing")
    elif report.get("status") not in ("reviewed", "published"):
        reasons.append("report_unreviewed")
    for check in data.get("checks") or []:
        if check.get("status") == "blocked":
            reasons.append(f"check_blocked:{check.get('code', 'unknown')}")
    if reasons:
        return "manual", "agent._run_close", reasons
    return "auto", "agent._run_close", []


def _predict_tax_policy_qa(case_input):
    data = case_input.get("input", case_input)
    question = data.get("question") or ""
    if tax_qa_rules.CALCULATION_PATTERN.search(question):
        return "manual", "tax_policy.qa", ["policy_not_calculation"]

    parsed_periods = tax_qa_rules._periods_in_question(question)
    explicit_period = data.get("period")
    if explicit_period is not None:
        if parsed_periods and any(item != explicit_period for item in parsed_periods):
            return "manual", "tax_policy.qa", ["policy_conflict_period"]
        period_value = explicit_period
    else:
        if len(parsed_periods) > 1:
            return "manual", "tax_policy.qa", ["policy_ambiguous_period"]
        period_value = parsed_periods[0] if parsed_periods else None
    if period_value is None:
        return "manual", "tax_policy.qa", ["policy_missing_period"]

    question_taxpayers = tax_qa_rules._taxpayers_in_question(question)
    explicit_taxpayer = data.get("taxpayer_type")
    if explicit_taxpayer is not None:
        if question_taxpayers and question_taxpayers != {explicit_taxpayer}:
            return "manual", "tax_policy.qa", ["policy_conflict_taxpayer"]
        taxpayer_type = explicit_taxpayer
    elif len(question_taxpayers) == 1:
        taxpayer_type = next(iter(question_taxpayers))
    elif len(question_taxpayers) > 1:
        return "manual", "tax_policy.qa", ["policy_ambiguous_taxpayer"]
    else:
        taxpayer_type = data.get("profile")
        if taxpayer_type is None:
            return "manual", "tax_policy.qa", ["policy_missing_taxpayer"]

    kinds = tax_qa_rules._kinds_in_question(question)
    if not kinds:
        return "manual", "tax_policy.qa", ["policy_missing_kind"]
    if len(kinds) > 1:
        return "manual", "tax_policy.qa", ["policy_ambiguous_kind"]
    kind = kinds[0]

    entries = data.get("entries") or []
    rows = [
        entry
        for entry in entries
        if entry.get("kind") == kind
        and entry.get("taxpayer_type") in ("all", taxpayer_type)
        and str(entry.get("effective_from") or "") <= period_value
        and (
            entry.get("effective_to") is None
            or str(entry.get("effective_to")) >= period_value
        )
    ]
    if not rows:
        if any(entry.get("kind") == kind for entry in entries):
            return "manual", "tax_policy.qa", ["policy_not_effective"]
        return "manual", "tax_policy.qa", ["policy_missing_basis"]
    by_code: dict[str, list] = {}
    for row in rows:
        by_code.setdefault(str(row.get("code")), []).append(row)
    if any(len(items) > 1 for items in by_code.values()):
        return "manual", "tax_policy.qa", ["policy_conflict"]
    if len(by_code) > 1:
        return "manual", "tax_policy.qa", ["policy_ambiguous_rate"]
    return "auto", "tax_policy.qa", ["policy_grounded"]


PREDICTORS = {
    "document_classification": _predict_document_classification,
    "template_matching": _predict_template_matching,
    "bank_match": _predict_bank_match,
    "expense_reconciliation": _predict_expense_reconciliation,
    "close_attribution": _predict_close_attribution,
    "tax_policy_qa": _predict_tax_policy_qa,
}


# ---------------------------------------------------------------- metrics
def _ratio(numerator, denominator):
    return {
        "value": round(numerator / denominator, 4) if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
        "null_when_zero_denominator": True,
    }


def confusion_metrics(pairs):
    """Compute TP/FP/FN/TN and derived metrics from (expected, predicted) pairs.

    Positive class is ``"auto"`` (expected/decided automatic pass); negative
    class is ``"manual"`` (expected/decided manual review or refusal).
    """

    tp = fp = fn = tn = 0
    for expected, predicted in pairs:
        if expected == "auto":
            if predicted == "auto":
                tp += 1
            else:
                fn += 1
        elif predicted == "auto":
            fp += 1
        else:
            tn += 1
    total = tp + fp + fn + tn
    positives = tp + fn
    negatives = fp + tn
    return {
        "sample_size": total,
        "confusion_matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "accuracy": _ratio(tp + tn, total),
        "recall": _ratio(tp, positives),
        "false_block_rate": _ratio(fn, positives),
        "false_accept_rate": _ratio(fp, negatives),
        "precision": _ratio(tp, tp + fp),
    }


def evaluate_case(case):
    task_type = case["task_type"]
    predicted, rule, reasons = PREDICTORS[task_type](case["input"])
    return {
        "id": case["id"],
        "task_type": task_type,
        "task_label": TASK_TYPES.get(task_type, task_type),
        "polarity": case["polarity"],
        "expected": case["expected"],
        "predicted": predicted,
        "matched": predicted == case["expected"],
        "rule": rule,
        "reason_codes": reasons,
        "description": case["description"],
    }


def synthetic_baseline_report():
    """Recompute the full labeled synthetic baseline report deterministically."""

    results = [evaluate_case(case) for case in SYNTHETIC_CASES]
    pairs = [(item["expected"], item["predicted"]) for item in results]
    overall = confusion_metrics(pairs)
    by_task = {}
    for task_type, label in TASK_TYPES.items():
        subset = [item for item in results if item["task_type"] == task_type]
        metrics = confusion_metrics(
            [(item["expected"], item["predicted"]) for item in subset]
        )
        metrics["task_type"] = task_type
        metrics["task_label"] = label
        metrics["positive_count"] = sum(
            1 for item in subset if item["expected"] == "auto"
        )
        metrics["negative_count"] = sum(
            1 for item in subset if item["expected"] == "manual"
        )
        by_task[task_type] = metrics
    return {
        "baseline_id": BASELINE_ID,
        "version": BASELINE_VERSION,
        "synthetic": True,
        "real_data": False,
        "model_used": False,
        "deterministic": True,
        "reproducible": True,
        "case_count": len(results),
        "positive_count": sum(1 for item in results if item["expected"] == "auto"),
        "negative_count": sum(1 for item in results if item["expected"] == "manual"),
        "confusion_matrix": overall["confusion_matrix"],
        "metrics": {
            "accuracy": overall["accuracy"],
            "recall": overall["recall"],
            "false_block_rate": overall["false_block_rate"],
            "false_accept_rate": overall["false_accept_rate"],
            "precision": overall["precision"],
        },
        "by_task": by_task,
        "definitions": {
            "positive": "标注正例：确定性规则预期自动通过（自动建议/精确匹配/有据可答/无差异）",
            "negative": "标注反例：确定性规则预期转人工（低置信、异常差异、阻断、拒答、无唯一匹配）",
            "auto": BASELINE_DECISIONS["auto"],
            "manual": BASELINE_DECISIONS["manual"],
            "tp": "预期 auto 且规则判定 auto（TP）",
            "fp": "预期 manual 但规则判定 auto（FP，漏拦截）",
            "fn": "预期 auto 但规则判定 manual（FN，误拦截）",
            "tn": "预期 manual 且规则判定 manual（TN）",
            "accuracy": "(TP+TN) ÷ 样本总数；分母为 0 返回 null",
            "recall": "TP ÷ (TP+FN)，合法正例未被转人工/拒答的比例；分母为 0 返回 null",
            "false_block_rate": "FN ÷ (TP+FN)，合法正例被规则错误转人工/拒答的比例（误拦截率，等于 1-recall；不同于事实表人工复核率 manual_review_rate）；分母为 0 返回 null",
            "false_accept_rate": "FP ÷ (FP+TN)，应拦截反例被规则错误自动通过的比例；分母为 0 返回 null",
            "precision": "TP ÷ (TP+FP)；分母为 0 返回 null",
            "human_correction_rate": "人工修正率仅从 agent_reviews 事实表 corrected ÷ reviewed 计算；本合成标注基线不含人工修正记录，不参与计算",
            "data": "全部为合成标注样本，无真实客户/银行/发票数据，不调用模型，每次请求确定性重算",
        },
        "cases": results,
    }
