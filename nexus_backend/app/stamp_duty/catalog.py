"""Static reference data for the E6 stamp duty closed loop.

No statutory rate or tax item table lives here. A contract type is mapped to a
versioned stamp duty policy entry from the company's tax policy library; the
existing deterministic engine computes every cent. This file only names the
boundary, the human-registered record kinds and the deterministic difference
codes a reconciliation may emit.
"""

BOUNDARY = (
    "印花税闭环仅用于内部合同台账、计提底稿、申报/缴款回执登记与差异核对：本系统不连接电子税局、"
    "不代申报、不代缴款、不生成或伪造回执，申报与缴款回执只能由人工登记并核对；"
    "合同类型到印花税税目的映射只引用本公司政策库中经人工确认的印花税政策条目及其版本，"
    "模型不决定税目或税率、不计算税额；计提金额仅由现有确定性印花税引擎按合同金额（分）"
    "与政策税率（万分比）逐分计算；底稿复核需独立复核人，计提凭证沿用既有手工凭证复核与"
    "过账链路，不自动审批、不自动过账；合同仅作废不删除，底稿、回执、比对与凭证关联只追加、"
    "不覆盖，新版本不改变历史记录。"
)

RECORD_TYPES = [
    {
        "code": "filing",
        "label": "申报回执",
        "description": "人工登记的电子税局申报回执：外部编号、申报日期、申报金额；系统不代申报、不校验真伪。",
    },
    {
        "code": "payment",
        "label": "缴款回执",
        "description": "人工登记的缴款回执或完税凭证：外部编号、缴款日期、缴款金额；系统不代缴、不校验真伪。",
    },
]

#: Deterministic difference codes. ``blocking`` differences mean the closing
#: evidence is not yet consistent; a non-blocking difference is a warning that
#: the contract ledger changed after the run snapshot and a new version is due.
DIFFERENCE_CODES = [
    {
        "code": "filing_missing",
        "label": "未登记申报回执",
        "blocking": True,
        "description": "已复核底稿有应纳税额，但尚未登记任何申报回执。",
    },
    {
        "code": "filing_amount_diff",
        "label": "申报金额与底稿不一致",
        "blocking": True,
        "description": "已登记申报回执金额合计与已复核底稿计提金额不一致（逐分比较）。",
    },
    {
        "code": "payment_missing",
        "label": "未登记缴款回执",
        "blocking": True,
        "description": "已复核底稿有应纳税额，但尚未登记任何缴款回执。",
    },
    {
        "code": "payment_amount_diff",
        "label": "缴款金额与底稿不一致",
        "blocking": True,
        "description": "已登记缴款回执金额合计与已复核底稿计提金额不一致（逐分比较）。",
    },
    {
        "code": "run_total_mismatch",
        "label": "底稿合计复算不一致",
        "blocking": True,
        "description": "底稿明细行金额合计与底稿合计字段不一致，底稿内容可能被改动，需重新生成并复核。",
    },
    {
        "code": "contract_ledger_changed",
        "label": "合同台账在底稿后发生变动",
        "blocking": False,
        "description": "底稿生成后，同期间有效合同集合或合同内容发生变化，请重新生成新版本底稿。",
    },
]


def catalog():
    return {
        "boundary": BOUNDARY,
        "record_types": RECORD_TYPES,
        "difference_codes": DIFFERENCE_CODES,
        "flows": [
            "合同台账（按账套月份登记，仅作废不删除）",
            "税目映射（合同类型 → 政策库印花税条目版本，带生效期）",
            "计提底稿（确定性引擎逐分计算，版本只增，独立复核）",
            "申报/缴款回执（人工登记，只追加，不覆盖已申报记录）",
            "差异比对（底稿 × 回执 × 当前合同台账，可复算）",
            "计提凭证（生成既有手工凭证待复核申请，独立复核后由人工过账）",
        ],
    }
