"""Shared adapter contract for template/registration channels.

Both delivered channels (tax invoice list and T+ opening balances) implement
the same contract: a versioned template maps file headers to canonical
fields, the adapter validates and normalizes one row at a time, and every
normalized row carries a stable external key used for idempotent dedupe.
Adapters are pure validators: they never touch the database or the network,
and never compute ledger balances.
"""

from __future__ import annotations

import re

from ..accounting.models import cents_to_money
from ..import_wizard.parser import convert_date, convert_money

MAX_CENTS = 100_000_000_000_000
ACCOUNT_CODE = re.compile(r"^[0-9]{1,8}(?:\.[0-9]{1,4}){0,4}$")
PERIOD = re.compile(r"^20\d{2}-(0[1-9]|1[0-2])$")
SAFE_CODE = re.compile(r"^[0-9A-Za-z\-]{1,40}$")


def _text(values, field):
    return (values.get(field) or "").strip()


def _money(values, field, label, options, *, default=None, signed=False):
    raw = _text(values, field)
    if not raw:
        if default is not None:
            return default
        raise ValueError(f"{label}不能为空")
    cents = convert_money(raw, bool(options.get("allow_grouping", False)), signed=signed)
    if cents > MAX_CENTS:
        raise ValueError(f"{label}超过支持范围")
    return cents


def _date(values, field, label, options, *, optional=False):
    raw = _text(values, field)
    if not raw:
        if optional:
            return ""
        raise ValueError(f"{label}不能为空")
    fmt = options.get("date_format", "ymd")
    if fmt not in ("ymd", "dmy", "mdy", "excel_serial"):
        raise ValueError("日期格式选项无效")
    return convert_date(raw, fmt)


def _key(values, field, label, *, max_length=60):
    value = _text(values, field)
    if not value:
        raise ValueError(f"{label}不能为空")
    if len(value) > max_length:
        raise ValueError(f"{label}超过 {max_length} 字")
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"{label}包含不可见控制字符")
    return value


def _bounded(values, field, label, *, max_length, required=False):
    value = _text(values, field)
    if required and not value:
        raise ValueError(f"{label}不能为空")
    if len(value) > max_length:
        raise ValueError(f"{label}超过 {max_length} 字")
    return value


DIRECTIONS = {
    "收入": "credit",
    "进": "credit",
    "收": "credit",
    "贷": "credit",
    "贷方": "credit",
    "credit": "credit",
    "支出": "debit",
    "出": "debit",
    "付": "debit",
    "借": "debit",
    "借方": "debit",
    "debit": "debit",
}
INVOICE_STATUS = {
    "": "none",
    "无": "none",
    "无发票": "none",
    "none": "none",
    "待收": "pending",
    "待开": "pending",
    "pending": "pending",
    "已收": "received",
    "received": "received",
    "已核验": "verified",
    "verified": "verified",
    "异常": "exception",
    "exception": "exception",
}


class ConnectorAdapter:
    channel: str = ""
    label: str = ""
    description: str = ""
    template_name: str = ""
    fields: dict[str, str] = {}
    required: tuple[str, ...] = ()
    default_mapping: dict[str, str] = {}
    default_options: dict = {}

    def all_fields(self) -> tuple[str, ...]:
        return tuple(self.fields)

    def parse_row(self, values: dict[str, str], options: dict | None = None) -> dict:
        raise NotImplementedError

    def _external_key(self, values: dict[str, str]) -> str:
        raise NotImplementedError


class TaxInvoiceListAdapter(ConnectorAdapter):
    channel = "tax_invoice_list"
    label = "税务发票清单"
    description = "税务数字账户导出的发票清单模板登记（不含任何实时接口连接）"
    template_name = "税务发票清单登记模板"
    fields = {
        "invoice_code": "发票代码",
        "invoice_number": "发票号码",
        "invoice_date": "开票日期",
        "seller_name": "销方名称",
        "buyer_name": "购方名称",
        "amount": "金额",
        "tax_amount": "税额",
        "total_amount": "价税合计",
        "invoice_status": "发票状态",
    }
    required = ("invoice_number", "invoice_date", "amount")
    default_mapping = {
        "invoice_code": "发票代码",
        "invoice_number": "发票号码",
        "invoice_date": "开票日期",
        "seller_name": "销方名称",
        "buyer_name": "购方名称",
        "amount": "金额",
        "tax_amount": "税额",
        "total_amount": "价税合计",
        "invoice_status": "发票状态",
    }
    default_options = {"date_format": "ymd", "allow_grouping": False}

    def parse_row(self, values, options=None):
        options = {**self.default_options, **(options or {})}
        fmt = options.get("date_format", "ymd")
        if fmt not in ("ymd", "dmy", "mdy", "excel_serial"):
            raise ValueError("日期格式选项无效")
        code = _text(values, "invoice_code")
        number = _text(values, "invoice_number")
        if not number:
            raise ValueError("发票号码不能为空")
        if not SAFE_CODE.fullmatch(number):
            raise ValueError("发票号码仅允许字母、数字与短横线，最长 40 位")
        if code and not SAFE_CODE.fullmatch(code):
            raise ValueError("发票代码仅允许字母、数字与短横线，最长 40 位")
        date_value = convert_date(_text(values, "invoice_date"), fmt)
        amount = _money(values, "amount", "金额", options)
        tax = _money(values, "tax_amount", "税额", options, default=0)
        total = amount + tax
        if _text(values, "total_amount"):
            given = _money(values, "total_amount", "价税合计", options)
            if given != total:
                raise ValueError("价税合计与金额+税额不一致")
        seller = _text(values, "seller_name")
        buyer = _text(values, "buyer_name")
        status = _text(values, "invoice_status")
        if len(seller) > 120 or len(buyer) > 120:
            raise ValueError("销方或购方名称超过 120 字")
        if len(status) > 40:
            raise ValueError("发票状态超过 40 字")
        return {
            "external_key": f"{code or 'none'}:{number}",
            "record": {
                "invoice_code": code,
                "invoice_number": number,
                "invoice_date": date_value,
                "seller_name": seller,
                "buyer_name": buyer,
                "invoice_status": status,
                "amount": cents_to_money(amount),
                "tax_amount": cents_to_money(tax),
                "total_amount": cents_to_money(total),
            },
        }


class TPlusOpeningAdapter(ConnectorAdapter):
    channel = "tplus_opening"
    label = "T+ 期初"
    description = "T+ 期初余额模板登记（合成模板，不主张为 T+ 原生导出格式）"
    template_name = "T+ 期初余额登记模板"
    fields = {
        "account_code": "科目编码",
        "account_name": "科目名称",
        "direction": "方向",
        "opening_balance": "期初余额",
        "period": "会计期间",
        "auxiliary_type": "辅助核算类型",
        "auxiliary_code": "辅助核算编码",
        "source_id": "来源编号",
    }
    required = ("account_code", "account_name", "direction", "opening_balance", "period")
    default_mapping = {
        "account_code": "科目编码",
        "account_name": "科目名称",
        "direction": "方向",
        "opening_balance": "期初余额",
        "period": "会计期间",
        "auxiliary_type": "辅助核算类型",
        "auxiliary_code": "辅助核算编码",
        "source_id": "来源编号",
    }
    default_options = {"allow_grouping": False}
    DIRECTIONS = {
        "借": "debit",
        "借方": "debit",
        "debit": "debit",
        "贷": "credit",
        "贷方": "credit",
        "credit": "credit",
    }

    def parse_row(self, values, options=None):
        options = {**self.default_options, **(options or {})}
        code = _text(values, "account_code")
        if not ACCOUNT_CODE.fullmatch(code):
            raise ValueError("科目编码须为数字科目编码（可含最多 4 级小数点）")
        name = _text(values, "account_name")
        if not 1 <= len(name) <= 80:
            raise ValueError("科目名称须为 1–80 字")
        direction = self.DIRECTIONS.get(_text(values, "direction").lower())
        if not direction:
            raise ValueError("方向须为借或贷")
        balance = _money(values, "opening_balance", "期初余额", options)
        period = _text(values, "period")
        if not PERIOD.fullmatch(period):
            raise ValueError("会计期间须为 YYYY-MM")
        auxiliary_type = _text(values, "auxiliary_type")
        auxiliary_code = _text(values, "auxiliary_code")
        if len(auxiliary_type) > 40 or len(auxiliary_code) > 60:
            raise ValueError("辅助核算类型或编码过长")
        source_id = _text(values, "source_id")
        if len(source_id) > 100:
            raise ValueError("来源编号超过 100 字")
        key = source_id or f"{period}:{code}:{auxiliary_code or '-'}"
        return {
            "external_key": key,
            "record": {
                "account_code": code,
                "account_name": name,
                "direction": direction,
                "opening_balance": cents_to_money(balance),
                "period": period,
                "auxiliary_type": auxiliary_type,
                "auxiliary_code": auxiliary_code,
            },
        }


class ChuguanContractAdapter(ConnectorAdapter):
    """出管合同登记：合同、客户、金额与履行期间，来源键为合同编号。"""

    channel = "chuguan_contract"
    label = "出管合同"
    description = "出管系统合同模板适配（合同、客户、金额与起止日期登记）"
    template_name = "出管合同登记模板"
    fields = {
        "contract_no": "合同编号",
        "customer_name": "客户名称",
        "contract_name": "合同名称",
        "signed_date": "签订日期",
        "start_date": "开始日期",
        "end_date": "结束日期",
        "amount": "合同金额",
        "status": "合同状态",
        "change_type": "变更类型",
        "effective_date": "变更生效日期",
        "vehicle": "车牌号",
        "driver": "驾驶员",
    }
    required = ("contract_no", "customer_name", "amount")
    default_mapping = dict(fields)
    default_options = {"date_format": "ymd", "allow_grouping": False}

    def parse_row(self, values, options=None):
        options = {**self.default_options, **(options or {})}
        contract_no = _key(values, "contract_no", "合同编号")
        customer = _bounded(values, "customer_name", "客户名称", max_length=160, required=True)
        name = _bounded(values, "contract_name", "合同名称", max_length=160)
        signed = _date(values, "signed_date", "签订日期", options, optional=True)
        start = _date(values, "start_date", "开始日期", options, optional=True)
        end = _date(values, "end_date", "结束日期", options, optional=True)
        if start and end and end < start:
            raise ValueError("结束日期不能早于开始日期")
        amount = _money(values, "amount", "合同金额", options)
        if amount <= 0:
            raise ValueError("合同金额须大于 0")
        status = _bounded(values, "status", "合同状态", max_length=20)
        change = _text(values, "change_type")
        effective = _date(values, "effective_date", "变更生效日期", options, optional=True)
        vehicle = _bounded(values, "vehicle", "车牌号", max_length=32)
        driver = _bounded(values, "driver", "驾驶员", max_length=80)
        additions = {}
        if re.search(r"@\d{4}-\d{2}-\d{2}$", contract_no):
            raise ValueError("合同编号末尾的 @日期 保留给变更版本")
        if change or effective:
            if change not in ("续签", "换车", "换司机", "终止") or not effective:
                raise ValueError("变更须填写续签、换车、换司机或终止及生效日期")
            if not start or not end or not signed or signed > effective or effective < start:
                raise ValueError("变更须填写整份合同起止、签订日期，签订日期不得迟于生效日期")
            if change == "换车" and not vehicle or change == "换司机" and not driver:
                raise ValueError("换车或换司机须填写对应的新车牌号或驾驶员")
            if change == "终止":
                if status != "终止":
                    raise ValueError("终止合同须填写终止状态")
            elif status not in ("有效", "生效", "active", "执行中") or effective > end:
                raise ValueError("请核对变更后的有效状态及生效日期")
            additions.update(change_type=change, effective_date=effective)
        if vehicle:
            additions["vehicle"] = vehicle
        if driver:
            additions["driver"] = driver
        return {
            "external_key": contract_no + "@" + effective if change else contract_no,
            "record": {
                **additions,
                "contract_no": contract_no,
                "customer_name": customer,
                "contract_name": name,
                "signed_date": signed,
                "start_date": start,
                "end_date": end,
                "amount": cents_to_money(amount),
                "amount_cents": amount,
                "status": status or "active",
            },
        }


class ChuguanReceivableAdapter(ConnectorAdapter):
    """出管应收登记：来源键为应收单号，可关联合同编号。"""

    channel = "chuguan_receivable"
    label = "出管应收"
    description = "出管系统应收台账模板适配（应收单、客户、到期日与金额登记）"
    template_name = "出管应收登记模板"
    fields = {
        "receivable_no": "应收单号",
        "contract_no": "合同编号",
        "customer_name": "客户名称",
        "receivable_date": "应收日期",
        "due_date": "到期日期",
        "amount": "应收金额",
        "status": "收款状态",
        "included_tax": "其中税额",
    }
    required = ("receivable_no", "customer_name", "receivable_date", "amount")
    default_mapping = dict(fields)
    default_options = {"date_format": "ymd", "allow_grouping": False}
    STATUS = {
        "": "unpaid",
        "未收": "unpaid",
        "unpaid": "unpaid",
        "部分": "partial",
        "部分收款": "partial",
        "partial": "partial",
        "已收": "paid",
        "已收齐": "paid",
        "paid": "paid",
    }

    def parse_row(self, values, options=None):
        options = {**self.default_options, **(options or {})}
        number = _key(values, "receivable_no", "应收单号")
        contract_no = _bounded(values, "contract_no", "合同编号", max_length=60)
        customer = _bounded(values, "customer_name", "客户名称", max_length=160, required=True)
        on_date = _date(values, "receivable_date", "应收日期", options)
        due_date = _date(values, "due_date", "到期日期", options, optional=True)
        if due_date and due_date < on_date:
            raise ValueError("到期日期不能早于应收日期")
        amount = _money(values, "amount", "应收金额", options)
        if amount <= 0:
            raise ValueError("应收金额须大于 0")
        tax = {}
        if _text(values, "included_tax"):
            cents = _money(values, "included_tax", "其中税额", options)
            if not 0 <= cents < amount:
                raise ValueError("其中税额必须非负且小于应收金额")
            tax["included_tax_cents"] = cents
        raw_status = _text(values, "status")
        status = self.STATUS.get(raw_status)
        if status is None:
            raise ValueError("收款状态须为未收、部分收款或已收")
        return {
            "external_key": number,
            "record": {
                **tax,
                "receivable_no": number,
                "contract_no": contract_no,
                "customer_name": customer,
                "receivable_date": on_date,
                "due_date": due_date,
                "amount": cents_to_money(amount),
                "amount_cents": amount,
                "status": status,
            },
        }


class ChuguanReceiptAdapter(ConnectorAdapter):
    """出管实收登记：来源键为收款单号，可追溯应收单/合同与银行流水号。"""

    channel = "chuguan_receipt"
    label = "出管实收"
    description = "出管系统实收流水模板适配（收款单、客户、收款日期与金额登记）"
    template_name = "出管实收登记模板"
    fields = {
        "receipt_no": "收款单号",
        "receivable_no": "应收单号",
        "contract_no": "合同编号",
        "customer_name": "客户名称",
        "receipt_date": "收款日期",
        "amount": "收款金额",
        "bank_serial": "银行流水号",
        "method": "收款方式",
    }
    required = ("receipt_no", "customer_name", "receipt_date", "amount")
    default_mapping = dict(fields)
    default_options = {"date_format": "ymd", "allow_grouping": False}

    def parse_row(self, values, options=None):
        options = {**self.default_options, **(options or {})}
        number = _key(values, "receipt_no", "收款单号")
        receivable_no = _bounded(values, "receivable_no", "应收单号", max_length=60)
        contract_no = _bounded(values, "contract_no", "合同编号", max_length=60)
        customer = _bounded(values, "customer_name", "客户名称", max_length=160, required=True)
        on_date = _date(values, "receipt_date", "收款日期", options)
        amount = _money(values, "amount", "收款金额", options)
        if amount <= 0:
            raise ValueError("收款金额须大于 0")
        bank_serial = _bounded(values, "bank_serial", "银行流水号", max_length=80)
        method = _bounded(values, "method", "收款方式", max_length=40)
        return {
            "external_key": number,
            "record": {
                "receipt_no": number,
                "receivable_no": receivable_no,
                "contract_no": contract_no,
                "customer_name": customer,
                "receipt_date": on_date,
                "amount": cents_to_money(amount),
                "amount_cents": amount,
                "bank_serial": bank_serial,
                "method": method,
            },
        }


class ChuguanSettlementAdapter(ConnectorAdapter):
    """出管结算登记：来源键为结算单号，可关联合同与发票号。"""

    channel = "chuguan_settlement"
    label = "出管结算"
    description = "出管系统结算单模板适配（结算单、合同、客户与金额登记）"
    template_name = "出管结算登记模板"
    fields = {
        "settlement_no": "结算单号",
        "contract_no": "合同编号",
        "customer_name": "客户名称",
        "settlement_date": "结算日期",
        "amount": "结算金额",
        "invoice_no": "发票号码",
        "note": "备注",
    }
    required = ("settlement_no", "customer_name", "settlement_date", "amount")
    default_mapping = dict(fields)
    default_options = {"date_format": "ymd", "allow_grouping": False}

    def parse_row(self, values, options=None):
        options = {**self.default_options, **(options or {})}
        number = _key(values, "settlement_no", "结算单号")
        contract_no = _bounded(values, "contract_no", "合同编号", max_length=60)
        customer = _bounded(values, "customer_name", "客户名称", max_length=160, required=True)
        on_date = _date(values, "settlement_date", "结算日期", options)
        amount = _money(values, "amount", "结算金额", options)
        if amount <= 0:
            raise ValueError("结算金额须大于 0")
        invoice_no = _bounded(values, "invoice_no", "发票号码", max_length=40)
        note = _bounded(values, "note", "备注", max_length=200)
        return {
            "external_key": number,
            "record": {
                "settlement_no": number,
                "contract_no": contract_no,
                "customer_name": customer,
                "settlement_date": on_date,
                "amount": cents_to_money(amount),
                "amount_cents": amount,
                "invoice_no": invoice_no,
                "note": note,
            },
        }


class _PaymentLedgerBaseAdapter(ConnectorAdapter):
    """付款台账类适配器（出管付款台账与泛微 OA 已付款清单共用字段）。"""

    default_options = {"date_format": "ymd", "allow_grouping": False}

    def _parse_payment(self, values, options, *, approval_no=""):
        options = {**self.default_options, **(options or {})}
        number = _key(values, "payment_no", "付款单号")
        supplier = _bounded(values, "supplier_name", "供应商名称", max_length=160, required=True)
        supplier_code = _bounded(values, "supplier_code", "供应商编码", max_length=80)
        payee_account = _bounded(values, "payee_account", "收款账户", max_length=120)
        amount = _money(values, "amount", "付款金额", options)
        if amount <= 0:
            raise ValueError("付款金额须大于 0")
        payment_date = _date(values, "payment_date", "付款日期", options)
        raw_status = _text(values, "invoice_status").lower()
        invoice_status = INVOICE_STATUS.get(raw_status)
        if invoice_status is None:
            raise ValueError("发票状态须为无、待收、已收、已核验或异常")
        invoice_no = _bounded(values, "invoice_no", "发票号码", max_length=80)
        invoice_amount = _money(values, "invoice_amount", "发票金额", options, default=0)
        budget_code = _bounded(values, "budget_code", "预算编码", max_length=80)
        budget_amount = _money(values, "budget_amount", "预算金额", options, default=0)
        account_code = _text(values, "account_code")
        if account_code and not ACCOUNT_CODE.fullmatch(account_code):
            raise ValueError("核算科目编码须为数字科目编码（可含最多 4 级小数点）")
        counter_account = _text(values, "counter_account_code")
        if counter_account and not ACCOUNT_CODE.fullmatch(counter_account):
            raise ValueError("对方科目编码须为数字科目编码（可含最多 4 级小数点）")
        source_url = _text(values, "source_url")
        if source_url:
            if len(source_url) > 500:
                raise ValueError("来源链接超过 500 字")
            if not source_url.startswith(("http://", "https://")):
                raise ValueError("来源链接须以 http:// 或 https:// 开头")
        return {
            "external_key": number,
            "record": {
                "payment_no": number,
                "approval_no": approval_no,
                "supplier_name": supplier,
                "supplier_code": supplier_code,
                "payee_account": payee_account,
                "amount": cents_to_money(amount),
                "amount_cents": amount,
                "payment_date": payment_date,
                "invoice_status": invoice_status,
                "invoice_no": invoice_no,
                "invoice_amount": cents_to_money(invoice_amount),
                "invoice_amount_cents": invoice_amount,
                "budget_code": budget_code,
                "budget_amount": cents_to_money(budget_amount),
                "budget_amount_cents": budget_amount,
                "account_code": account_code,
                "counter_account_code": counter_account,
                "source_url": source_url,
            },
        }


class ChuguanPaymentAdapter(_PaymentLedgerBaseAdapter):
    channel = "chuguan_payment"
    label = "出管付款台账"
    description = "出管系统付款台账模板适配，登记后进入 B2 付款台账并保留来源追溯"
    template_name = "出管付款台账登记模板"
    fields = {
        "payment_no": "付款单号",
        "supplier_name": "供应商名称",
        "supplier_code": "供应商编码",
        "payee_account": "收款账户",
        "amount": "付款金额",
        "payment_date": "付款日期",
        "invoice_status": "发票状态",
        "invoice_no": "发票号码",
        "invoice_amount": "发票金额",
        "budget_code": "预算编码",
        "budget_amount": "预算金额",
        "account_code": "核算科目编码",
        "counter_account_code": "对方科目编码",
        "source_url": "来源链接",
    }
    required = ("payment_no", "supplier_name", "amount", "payment_date")
    default_mapping = dict(fields)

    def parse_row(self, values, options=None):
        return self._parse_payment(values, options)


class BankStatementAdapter(ConnectorAdapter):
    """银行流水：按账号+流水号构成来源键，收入为正、支出为负。"""

    channel = "bank_statement"
    label = "银行流水"
    description = "银行流水模板适配（按账号与流水号防重，落库待勾对银行流水行）"
    template_name = "银行流水登记模板"
    fields = {
        "account_no": "账号",
        "serial_no": "流水号",
        "trade_date": "交易日期",
        "direction": "收付方向",
        "amount": "发生金额",
        "balance": "余额",
        "counterparty_name": "对方户名",
        "summary": "摘要",
    }
    required = (
        "account_no",
        "serial_no",
        "trade_date",
        "direction",
        "amount",
        "counterparty_name",
    )
    default_mapping = dict(fields)
    default_options = {"date_format": "ymd", "allow_grouping": False}

    def parse_row(self, values, options=None):
        return _parse_bank(values, options, self.default_options, receipt=False)


class BankReceiptAdapter(ConnectorAdapter):
    """银行回单：与流水共用来源键，用于与已落库流水做精确匹配。"""

    channel = "bank_receipt"
    label = "银行回单"
    description = "银行回单模板适配（与银行流水按账号、流水号、日期、金额、对方户名精确匹配）"
    template_name = "银行回单登记模板"
    fields = {
        "account_no": "账号",
        "serial_no": "流水号",
        "trade_date": "交易日期",
        "direction": "收付方向",
        "amount": "回单金额",
        "counterparty_name": "对方户名",
        "receipt_no": "回单编号",
    }
    required = (
        "account_no",
        "serial_no",
        "trade_date",
        "direction",
        "amount",
        "counterparty_name",
    )
    default_mapping = dict(fields)
    default_options = {"date_format": "ymd", "allow_grouping": False}

    def parse_row(self, values, options=None):
        return _parse_bank(values, options, self.default_options, receipt=True)


def _parse_bank(values, options, defaults, *, receipt):
    options = {**defaults, **(options or {})}
    account_no = _key(values, "account_no", "账号", max_length=40)
    if any(char.isspace() for char in account_no):
        raise ValueError("账号不能包含空白字符")
    serial_no = _key(values, "serial_no", "流水号", max_length=60)
    trade_date = _date(values, "trade_date", "交易日期", options)
    direction = DIRECTIONS.get(_text(values, "direction").lower())
    if not direction:
        raise ValueError("收付方向须为收入或支出")
    amount = _money(values, "amount", "发生金额", options)
    if amount <= 0:
        raise ValueError("发生金额须大于 0，方向由收付方向表达")
    signed = amount if direction == "credit" else -amount
    counterparty = _bounded(values, "counterparty_name", "对方户名", max_length=160, required=True)
    record = {
        "account_no": account_no,
        "serial_no": serial_no,
        "trade_date": trade_date,
        "direction": direction,
        "amount": cents_to_money(amount),
        "amount_cents": signed,
        "counterparty_name": counterparty,
    }
    if receipt:
        record["receipt_no"] = _bounded(values, "receipt_no", "回单编号", max_length=80)
    else:
        balance_raw = _text(values, "balance")
        if balance_raw:
            balance = _money(values, "balance", "余额", options, signed=True)
            record["balance"] = cents_to_money(balance)
            record["balance_cents"] = balance
        record["summary"] = _bounded(values, "summary", "摘要", max_length=200)
    return {
        "external_key": f"{account_no}|{serial_no}",
        "record": record,
    }


class WeaverOaPaidAdapter(_PaymentLedgerBaseAdapter):
    channel = "weaver_oa_paid"
    label = "泛微 OA 已付款清单"
    description = "泛微 OA 已付款清单模板适配（校验审批单号与审批结果后登记付款台账）"
    template_name = "泛微 OA 已付款清单登记模板"
    fields = {
        "payment_no": "付款单号",
        "approval_no": "审批单号",
        "supplier_name": "供应商名称",
        "supplier_code": "供应商编码",
        "payee_account": "收款账户",
        "amount": "付款金额",
        "payment_date": "付款日期",
        "invoice_status": "发票状态",
        "invoice_no": "发票号码",
        "invoice_amount": "发票金额",
        "budget_code": "预算编码",
        "budget_amount": "预算金额",
        "account_code": "核算科目编码",
        "counter_account_code": "对方科目编码",
        "source_url": "来源链接",
    }
    required = ("payment_no", "approval_no", "supplier_name", "amount", "payment_date")
    default_mapping = dict(fields)

    def parse_row(self, values, options=None):
        approval_no = _key(values, "approval_no", "审批单号")
        return self._parse_payment(values, options, approval_no=approval_no)


class WeaverOaApprovalAdapter(ConnectorAdapter):
    """泛微 OA 审批结果：来源键为审批单号，供付款台账核对审批与金额。"""

    channel = "weaver_oa_approval"
    label = "泛微 OA 审批结果"
    description = "泛微 OA 审批结果模板适配，作为付款审批证据并与已付款清单核对"
    template_name = "泛微 OA 审批结果登记模板"
    fields = {
        "approval_no": "审批单号",
        "applicant": "申请人",
        "department": "部门",
        "amount": "审批金额",
        "submit_date": "提交日期",
        "approved_date": "审批日期",
        "status": "审批状态",
        "summary": "事由",
    }
    required = ("approval_no", "amount", "status")
    default_mapping = dict(fields)
    default_options = {"date_format": "ymd", "allow_grouping": False}
    STATUS = {
        "已通过": "approved",
        "通过": "approved",
        "同意": "approved",
        "approved": "approved",
        "已驳回": "rejected",
        "驳回": "rejected",
        "不同意": "rejected",
        "rejected": "rejected",
        "审批中": "pending",
        "待审批": "pending",
        "pending": "pending",
    }

    def parse_row(self, values, options=None):
        options = {**self.default_options, **(options or {})}
        approval_no = _key(values, "approval_no", "审批单号")
        applicant = _bounded(values, "applicant", "申请人", max_length=80)
        department = _bounded(values, "department", "部门", max_length=80)
        amount = _money(values, "amount", "审批金额", options)
        if amount <= 0:
            raise ValueError("审批金额须大于 0")
        submit_date = _date(values, "submit_date", "提交日期", options, optional=True)
        approved_date = _date(values, "approved_date", "审批日期", options, optional=True)
        status = self.STATUS.get(_text(values, "status").lower())
        if status is None:
            raise ValueError("审批状态须为已通过、已驳回或审批中")
        if status == "approved" and not approved_date:
            raise ValueError("审批通过的记录须填写审批日期")
        return {
            "external_key": approval_no,
            "record": {
                "approval_no": approval_no,
                "applicant": applicant,
                "department": department,
                "amount": cents_to_money(amount),
                "amount_cents": amount,
                "submit_date": submit_date,
                "approved_date": approved_date,
                "status": status,
                "summary": _bounded(values, "summary", "事由", max_length=200),
            },
        }


ADAPTERS: dict[str, ConnectorAdapter] = {
    adapter.channel: adapter
    for adapter in (
        TaxInvoiceListAdapter(),
        TPlusOpeningAdapter(),
        ChuguanContractAdapter(),
        ChuguanReceivableAdapter(),
        ChuguanReceiptAdapter(),
        ChuguanSettlementAdapter(),
        ChuguanPaymentAdapter(),
        BankStatementAdapter(),
        BankReceiptAdapter(),
        WeaverOaPaidAdapter(),
        WeaverOaApprovalAdapter(),
    )
}

# Channels that also write into existing business engines (payment ledger,
# bank statement lines, bank match records or exception pool). Other channels
# remain template-registration-only.
LINKED_CHANNELS = {
    "chuguan_contract",
    "chuguan_receivable",
    "chuguan_receipt",
    "chuguan_settlement",
    "chuguan_payment",
    "bank_statement",
    "bank_receipt",
    "weaver_oa_paid",
    "weaver_oa_approval",
}
# Channels that require an accounting book context at import time.
BOOK_CHANNELS = {
    "chuguan_payment",
    "weaver_oa_paid",
    "bank_statement",
    "bank_receipt",
}


def get_adapter(channel: str) -> ConnectorAdapter:
    adapter = ADAPTERS.get(channel)
    if adapter is None:
        raise KeyError(channel)
    return adapter


def adapter_contract() -> list[dict]:
    """Serializable description of the shared adapter contract."""
    return [
        {
            "channel": adapter.channel,
            "label": adapter.label,
            "description": adapter.description,
            "template_name": adapter.template_name,
            "required_fields": list(adapter.required),
            "optional_fields": [field for field in adapter.fields if field not in adapter.required],
            "fields": [
                {
                    "field": field,
                    "label": label,
                    "required": field in adapter.required,
                    "default_header": adapter.default_mapping.get(field, ""),
                }
                for field, label in adapter.fields.items()
            ],
            "default_options": adapter.default_options,
            "connectivity": "template_registration_only",
            "business_linkage": adapter.channel in LINKED_CHANNELS,
            "requires_book": adapter.channel in BOOK_CHANNELS,
        }
        for adapter in ADAPTERS.values()
    ]
