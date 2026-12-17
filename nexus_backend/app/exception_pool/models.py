"""Request models and display labels for the exception pool."""

from datetime import date, datetime, timedelta, timezone
from typing import Literal

from pydantic import Field, StrictStr, field_validator

from ..accounting.models import InputModel

POOL_STATUSES = {
    "open": "待处理",
    "acknowledged": "已认领",
    "in_progress": "处理中",
    "resolved": "已解决",
}
OPEN_STATUSES = ("open", "acknowledged", "in_progress")

POOL_SOURCE_TYPES = {
    "document": "单据异常",
    "document_voucher": "凭证申请撤回",
    "case": "异常工单",
    "intelligence": "智能发现",
    "manual": "人工登记",
    "automation": "自动化转人工",
    "tplus_export": "T+ 导出差异",
}

POOL_CATEGORIES = {
    "incomplete": "资料不完整",
    "amount_mismatch": "金额或科目不一致",
    "source_missing": "原始来源缺失",
    "approval_missing": "审批或附件缺失",
    "other": "其他",
    "case_overdue": "异常工单超期",
    "intelligence": "智能核查发现",
}

POOL_SEVERITIES = {"warning": "警告", "blocking": "阻断"}
POOL_PRIORITIES = {"normal": "普通", "high": "高", "urgent": "紧急"}
RESOLUTION_CODES = {
    "fixed": "已修复",
    "false_positive": "误报",
    "duplicate": "重复",
    "accepted": "已接受",
}
POOL_ACTIONS = {
    "collected": "汇聚入池",
    "merged": "合并来源",
    "assigned": "分派",
    "claimed": "认领",
    "started": "开始处理",
    "commented": "备注",
    "resolved": "解决",
    "reopened": "重新打开",
}

PoolStatus = Literal["open", "acknowledged", "in_progress", "resolved"]
PoolSourceType = Literal[
    "document",
    "document_voucher",
    "case",
    "intelligence",
    "manual",
    "automation",
    "tplus_export",
]
PoolCategory = Literal[
    "incomplete",
    "amount_mismatch",
    "source_missing",
    "approval_missing",
    "other",
    "case_overdue",
    "intelligence",
]
PoolSeverity = Literal["warning", "blocking"]
PoolPriority = Literal["normal", "high", "urgent"]
ResolutionCode = Literal["fixed", "false_positive", "duplicate", "accepted"]

SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")


def normalize_due_at(value: str | None) -> str | None:
    """Normalize a due date/datetime to an ISO-8601 UTC timestamp string.

    A bare date means end of that day in Asia/Shanghai; a naive datetime is
    interpreted as Asia/Shanghai wall time. Aware datetimes are converted to
    UTC. Output always carries microseconds and a ``+00:00`` offset so
    consistent timestamps remain easy to compare and display.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            parsed = datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=SHANGHAI)
        else:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=SHANGHAI)
    except ValueError as error:
        raise ValueError("到期时间须为 ISO 日期或时间") from error
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class PoolManualCreate(InputModel):
    company_id: StrictStr = Field(min_length=1, max_length=100)
    book_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)
    title: StrictStr = Field(min_length=2, max_length=200)
    category: Literal[
        "incomplete", "amount_mismatch", "source_missing", "approval_missing", "other"
    ]
    severity: PoolSeverity = "warning"
    priority: PoolPriority = "normal"
    assignee_id: StrictStr | None = Field(default=None, min_length=1, max_length=80)
    due_at: StrictStr | None = Field(default=None, max_length=40)
    source_ref: StrictStr = Field(default="", max_length=500)
    detail: StrictStr = Field(default="", max_length=1000)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)

    @field_validator("due_at")
    @classmethod
    def validate_due_at(cls, value):
        normalize_due_at(value)
        return value


class PoolAssign(InputModel):
    expected_version: int = Field(ge=1)
    assignee_id: StrictStr = Field(min_length=1, max_length=80)
    priority: PoolPriority | None = None
    due_at: StrictStr | None = Field(default=None, max_length=40)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("due_at")
    @classmethod
    def validate_due_at(cls, value):
        normalize_due_at(value)
        return value


class PoolClaim(InputModel):
    expected_version: int = Field(ge=1)
    note: StrictStr = Field(default="", max_length=1000)


class PoolStart(InputModel):
    expected_version: int = Field(ge=1)
    note: StrictStr = Field(default="", max_length=1000)


class PoolComment(InputModel):
    expected_version: int = Field(ge=1)
    note: StrictStr = Field(min_length=1, max_length=1000)


class PoolResolve(InputModel):
    expected_version: int = Field(ge=1)
    resolution_code: Literal["fixed", "false_positive", "duplicate", "accepted"]
    resolution_note: StrictStr = Field(min_length=2, max_length=1000)
    note: StrictStr = Field(default="", max_length=1000)


class PoolReopen(InputModel):
    expected_version: int = Field(ge=1)
    note: StrictStr = Field(min_length=2, max_length=1000)


class PoolMerge(InputModel):
    """Merge a duplicate exception item into the surviving target item."""

    expected_version: int = Field(ge=1)
    duplicate_item_id: StrictStr = Field(min_length=1, max_length=100)
    duplicate_version: int = Field(ge=1)
    note: StrictStr = Field(min_length=2, max_length=1000)
