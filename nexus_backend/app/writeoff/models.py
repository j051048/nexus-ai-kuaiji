"""OPT07 回单核销请求契约。

四种事实各自独立：回单与流水匹配、银行分录关联、往来核销、凭证复核与过账。
客户端只能提交业务意图与版本号，不能提交“已匹配/已过账”等服务端事实。
"""

from datetime import date
from typing import Literal

from pydantic import Field, StrictStr, field_validator, model_validator

from .bank_formats import MAX_WIRE_LENGTH
from ..accounting.models import InputModel, money_to_cents

Scenario = Literal[
    "rent_multi_month",
    "multi_vehicle",
    "many_to_one",
    "partial_collection",
    "deposit_offset",
    "refund",
    "waiver",
    "same_name_same_amount",
    "duplicate_receipt",
    "cross_period",
    "duplicate_confirm",
    "other",
]


def _positive_money(value: str) -> int:
    cents = money_to_cents(value)
    if cents <= 0:
        raise ValueError("金额必须大于零")
    return cents


class WriteoffImportCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    bank: Literal["chengdu_bank", "icbc"]
    kind: Literal["bank_receipt", "bank_statement"]
    filename: StrictStr = Field(min_length=1, max_length=255)
    content: StrictStr = Field(min_length=1, max_length=MAX_WIRE_LENGTH)
    bank_account_id: StrictStr | None = Field(default=None, max_length=100)
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    reason: StrictStr = Field(min_length=3, max_length=1000)


class WriteoffPartInput(InputModel):
    item_id: StrictStr = Field(min_length=1, max_length=100)
    amount: StrictStr

    @field_validator("amount")
    @classmethod
    def positive(cls, value):
        _positive_money(value)
        return value


class WriteoffVoucherLine(InputModel):
    account_id: StrictStr = Field(min_length=1, max_length=100)
    account_version: int = Field(strict=True, ge=1)
    debit: StrictStr = "0.00"
    credit: StrictStr = "0.00"
    auxiliary_values: dict = Field(default_factory=dict)
    source_ref: StrictStr = Field(default="", max_length=200)

    @field_validator("debit", "credit")
    @classmethod
    def valid_money(cls, value):
        money_to_cents(value)
        return value


class WriteoffVoucherSpec(InputModel):
    voucher_date: StrictStr
    voucher_type: Literal["记", "收", "付", "转"] = "记"
    description: StrictStr = Field(min_length=1, max_length=500)
    lines: list[WriteoffVoucherLine] = Field(min_length=2, max_length=200)

    @field_validator("voucher_date")
    @classmethod
    def valid_date(cls, value):
        date.fromisoformat(value)
        return value

    @field_validator("lines")
    @classmethod
    def unique_account_aux(cls, value):
        keys = [(line.account_id, str(sorted(line.auxiliary_values.items()))) for line in value]
        if len(keys) != len(set(keys)):
            raise ValueError("同一科目及辅助维度不能在同一凭证中重复")
        return value

    @model_validator(mode="after")
    def balanced(self):
        debit = sum(money_to_cents(line.debit) for line in self.lines)
        credit = sum(money_to_cents(line.credit) for line in self.lines)
        if debit != credit or debit <= 0:
            raise ValueError("凭证草稿借贷必须平衡且大于零")
        return self


class WriteoffPoolOrigin(InputModel):
    exception_id: StrictStr = Field(min_length=1, max_length=100)
    version: int = Field(strict=True, ge=1)


class WriteoffOrderCreate(InputModel):
    pool_origin: WriteoffPoolOrigin | None = None
    book_id: StrictStr = Field(min_length=1, max_length=100)
    scenario: Scenario = "other"
    counterparty_name: StrictStr = Field(min_length=1, max_length=200)
    counterparty_id: StrictStr | None = Field(default=None, max_length=100)
    contract_no: StrictStr = Field(default="", max_length=100)
    source_type: Literal["receipt", "statement_line", "deposit", "manual"] = "manual"
    receipt_id: StrictStr | None = Field(default=None, max_length=100)
    bank_line_id: StrictStr | None = Field(default=None, max_length=100)
    existing_voucher_id: StrictStr | None = Field(default=None, max_length=100)
    total: StrictStr
    allocations: list[WriteoffPartInput] = Field(min_length=1, max_length=100)
    voucher_spec: WriteoffVoucherSpec | None = None
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    reason: StrictStr = Field(min_length=3, max_length=1000)

    @field_validator("total")
    @classmethod
    def positive_total(cls, value):
        _positive_money(value)
        return value

    @field_validator("allocations")
    @classmethod
    def unique_items(cls, value):
        if len({part.item_id for part in value}) != len(value):
            raise ValueError("同一核销单不能重复分配同一未结事项")
        return value

    @model_validator(mode="after")
    def coherent(self):
        allocated = sum(money_to_cents(part.amount) for part in self.allocations)
        total = money_to_cents(self.total)
        if allocated > total:
            raise ValueError("候选分摊合计不能超过核销总额")
        if self.source_type == "receipt" and not self.receipt_id:
            raise ValueError("来源为回单时必须指定回单")
        if self.source_type == "statement_line" and not self.bank_line_id:
            raise ValueError("来源为银行流水时必须指定流水")
        if self.existing_voucher_id and self.voucher_spec is not None:
            raise ValueError("已存在凭证时只关联，不能再提交新凭证草稿")
        if not self.existing_voucher_id and self.voucher_spec is None:
            raise ValueError("尚无凭证时必须提交凭证分录草稿，供后续复核与过账")
        return self


class WriteoffVersionRequest(InputModel):
    expected_version: int = Field(strict=True, ge=1)


class WriteoffReject(WriteoffVersionRequest):
    reason: StrictStr = Field(min_length=3, max_length=1000)


class WriteoffConfirm(WriteoffVersionRequest):
    reason: StrictStr = Field(default="", max_length=1000)


class WriteoffReview(WriteoffVersionRequest):
    expected_review_version: int = Field(strict=True, ge=1)
    expected_policy_version: int = Field(strict=True, ge=0)
    reason: StrictStr = Field(min_length=3, max_length=1000)


class WriteoffPost(WriteoffVersionRequest):
    expected_review_version: int = Field(strict=True, ge=1)


class WriteoffReverse(WriteoffVersionRequest):
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    reason: StrictStr = Field(min_length=3, max_length=1000)


class WriteoffSuggestionQuery(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    receipt_id: StrictStr | None = Field(default=None, max_length=100)
    counterparty_name: StrictStr | None = Field(default=None, max_length=200)
    contract_no: StrictStr | None = Field(default=None, max_length=100)
    amount: StrictStr | None = None

    @field_validator("amount")
    @classmethod
    def positive_amount(cls, value):
        if value is not None:
            _positive_money(value)
        return value
