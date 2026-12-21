"""T+ 填制凭证原表的文件内核对。结果不参与迁移、复核和过账。"""

import re

from ..accounting.domain import AccountingError
from ..import_wizard.parser import convert_date
from .normalization import AUX_KINDS, MAX_LINES, _aux, signed_cents

REQUIRED = {"制单日期", "凭证字号", "科目编码", "摘要", "借方", "贷方"}
WORD = re.compile(r"([^\d\s\-]{1,16})\s*-\s*([0-9]{1,32})号?")


# Independent columns are mandatory for an actual import. A displayed
# voucher number or a row position cannot substitute for a source key.
SOURCE_FIELDS = {
    "external_id": ("原凭证 ID", "原凭证ID", "凭证ID", "external_id", "voucher_id"),
    "status": ("原凭证状态", "凭证状态", "状态", "status"),
    "ordinal": ("分录序号", "行号", "ordinal"),
    "voucher_type": ("凭证字", "凭证类别", "voucher_type"),
    "number": ("凭证号", "number"),
}


def source_columns(headers):
    return {
        key: [headers.index(h) for h in names if h in headers]
        for key, names in SOURCE_FIELDS.items()
    }


def import_problem(table, check, columns):
    if check["issues"]:
        return check["issues"][0]
    missing = [k for k in check["missing"] if k in {names[0] for names in SOURCE_FIELDS.values()}]
    if missing:
        return "请补充原系统字段：" + "、".join(missing)
    headers = table["headers"]
    for field, names in SOURCE_FIELDS.items():
        if columns.get(field) not in source_columns(headers)[field]:
            return f"请将{names[0]}对应原系统独立列"
    for field, header in (
        ("date", "制单日期"),
        ("account_code", "科目编码"),
        ("description", "摘要"),
        ("debit", "借方"),
        ("credit", "贷方"),
    ):
        if columns.get(field) != headers.index(header):
            return f"请将{header}对应已核对的原表列"
    if check["negative"] and "is_reversal" not in columns:
        return "请补充并对应负数分录的红冲依据"
    if check["with_auxiliary"]:
        for row, values in zip(table["positions"], table["rows"], strict=True):
            if not values[headers.index("辅助项")].strip():
                continue
            try:
                codes = (
                    _aux(values[columns["auxiliaries"]].strip())
                    if "auxiliaries" in columns
                    else {
                        field: values[columns[field]].strip()
                        for field in AUX_KINDS
                        if field in columns and values[columns[field]].strip()
                    }
                )
            except (AccountingError, ValueError):
                codes = {}
            if not codes:
                return f"第 {row} 行含辅助项，须提供对应的辅助档案编码"
    return None


def _format(total):
    return f"{'-' if total < 0 else ''}{abs(total) // 100}.{abs(total) % 100:02d}"


def recognized(table):
    return REQUIRED.issubset(table.get("headers", ()))


def analyze(table, start, end):
    if not recognized(table):
        raise AccountingError(
            "请选择含制单日期、凭证字号、科目编码、摘要、借方和贷方的 T+ 填制凭证表", 422
        )
    headers = table["headers"]
    groups, issues, accounts, periods = {}, [], set(), set()
    count = negative = auxiliary = debit = credit = 0
    indices = source_columns(headers)
    absent, by_group, by_id = set(), {}, {}
    for field, idx in indices.items():
        if len(idx) > 1:
            issues.append(f"{SOURCE_FIELDS[field][0]}存在多列，请保留唯一来源")
    last = None
    footer = False
    positions = table["positions"]
    if any(left >= right for left, right in zip(positions, positions[1:])):
        raise AccountingError("原表行号顺序异常，请按原始行序重新导出", 422)
    for row, values in zip(positions, table["rows"], strict=True):
        item = dict(zip(headers, values, strict=True))
        date = item["制单日期"].strip()
        try:
            d, c = (signed_cents(item[name].strip() or "0", True) for name in ("借方", "贷方"))
            if date.replace(" ", "") in {"合计", "总计"}:
                if row != positions[-1] or any(
                    v.strip() for k, v in item.items() if k not in {"制单日期", "借方", "贷方"}
                ):
                    raise ValueError("合计行位置或内容异常，不能跳过明细")
                footer = True
                if (
                    not item["借方"].strip()
                    or not item["贷方"].strip()
                    or (debit, credit) != (d, c)
                ):
                    issues.append(f"第 {row} 行合计与明细不符")
                continue
            date = convert_date(
                date, "excel_serial" if re.fullmatch(r"[0-9]{5}(?:\.0+)?", date) else "ymd"
            )
            period = date[:7]
            if not start <= period <= end:
                raise ValueError("不在所选账套月份或项目期间内，请核对日期")
            periods.add(period)
            match = WORD.fullmatch(item["凭证字号"].strip())
            if not match:
                raise ValueError("凭证字号应为凭证字-数字")
            word, number = match.groups()
            key = (period, word, number)
            account = item["科目编码"].strip()
            if not account:
                raise ValueError("科目编码为空")
            accounts.add(account)
            if bool(d) == bool(c):
                raise ValueError("借方或贷方应且仅应有一方为非零金额")
            total = (
                signed_cents(item["凭证总金额"], True)
                if item.get("凭证总金额", "").strip()
                else None
            )
        except ValueError as error:
            raise AccountingError(f"第 {row} 行：{error}", 422) from None
        if key not in groups:
            groups[key] = dict(
                word=word,
                number=number,
                start=row,
                date=date,
                total=total,
                debit=0,
                credit=0,
                lines=0,
            )
        elif last != key:
            issues.append(f"第 {row} 行凭证字号不连续，需确认是否重号")
        group = groups[key]
        native = {
            field: values[idx[0]].strip() if len(idx) == 1 else "" for field, idx in indices.items()
        }
        for field, value in native.items():
            if not value:
                absent.add(field)
        if native["voucher_type"] and native["voucher_type"] != word:
            issues.append(f"第 {row} 行凭证字与凭证字号不一致")
        if native["number"] and native["number"] != number:
            issues.append(f"第 {row} 行凭证号与凭证字号不一致")
        if native["ordinal"] and native["ordinal"] != str(group["lines"] + 1):
            issues.append(f"第 {row} 行分录序号重复、缺失或乱序")
        identity = (native["external_id"], native["status"])
        if by_group.setdefault(key, identity) != identity:
            issues.append(f"第 {row} 行原凭证 ID 或状态与同组分录不一致")
        if identity[0] and by_id.setdefault((period, identity[0]), key) != key:
            issues.append(f"第 {row} 行原凭证 ID 对应多个凭证字号")
        if (group["date"], group["total"]) != (date, total):
            issues.append(f"第 {row} 行同一凭证日期或总金额不一致")
        group["end"] = row
        group["lines"] += 1
        group["debit"] += d
        group["credit"] += c
        debit += d
        credit += c
        count += 1
        negative += int(d < 0 or c < 0)
        auxiliary += int(bool(item.get("辅助项", "").strip()))
        last = key
    if not count:
        raise AccountingError("没有可核对的凭证分录", 422)
    balanced = zero_net = 0
    for group in groups.values():
        d, c = group["debit"], group["credit"]
        group["balanced"] = d == c
        balanced += int(d == c)
        zero_net += int(d == c == 0)
        if d != c:
            issues.append(f"第 {group['start']} 行起的凭证借贷不平")
        if group["lines"] > MAX_LINES:
            issues.append(f"第 {group['start']} 行起的分录数超过 {MAX_LINES}，请保留整张凭证核实")
        total = group.pop("total")
        if total is not None and total != d:
            issues.append(f"第 {group['start']} 行起的凭证总金额与明细不符")
        group.update(debit=_format(d), credit=_format(c))
    # Blank reviewer cells, presentation numbers and spreadsheet row numbers
    # never establish status, native IDs or stable line identities.
    missing = [names[0] for field, names in SOURCE_FIELDS.items() if field in absent]
    if negative:
        missing.append("负数分录的红冲依据")
    if auxiliary:
        missing.append("辅助项与档案对应关系")
    return dict(
        period=" / ".join(sorted(periods)),
        lines=count,
        vouchers=len(groups),
        max_lines=max(g["lines"] for g in groups.values()),
        accounts=len(accounts),
        with_auxiliary=auxiliary,
        negative=negative,
        zero_net=zero_net,
        debit=_format(debit),
        credit=_format(credit),
        balanced=balanced,
        footer=footer,
        missing=missing,
        issues=issues[:100],
        issue_count=len(issues),
        groups=list(groups.values()),
    )
