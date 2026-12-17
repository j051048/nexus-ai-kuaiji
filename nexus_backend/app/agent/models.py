"""Request models and display labels for the F1/F2 agent orchestrator."""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from ..accounting.invariants import money_to_cents
from ..accounting.models import InputModel

TASK_TYPES = {
    "document_classification": "单据分类与字段补全",
    "template_matching": "收入确认与计提模板匹配",
    "bank_match": "银行流水精确匹配与核销建议",
    "expense_reconciliation": "报销三方比对与差异解释",
    "close_attribution": "月结检查归因",
    "tax_policy_qa": "税率与政策问答（带出处）",
}
TASK_TYPE_LITERAL = Literal[
    "document_classification",
    "template_matching",
    "bank_match",
    "expense_reconciliation",
    "close_attribution",
    "tax_policy_qa",
]

TASK_STATUSES = {
    "running": "执行中",
    "completed": "已完成",
    "degraded": "已降级转人工",
    "failed": "已失败",
    "taken_over": "已人工接管",
}
TASK_STATUS_LITERAL = Literal["running", "completed", "degraded", "failed", "taken_over"]

FINDING_STATUSES = {
    "suggested": "待人工确认",
    "manual_review": "待人工复核",
    "confirmed": "已确认",
    "action_failed": "写动作失败（不自动重发）",
    "acknowledged": "已知悉",
    "rejected": "已驳回",
    "corrected": "已修正",
}
FINDING_STATUS_LITERAL = Literal[
    "suggested",
    "manual_review",
    "confirmed",
    "action_failed",
    "acknowledged",
    "rejected",
    "corrected",
]

ACTION_KINDS = {
    "create_draft": "生成草稿（仅草稿，不提交/审批/过账）",
    "accept_match": "接受匹配建议（不自动核销）",
}
ACTION_KIND_LITERAL = Literal["create_draft", "accept_match"]

ACTION_STATUSES = {
    "prepared": "待确认",
    "confirming": "确认中",
    "confirmed": "已确认执行",
    "confirm_failed": "执行失败（不自动重发）",
    "expired": "已过期/已失效",
}
ACTION_STATUS_LITERAL = Literal["prepared", "confirming", "confirmed", "confirm_failed", "expired"]

REVIEW_DECISIONS = {
    "acknowledged": "已知悉",
    "rejected": "驳回",
    "corrected": "修正",
}
REVIEW_DECISION_LITERAL = Literal["acknowledged", "rejected", "corrected"]

TASK_INPUT_MODEL: dict[str, type[InputModel]] = {}

DATE_TEXT = re.compile(r"^(?:20\d{2})-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])$")
PERIOD_TEXT = re.compile(r"^20\d{2}-(?:0[1-9]|1[0-2])$")


def _check_money(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    try:
        money_to_cents(value)
    except ValueError as error:
        raise ValueError(f"{label}格式不正确：{error}") from error
    return value


def _check_date(value: str | None, label: str) -> str | None:
    if value is None:
        return value
    if not DATE_TEXT.match(value):
        raise ValueError(f"{label}须为 YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{label}不是有效日期") from error
    return value


def _check_period(value: str | None) -> str | None:
    if value is None:
        return value
    if not PERIOD_TEXT.match(value) or not 1 <= int(value[5:7]) <= 12:
        raise ValueError("期间须为 YYYY-MM")
    return value


class DocumentTaskInput(InputModel):
    """Classification and field completion for supported document types."""

    source_text: StrictStr = Field(min_length=2, max_length=4000)
    document_type: StrictStr | None = Field(default=None, max_length=40)
    document_date: StrictStr | None = Field(default=None, max_length=32)
    counterparty: StrictStr | None = Field(default=None, max_length=120)
    summary: StrictStr | None = Field(default=None, max_length=200)
    amount: StrictStr | None = Field(default=None, max_length=40)
    tax_amount: StrictStr | None = Field(default=None, max_length=40)
    template_id: StrictStr | None = Field(default=None, max_length=100)
    source_ref: StrictStr = Field(default="", max_length=200)

    @field_validator("amount")
    @classmethod
    def valid_amount(cls, value):
        return _check_money(value, "金额")

    @field_validator("tax_amount")
    @classmethod
    def valid_tax(cls, value):
        return _check_money(value, "税额")

    @field_validator("document_date")
    @classmethod
    def valid_date(cls, value):
        return _check_date(value, "单据日期")


class TemplateMatchInput(DocumentTaskInput):
    """Income confirmation / accrual amortization template matching."""

    document_type: StrictStr = Field(default="accrual_amortization", max_length=40)


INVESTIGATION_KINDS = {
    "bank_unmatched": "银行未匹配事项",
    "invoice_exception": "发票异常",
    "close_blocker": "月结阻断",
    "revenue_anomaly": "收入异常",
    "tax_missing": "税务缺件",
}
INVESTIGATION_KIND_LITERAL = Literal[
    "bank_unmatched",
    "invoice_exception",
    "close_blocker",
    "revenue_anomaly",
    "tax_missing",
]


class InvestigationRequest(InputModel):
    """业务调查输入：复用既有 agent 运行/发现/预览/确认接口与受限数据源。"""

    kind: INVESTIGATION_KIND_LITERAL
    target_id: StrictStr = Field(min_length=1, max_length=120)
    expected_version: StrictStr | None = Field(default=None, max_length=120)
    max_steps: StrictInt = Field(default=6, ge=1, le=20)
    timeout_ms: StrictInt = Field(default=5000, ge=1, le=60000)
    narrative: StrictStr | None = Field(default=None, max_length=1000)
    period: StrictStr | None = Field(default=None, max_length=7)

    @field_validator("period")
    @classmethod
    def valid_period(cls, value):
        return _check_period(value)


class ExpenseReconciliationInput(InputModel):
    period: StrictStr | None = Field(default=None, max_length=7)
    as_of: StrictStr | None = Field(default=None, max_length=10)
    batch_id: StrictStr | None = Field(default=None, max_length=100)
    investigation: InvestigationRequest | None = None

    @field_validator("period")
    @classmethod
    def valid_period(cls, value):
        return _check_period(value)

    @field_validator("as_of")
    @classmethod
    def valid_as_of(cls, value):
        return _check_date(value, "基准日")

    @model_validator(mode="after")
    def require_period_or_investigation(self):
        if self.investigation is None and not self.period:
            raise ValueError("period 必填（格式 YYYY-MM）")
        return self


class CloseAttributionInput(InputModel):
    report_id: StrictStr | None = Field(default=None, max_length=100)
    period: StrictStr | None = Field(default=None, max_length=7)
    investigation: InvestigationRequest | None = None

    @field_validator("period")
    @classmethod
    def valid_period(cls, value):
        return _check_period(value)


class TaxPolicyQaInput(InputModel):
    question: StrictStr | None = Field(default=None, max_length=500)
    period: StrictStr | None = Field(default=None, max_length=7)
    taxpayer_type: StrictStr | None = Field(default=None, max_length=40)
    investigation: InvestigationRequest | None = None

    @field_validator("period")
    @classmethod
    def valid_period(cls, value):
        return _check_period(value)

    @model_validator(mode="after")
    def require_question_or_investigation(self):
        if self.investigation is None and (self.question is None or len(self.question) < 4):
            raise ValueError("question 至少 4 个字符")
        return self


class _EmptyInput(InputModel):
    """Bank match takes no extra input beyond the book."""


class BankMatchInput(InputModel):
    investigation: InvestigationRequest | None = None


TASK_INPUT_MODEL.update(
    {
        "document_classification": DocumentTaskInput,
        "template_matching": TemplateMatchInput,
        "bank_match": BankMatchInput,
        "expense_reconciliation": ExpenseReconciliationInput,
        "close_attribution": CloseAttributionInput,
        "tax_policy_qa": TaxPolicyQaInput,
    }
)


class AgentRunCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    task_type: TASK_TYPE_LITERAL
    input: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)


class ActionPreview(InputModel):
    note: StrictStr | None = Field(default=None, max_length=500)


class ActionConfirm(InputModel):
    fingerprint: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: StrictBool
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    note: StrictStr | None = Field(default=None, max_length=500)


class FindingReviewRequest(InputModel):
    expected_version: StrictInt = Field(ge=1)
    decision: REVIEW_DECISION_LITERAL
    note: StrictStr | None = Field(default=None, max_length=500)
    correction: dict[str, Any] | None = None


class RunTakeoverRequest(InputModel):
    reason: StrictStr = Field(min_length=2, max_length=500)
