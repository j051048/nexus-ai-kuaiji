"""Request contracts for the E6 stamp duty closed loop.

All amounts cross the boundary as decimal strings and are converted to integer
cents once; dates and periods are validated by the service and the database
triggers. ``confirmed=true`` is required wherever a human is attesting to an
external fact (review, filing/payment registration).
"""

from typing import Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr

from ..accounting.models import InputModel


class MappingCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    contract_type: StrictStr = Field(min_length=2, max_length=40)
    policy_entry_id: StrictStr = Field(min_length=1, max_length=100)
    effective_from: StrictStr = Field(min_length=7, max_length=7)
    reason: StrictStr = Field(min_length=3, max_length=500)


class ContractCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    contract_no: StrictStr = Field(min_length=2, max_length=60)
    contract_type: StrictStr = Field(min_length=2, max_length=40)
    counterparty: StrictStr = Field(min_length=2, max_length=100)
    amount: StrictStr = Field(min_length=1, max_length=30)
    signed_on: StrictStr = Field(min_length=10, max_length=10)
    note: StrictStr = Field(default="", max_length=300)


class ContractVoid(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    reason: StrictStr = Field(min_length=3, max_length=500)


class RunGenerate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    period: StrictStr | None = Field(default=None, min_length=7, max_length=7)
    reason: StrictStr = Field(min_length=3, max_length=500)


class RunReview(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    expected_version: StrictInt = Field(ge=1)
    confirmed: StrictBool = False
    note: StrictStr = Field(default="", max_length=500)


class RecordRegister(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    run_id: StrictStr = Field(min_length=1, max_length=100)
    record_type: Literal["filing", "payment"]
    external_ref: StrictStr = Field(min_length=3, max_length=100)
    occurred_on: StrictStr = Field(min_length=10, max_length=10)
    amount: StrictStr = Field(min_length=1, max_length=30)
    note: StrictStr = Field(default="", max_length=300)
    confirmed: StrictBool = False


class ReconciliationCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    run_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)


class VoucherLinkCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    voucher_date: StrictStr | None = Field(default=None, min_length=10, max_length=10)
    description: StrictStr = Field(default="", max_length=500)
    reason: StrictStr = Field(default="", max_length=1000)
