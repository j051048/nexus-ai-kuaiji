"""Request models and template definitions for D2 T+ opening migration."""

from typing import Literal

from pydantic import Field, StrictStr

from ..accounting.models import InputModel

CATEGORIES = ("accounts", "balances", "open_items", "assets", "contracts_leases")
CATEGORY_LABELS = {
    "accounts": "科目表",
    "balances": "期初余额",
    "open_items": "往来余额",
    "assets": "固定资产",
    "contracts_leases": "合同与租赁",
}
REQUIRED_CATEGORIES = ("accounts", "balances")
BATCH_STATUSES = ("collecting", "ready", "blocked", "frozen")
BATCH_STATUS_LABELS = {
    "collecting": "资料收集中",
    "ready": "最新版本核验通过",
    "blocked": "最新版本存在阻断差异",
    "frozen": "已冻结并出具回执",
}
VERSION_RESULTS = ("ready", "blocked")
VERSION_RESULT_LABELS = {"ready": "核验通过", "blocked": "存在阻断差异"}
SEVERITY_LABELS = {"blocking": "阻断", "warning": "提醒"}

TEMPLATES = {
    "accounts": {
        "label": "科目表",
        "required": True,
        "headers": [
            "科目编码",
            "科目名称",
            "科目类别",
            "余额方向",
            "上级科目编码",
            "是否末级",
            "辅助核算",
        ],
        "required_headers": ["科目编码", "科目名称", "科目类别", "余额方向"],
        "fields": {
            "科目编码": "数字编码，可含最多 3 级小数点（如 1122.01.01）",
            "科目名称": "1–80 字",
            "科目类别": "资产/负债/权益/成本/损益/共同",
            "余额方向": "借 或 贷",
            "上级科目编码": "可选，须在科目表中定义",
            "是否末级": "是 或 否，默认 是",
            "辅助核算": "可选，最多 60 字",
        },
        "example": {
            "科目编码": "1002",
            "科目名称": "银行存款",
            "科目类别": "资产",
            "余额方向": "借",
            "上级科目编码": "",
            "是否末级": "是",
            "辅助核算": "",
        },
    },
    "balances": {
        "label": "期初余额",
        "required": True,
        "headers": [
            "科目编码",
            "会计期间",
            "余额方向",
            "期初余额",
            "期初数量",
            "辅助核算类型",
            "辅助核算编码",
            "来源编号",
        ],
        "required_headers": ["科目编码", "会计期间", "余额方向", "期初余额"],
        "fields": {
            "科目编码": "须在科目表中定义",
            "会计期间": "须等于迁移截止期间 YYYY-MM",
            "余额方向": "借 或 贷",
            "期初余额": "精确十进制金额（元，最多两位小数，不允许负数）",
            "期初数量": "可选，最多 40 字",
            "辅助核算类型": "可选，与辅助核算编码成对填写",
            "辅助核算编码": "可选，与辅助核算类型成对填写",
            "来源编号": "可选，外部唯一键；缺省按科目+辅助核算组合生成",
        },
        "example": {
            "科目编码": "1002",
            "会计期间": "2026-10",
            "余额方向": "借",
            "期初余额": "520.00",
            "期初数量": "",
            "辅助核算类型": "",
            "辅助核算编码": "",
            "来源编号": "BAL-1002",
        },
    },
    "open_items": {
        "label": "往来余额",
        "required": False,
        "headers": [
            "往来类型",
            "单位名称",
            "科目编码",
            "会计期间",
            "方向",
            "金额",
            "到期日",
            "单据号",
            "来源编号",
        ],
        "required_headers": ["往来类型", "单位名称", "科目编码", "会计期间", "方向", "金额"],
        "fields": {
            "往来类型": "应收/应付/预收/预付",
            "单位名称": "1–120 字",
            "科目编码": "须在科目表中定义",
            "会计期间": "须等于迁移截止期间 YYYY-MM",
            "方向": "借 或 贷",
            "金额": "精确十进制金额（元，不允许负数）",
            "到期日": "可选，YYYY-MM-DD",
            "单据号": "可选，最多 60 字",
            "来源编号": "可选，外部唯一键",
        },
        "example": {
            "往来类型": "应收",
            "单位名称": "合成客户",
            "科目编码": "1122",
            "会计期间": "2026-10",
            "方向": "借",
            "金额": "160.00",
            "到期日": "2026-12-31",
            "单据号": "AR-001",
            "来源编号": "AR-001",
        },
    },
    "assets": {
        "label": "固定资产",
        "required": False,
        "headers": [
            "资产编号",
            "资产名称",
            "资产类别",
            "原值",
            "累计折旧",
            "累计减值",
            "净值",
            "入账日期",
            "使用部门",
            "折旧方法",
            "使用年限",
            "残值率",
            "来源编号",
        ],
        "required_headers": [
            "资产编号",
            "资产名称",
            "资产类别",
            "原值",
            "累计折旧",
            "净值",
            "入账日期",
        ],
        "fields": {
            "资产编号": "1–60 字",
            "资产名称": "1–120 字",
            "资产类别": "可选，最多 60 字",
            "原值": "精确十进制金额（元，不允许负数）",
            "累计折旧": "精确十进制金额（元，不允许负数）",
            "累计减值": "可选，默认 0.00",
            "净值": "须等于 原值 - 累计折旧 - 累计减值",
            "入账日期": "YYYY-MM-DD",
            "使用部门": "可选，最多 80 字",
            "折旧方法": "可选，最多 60 字",
            "使用年限": "可选，正整数",
            "残值率": "可选，0–100，可带 %",
            "来源编号": "可选，外部唯一键",
        },
        "example": {
            "资产编号": "FA-001",
            "资产名称": "合成设备",
            "资产类别": "运输设备",
            "原值": "300.00",
            "累计折旧": "100.00",
            "累计减值": "0.00",
            "净值": "200.00",
            "入账日期": "2026-10-01",
            "使用部门": "运营部",
            "折旧方法": "平均年限法",
            "使用年限": "3",
            "残值率": "0%",
            "来源编号": "FA-001",
        },
    },
    "contracts_leases": {
        "label": "合同与租赁",
        "required": False,
        "headers": [
            "合同编号",
            "合同类型",
            "对方名称",
            "开始日期",
            "结束日期",
            "合同金额",
            "每期金额",
            "期数",
            "已执行期数",
            "租赁负债",
            "使用权资产",
            "来源编号",
        ],
        "required_headers": [
            "合同编号",
            "合同类型",
            "对方名称",
            "开始日期",
            "结束日期",
            "合同金额",
            "每期金额",
            "期数",
            "已执行期数",
        ],
        "fields": {
            "合同编号": "1–80 字",
            "合同类型": "合同 或 租赁",
            "对方名称": "1–120 字",
            "开始日期": "YYYY-MM-DD，且不晚于结束日期",
            "结束日期": "YYYY-MM-DD",
            "合同金额": "精确十进制金额（元，不允许负数）",
            "每期金额": "精确十进制金额（元，不允许负数）",
            "期数": "正整数，1–1200",
            "已执行期数": "0 至 期数",
            "租赁负债": "租赁类型建议填写；精确十进制金额",
            "使用权资产": "租赁类型建议填写；精确十进制金额",
            "来源编号": "可选，外部唯一键",
        },
        "example": {
            "合同编号": "LEASE-001",
            "合同类型": "租赁",
            "对方名称": "合成出租方",
            "开始日期": "2026-10-01",
            "结束日期": "2026-12-31",
            "合同金额": "300.00",
            "每期金额": "100.00",
            "期数": "3",
            "已执行期数": "1",
            "租赁负债": "200.00",
            "使用权资产": "300.00",
            "来源编号": "LEASE-001",
        },
    },
}

Category = Literal["accounts", "balances", "open_items", "assets", "contracts_leases"]


class BatchCreate(InputModel):
    book_id: StrictStr = Field(min_length=1, max_length=100)
    cutover_period: StrictStr = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    source_system_key: StrictStr = Field(min_length=1, max_length=100)
    external_book_id: StrictStr = Field(min_length=1, max_length=100)
    create_key: StrictStr = Field(min_length=8, max_length=120)
    reason: StrictStr = Field(min_length=2, max_length=500)


class BuildRequest(InputModel):
    expected_version: int = Field(ge=1, le=1_000_000)
    reason: StrictStr = Field(min_length=2, max_length=500)
    build_key: StrictStr = Field(min_length=8, max_length=120)


class FreezeRequest(InputModel):
    expected_version: int = Field(ge=1, le=1_000_000)
    reason: StrictStr = Field(min_length=2, max_length=1000)
    note: StrictStr = Field(default="", max_length=500)
    confirmed: bool
