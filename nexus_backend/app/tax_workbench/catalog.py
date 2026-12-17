"""Static reference catalog for the E1 tax workbench.

These are *templates suggestions* only: nothing here is a legal tax rate and
no amount is calculated.  Accountants create versioned templates, effective
ranges and reasons in the company's own books; the catalog merely explains the
supported line sources and offers a starting layout that must be reviewed and
saved explicitly.  The layout follows the common structure of VAT and surtax
returns but is not a substitute for the tax authority's current form.
"""

from __future__ import annotations

from collections import OrderedDict

# Line sources are frozen workpaper totals in cents.  The mapping from source to
# label is descriptive only; the template stores the accountant's own labels.
LINE_SOURCES = OrderedDict(
    [
        ("output_net", "销项不含税销售额（底稿合计）"),
        ("output_tax", "销项税额（底稿合计）"),
        ("input_net", "进项不含税金额（底稿合计，小规模不抵扣仅列示）"),
        ("input_tax", "进项票面税额（底稿合计，小规模仅列示）"),
        ("tax", "本期增值税测算额（底稿 tax）"),
        ("surtax", "附加税测算额（底稿 surtax）"),
    ]
)

RECEIPT_TYPES = OrderedDict([("filing", "申报回执"), ("payment", "缴款回执")])

RECEIPT_CSV_COLUMNS = [
    "return_id",
    "receipt_type",
    "external_ref",
    "occurred_at",
    "amount",
    "note",
]

CATALOG_TEMPLATES: dict[str, dict] = {
    "vat": {
        "suggested_key": "vat-main",
        "tax_kind": "vat",
        "name": "增值税月度申报表模板（参考结构）",
        "lines": [
            {
                "code": "1",
                "label": "应征增值税不含税销售额（销项）",
                "source": "output_net",
                "sign": 1,
            },
            {"code": "2", "label": "销项税额", "source": "output_tax", "sign": 1},
            {
                "code": "3",
                "label": "进项不含税金额（小规模仅列示）",
                "source": "input_net",
                "sign": 1,
            },
            {
                "code": "4",
                "label": "进项票面税额（小规模仅列示）",
                "source": "input_tax",
                "sign": 1,
            },
            {"code": "5", "label": "本期应纳税额", "source": "tax", "sign": 1},
        ],
        "total_line_code": "5",
        "citation": (
            "参考常见增值税纳税申报表主表项目结构整理，仅供会计建模板参考；"
            "正式报送表样与行次以主管税务机关当期要求为准，系统不代申报。"
        ),
    },
    "surtax": {
        "suggested_key": "surtax-main",
        "tax_kind": "surtax",
        "name": "附加税费申报表模板（参考结构）",
        "lines": [
            {"code": "1", "label": "增值税税额（计税依据）", "source": "tax", "sign": 1},
            {"code": "2", "label": "本期应纳附加税费", "source": "surtax", "sign": 1},
        ],
        "total_line_code": "2",
        "citation": (
            "参考常见附加税费申报表项目结构整理，仅供会计建模板参考；"
            "具体表样与税率以经确认的政策库条目和主管税务机关要求为准，系统不代申报。"
        ),
    },
}

VARIANCE_CODES = [
    {"code": "workpaper_changed", "label": "底稿版本或复核状态已变化"},
    {"code": "workpaper_snapshot_invalid", "label": "底稿快照校验失败"},
    {"code": "workpaper_stale", "label": "底稿来源已变化（发票/科目/正式账）"},
    {"code": "workpaper_missing", "label": "当前无可用底稿"},
    {"code": "basis_changed", "label": "当前生效口径与申报表绑定口径不一致"},
    {"code": "basis_missing", "label": "当前无生效口径"},
    {"code": "template_changed", "label": "当前生效模板与申报表绑定模板不一致"},
    {"code": "template_not_effective", "label": "申报期间无生效模板"},
    {"code": "policy_changed", "label": "口径引用的政策条目已变化"},
    {"code": "line_amount_diff", "label": "模板行金额与按当前底稿复算金额不一致"},
    {"code": "line_missing_in_return", "label": "申报表缺少模板行"},
    {"code": "line_missing_in_current", "label": "申报表存在模板外行"},
    {"code": "total_amount_diff", "label": "合计行与复算合计不一致"},
    {"code": "filing_receipt_missing", "label": "尚未登记申报回执"},
    {"code": "payment_receipt_missing", "label": "有应纳税额但尚未登记缴款回执"},
    {"code": "payment_amount_diff", "label": "缴款回执金额合计与申报表应纳税额不一致"},
    {"code": "receipt_before_confirmation", "label": "回执日期早于申报表确认日期"},
]

BOUNDARY = {
    "no_etax_connection": "系统不连接电子税局、不自动申报、不代扣缴款、不生成或伪造回执。",
    "receipts_manual": "申报回执与缴款回执只能由人工录入或导入 CSV，来源标记为 manual/import。",
    "no_model_math": "模板行金额由已复核底稿的确定性汇总按符号映射，模型不参与税额或金额计算。",
    "no_auto_filing": "申报表确认仅表示本地复核确认，不代表已向税务机关报送；filing_status 恒为 not_filed。",
    "versions_frozen": "模板、口径、申报表与差异复算均按版本冻结；新版本不得与旧版本生效月份重叠。",
}


def catalog() -> dict:
    return {
        "line_sources": [{"key": key, "label": label} for key, label in LINE_SOURCES.items()],
        "receipt_types": [{"key": key, "label": label} for key, label in RECEIPT_TYPES.items()],
        "receipt_csv_columns": list(RECEIPT_CSV_COLUMNS),
        "templates": [
            {
                "tax_kind": key,
                "suggested_key": item["suggested_key"],
                "name": item["name"],
                "lines": item["lines"],
                "total_line_code": item["total_line_code"],
                "citation": item["citation"],
            }
            for key, item in CATALOG_TEMPLATES.items()
        ],
        "variance_codes": list(VARIANCE_CODES),
        "boundary": dict(BOUNDARY),
    }
