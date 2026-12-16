"""G1 行业模板包契约。

模板包是版本化的声明式配置：科目与辅助、单据蓝图、计提字典、税种政策引用、
岗位蓝图、期初迁移行与对账规则声明。它不携带可执行 SQL、公式或脚本，
也不自带真实客户数据；每个用到的账套仍按正式期初、岗位和复核流程落地。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictStr, field_validator, model_validator

from ..accounting.invariants import money_to_cents, signed_money_to_cents
from ..accounting.models import InputModel
from ..documents.accrual_ledger import CATEGORIES as ACCRUAL_CATEGORIES
from ..documents.accrual_ledger import METHODS as ACCRUAL_METHODS
from ..documents.models import DocumentType
from ..opening.models import AccountCategory, AuxiliaryDimension, StandardKind, TaxpayerKind

TEMPLATE_KEY_PATTERN = r"^[a-z][a-z0-9_]{2,49}$"
INDUSTRY_KEY_PATTERN = r"^[a-z][a-z0-9_]{2,49}$"
ACCOUNT_CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,29}$"
BLUEPRINT_CODE_PATTERN = r"^[a-z][a-z0-9_]{1,39}$"
FORBIDDEN_KEYS = frozenset({"sql", "formula", "script", "command", "eval", "exec"})
TAX_KINDS = (
    "surtax",
    "culture_fee",
    "agriculture_deduction",
    "cit_prepayment",
    "stamp_duty",
    "vat_output",
)
TAXPAYER_TYPES = ("all", "small_scale", "general")
RECON_ENGINES = (
    "bank_statement",
    "bank_receipt",
    "chuguan_contract",
    "chuguan_receivable",
    "chuguan_receipt",
    "weaver_oa_approval",
    "weaver_oa_paid",
)
ROLE_SYSTEMS = ("document_voucher", "payment", "duty")
ROLE_NAMES = {
    "document_voucher": ("voucher_maker", "voucher_reviewer"),
    "payment": ("cashier", "treasury_approver"),
    "duty": (
        "accounting_operator",
        "funds_operator",
        "tax_operator",
        "review_supervisor",
        "independent_reviewer",
        "archive_manager",
    ),
}

MoneyText = StrictStr


def _positive_money(value: str) -> str:
    if money_to_cents(value) <= 0:
        raise ValueError("金额必须大于 0")
    return value.strip()


def _non_negative_money(value: str) -> str:
    money_to_cents(value)
    return value.strip()


def _signed_money(value: str) -> str:
    signed_money_to_cents(value)
    return value.strip()


class TemplatePolicy(InputModel):
    """账套政策：行业模板只声明政策口径，批准仍由第二人完成。"""

    standard_kind: StandardKind = "small_enterprise"
    taxpayer_kind: TaxpayerKind = "small_scale"
    formal_book_system: Literal["local", "external", "unassessed"] = "local"
    formal_book_system_name: StrictStr = Field(default="", max_length=120)
    fiscal_year_start_month: int = Field(default=1, strict=True, ge=1, le=12)

    @model_validator(mode="after")
    def valid_formal_book(self):
        name = self.formal_book_system_name.strip()
        if self.formal_book_system == "external" and len(name) < 2:
            raise ValueError("外部正式账必须写明系统名称")
        if self.formal_book_system != "external" and name:
            raise ValueError("仅外部正式账可以填写系统名称")
        self.formal_book_system_name = name
        return self


class TemplateAccount(InputModel):
    code: StrictStr = Field(pattern=ACCOUNT_CODE_PATTERN)
    name: StrictStr = Field(min_length=1, max_length=120)
    category: AccountCategory = "other"
    normal_balance: Literal["debit", "credit"] = "debit"
    auxiliary_requirements: list[AuxiliaryDimension] = Field(default_factory=list, max_length=4)


class TemplateDocument(InputModel):
    """单据蓝图：字段只是生成凭证的科目与示例金额，不自动过账。"""

    code: StrictStr = Field(pattern=BLUEPRINT_CODE_PATTERN)
    name: StrictStr = Field(min_length=1, max_length=80)
    document_type: DocumentType = "income_confirmation"
    counterparty: StrictStr = Field(default="", max_length=120)
    summary: StrictStr = Field(min_length=1, max_length=120)
    debit_account_code: StrictStr = Field(pattern=ACCOUNT_CODE_PATTERN)
    credit_account_code: StrictStr = Field(pattern=ACCOUNT_CODE_PATTERN)
    sample_amount: MoneyText
    day: int = Field(default=15, strict=True, ge=1, le=28)

    @field_validator("sample_amount")
    @classmethod
    def amount_ok(cls, value):
        return _positive_money(value)


class TemplateAccrual(InputModel):
    """计提字典蓝图：期数从账套期间起按月展开，尾差由现有服务处理。"""

    code: StrictStr = Field(pattern=BLUEPRINT_CODE_PATTERN)
    name: StrictStr = Field(min_length=1, max_length=120)
    category: str
    method: str = "straight_line"
    total_amount: MoneyText
    period_count: int = Field(strict=True, ge=1, le=120)
    debit_account_code: StrictStr = Field(pattern=ACCOUNT_CODE_PATTERN)
    credit_account_code: StrictStr = Field(pattern=ACCOUNT_CODE_PATTERN)
    description: StrictStr = Field(default="", max_length=1000)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("category")
    @classmethod
    def category_ok(cls, value):
        if value not in ACCRUAL_CATEGORIES:
            raise ValueError("计提类别无效")
        return value

    @field_validator("method")
    @classmethod
    def method_ok(cls, value):
        if value not in ACCRUAL_METHODS:
            raise ValueError("计提方法无效")
        return value

    @field_validator("total_amount")
    @classmethod
    def amount_ok(cls, value):
        return _positive_money(value)

    @model_validator(mode="after")
    def amount_covers_periods(self):
        if money_to_cents(self.total_amount) < self.period_count:
            raise ValueError("计提总额必须不少于期数（每期至少 0.01 元）")
        return self


class TemplateTaxBasis(InputModel):
    """税种口径只引用政策库，不在模板里编造税率或政策文号。"""

    tax_type: StrictStr
    taxpayer_type: Literal["all", "small_scale", "general"] = "all"
    selection: Literal["latest_active_in_library"] = "latest_active_in_library"
    note: StrictStr = Field(default="", max_length=500)

    @field_validator("tax_type")
    @classmethod
    def tax_type_ok(cls, value):
        if value not in TAX_KINDS:
            raise ValueError("税种不在已确认政策库类别内")
        return value


class TemplateRoleGrant(InputModel):
    """岗位蓝图：按账套基础角色授予岗位，由真实岗位服务落地并校验资格。"""

    system: Literal["document_voucher", "payment", "duty"]
    base_role: Literal["editor", "reviewer", "viewer"]
    role: StrictStr

    @model_validator(mode="after")
    def role_ok(self):
        if self.role not in ROLE_NAMES[self.system]:
            raise ValueError("岗位不属于所选岗位体系")
        if self.system == "document_voucher":
            required = "editor" if self.role == "voucher_maker" else "reviewer"
            if self.base_role != required:
                raise ValueError("单据凭证制单岗须对应账套编辑角色，复核岗须对应账套复核角色")
        return self


class TemplateOpeningLine(InputModel):
    """期初迁移行：沿用期初服务的恒等式，禁止把累计发生额与余额混用。"""

    account_code: StrictStr = Field(pattern=ACCOUNT_CODE_PATTERN)
    year_opening: MoneyText = "0.00"
    ytd_debit: MoneyText = "0.00"
    ytd_credit: MoneyText = "0.00"
    opening: MoneyText = "0.00"

    @field_validator("year_opening", "ytd_debit", "ytd_credit")
    @classmethod
    def non_negative(cls, value):
        return _non_negative_money(value)

    @field_validator("opening")
    @classmethod
    def signed(cls, value):
        return _signed_money(value)

    @model_validator(mode="after")
    def balanced(self):
        if (
            money_to_cents(self.year_opening)
            + money_to_cents(self.ytd_debit)
            - money_to_cents(self.ytd_credit)
            != signed_money_to_cents(self.opening)
        ):
            raise ValueError("期初余额必须等于年初余额加本年累计借方减本年累计贷方")
        return self


class TemplateReconRule(InputModel):
    """对账规则只做声明，执行仍由既有固定引擎与其人工复核完成。"""

    code: StrictStr = Field(pattern=BLUEPRINT_CODE_PATTERN)
    name: StrictStr = Field(min_length=1, max_length=80)
    engine: StrictStr
    match_fields: list[StrictStr] = Field(min_length=1, max_length=8)
    description: StrictStr = Field(default="", max_length=500)

    @field_validator("engine")
    @classmethod
    def engine_ok(cls, value):
        if value not in RECON_ENGINES:
            raise ValueError("对账引擎必须是已确认的固定引擎")
        return value

    @field_validator("match_fields")
    @classmethod
    def fields_ok(cls, values):
        cleaned = []
        for value in values:
            text = str(value or "").strip()
            if not text or len(text) > 40:
                raise ValueError("对账匹配字段长度须为 1 到 40 个字符")
            cleaned.append(text)
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("对账匹配字段不能重复")
        return cleaned


class TemplateConfig(InputModel):
    schema_version: Literal[1] = 1
    industry_code: StrictStr = Field(pattern=INDUSTRY_KEY_PATTERN)
    industry_name: StrictStr = Field(min_length=2, max_length=120)
    policy: TemplatePolicy = Field(default_factory=TemplatePolicy)
    accounts: list[TemplateAccount] = Field(min_length=2, max_length=200)
    document_templates: list[TemplateDocument] = Field(min_length=1, max_length=60)
    accrual_dictionaries: list[TemplateAccrual] = Field(default_factory=list, max_length=60)
    tax_basis: list[TemplateTaxBasis] = Field(default_factory=list, max_length=20)
    role_grants: list[TemplateRoleGrant] = Field(default_factory=list, max_length=20)
    opening_migration: list[TemplateOpeningLine] = Field(default_factory=list, max_length=200)
    reconciliation_rules: list[TemplateReconRule] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def consistent(self):
        account_codes = [item.code for item in self.accounts]
        if len(account_codes) != len(set(account_codes)):
            raise ValueError("模板科目编码不能重复")
        known = set(account_codes)

        blueprint_codes = [item.code for item in self.document_templates]
        if len(blueprint_codes) != len(set(blueprint_codes)):
            raise ValueError("单据蓝图编码不能重复")
        for item in self.document_templates:
            for code in (item.debit_account_code, item.credit_account_code):
                if code not in known:
                    raise ValueError(f"单据蓝图 {item.code} 引用了未定义科目 {code}")

        accrual_codes = [item.code for item in self.accrual_dictionaries]
        if len(accrual_codes) != len(set(accrual_codes)):
            raise ValueError("计提字典蓝图编码不能重复")
        for item in self.accrual_dictionaries:
            for code in (item.debit_account_code, item.credit_account_code):
                if code not in known:
                    raise ValueError(f"计提字典 {item.code} 引用了未定义科目 {code}")

        opening_codes = [item.account_code for item in self.opening_migration]
        if len(opening_codes) != len(set(opening_codes)):
            raise ValueError("期初迁移行的科目不能重复")
        for code in opening_codes:
            if code not in known:
                raise ValueError(f"期初迁移行引用了未定义科目 {code}")

        tax_keys = [(item.tax_type, item.taxpayer_type) for item in self.tax_basis]
        if len(tax_keys) != len(set(tax_keys)):
            raise ValueError("税种口径引用不能重复")

        grant_keys = [(item.system, item.base_role, item.role) for item in self.role_grants]
        if len(grant_keys) != len(set(grant_keys)):
            raise ValueError("岗位蓝图不能重复")

        rule_codes = [item.code for item in self.reconciliation_rules]
        if len(rule_codes) != len(set(rule_codes)):
            raise ValueError("对账规则编码不能重复")
        return self


class TemplatePackCreate(InputModel):
    template_key: StrictStr = Field(pattern=TEMPLATE_KEY_PATTERN)
    title: StrictStr = Field(min_length=2, max_length=120)
    summary: StrictStr = Field(min_length=2, max_length=500)
    data_classification: Literal["synthetic", "desensitized"] = "synthetic"
    authorization_ref: StrictStr = Field(default="", max_length=120)
    note: StrictStr = Field(default="", max_length=1000)
    config: TemplateConfig
    reason: StrictStr = Field(min_length=3, max_length=1000)

    @model_validator(mode="after")
    def desensitized_requires_authorization(self):
        if (
            self.data_classification == "desensitized"
            and len(self.authorization_ref.strip()) < 4
        ):
            raise ValueError("脱敏数据模板必须填写客户数据授权引用")
        return self


class TemplatePackSubmit(InputModel):
    expected_version: int = Field(strict=True, ge=1, le=1_000_000)
    reason: StrictStr = Field(min_length=3, max_length=1000)


class TemplatePackReview(InputModel):
    expected_version: int = Field(strict=True, ge=1, le=1_000_000)
    decision: Literal["publish", "reject"]
    note: StrictStr = Field(min_length=3, max_length=1000)


class ApplicationCreate(InputModel):
    template_key: StrictStr = Field(pattern=TEMPLATE_KEY_PATTERN)
    book_id: StrictStr = Field(min_length=1, max_length=100)
    target_authority: Literal["ours", "external"] = "ours"
    idempotency_key: StrictStr = Field(min_length=8, max_length=120)
    note: StrictStr = Field(default="", max_length=500)
    reason: StrictStr = Field(min_length=3, max_length=1000)


class ApplicationPrepare(InputModel):
    reason: StrictStr = Field(min_length=3, max_length=1000)


class ApplicationConfirm(InputModel):
    reason: StrictStr = Field(min_length=3, max_length=1000)


class ApplicationPilotCheck(InputModel):
    reason: StrictStr = Field(min_length=3, max_length=1000)


class ApplicationAuthoritySwitch(InputModel):
    reason: StrictStr = Field(min_length=3, max_length=1000)
