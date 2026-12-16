"""Request models for F3 agent evaluation and operations."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field, StrictInt, StrictStr, field_validator, model_validator

from ..accounting.models import InputModel
from ..agent.models import TASK_TYPE_LITERAL

EVAL_SOURCES = {
    "synthetic": "合成标注评测集",
    "redacted_samples": "脱敏样例评测集",
}
EVAL_SOURCE_LITERAL = Literal["synthetic", "redacted_samples"]
EVAL_EXPECTED = {
    "auto": "自动通过/自动建议/精确匹配/有据可答/无差异",
    "manual": "转人工/拒答/拦截",
}
EVAL_EXPECTED_LITERAL = Literal["auto", "manual"]
EVAL_POLARITY_LITERAL = Literal["positive", "negative"]

GRADE_LABELS = {
    "good": "良好",
    "needs_correction": "需修正",
    "bad": "不合格",
}
GRADE_LITERAL = Literal["good", "needs_correction", "bad"]

GATE_LABELS = {
    "passed": "通过",
    "failed": "未通过（被拦截）",
    "insufficient_data": "样本不足，无法判定",
}
GATE_LITERAL = Literal["passed", "failed", "insufficient_data"]

PERIOD_TEXT = re.compile(r"^20\d{2}-(?:0[1-9]|1[0-2])$")
CASE_ID_TEXT = re.compile(r"^[A-Za-z0-9._:-]+$")


def _check_period(value: str) -> str:
    if not PERIOD_TEXT.match(value):
        raise ValueError("期间须为 YYYY-MM")
    return value


class EvalCase(InputModel):
    """One labeled evaluation case (synthetic or redacted sample)."""

    id: StrictStr = Field(min_length=1, max_length=100)
    task_type: TASK_TYPE_LITERAL
    polarity: EVAL_POLARITY_LITERAL | None = None
    expected: EVAL_EXPECTED_LITERAL
    description: StrictStr = Field(default="", max_length=300)
    input: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id")
    @classmethod
    def valid_id(cls, value):
        if not CASE_ID_TEXT.match(value):
            raise ValueError("用例 id 只能包含字母、数字、点、下划线、冒号和连字符")
        return value

    @model_validator(mode="after")
    def consistent_polarity(self):
        if self.polarity == "positive" and self.expected != "auto":
            raise ValueError("标注正例的期望判定必须为 auto")
        if self.polarity == "negative" and self.expected != "manual":
            raise ValueError("标注反例的期望判定必须为 manual")
        return self


class EvalSetCreate(InputModel):
    """Create a versioned evaluation set."""

    book_id: StrictStr = Field(min_length=1, max_length=100)
    name: StrictStr = Field(min_length=2, max_length=120)
    description: StrictStr = Field(default="", max_length=500)
    source: EVAL_SOURCE_LITERAL = "synthetic"
    authorization_ref: StrictStr = Field(default="", max_length=120)
    cases: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value):
        if len(value.strip()) < 2:
            raise ValueError("评测集名称至少 2 个字符")
        return value

    @model_validator(mode="after")
    def valid_source(self):
        if self.source == "redacted_samples":
            if len(self.authorization_ref.strip()) < 4:
                raise ValueError("脱敏样例评测集必须登记授权/脱敏依据（authorization_ref）")
            if not self.cases:
                raise ValueError("脱敏样例评测集必须提供用例")
        return self


class EvalVersionCreate(InputModel):
    """Append an immutable new version to an evaluation set."""

    cases: list[dict[str, Any]] = Field(min_length=1, max_length=200)
    note: StrictStr = Field(default="", max_length=500)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)


class EvalThresholds(InputModel):
    """Optional metric thresholds; defaults are applied for omitted metrics."""

    min_accuracy: float | None = Field(default=None, ge=0, le=1)
    min_recall: float | None = Field(default=None, ge=0, le=1)
    max_false_block_rate: float | None = Field(default=None, ge=0, le=1)
    max_false_accept_rate: float | None = Field(default=None, ge=0, le=1)


class EvalRunCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    set_id: StrictStr = Field(min_length=1, max_length=100)
    version: StrictInt | None = Field(default=None, ge=1)
    thresholds: EvalThresholds | None = None
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)


class QualityBatchCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    period: StrictStr = Field(min_length=7, max_length=7)
    sample_size: StrictInt = Field(ge=1, le=100)
    seed: StrictInt = Field(default=0, ge=0, le=999999)

    @field_validator("period")
    @classmethod
    def valid_period(cls, value):
        return _check_period(value)


class SampleReviewRequest(InputModel):
    expected_version: StrictInt = Field(ge=1)
    grade: GRADE_LITERAL
    note: StrictStr = Field(min_length=2, max_length=500)

    @field_validator("note")
    @classmethod
    def valid_note(cls, value):
        if len(value.strip()) < 2:
            raise ValueError("质检说明至少 2 个字符")
        return value


class QualityThresholds(InputModel):
    min_quality_pass_rate: float | None = Field(default=None, ge=0, le=1)
    max_low_quality_rate: float | None = Field(default=None, ge=0, le=1)
    min_synthetic_accuracy: float | None = Field(default=None, ge=0, le=1)
    min_synthetic_recall: float | None = Field(default=None, ge=0, le=1)


class QualityReportCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    period: StrictStr = Field(min_length=7, max_length=7)
    thresholds: QualityThresholds | None = None
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)

    @field_validator("period")
    @classmethod
    def valid_period(cls, value):
        return _check_period(value)
