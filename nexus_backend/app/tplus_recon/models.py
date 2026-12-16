"""Request models for D5 dual-run reconciliation tasks, runs and sign-offs."""

from typing import Literal

from pydantic import Field, StrictStr

from ..accounting.models import InputModel

Frequency = Literal["daily", "monthly"]
SourceType = Literal["tplus_report", "opening_migration"]
TaskStatus = Literal["pending", "balanced", "diff", "signed"]

BOUNDARY_NOTE = (
    "双轨对账只读：只读取我方账簿与 T+ 报表/冻结期初快照并逐分比对，不写凭证、不调整余额、"
    "不自动抹平差异，也不伪造 T+ 回执或签认；差异未归零或未独立签认前，账务权威不得停用 T+ 记账。"
)
SIGN_INDEPENDENCE_NOTE = (
    "签认须由具备账套复核权限的独立复核人完成，且不能与本次对账运行创建人为同一人；"
    "签认后若产生新的对账运行，须重新签认。"
)


class ReconTaskCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    frequency: Frequency
    scope_date: StrictStr | None = Field(default=None, max_length=10)
    source_type: SourceType = "tplus_report"
    note: StrictStr = Field(default="", max_length=500)


class ReconRunCreate(InputModel):
    idempotency_key: StrictStr = Field(min_length=1, max_length=120)
    expected_version: int = Field(ge=1, le=1_000_000)
    source_name: StrictStr = Field(default="", max_length=200)
    source_content: StrictStr | None = Field(default=None, max_length=4_000_000)
    note: StrictStr = Field(default="", max_length=500)


class ReconSignoffRequest(InputModel):
    expected_version: int = Field(ge=1, le=1_000_000)
    note: StrictStr = Field(min_length=2, max_length=500)
    confirmed: bool
