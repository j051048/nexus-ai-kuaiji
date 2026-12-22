"""虚构银行回单/流水适配（成都银行、工商银行）。

所有列名与样例均为虚构，仅用于本地演示与自动化测试。每个格式都显式标注
``fictional_unverified`` 及待验证项：真实银行文件的列名、日期/金额格式、
借贷标志含义、编码规则与签章要求必须在取得真实样本后逐项核对，不能把
本适配当作已对接真实银行。
"""

from __future__ import annotations

import base64
import binascii
import csv
import io
import re
from datetime import date

from ..accounting.domain import AccountingError
from ..accounting.invariants import check_bank_columns, import_money_cents

MAX_FILE_BYTES = 2_000_000
CSV_HEADER = "data:text/csv;base64,"
MAX_WIRE_LENGTH = len(CSV_HEADER) + 4 * ((MAX_FILE_BYTES + 2) // 3)


def file_bytes(content: str) -> bytes:
    if not content.startswith(CSV_HEADER):
        return content.encode("utf-8")
    try:
        return base64.b64decode(content[len(CSV_HEADER) :], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise AccountingError("银行原件不完整，请重新选择文件", 422) from exc


MAX_ROWS = 5000

PENDING_VERIFICATION = (
    "真实回单/流水的列名与列顺序（当前为虚构样本）",
    "日期与金额格式、千分位与币种符号",
    "借贷标志与收付方向的实际含义",
    "回单编号/流水号/账号的唯一性与编码规则",
    "电子回单验签、印章与文件格式（PDF/OFD 等）",
    "真实文件中的合同号、附言、对方账户等可选字段",
)


def _meta(
    name: str,
    receipt_headers: tuple[str, ...],
    statement_headers: tuple[str, ...],
    *,
    receipt_required: tuple[str, ...],
    statement_required: tuple[str, ...],
    receipt_ref_field: str,
) -> dict:
    return {
        "name": name,
        "verification_status": "fictional_unverified",
        "fictional_notice": (
            "本适配仅依据虚构样本编写，未取得真实银行文件核对；"
            "接入真实回单/流水前必须完成待验证项并补充测试。"
        ),
        "pending_verification": list(PENDING_VERIFICATION),
        "formats": {
            "bank_receipt": {
                "label": "回单",
                "headers": list(receipt_headers),
                "required": list(receipt_required),
                "receipt_ref_field": receipt_ref_field,
            },
            "bank_statement": {
                "label": "流水",
                "headers": list(statement_headers),
                "required": list(statement_required),
                "receipt_ref_field": receipt_ref_field,
            },
        },
    }


BANK_FORMATS: dict[str, dict] = {
    "chengdu_bank": _meta(
        "成都银行（虚构适配）",
        receipt_headers=(
            "回单编号",
            "交易日期",
            "回单类型",
            "付款人名称",
            "付款人账号",
            "收款人名称",
            "收款人账号",
            "金额",
            "用途",
            "摘要",
            "关联合同号",
        ),
        statement_headers=(
            "交易流水号",
            "交易日期",
            "账户名称",
            "账号",
            "对方户名",
            "对方账号",
            "借贷标志",
            "发生额",
            "账户余额",
            "摘要",
            "附言",
            "关联合同号",
            "关联回单号",
        ),
        receipt_required=(
            "回单编号",
            "交易日期",
            "回单类型",
            "付款人名称",
            "付款人账号",
            "收款人名称",
            "收款人账号",
            "金额",
        ),
        statement_required=(
            "交易流水号",
            "交易日期",
            "账户名称",
            "账号",
            "对方户名",
            "借贷标志",
            "发生额",
        ),
        receipt_ref_field="关联回单号",
    ),
    "icbc": _meta(
        "工商银行（虚构适配）",
        receipt_headers=(
            "回单编号",
            "记账日期",
            "业务类型",
            "付款人户名",
            "付款人账号",
            "收款人户名",
            "收款人账号",
            "金额(小写)",
            "摘要",
            "交易用途",
            "合同编号",
        ),
        statement_headers=(
            "交易序号",
            "交易日期",
            "账户户名",
            "账号",
            "对方单位名称",
            "对方账号",
            "借贷标志",
            "发生额",
            "账户余额",
            "摘要",
            "附言",
            "合同编号",
            "关联回单号",
        ),
        receipt_required=(
            "回单编号",
            "记账日期",
            "业务类型",
            "付款人户名",
            "付款人账号",
            "收款人户名",
            "收款人账号",
            "金额(小写)",
        ),
        statement_required=(
            "交易序号",
            "交易日期",
            "账户户名",
            "账号",
            "对方单位名称",
            "借贷标志",
            "发生额",
        ),
        receipt_ref_field="关联回单号",
    ),
}


def bank_format_catalog() -> list[dict]:
    """Return the fictional adapter metadata shown in the workbench."""
    return [
        {"bank": code, **{key: value for key, value in meta.items()}}
        for code, meta in BANK_FORMATS.items()
    ]


def _decode(content: bytes, filename: str) -> str:
    if not filename.lower().endswith(".csv"):
        raise AccountingError("当前虚构适配仅接受 CSV 文件，请转换为 CSV 后再导入", 422)
    if not content:
        raise AccountingError("导入文件为空", 422)
    if len(content) > MAX_FILE_BYTES:
        raise AccountingError("导入文件超过 2MB 上限，请拆分后导入", 422)
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            raise AccountingError("导入文件包含二进制内容，无法解析", 422)
        return text
    raise AccountingError("文件编码无法识别，请使用 UTF-8 或 GB18030 编码的 CSV", 422)


def _clean(value) -> str:
    return (value or "").strip()


def _date(value: str, field: str) -> str:
    text = _clean(value).replace("/", "-").replace(".", "-")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise AccountingError(f"{field}须为 YYYY-MM-DD 格式的有效日期", 422)
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise AccountingError(f"{field}须为 YYYY-MM-DD 格式的有效日期", 422) from exc


def _money_cents(
    value: str, field: str, *, allow_zero: bool = False, allow_negative: bool = False
) -> int:
    if not _clean(value):
        raise AccountingError(f"{field}不能为空", 422)
    try:
        cents = import_money_cents(value, allow_grouping=True, signed=True)
    except ValueError as exc:
        raise AccountingError(f"{field}格式有误，请核对原件：{exc}", 422) from exc
    if cents < 0 and not allow_negative:
        raise AccountingError(f"{field}不能为负数", 422)
    if cents == 0 and not allow_zero:
        raise AccountingError(f"{field}必须大于零", 422)
    return cents


def _canonical_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    return f"{sign}{value // 100}.{value % 100:02d}"


def _direction(value: str, field: str) -> str:
    text = _clean(value)
    if text in ("收款", "入账", "来账", "贷"):
        return "in"
    if text in ("付款", "出账", "往账", "借"):
        return "out"
    raise AccountingError(f"{field}无法识别为收款或付款", 422)


def _receipt_direction(value: str) -> str:
    text = _clean(value)
    if text in ("收款", "收", "入账"):
        return "in"
    if text in ("付款", "付", "出账"):
        return "out"
    raise AccountingError("回单类型须为“收款”或“付款”", 422)


def _statement_side(value: str) -> str:
    text = _clean(value)
    if text == "贷":
        return "in"
    if text == "借":
        return "out"
    raise AccountingError("借贷标志须为“借”或“贷”", 422)


def _required(fields, headers, required, kind_label: str):
    actual = set(fields)
    missing = [name for name in required if name not in actual]
    if missing:
        raise AccountingError(
            f"{kind_label}文件缺少必要列：{'、'.join(missing)}；"
            f"虚构适配期望列：{'、'.join(headers)}",
            422,
        )
    if not actual:
        raise AccountingError(f"{kind_label}文件没有表头", 422)


def parse_bank_file(
    bank: str, kind: str, filename: str, content: bytes, *, issues=None
) -> list[dict]:
    """Parse one bank receipt/statement CSV into normalized rows.

    Raises AccountingError(422) for structural problems. Row-level validation is
    done here as well so callers only persist validated, normalized facts.
    """
    meta = BANK_FORMATS.get(bank)
    if not meta:
        raise AccountingError("不支持的银行；当前仅提供成都银行、工商银行虚构适配", 422)
    fmt = meta["formats"].get(kind)
    if not fmt:
        raise AccountingError("不支持的文件类型；须为回单或流水", 422)
    bank_name = meta["name"]
    kind_label = f"{bank_name}{fmt['label']}"
    text = _decode(content, filename)
    reader = csv.reader(io.StringIO(text), strict=True)
    try:
        fields = [_clean(name) for name in next(reader, [])]
    except csv.Error as exc:
        raise AccountingError("CSV 表头引号或分隔符有误", 422) from exc
    if len(set(fields)) != len(fields):
        raise AccountingError("CSV 表头存在重复列，请先核对", 422)
    _required(fields, fmt["headers"], fmt["required"], kind_label)
    rows: list[dict] = []
    # DictReader skips empty records, losing their physical line numbers.
    while True:
        index = reader.line_num + 1
        try:
            cells = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            raise AccountingError(f"第 {index} 行引号或分隔符有误", 422) from exc
        if len(cells) > len(fields):
            raise AccountingError(f"第 {index} 行列数超过表头，请检查分隔符", 422)
        values = dict(zip(fields, cells))
        if not any(_clean(value) for value in values.values()):
            continue
        if len(rows) + len(issues or []) >= MAX_ROWS:
            raise AccountingError(f"导入文件超过 {MAX_ROWS} 行上限，请拆分后导入", 422)
        try:
            record = _normalize_row(bank, bank_name, kind, fmt, values, index)
            if issues is not None:
                record["_line"] = index
            rows.append(record)
        except AccountingError as error:
            if issues is not None:
                issues.append(dict(line=index, status="error", reason=error.detail))
                continue
            raise AccountingError(f"第 {index} 行：{error.detail}", 422) from error
    if not rows and not issues:
        raise AccountingError(f"{kind_label}文件没有数据行", 422)
    return rows


def _normalize_row(
    bank: str, bank_name: str, kind: str, fmt: dict, values: dict, index: int
) -> dict:
    raw = {key: _clean(value) for key, value in values.items()}
    try:
        check_bank_columns(raw)
    except ValueError as exc:
        raise AccountingError(str(exc), 422) from exc
    if kind == "bank_receipt":
        receipt_no = raw.get("回单编号", "")
        if not receipt_no:
            raise AccountingError("回单编号不能为空", 422)
        trade_date_field = "交易日期" if "交易日期" in values else "记账日期"
        trade_date = _date(raw.get(trade_date_field, ""), trade_date_field)
        direction_field = "回单类型" if "回单类型" in values else "业务类型"
        if direction_field == "回单类型":
            direction = _receipt_direction(raw.get(direction_field, ""))
        else:
            direction = _direction(raw.get(direction_field, ""), direction_field)
        payer_name = raw.get("付款人名称") or raw.get("付款人户名") or ""
        payer_account = raw.get("付款人账号", "")
        payee_name = raw.get("收款人名称") or raw.get("收款人户名") or ""
        payee_account = raw.get("收款人账号", "")
        if not payer_name or not payer_account or not payee_name or not payee_account:
            raise AccountingError("回单付款人/收款人名称与账号均不能为空", 422)
        amount_field = "金额" if "金额" in values else "金额(小写)"
        amount_cents = _money_cents(raw.get(amount_field, ""), amount_field)
        if direction == "in":
            our_name, our_account = payee_name, payee_account
            counterparty_name, counterparty_account = payer_name, payer_account
        else:
            our_name, our_account = payer_name, payer_account
            counterparty_name, counterparty_account = payee_name, payee_account
        purpose = raw.get("用途") or raw.get("交易用途") or ""
        summary = raw.get("摘要", "")
        contract_no = raw.get("关联合同号") or raw.get("合同编号") or ""
        return {
            "record_kind": "receipt",
            "bank": bank,
            "receipt_no": receipt_no,
            "external_key": f"{bank}:{receipt_no}:{our_account}:{trade_date}",
            "external_ref": receipt_no,
            "trade_date": trade_date,
            "direction": direction,
            "our_name": our_name,
            "our_account": our_account,
            "counterparty_name": counterparty_name,
            "counterparty_account": counterparty_account,
            "amount_cents": amount_cents,
            "amount": _canonical_money(amount_cents),
            "purpose": purpose[:200],
            "summary": summary[:200],
            "contract_no": contract_no[:100],
        }

    serial_no = raw.get("交易流水号") or raw.get("交易序号") or ""
    if not serial_no:
        raise AccountingError("交易流水号不能为空", 422)
    trade_date = _date(raw.get("交易日期", ""), "交易日期")
    account_name = raw.get("账户名称") or raw.get("账户户名") or ""
    our_account = raw.get("账号", "")
    if not account_name or not our_account:
        raise AccountingError("账户名称与账号不能为空", 422)
    counterparty_name = raw.get("对方户名") or raw.get("对方单位名称") or ""
    counterparty_account = raw.get("对方账号", "")
    side = _statement_side(raw.get("借贷标志", ""))
    magnitude = _money_cents(raw.get("发生额", ""), "发生额")
    signed_cents = magnitude if side == "in" else -magnitude
    balance_text = raw.get("账户余额", "")
    balance_cents = (
        _money_cents(balance_text, "账户余额", allow_zero=True, allow_negative=True)
        if balance_text
        else None
    )
    receipt_ref = raw.get(fmt["receipt_ref_field"], "") if fmt.get("receipt_ref_field") else ""
    summary = raw.get("摘要", "")
    purpose = raw.get("附言", "")
    contract_no = raw.get("关联合同号") or raw.get("合同编号") or ""
    return {
        "record_kind": "statement",
        "bank": bank,
        "serial_no": serial_no,
        "external_key": f"{bank}:{our_account}:{serial_no}",
        "external_ref": receipt_ref or serial_no,
        "trade_date": trade_date,
        "direction": side,
        "our_name": account_name,
        "our_account": our_account,
        "counterparty_name": counterparty_name,
        "counterparty_account": counterparty_account,
        "amount_cents": magnitude,
        "signed_cents": signed_cents,
        "amount": _canonical_money(magnitude),
        "signed_amount": _canonical_money(signed_cents),
        "balance_cents": balance_cents,
        "balance": _canonical_money(balance_cents) if balance_cents is not None else None,
        "summary": summary[:200],
        "purpose": purpose[:200],
        "contract_no": contract_no[:100],
        "receipt_ref": receipt_ref[:100],
    }


def canonical_row(row: dict) -> dict:
    """Strip empty optional fields for stable JSON output."""
    return {key: value for key, value in row.items() if value is not None}
