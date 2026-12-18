"""Request models and display labels for ledger authority and T+ export batches."""

from typing import Literal

from pydantic import Field, StrictStr

from ..accounting.models import InputModel

AUTHORITY_MODES = ("ours", "external")
AUTHORITY_LABELS = {"ours": "本系统账簿", "external": "外部 T+ 账簿"}
AUTHORITY_NOTES = {
    "ours": "本系统账簿为账务权威；外部 T+ 仅接收标准导出文件，不改变本系统复核与入账规则",
    "external": "外部 T+ 账簿为账务权威；本系统仍执行单据、复核与凭证留痕，外部回执仅作批次核对，不绕过复核",
}
AUTHORITY_ACTION_LABELS = {
    "switch_to_ours": "切换为本系统账簿",
    "switch_to_external": "切换为外部 T+ 账簿",
}

DATASETS = ("vouchers", "trial_balance")
DATASET_LABELS = {"vouchers": "凭证文件", "trial_balance": "余额表"}
FORMAT_VERSION = "tplus-standard-v1"
BATCH_STATUSES = ("exported", "receipt_diff", "receipt_matched")
BATCH_STATUS_LABELS = {
    "exported": "已导出待回执",
    "receipt_diff": "回执存在差异",
    "receipt_matched": "回执逐项匹配",
}
RECEIPT_RESULT_LABELS = {
    "matched": "一致",
    "amount_diff": "金额不一致",
    "missing": "回执缺失",
    "extra": "回执多出",
    "rejected": "T+ 回执失败",
}

AUTHORITY_SWITCH_NOTE = (
    "账务权威切换需管理者权限、显式确认与原因说明；切换只影响报表、交付与导出等展示与确认口径，"
    "不改变既有凭证、复核和入账规则，也不绕过独立复核。"
)
TPLUS_CONNECTIVITY_NOTE = (
    "T+ 仅按批次文件导入导出与回执核对，不承诺实时双向；导出成功不等于 T+ 已入账，"
    "差异进入异常池后不自动重推，需人工核对处理。"
)

AuthorityMode = Literal["ours", "external"]
Dataset = Literal["vouchers", "trial_balance"]
BatchStatus = Literal["exported", "receipt_diff", "receipt_matched"]


class AuthoritySwitchRequest(InputModel):
    company_id: StrictStr = Field(min_length=1, max_length=100)
    authority: AuthorityMode
    expected_version: int = Field(ge=0, le=1_000_000)
    reason: StrictStr = Field(min_length=2, max_length=500)
    confirmed: bool


class ExportBatchCreate(InputModel):
    preview_digest: StrictStr | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    book_id: StrictStr = Field(min_length=1, max_length=100)
    dataset: Dataset
    idempotency_key: StrictStr = Field(min_length=1, max_length=120)
    note: StrictStr = Field(default="", max_length=500)


class ExportBatchRebuild(InputModel):
    expected_version: int = Field(ge=1, le=1_000_000)
    reason: StrictStr = Field(min_length=2, max_length=500)


class ReceiptSubmit(InputModel):
    receipt_ref: StrictStr = Field(min_length=2, max_length=120)
    content: StrictStr = Field(min_length=10, max_length=2_000_000)
    note: StrictStr = Field(default="", max_length=500)
