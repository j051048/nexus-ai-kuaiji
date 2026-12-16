"""Request contracts for the H1 payroll engine (synthetic data only).

Amounts cross the boundary as explicit integer cents (``*_cents``) and rates as
explicit integer basis points (``*_bp``) so that no float ever participates in a
calculation. Policy parameters are only accepted when the caller sets
``confirmed=true``; the draft still needs an independent reviewer to become
active.
"""

from typing import Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr

from ..accounting.models import InputModel


class BracketInput(InputModel):
    seq: StrictInt = Field(ge=1, le=100)
    lower_cents: StrictInt = Field(ge=0, le=1_000_000_000_000)
    upper_cents: StrictInt | None = Field(default=None, ge=0, le=1_000_000_000_000)
    rate_bp: StrictInt = Field(ge=0, le=100_000)
    quick_deduction_cents: StrictInt = Field(ge=0, le=1_000_000_000_000)


class IitPolicyInput(InputModel):
    basic_deduction_cents: StrictInt = Field(ge=0, le=1_000_000_000_000)
    brackets: list[BracketInput] = Field(min_length=1, max_length=100)


class SocialItemInput(InputModel):
    code: StrictStr = Field(min_length=2, max_length=40)
    name: StrictStr = Field(min_length=2, max_length=100)
    side: Literal["employee", "employer"]
    rate_bp: StrictInt = Field(ge=0, le=100_000)


class SocialInsuranceInput(InputModel):
    base_floor_cents: StrictInt | None = Field(default=None, ge=0, le=1_000_000_000_000)
    base_ceiling_cents: StrictInt | None = Field(default=None, ge=0, le=1_000_000_000_000)
    items: list[SocialItemInput] = Field(min_length=1, max_length=60)


class PolicyCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    title: StrictStr = Field(min_length=2, max_length=200)
    effective_from: StrictStr = Field(min_length=7, max_length=7)
    authority: StrictStr = Field(min_length=3, max_length=300)
    source_ref: StrictStr = Field(default="", max_length=300)
    basis: StrictStr = Field(min_length=3, max_length=300)
    note: StrictStr = Field(default="", max_length=500)
    reason: StrictStr = Field(min_length=3, max_length=500)
    iit: IitPolicyInput
    social_insurance: SocialInsuranceInput
    confirmed: StrictBool = False


class PolicyConfirm(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    expected_version: StrictInt = Field(ge=1)
    confirmed: StrictBool = False
    reason: StrictStr = Field(min_length=2, max_length=500)


class ItemCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    code: StrictStr = Field(min_length=2, max_length=40)
    name: StrictStr = Field(min_length=2, max_length=100)
    category: Literal["earning", "deduction"]
    calc_kind: Literal["fixed", "per_unit", "percent"]
    fixed_cents: StrictInt | None = Field(default=None, ge=0, le=1_000_000_000_000)
    unit_price_cents: StrictInt | None = Field(default=None, ge=0, le=1_000_000_000_000)
    rate_bp: StrictInt | None = Field(default=None, ge=0, le=100_000)
    description: StrictStr = Field(default="", max_length=300)
    effective_from: StrictStr = Field(min_length=7, max_length=7)
    reason: StrictStr = Field(min_length=3, max_length=500)


class EmployeeCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    code: StrictStr = Field(min_length=2, max_length=60)
    name: StrictStr = Field(min_length=2, max_length=100)
    department: StrictStr = Field(default="", max_length=100)
    position: StrictStr = Field(default="", max_length=100)
    hired_on: StrictStr = Field(min_length=10, max_length=10)
    id_number_masked: StrictStr = Field(default="", max_length=40)
    bank_account_masked: StrictStr = Field(default="", max_length=40)
    note: StrictStr = Field(default="", max_length=300)
    data_basis: Literal["synthetic"] = "synthetic"


class RunLineInput(InputModel):
    employee_id: StrictStr = Field(min_length=1, max_length=100)
    base_salary_cents: StrictInt = Field(ge=0, le=1_000_000_000_000)
    si_base_cents: StrictInt | None = Field(default=None, ge=0, le=1_000_000_000_000)
    special_deduction_cents: StrictInt = Field(default=0, ge=0, le=1_000_000_000_000)
    quantities: dict[StrictStr, StrictInt] = Field(default_factory=dict)


class RunGenerate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    lines: list[RunLineInput] = Field(min_length=1, max_length=1000)
    reason: StrictStr = Field(min_length=3, max_length=500)


class RunReview(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    expected_version: StrictInt = Field(ge=1)
    confirmed: StrictBool = False
    reason: StrictStr = Field(min_length=2, max_length=500)


class PaymentRegister(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    run_id: StrictStr = Field(min_length=1, max_length=100)
    run_version: StrictInt = Field(ge=1)
    run_fingerprint: StrictStr = Field(min_length=64, max_length=64)
    amount_cents: StrictInt = Field(ge=0, le=1_000_000_000_000)
    paid_on: StrictStr = Field(min_length=10, max_length=10)
    external_ref: StrictStr = Field(min_length=3, max_length=100)
    note: StrictStr = Field(default="", max_length=300)
    confirmed: StrictBool = False


class PayrollVoucherAccounts(InputModel):
    expense: StrictStr | None = Field(default=None, max_length=40)
    payable_salary: StrictStr | None = Field(default=None, max_length=40)
    payable_social: StrictStr | None = Field(default=None, max_length=40)
    payable_iit: StrictStr | None = Field(default=None, max_length=40)
    receivable_social: StrictStr | None = Field(default=None, max_length=40)
    other_deductions: StrictStr | None = Field(default=None, max_length=40)
    bank: StrictStr | None = Field(default=None, max_length=40)


class VoucherLinkCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    run_id: StrictStr = Field(min_length=1, max_length=100)
    run_version: StrictInt = Field(ge=1)
    run_fingerprint: StrictStr = Field(min_length=64, max_length=64)
    voucher_kind: Literal["accrual", "payment"]
    accounts: PayrollVoucherAccounts
    voucher_date: StrictStr | None = Field(default=None, min_length=10, max_length=10)
    description: StrictStr = Field(default="", max_length=500)
    reason: StrictStr = Field(default="", max_length=1000)
