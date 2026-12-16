"""Static H1 catalog: enums, labels and boundary texts only.

No statutory individual-income-tax bracket, basic deduction, social-insurance
rate, base floor or base ceiling is defined here. Every number a payroll run
uses comes from a versioned policy record that was registered and confirmed by
people for the book, and from versioned wage-item rules of that book.
"""

from __future__ import annotations

BOUNDARY = (
    "工资/社保计算只使用本公司账套内已由独立复核人确认的政策版本与工资项目规则，"
    "按整数分确定性计算；系统不内置任何法定税率、起征点、社保费率或缴费基数上下限，"
    "也不判断政策适用性。员工档案仅接受合成数据（data_basis=synthetic）。"
    "系统不连接银行、不代发工资、不替代个人所得税申报，也不自动审批或过账凭证；"
    "发放登记只是人工登记的事实，凭证必须经既有手工凭证独立复核与过账流程。"
)

VOUCHER_BOUNDARY = (
    "生成的是待独立复核的手工凭证申请，不审批、不过账；复核人批准并由有权人员过账前，"
    "凭证不会进入账簿。发放凭证必须先登记发放事实；本系统不发起银行付款。"
)

RUN_BOUNDARY = (
    "工资批次由当前账套政策版本与工资项目规则确定性计算，金额逐分核对；"
    "批次一旦生成不可修改，复核须由制单人以外的复核人显式确认。"
)

REFUSAL = {
    "no_policy": "当前期间没有已确认的工资政策版本，请先登记政策版本并由独立复核人确认",
    "no_item": "所涉及员工没有匹配的工资项目规则时不会自动套用缺省值，请先登记工资项目规则",
    "no_bracket": "缺少覆盖该应纳税所得额的个人所得税税率档，请先登记覆盖该金额的政策版本",
    "no_basis": "缺少政策依据、来源或授权机关信息的政策版本不会被接受",
}

ITEM_CATEGORIES = [
    {"code": "earning", "label": "收入项"},
    {"code": "deduction", "label": "扣减项"},
]
CALC_KINDS = [
    {"code": "fixed", "label": "每期固定金额（分）"},
    {"code": "per_unit", "label": "按单位数量计算（单价分 × 数量）"},
    {"code": "percent", "label": "按基本工资百分比（基点）"},
]
SIDES = [
    {"code": "employee", "label": "个人部分"},
    {"code": "employer", "label": "单位部分"},
]
VOUCHER_KINDS = [
    {"code": "accrual", "label": "工资计提凭证"},
    {"code": "payment", "label": "工资发放凭证"},
]
POLICY_STATUS_LABELS = {"draft": "待独立确认", "active": "现行生效", "superseded": "已被新版本替代"}
RUN_STATUS_LABELS = {"draft": "待复核", "reviewed": "已复核"}
VOUCHER_ACCOUNT_KEYS = [
    {"code": "expense", "label": "工资费用科目（借方，应发工资+单位社保）"},
    {"code": "payable_salary", "label": "应付职工薪酬—工资科目（贷方计提/借方发放）"},
    {"code": "payable_social", "label": "应付职工薪酬—单位社保科目（贷方计提）"},
    {"code": "payable_iit", "label": "应交个人所得税科目（贷方发放）"},
    {"code": "receivable_social", "label": "其他应付款—个人社保科目（贷方发放）"},
    {"code": "other_deductions", "label": "其他应付款—代扣扣减项科目（贷方发放）"},
    {"code": "bank", "label": "银行存款科目（贷方发放）"},
]


def catalog() -> dict:
    return {
        "boundary": BOUNDARY,
        "run_boundary": RUN_BOUNDARY,
        "voucher_boundary": VOUCHER_BOUNDARY,
        "refusal": REFUSAL,
        "item_categories": ITEM_CATEGORIES,
        "calc_kinds": CALC_KINDS,
        "sides": SIDES,
        "voucher_kinds": VOUCHER_KINDS,
        "policy_status_labels": POLICY_STATUS_LABELS,
        "run_status_labels": RUN_STATUS_LABELS,
        "voucher_account_keys": VOUCHER_ACCOUNT_KEYS,
        "synthetic_only": True,
        "auto_post": False,
        "auto_pay": False,
        "statutory_rates_hardcoded": False,
        "tax_filing_connected": False,
    }
