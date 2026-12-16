"""Standard formats and labels for D5 dual-run reconciliation."""

import csv
import io
import re

from ..accounting.domain import AccountingError

FREQUENCIES = ("daily", "monthly")
SOURCE_TYPES = ("tplus_report", "opening_migration")
FREQUENCY_LABELS = {"daily": "日核对", "monthly": "月度核对"}
SOURCE_TYPE_LABELS = {"tplus_report": "T+ 报表导入", "opening_migration": "期初迁移冻结快照"}
TASK_STATUS_LABELS = {
    "pending": "待对账",
    "balanced": "差异归零（待独立签认）",
    "diff": "存在差异",
    "signed": "已签认",
}
DIFF_CATEGORY_LABELS = {
    "missing_in_tplus": "我方有、T+ 无",
    "extra_in_tplus": "T+ 有、我方无",
    "opening_diff": "期初余额差异",
    "debit_diff": "借方发生额差异",
    "credit_diff": "贷方发生额差异",
    "closing_diff": "期末余额差异",
    "name_diff": "科目名称不一致",
}
DIFF_CATEGORY_ORDER = (
    "missing_in_tplus",
    "extra_in_tplus",
    "opening_diff",
    "debit_diff",
    "credit_diff",
    "closing_diff",
    "name_diff",
)
REPORT_HEADERS = ["科目编码", "科目名称", "期初余额", "借方发生额", "贷方发生额", "期末余额"]
REPORT_SAMPLE = (
    "科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额\r\n"
    "1002,银行存款,50000.00,12000.00,8000.00,54000.00\r\n"
    "6001,主营业务收入,0.00,0.00,880.00,-880.00\r\n"
)
DIFF_REPORT_HEADERS = [
    "差异序号",
    "科目编码",
    "科目名称",
    "差异类别",
    "差异字段",
    "我方金额(分)",
    "对方金额(分)",
    "差额(分)",
    "是否阻断",
    "说明",
    "追溯凭证",
]
_MONEY_RE = re.compile(r"-?\d{1,12}(?:\.\d{1,2})?")
_FIELD_LABELS = {
    "opening": "期初余额",
    "debit": "借方发生额",
    "credit": "贷方发生额",
    "closing": "期末余额",
    "name": "科目名称",
}


def parse_cents(raw: str, label: str, row_no: int, *, allow_negative: bool) -> int:
    value = (raw or "").strip()
    if value == "":
        return 0
    if not _MONEY_RE.fullmatch(value):
        raise AccountingError(
            f"T+ 对账报表第 {row_no} 行{label}格式无效：须为最多两位小数的金额", 422
        )
    negative = value.startswith("-")
    body = value[1:] if negative else value
    whole, _, frac = body.partition(".")
    cents = int(whole) * 100 + int((frac + "00")[:2])
    if negative and not allow_negative:
        raise AccountingError(f"T+ 对账报表第 {row_no} 行{label}不能为负数", 422)
    return -cents if negative else cents


def parse_tplus_report(content: str) -> list[dict]:
    """Parse the standard T+ trial-balance report CSV into per-account rows."""
    text = (content or "").lstrip("\ufeff")
    if not text.strip():
        raise AccountingError("T+ 对账报表内容为空", 422)
    if "\x00" in text:
        raise AccountingError("T+ 对账报表包含非法空字符", 422)
    reader = csv.reader(io.StringIO(text))
    try:
        rows = list(reader)
    except csv.Error as exc:
        raise AccountingError(f"T+ 对账报表 CSV 解析失败：{exc}", 422) from exc
    if not rows:
        raise AccountingError("T+ 对账报表内容为空", 422)
    header = [cell.strip() for cell in rows[0]]
    if header != REPORT_HEADERS:
        raise AccountingError(
            "T+ 对账报表表头不符合标准模板：须为 科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额",
            422,
        )
    parsed: dict[str, dict] = {}
    for offset, raw in enumerate(rows[1:], start=2):
        if not any((cell or "").strip() for cell in raw):
            continue
        if len(raw) != len(REPORT_HEADERS):
            raise AccountingError(
                f"T+ 对账报表第 {offset} 行列数应为 {len(REPORT_HEADERS)} 列", 422
            )
        cells = [cell.strip() for cell in raw]
        code, name = cells[0], cells[1]
        if not code or len(code) > 40:
            raise AccountingError(f"T+ 对账报表第 {offset} 行科目编码无效", 422)
        if not name or len(name) > 100:
            raise AccountingError(f"T+ 对账报表第 {offset} 行科目名称无效", 422)
        if code in parsed:
            raise AccountingError(f"T+ 对账报表第 {offset} 行科目编码重复：{code}", 422)
        parsed[code] = {
            "code": code,
            "name": name,
            "opening_cents": parse_cents(cells[2], "期初余额", offset, allow_negative=True),
            "debit_cents": parse_cents(cells[3], "借方发生额", offset, allow_negative=False),
            "credit_cents": parse_cents(cells[4], "贷方发生额", offset, allow_negative=False),
            "closing_cents": parse_cents(cells[5], "期末余额", offset, allow_negative=True),
        }
    if not parsed:
        raise AccountingError("T+ 对账报表没有科目数据行", 422)
    return [parsed[code] for code in sorted(parsed)]


def field_label(field_name: str) -> str:
    return _FIELD_LABELS.get(field_name, field_name)


def diff_trace_summary(trace: list[dict]) -> str:
    parts = []
    for item in trace or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "voucher":
            parts.append(
                f"凭证{item.get('voucher_type', '')}-{item.get('voucher_no', '')}"
                f"({item.get('voucher_date', '')})"
            )
        elif item.get("type") == "opening_line":
            parts.append(f"期初行{item.get('line_no', '')}")
    return "；".join(parts)


def build_diff_report_csv(run: dict, differences: list[dict]) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(DIFF_REPORT_HEADERS)
    for index, diff in enumerate(differences, start=1):
        trace = diff.get("trace") or []
        writer.writerow(
            [
                str(index),
                diff["account_code"],
                diff.get("our_account_name") or diff.get("tplus_account_name") or "",
                DIFF_CATEGORY_LABELS.get(diff["category"], diff["category"]),
                field_label(diff.get("field_name") or ""),
                "" if diff.get("our_cents") is None else str(diff["our_cents"]),
                "" if diff.get("tplus_cents") is None else str(diff["tplus_cents"]),
                str(diff.get("diff_cents", 0)),
                "是" if diff.get("blocking") else "否",
                diff.get("message", ""),
                diff_trace_summary(trace),
            ]
        )
    return "\ufeff" + output.getvalue()
