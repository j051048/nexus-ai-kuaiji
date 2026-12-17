"""Request models for the E1 tax workbench (templates, basis, returns, receipts, variance)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictBool, StrictStr

from ..accounting.models import InputModel

TaxKind = Literal["vat", "surtax"]
LineSource = Literal["output_net", "output_tax", "input_net", "input_tax", "tax", "surtax"]
ReceiptType = Literal["filing", "payment"]
FilingCycle = Literal["monthly", "quarterly"]


class TemplateLineInput(InputModel):
    code: StrictStr = Field(min_length=1, max_length=20)
    label: StrictStr = Field(min_length=1, max_length=60)
    source: LineSource
    sign: Literal[1, -1] = 1


class TemplateCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    template_key: StrictStr = Field(min_length=2, max_length=60)
    tax_kind: TaxKind
    name: StrictStr = Field(min_length=2, max_length=100)
    effective_from: StrictStr = Field(min_length=7, max_length=7)
    lines: list[TemplateLineInput] = Field(min_length=1, max_length=20)
    total_line_code: StrictStr = Field(min_length=1, max_length=20)
    citation: StrictStr = Field(min_length=3, max_length=500)
    reason: StrictStr = Field(min_length=3, max_length=500)


class BasisCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    tax_kind: TaxKind
    name: StrictStr = Field(min_length=2, max_length=100)
    filing_cycle: FilingCycle
    template_id: StrictStr = Field(min_length=1, max_length=100)
    policy_entry_ids: list[StrictStr] = Field(default_factory=list, max_length=100)
    applicable_from: StrictStr = Field(min_length=7, max_length=7)
    reason: StrictStr = Field(min_length=3, max_length=500)


class BasisClose(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    effective_to: StrictStr = Field(min_length=7, max_length=7)
    reason: StrictStr = Field(min_length=2, max_length=500)


class ReturnGenerate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    tax_kind: TaxKind
    period: StrictStr | None = Field(default=None, min_length=7, max_length=7)
    reason: StrictStr = Field(default="", max_length=500)


class ReturnConfirm(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    expected_version: int = Field(ge=1)
    confirmed: bool = False
    note: StrictStr = Field(default="", max_length=500)


class ReceiptRegister(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    return_id: StrictStr = Field(min_length=1, max_length=100)
    receipt_type: ReceiptType
    external_ref: StrictStr = Field(min_length=3, max_length=100)
    occurred_at: StrictStr = Field(min_length=10, max_length=10)
    amount: StrictStr = Field(max_length=30)
    note: StrictStr = Field(default="", max_length=300)
    confirmed: bool = False


class ReceiptImport(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    filename: StrictStr = Field(min_length=1, max_length=200)
    content: StrictStr = Field(max_length=500000)
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    confirmed: bool = False


class VarianceRecompute(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    return_id: StrictStr = Field(min_length=1, max_length=100)
    reason: StrictStr = Field(default="", max_length=500)


class ReceiptVerify(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    receipt_id: StrictStr = Field(min_length=1, max_length=100)
    decision: StrictStr = Field(min_length=1, max_length=20)
    confirmed: StrictBool = False
    note: StrictStr = Field(default="", max_length=500)


class FundVerify(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    receipt_id: StrictStr = Field(min_length=1, max_length=100)
    bank_line_id: StrictStr = Field(min_length=1, max_length=100)
    decision: StrictStr = Field(min_length=1, max_length=20)
    confirmed: StrictBool = False
    note: StrictStr = Field(default="", max_length=500)
