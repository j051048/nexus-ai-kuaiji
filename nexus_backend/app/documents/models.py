"""Request models and display labels for the document chain."""

from datetime import date
import json
from typing import Literal

from pydantic import Field, StrictStr, field_validator, model_validator

from ..accounting.models import InputModel, money_to_cents, cents_to_money

DOCUMENT_TYPES = {
    "income_confirmation": "收入确认单",
    "receipt_settlement": "收款核销单",
    "accrual_amortization": "计提摊销单",
    "arrears_settlement": "欠费结算单",
    "payment_ledger": "付款台账",
}

STATUS_LABELS = {
    "draft": "草稿",
    "submitted": "待复核",
    "approved": "已批准",
    "rejected": "已驳回",
    "cancelled": "已作废",
    "reversed": "已红冲",
}

ACTION_LABELS = {
    "created": "创建",
    "updated": "修改",
    "submitted": "提交复核",
    "approved": "复核批准",
    "rejected": "复核驳回",
    "cancelled": "作废",
    "reversed": "红冲",
    "exception_recorded": "登记异常",
}

DocumentType = Literal[
    "income_confirmation",
    "receipt_settlement",
    "accrual_amortization",
    "arrears_settlement",
    "payment_ledger",
]
DocumentStatus = Literal[
    "draft",
    "submitted",
    "approved",
    "rejected",
    "cancelled",
    "reversed",
]
LineDirection = Literal["debit", "credit"]
VOUCHER_KINDS = {"generation": "生成凭证", "reversal": "红冲凭证"}

EXCEPTION_CATEGORIES = {
    "incomplete": "资料不完整",
    "amount_mismatch": "金额或科目不一致",
    "source_missing": "原始来源缺失",
    "approval_missing": "审批或附件缺失",
    "other": "其他",
}
ExceptionCategory = Literal[
    "incomplete",
    "amount_mismatch",
    "source_missing",
    "approval_missing",
    "other",
]
TodoKind = Literal["review", "author"]


def validate_document_money(value: str) -> str:
    cents = money_to_cents(value)
    if cents <= 0:
        raise ValueError("金额必须大于零")
    return cents_to_money(cents)


def validate_document_date(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("单据日期必须是 YYYY-MM-DD") from None
    if len(value) != 10 or parsed.isoformat() != value:
        raise ValueError("单据日期必须是 YYYY-MM-DD")
    if not 2000 <= parsed.year <= 2999:
        raise ValueError("单据日期超出允许范围")
    return value


def canonical_payload(payload: dict) -> str:
    try:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        raise ValueError("行附加信息必须是可序列化的 JSON") from None
    if len(text) > 4096:
        raise ValueError("行附加信息不能超过 4096 字符")
    return text


class DocumentNumberLookup(InputModel):
    number: StrictStr = Field(pattern=r"^记-2[0-9]{3}(0[1-9]|1[0-2])-[0-9]{4,18}$")
    offset: int = Field(default=0, strict=True, ge=0, le=1_000_000)


class DocumentLineInput(InputModel):
    summary: StrictStr = Field(min_length=1, max_length=200)
    account_code: StrictStr = Field(default="", max_length=40)
    direction: LineDirection = "debit"
    amount: StrictStr
    payload: dict = Field(default_factory=dict)

    @field_validator("amount")
    @classmethod
    def money(cls, value):
        return validate_document_money(value)

    @field_validator("payload")
    @classmethod
    def payload_size(cls, value):
        canonical_payload(value)
        return value


class DocumentCreate(InputModel):
    document_type: DocumentType
    document_date: StrictStr
    summary: StrictStr = Field(min_length=1, max_length=200)
    counterparty: StrictStr = Field(default="", max_length=120)
    currency: Literal["CNY"] = "CNY"
    lines: list[DocumentLineInput] = Field(min_length=1, max_length=200)

    @field_validator("document_date")
    @classmethod
    def date_format(cls, value):
        return validate_document_date(value)


class DocumentUpdate(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    summary: StrictStr | None = Field(default=None, min_length=1, max_length=200)
    counterparty: StrictStr | None = Field(default=None, max_length=120)
    document_date: StrictStr | None = None
    lines: list[DocumentLineInput] | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("document_date")
    @classmethod
    def date_format(cls, value):
        if value is None:
            return value
        return validate_document_date(value)

    @model_validator(mode="after")
    def has_change(self):
        editable = ("summary", "counterparty", "document_date", "lines")
        if not any(name in self.model_fields_set for name in editable):
            raise ValueError("至少需要提供一个可修改字段")
        for name in editable:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("修改字段不能为 null")
        return self


class DocumentSubmit(InputModel):
    expected_version: int = Field(strict=True, ge=1)


class DocumentApprove(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    note: StrictStr = Field(default="", max_length=1000)


class DocumentReject(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    note: StrictStr = Field(min_length=2, max_length=1000)


class DocumentCancel(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    reason: StrictStr = Field(min_length=2, max_length=1000)


class DocumentVoucherRequest(InputModel):
    expected_version: int = Field(strict=True, ge=1)


class DocumentReversalRequest(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    reason: StrictStr = Field(default="单据红冲", min_length=3, max_length=1000)


class DocumentVoucherReview(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    reason: StrictStr = Field(default="单据凭证复核通过", min_length=3, max_length=1000)


class DocumentVoucherWithdrawal(InputModel):
    """Withdraw the current pending voucher request prepared by the actor."""

    request_version: int = Field(strict=True, ge=1)
    reason: StrictStr = Field(min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def trimmed_reason(cls, value):
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("撤回原因不能少于 3 个字")
        return stripped


class DocumentVoucherRoleGrant(InputModel):
    role: Literal["voucher_maker", "voucher_reviewer"]
    reason: StrictStr = Field(min_length=3, max_length=1000)


class DocumentVoucherRoleRevoke(InputModel):
    reason: StrictStr = Field(min_length=3, max_length=1000)


class DocumentExceptionCreate(InputModel):
    category: ExceptionCategory
    reason: StrictStr = Field(min_length=2, max_length=1000)

    @field_validator("reason")
    @classmethod
    def trimmed_reason(cls, value):
        stripped = value.strip()
        if len(stripped) < 2:
            raise ValueError("异常原因不能少于 2 个字")
        return stripped


class DocumentAttachmentWithdraw(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    reason: StrictStr = Field(min_length=2, max_length=500)

    @field_validator("reason")
    @classmethod
    def trimmed_withdraw_reason(cls, value):
        stripped = value.strip()
        if len(stripped) < 2:
            raise ValueError("撤回原因不能少于 2 个字")
        return stripped


class DocumentBatchItem(InputModel):
    document_id: StrictStr = Field(min_length=1, max_length=64)
    expected_version: int = Field(strict=True, ge=1)


class DocumentBatchApprove(InputModel):
    items: list[DocumentBatchItem] = Field(min_length=1, max_length=100)
    note: StrictStr = Field(default="", max_length=1000)


class DocumentBatchReject(InputModel):
    items: list[DocumentBatchItem] = Field(min_length=1, max_length=100)
    note: StrictStr = Field(min_length=2, max_length=1000)


class DocumentBatchVoucher(InputModel):
    items: list[DocumentBatchItem] = Field(min_length=1, max_length=100)


class DocumentBatchReversal(InputModel):
    items: list[DocumentBatchItem] = Field(min_length=1, max_length=100)
    reason: StrictStr = Field(default="单据红冲", min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def trimmed_reason(cls, value):
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("红冲原因不能少于 3 个字")
        return stripped


BatchVoucherKind = Literal["generation", "reversal"]


class DocumentCrossBookBatchRetryItem(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=64)
    document_id: StrictStr = Field(min_length=1, max_length=64)
    expected_version: int = Field(strict=True, ge=1)
    kind: BatchVoucherKind = "generation"
    reason: StrictStr = Field(default="单据红冲", min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def trimmed_reason(cls, value):
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("红冲原因不能少于 3 个字")
        return stripped


class DocumentCrossBookBatchRetry(InputModel):
    items: list[DocumentCrossBookBatchRetryItem] = Field(min_length=1, max_length=100)
