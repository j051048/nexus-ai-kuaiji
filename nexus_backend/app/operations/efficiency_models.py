"""Explicit human work sessions; elapsed browser-open time is never work time."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, Field, model_validator


class SessionStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)
    event_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)
    activity: Literal["review", "correction", "supplement", "month_close", "business_entry"] = (
        "review"
    )
    idempotency_key: StrictStr = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def scope(self):
        if bool(self.book_id) == bool(self.event_id):
            raise ValueError("请选择一个账套或本人的业务事项")
        if self.event_id and self.activity != "business_entry":
            raise ValueError("员工事项计时仅用于本人业务录入")
        if self.book_id and self.activity == "business_entry":
            raise ValueError("业务录入计时需要本人事项")
        return self


class SessionCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["heartbeat", "pause", "resume", "complete"]
    expected_version: StrictInt = Field(ge=1)
    idempotency_key: StrictStr = Field(min_length=1, max_length=100)


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    book_id: StrictStr = Field(min_length=1, max_length=100)
    stream: StrictStr = Field(pattern=r"^[a-f0-9]{32}$")
    sequence: StrictInt = Field(default=0, ge=0, le=1_000_000)
    source: Literal[
        "bank",
        "invoice",
        "business",
        "oa",
        "workbook",
        "assets",
        "tax",
        "tplus",
        "voucher",
        "exception",
        "close",
    ]
    activity: Literal["prepare", "review", "supplement", "month_close"]
    complexity: Literal["standard", "exception"]
    touches: StrictInt = Field(default=0, ge=0, le=1000)
    active_ms: StrictInt = Field(default=0, ge=0, le=30_000)
    wait_ms: StrictInt = Field(default=0, ge=0, le=30_000)
    offline_minutes: StrictInt = Field(default=0, ge=0, le=480)
    basis: StrictStr = Field(default="", max_length=200)

    @model_validator(mode="after")
    def separate_measurements(self):
        if self.offline_minutes:
            if (
                len(self.basis) < 2
                or self.sequence
                or self.touches
                or self.active_ms
                or self.wait_ms
            ):
                raise ValueError("线下补记需单独填写依据")
        elif (
            self.basis
            or self.active_ms + self.wait_ms > 30_000
            or (self.sequence == 0 and (self.active_ms or self.wait_ms or not self.touches))
        ):
            raise ValueError("活跃操作与等待区间不正确")
        return self
