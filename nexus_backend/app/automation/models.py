"""Request models and display labels for the L2 automation tasks (C7/C8)."""

import re
from datetime import date
from typing import Literal

from pydantic import Field, StrictBool, StrictStr, field_validator

from ..accounting.invariants import money_to_cents
from ..accounting.models import InputModel

TASK_TYPES = {
    "document_classification": "单据分类与字段补全",
    "bank_match": "银行流水精确匹配与核销建议",
    "invoice_voucher": "发票转凭证建议",
}
TASK_TYPE_LITERAL = Literal["document_classification", "bank_match", "invoice_voucher"]

SUGGESTION_STATUSES = {
    "suggested": "待人工确认",
    "manual_review": "低置信转人工",
    "confirmed": "已确认",
    "confirm_failed": "确认失败（不自动重发）",
    "rejected": "已驳回",
}
SUGGESTION_STATUS_LITERAL = Literal[
    "suggested", "manual_review", "confirmed", "confirm_failed", "rejected"
]
AUTOMATION_LEVELS = {
    "L2": "L2 建议人工确认（默认）",
    "L3": "L3 白名单自动草稿（默认关闭）",
}
AUTOMATION_LEVEL_LITERAL = Literal["L2", "L3"]

DATE_TEXT = re.compile(r"^(?:20\d{2})-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])$")


def _check_money(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    try:
        money_to_cents(value)
    except ValueError as error:
        raise ValueError(f"{label}格式不正确：{error}") from error
    return value


class DocumentClassificationRequest(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    source_text: StrictStr = Field(min_length=2, max_length=4000)
    document_type: StrictStr | None = Field(default=None, max_length=40)
    document_date: StrictStr | None = Field(default=None, max_length=32)
    counterparty: StrictStr | None = Field(default=None, max_length=120)
    summary: StrictStr | None = Field(default=None, max_length=200)
    amount: StrictStr | None = Field(default=None, max_length=40)
    tax_amount: StrictStr | None = Field(default=None, max_length=40)
    template_id: StrictStr | None = Field(default=None, max_length=100)
    source_ref: StrictStr = Field(default="", max_length=200)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)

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
        if value is None:
            return value
        if not DATE_TEXT.match(value):
            raise ValueError("单据日期须为 YYYY-MM-DD")
        try:
            date.fromisoformat(value)
        except ValueError as error:
            raise ValueError("单据日期不是有效日期") from error
        return value


class BankMatchRequest(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)


class InvoiceVoucherRequest(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    batch_id: StrictStr = Field(min_length=1, max_length=100)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)


class SettingsUpdate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    l3_enabled: StrictBool
    trial_ids: dict[StrictStr, StrictStr] = Field(default_factory=dict, max_length=2)
    l3_whitelist: list[StrictStr] = Field(default_factory=list, max_length=20)
    reason: StrictStr = Field(min_length=2, max_length=500)
    expected_version: int | None = Field(default=None, ge=0)


class SuggestionConfirm(InputModel):
    expected_version: int = Field(ge=1)
    note: StrictStr = Field(default="", max_length=500)


class SuggestionReject(InputModel):
    expected_version: int = Field(ge=1)
    reason: StrictStr = Field(min_length=2, max_length=500)
