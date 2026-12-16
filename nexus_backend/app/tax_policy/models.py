"""Request models for the E4 tax policy library and deterministic Q&A."""

from typing import Literal

from pydantic import Field, StrictStr

from ..accounting.models import InputModel

PolicyKind = Literal[
    "vat_output",
    "surtax",
    "culture_fee",
    "agriculture_deduction",
    "cit_prepayment",
    "stamp_duty",
]
TaxpayerType = Literal["all", "small_scale", "general"]

LIBRARY_BOUNDARY_NOTE = (
    "政策库仅保存经确认的政策条目（税率/比率、依据、文号、有效期与适用纳税人类型），"
    "供查询、引用与确定性问答；不连接电子税局、不替代税务师或会计的适用判断，"
    "也不计算任何税额。过期或不适用于所选期间的条目不会按现行政策回答。"
)
QA_BOUNDARY_NOTE = (
    "确定性问答只从本政策库及已登记的纳税人档案读取事实并给出条目出处；"
    "期间、纳税人类型、税种或政策条目任一缺失/不唯一时明确拒答。"
    "模型不选择税率、不编造政策、不计算税额。"
)


class PolicyEntryCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    kind: PolicyKind
    code: StrictStr = Field(min_length=2, max_length=40)
    name: StrictStr = Field(min_length=2, max_length=100)
    rate_bp: int = Field(ge=0, le=100000)
    basis: StrictStr = Field(min_length=2, max_length=200)
    authority: StrictStr = Field(min_length=3, max_length=200)
    source_ref: StrictStr = Field(default="", max_length=100)
    taxpayer_type: TaxpayerType = "all"
    effective_from: StrictStr = Field(min_length=7, max_length=7)
    note: StrictStr = Field(default="", max_length=500)
    reason: StrictStr = Field(min_length=3, max_length=500)


class PolicyEntryRetire(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    effective_to: StrictStr = Field(min_length=7, max_length=7)
    reason: StrictStr = Field(min_length=3, max_length=500)


class PolicyQaRequest(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    question: StrictStr = Field(min_length=2, max_length=500)
    period: StrictStr | None = Field(default=None, min_length=7, max_length=7)
    taxpayer_type: Literal["small_scale", "general"] | None = None
