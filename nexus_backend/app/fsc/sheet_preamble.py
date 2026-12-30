"""Validate exported headings against the selected book before reading detail rows."""

from datetime import datetime
import re

from ..accounting.domain import AccountingError
from ..import_wizard.parser import convert_date
from .industry_period import HOSPITAL_KINDS


CNY_UNITS = {"人民币", "人民币元", "RMB", "CNY", "元"}
_FIELDS = {
    label: key
    for key, aliases in {
        "单位名称": ("公司名称", "核算单位", "所属公司", "单位", "公司"),
        "统计期间": ("会计期间", "所属期间", "统计月份", "期间", "账期"),
        "币种": ("货币", "金额单位"),
        "制表人": (),
        "导出时间": ("导出日期",),
        "原表类型": (),
        "模板版本": (),
    }.items()
    for label in (key, *aliases)
}
_TITLE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9 ()/.-]{1,68}(?:表|清单|明细)")
_MONTH = re.compile(r"([0-9]{4})(?:年([0-9]{1,2})月|[-/.]([0-9]{1,2})(?![0-9]))")
_DAY = re.compile(r"[0-9]{4}(?:年[0-9]{1,2}月[0-9]{1,2}日|([-/.])[0-9]{1,2}\1[0-9]{1,2})")


def reject_cell(sheet, line, column, reason, value=""):
    # Never reflect untrusted free text, identifiers or a worker's name.
    safe_number = re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,2})?", value)
    shown = f"（原值 {value}）" if safe_number or _DAY.fullmatch(value) else ""
    raise AccountingError(
        f"工作表「{sheet}」第 {line} 行第 {column} 列{reason}{shown}，请出纳核对原表后重新上传"
    )


def _month(match):
    return f"{match[1]}-{int(match[2] or match[3]):02d}"


def _period_matches(value, period):
    month = _MONTH.fullmatch(value)
    if month:
        return _month(month) == period
    bounds = [side.strip() for side in value.split("至")]
    if len(bounds) != 2 or not all(_DAY.fullmatch(side) for side in bounds):
        return False
    try:
        start, end = (convert_date(side, "ymd") for side in bounds)
    except ValueError:
        return False
    return start <= end and start[:7] == end[:7] == period


def _export_time(value):
    day, _, time = value.partition(" ")
    if not _DAY.fullmatch(day):
        return False
    try:
        convert_date(day, "ymd")
        if time:
            datetime.strptime(time, "%H:%M:%S" if time.count(":") == 2 else "%H:%M")
    except ValueError:
        return False
    return True


def validate_preamble(rows, positions, sheet, recipe, company, period, version):
    """Every nonempty preamble cell needs an explicit meaning. Never log free text."""
    hospital = recipe in HOSPITAL_KINDS
    display = "科室汇总" if hospital else sheet
    seen = set()
    for values, line in zip(rows, positions):
        cells = [(n, v) for n, v in enumerate(values, 1) if v]

        def reject(column, reason):
            reject_cell(display, line, column, reason)

        if cells and _TITLE.fullmatch(cells[0][1]) and (not hospital or len(cells) == 1):
            column, text = cells[0]
            label = re.sub(r"\s+", "", text)
            name = re.sub(r"\s+", "", company)
            if any(_month(m) != period for m in _MONTH.finditer(label)) or any(
                year != period[:4] for year in re.findall(r"([0-9]{4})年", label)
            ):
                reject(column, "标题中的期间与当前账套不符")
            if not label.startswith(name):
                prefix = _MONTH.match(label) or re.match(r"[0-9]{4}年", label)
                if prefix:
                    label = label[prefix.end() :]
            label = label.removeprefix(name)
            if re.search(r"公司|医院|集团|企业|事务所", label):
                reject(column, "标题中的单位与当前账套不符或无法确认")
            if re.search(r"千元|万元|亿元|美元|欧元|港元|日元|USD|EUR|HKD|JPY", label, re.I):
                reject(column, "标题中的币种或金额单位不符，仅支持人民币元")
            cells = cells[1:]

        # A labelled value may occupy one cell or a pair of adjacent cells.
        entries = iter(cells)
        for column, cell in entries:
            label, _, value = cell.partition(":")
            key = _FIELDS.get(label.strip())
            if not key or (hospital and (key != "单位名称" or len(cells) != 1)):
                reject(column, "表头前存在无法核实的内容")
            if key in seen:
                reject(column, f"{key}重复")
            seen.add(key)
            value = value.strip()
            if not value:
                next_cell = next(entries, None)
                if not next_cell or next_cell[0] != column + 1:
                    reject(column, f"{key}缺少内容")
                column, value = next_cell
            if key == "单位名称" and value != company:
                reject(column, "单位与当前账套不符")
            if key == "统计期间" and not _period_matches(value, period):
                shown = f"（{value}）" if _MONTH.fullmatch(value) else ""
                reject(column, f"统计期间{shown}与当前账套不符")
            if key == "币种" and value not in CNY_UNITS:
                reject(column, "币种不符，仅支持人民币元")
            if key == "制表人" and (
                not re.fullmatch(r"[\u4e00-\u9fff]{2,4}", value)
                or re.search(r"公司|医院|集团|企业|金额|合计|小计|期间|币种", value)
                or value in _FIELDS
            ):
                reject(column, "制表人无法确认")
            if key == "导出时间" and not _export_time(value):
                reject(column, "导出时间无效")
            if key == "原表类型" and value != recipe:
                reject(column, "原表类型与所选来源不符")
            if key == "模板版本" and value != version:
                reject(column, "模板版本不符，请先核对来源配置")
