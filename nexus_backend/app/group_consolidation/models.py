"""Request models and fixed boundary texts for group consolidation (H4)."""

from typing import Literal

from pydantic import Field, StrictStr, field_validator

from ..accounting.invariants import validate_period
from ..accounting.models import InputModel

Standard = Literal["enterprise", "small_enterprise"]
Section = Literal["asset", "liability", "equity", "income", "expense"]
Statement = Literal["balance_sheet", "profit_statement"]
Decision = Literal["approve", "reject"]

BOUNDARY_NOTE = (
    "合并底稿仅为管理口径汇总：只读取各单体已复核/已发布的正式报表与已批准且有依据的调整，"
    "按整数分确定性汇总，不写回任何单体法定账、不生成凭证、不自动过账，不构成法定审计报告；"
    "模型不参与合并金额、抵消分录或少数股东权益计算。"
)
SOURCE_NOTE = (
    "合并范围与科目映射为版本化记录；调整仅可使用已过账凭证作为依据，"
    "抵消分录不得无依据生成；底稿可追溯到单体报表与来源凭证。"
)
ACCOUNTING_BASIS_NOTE = (
    "少数股东权益按持股比例（万分比）对调整后净资产与调整后利润向下取整计算，"
    "折算余数归母公司；跨准则映射按目标准则行次与方向系数折算。"
)


class GroupCreate(InputModel):
    name: StrictStr = Field(min_length=2, max_length=80)
    target_standard: Standard
    reporting_currency: StrictStr = Field(default="CNY", min_length=3, max_length=3)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("reporting_currency")
    @classmethod
    def _currency(cls, value: str) -> str:
        if not value.isalpha() or value != value.upper():
            raise ValueError("记账本位币须为三个大写字母代码")
        return value


class ScopeEntityInput(InputModel):
    company_id: StrictStr = Field(min_length=1, max_length=100)
    parent_company_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)
    ownership_bp: int = Field(strict=True, ge=1, le=10000)
    note: StrictStr = Field(default="", max_length=500)


class ScopeCreate(InputModel):
    entities: list[ScopeEntityInput] = Field(min_length=1, max_length=200)
    note: StrictStr = Field(default="", max_length=1000)


class MappingLineInput(InputModel):
    source_standard: Standard
    source_section: Statement
    source_code: StrictStr = Field(min_length=1, max_length=40)
    source_name: StrictStr = Field(min_length=1, max_length=120)
    target_section: Section
    target_code: StrictStr = Field(min_length=1, max_length=40)
    target_name: StrictStr = Field(min_length=1, max_length=120)
    sign_multiplier: int = Field(default=1, strict=True, ge=-1, le=1)

    @field_validator("sign_multiplier")
    @classmethod
    def _sign(cls, value: int) -> int:
        if value not in (1, -1):
            raise ValueError("方向系数只能为 1 或 -1")
        return value


class MappingCreate(InputModel):
    target_standard: Standard
    lines: list[MappingLineInput] = Field(min_length=1, max_length=2000)
    note: StrictStr = Field(default="", max_length=1000)


class AdjustmentLineInput(InputModel):
    statement: Statement
    section: Section
    line_code: StrictStr = Field(min_length=1, max_length=40)
    line_name: StrictStr = Field(min_length=1, max_length=120)
    debit_cents: int = Field(default=0, strict=True, ge=0, le=10**15)
    credit_cents: int = Field(default=0, strict=True, ge=0, le=10**15)
    entity_company_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)


class AdjustmentSourceInput(InputModel):
    company_id: StrictStr = Field(min_length=1, max_length=100)
    voucher_id: StrictStr = Field(min_length=1, max_length=100)
    note: StrictStr = Field(default="", max_length=500)


class AdjustmentCreate(InputModel):
    period: StrictStr
    kind: Literal["cross_standard", "elimination"]
    description: StrictStr = Field(min_length=2, max_length=500)
    basis_type: Literal[
        "policy_mapping", "intercompany_balance", "intercompany_transaction", "other_document"
    ]
    basis_ref: StrictStr = Field(min_length=4, max_length=120)
    lines: list[AdjustmentLineInput] = Field(min_length=2, max_length=500)
    sources: list[AdjustmentSourceInput] = Field(default_factory=list, max_length=200)
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("period")
    @classmethod
    def _period(cls, value: str) -> str:
        return validate_period(value)


class ReviewRequest(InputModel):
    expected_version: int = Field(strict=True, ge=1, le=1_000_000)
    decision: Decision
    note: StrictStr = Field(default="", max_length=1000)


class WorkpaperCreate(InputModel):
    period: StrictStr
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("period")
    @classmethod
    def _period(cls, value: str) -> str:
        return validate_period(value)


class PublishRequest(InputModel):
    expected_version: int = Field(strict=True, ge=1, le=1_000_000)
    note: StrictStr = Field(default="", max_length=1000)
