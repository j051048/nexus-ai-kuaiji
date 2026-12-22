"""Deterministic primitives shared by requests, domain workflows and SQL probes."""

import re
from datetime import date

MAX_CENTS = 99_999_999_999_999
MONEY_PATTERN = re.compile(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,2})?\Z")
SIGNED_MONEY_PATTERN = re.compile(r"-?(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,2})?\Z")
PERIOD_PATTERN = re.compile(r"20[0-9]{2}-(?:0[1-9]|1[0-2])\Z")


def money_to_cents(value: str) -> int:
    if not isinstance(value, str) or not MONEY_PATTERN.fullmatch(value):
        raise ValueError("金额必须是非负十进制字符串，最多两位小数，不接受指数或浮点数")
    whole, _, fraction = value.partition(".")
    result = int(whole) * 100 + int(fraction.ljust(2, "0") or "0")
    if result > MAX_CENTS:
        raise ValueError("金额超出允许范围")
    return result


def check_bank_columns(values, account=None):
    """Only enforce explicit source columns. Never infer the payer's own account."""
    for name, raw in values.items():
        field = name.strip().lower()
        value = (raw or "").strip()
        if field in {"币种", "交易币种", "货币代码", "currency"} and value.upper() not in {
            "CNY",
            "RMB",
            "人民币",
            "人民币元",
            "156",
        }:
            raise ValueError("币种须为人民币，请核对原始流水")
        if (
            account
            and field in {"本方账号", "本方账户", "我方账号", "本方银行账号", "bank_account"}
            and value != account
        ):
            raise ValueError("本方账号与本次导入账号不一致，请核对原件")


def import_money_cents(value, allow_grouping=False, signed=False):
    """Parse an imported decimal once. Never join digits across punctuation."""
    value = re.sub(r"^(?:人民币|[￥¥])\s*", "", value.strip())
    negative = signed and value.startswith("-")
    if value.startswith(("+", "-")):
        if not signed:
            raise ValueError("此模式要求正数金额；请显式选择正负金额模式")
        value = value[1:]
    if "," in value:
        if not allow_grouping or not re.fullmatch(
            r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?", value
        ):
            raise ValueError("金额分隔符不明确；请确认千位逗号选项或整理金额")
        value = value.replace(",", "")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
        raise ValueError("金额须为最多两位小数，科学计数法和四舍五入不支持")
    integer, dot, fraction = value.partition(".")
    value = (integer.lstrip("0") or "0") + (dot + fraction if dot else "")
    cents = money_to_cents(value)
    return -cents if negative else cents


def signed_money_to_cents(value: str) -> int:
    """Parse a signed balance while keeping transaction amounts non-negative."""
    if not isinstance(value, str) or not SIGNED_MONEY_PATTERN.fullmatch(value):
        raise ValueError("余额必须是有符号十进制字符串，最多两位小数")
    negative = value.startswith("-")
    amount = value[1:] if negative else value
    cents = money_to_cents(amount)
    return -cents if negative and cents else cents


def cents_to_money(cents: int) -> str:
    if type(cents) is not int or not 0 <= cents <= MAX_CENTS:
        raise ValueError("金额须为允许范围内的整数分")
    return f"{cents // 100}.{cents % 100:02d}"


def signed_cents_to_money(cents: int) -> str:
    """Format a signed balance or net change without weakening non-negative input rules."""
    if type(cents) is not int or abs(cents) > MAX_CENTS:
        raise ValueError("金额须为允许范围内的整数分")
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    return f"{sign}{value // 100}.{value % 100:02d}"


def scale_by_basis_points(cents: int, rate_bp: int) -> int:
    """Apply a non-negative basis-point rate to integer cents, half-up.

    Negative amounts are rounded by absolute value and then restored to the
    original sign. No float or Decimal participates in the calculation.
    """
    if type(cents) is not int or type(rate_bp) is not int:
        raise ValueError("金额和基点费率必须是整数")
    if rate_bp < 0:
        raise ValueError("基点费率不能为负")
    sign = -1 if cents < 0 else 1
    return sign * ((abs(cents) * rate_bp + 5000) // 10000)


def validate_period(value: str) -> str:
    if not isinstance(value, str) or not PERIOD_PATTERN.fullmatch(value):
        raise ValueError("期间必须是 2000 至 2099 年内的 YYYY-MM")
    return value


def validate_date(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("日期必须是 YYYY-MM-DD")
    date.fromisoformat(value)
    return value
