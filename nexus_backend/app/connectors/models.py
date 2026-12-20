"""Request models and display labels for the connector foundation (C1)."""

from typing import Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr, field_validator

from ..accounting.models import InputModel

CHANNELS = {
    "tax_invoice_list": "税务发票清单",
    "tplus_opening": "T+ 期初",
    "chuguan_contract": "出管合同",
    "chuguan_receivable": "出管应收",
    "chuguan_receipt": "出管实收",
    "chuguan_settlement": "出管结算",
    "chuguan_payment": "出管付款台账",
    "bank_statement": "银行流水",
    "bank_receipt": "银行回单",
    "weaver_oa_paid": "泛微 OA 已付款清单",
    "weaver_oa_approval": "泛微 OA 审批结果",
}
# Daily file handlers are independent of the contact who oversees a source.
DUTY_FOR_POSITION = {"B": "accounting_operator", "C": "tax_operator", "D": "funds_operator"}
CHANNEL_POSITIONS = {
    "tax_invoice_list": "C",
    "tplus_opening": "B",
    "chuguan_contract": "B",
    "chuguan_receivable": "B",
    "chuguan_receipt": "D",
    "chuguan_settlement": "B",
    "chuguan_payment": "D",
    "bank_statement": "D",
    "bank_receipt": "D",
    "weaver_oa_paid": "D",
    "weaver_oa_approval": "D",
}
Channel = Literal[
    "tax_invoice_list",
    "tplus_opening",
    "chuguan_contract",
    "chuguan_receivable",
    "chuguan_receipt",
    "chuguan_settlement",
    "chuguan_payment",
    "bank_statement",
    "bank_receipt",
    "weaver_oa_paid",
    "weaver_oa_approval",
]
SYNC_MODES = {"incremental": "日增量", "full": "月末全量"}

IMPORT_STATES = {
    "queued": "排队中",
    "completed": "已完成",
    "partial": "部分成功",
    "failed": "失败",
}
ROW_STATES = {"accepted": "已登记", "duplicate": "重复跳过", "rejected": "校验失败"}
ERROR_STATES = {"open": "待处理", "taken_over": "已接管", "resolved": "已解决"}
ERROR_RESOLUTION_CODES = {
    "corrected": "更正后登记",
    "duplicate": "重复数据",
    "ignored": "人工忽略",
}
AUDIT_ACTIONS = {
    "channel.updated": "更新通道配置",
    "template.created": "登记模板版本",
    "import.created": "创建导入任务",
    "import.completed": "导入任务处理完成",
    "import.dispatched": "调度执行导入任务",
    "error.takeover": "人工接管错误",
    "error.retry": "重试错误行",
    "error.resolve": "解决错误",
    "schedule.dispatched": "调度到期通道",
    "bank_writeoff.confirmed": "人工确认银行回单核销",
}


class ChannelUpdate(InputModel):
    enabled: StrictBool | None = None
    schedule_minutes: StrictInt | None = Field(default=None, ge=5, le=1440)
    clear_schedule: StrictBool = False
    expected_version: StrictInt | None = Field(default=None, ge=0)

    @field_validator("schedule_minutes")
    @classmethod
    def schedule_bounds(cls, value):
        if value is not None and not 5 <= value <= 1440:
            raise ValueError("调度间隔须为 5–1440 分钟")
        return value


class TemplateCreate(InputModel):
    company_id: StrictStr = Field(min_length=1, max_length=100)
    channel: Channel
    name: StrictStr = Field(min_length=1, max_length=80)
    mapping: dict[StrictStr, StrictStr] = Field(min_length=1, max_length=30)
    options: dict[StrictStr, StrictStr | StrictBool] = Field(default_factory=dict)
    note: StrictStr = Field(default="", max_length=500)


class ImportCreate(InputModel):
    date_from: StrictStr | None = Field(default=None, max_length=10)
    date_to: StrictStr | None = Field(default=None, max_length=10)
    company_id: StrictStr = Field(min_length=1, max_length=100)
    channel: Channel
    book_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)
    sync_mode: Literal["incremental", "full"] = "incremental"
    template_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)
    filename: StrictStr = Field(min_length=1, max_length=150)
    content: StrictStr = Field(min_length=1, max_length=2_097_152)
    idempotency_key: StrictStr | None = Field(default=None, min_length=8, max_length=120)
    auto_run: StrictBool = True
    preview_fingerprint: StrictStr | None = Field(default=None, pattern="^[0-9a-f]{64}$")

    @field_validator("content")
    @classmethod
    def content_bytes_bound(cls, value):
        if len(value.encode("utf-8")) > 10 * 1024 * 1024:
            raise ValueError("文件不能为空，单个文件最多10MB")
        return value


class ErrorTakeover(InputModel):
    expected_version: StrictInt = Field(ge=1)
    note: StrictStr = Field(default="", max_length=500)


class ErrorRetry(InputModel):
    expected_version: StrictInt = Field(ge=1)
    corrections: dict[StrictStr, StrictStr] = Field(default_factory=dict, max_length=40)
    note: StrictStr = Field(default="", max_length=500)


class ErrorResolve(InputModel):
    expected_version: StrictInt = Field(ge=1)
    resolution_code: Literal["ignored"] = "ignored"
    note: StrictStr = Field(min_length=2, max_length=500)


class BankWriteoffConfirm(InputModel):
    """Human confirmation of a matched receipt-statement pair against a formal voucher line.

    The connector never creates vouchers or posts entries itself; the caller must
    select an existing posted bank/cash formal voucher line. The actual write-off
    is performed by SubledgerService.match_bank_line with review permission.
    """

    voucher_line_id: StrictStr = Field(min_length=1, max_length=100)
    note: StrictStr = Field(default="", max_length=300)
