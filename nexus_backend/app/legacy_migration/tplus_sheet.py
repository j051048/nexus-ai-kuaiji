"""T+ 填制凭证原表的文件内核对。结果不参与迁移、复核和过账。"""

import re

from ..accounting.domain import AccountingError
from ..import_wizard.parser import convert_date
from .normalization import MAX_LINES, signed_cents

REQUIRED = {"制单日期", "凭证字号", "科目编码", "摘要", "借方", "贷方"}
WORD = re.compile(r"([^\d\s\-]{1,16})\s*-\s*([0-9]{1,32})号?")


def _format(total):
    return f"{'-' if total < 0 else ''}{abs(total) // 100}.{abs(total) % 100:02d}"


def recognized(table):
    return REQUIRED.issubset(table.get("headers", ()))


def analyze(table, start, end):
    if not recognized(table):
        raise AccountingError("请选择含制单日期、凭证字号、科目编码、摘要、借方和贷方的 T+ 填制凭证表", 422)
    headers = table["headers"]
    groups, issues, accounts, periods = {}, [], set(), set()
    count = negative = auxiliary = debit = credit = 0
    last = None
    footer = False
    positions = table["positions"]
    if any(left >= right for left, right in zip(positions, positions[1:])):
        raise AccountingError("原表行号顺序异常，请按原始行序重新导出",422)
    for row, values in zip(positions, table["rows"], strict=True):
        item = dict(zip(headers, values, strict=True))
        date = item["制单日期"].strip()
        try:
            d,c = (signed_cents(item[name].strip() or "0", True) for name in ("借方","贷方"))
            if date.replace(" ", "") in {"合计","总计"}:
                if row!=positions[-1] or any(v.strip() for k,v in item.items() if k not in {"制单日期","借方","贷方"}):
                    raise ValueError("合计行位置或内容异常，不能跳过明细")
                footer=True
                if not item["借方"].strip() or not item["贷方"].strip() or (debit, credit)!=(d,c):
                    issues.append(f"第 {row} 行合计与明细不符")
                continue
            date=convert_date(date, "excel_serial" if re.fullmatch(r"[0-9]{5}(?:\.0+)?",date) else "ymd")
            period=date[:7]
            if not start <= period <= end:
                raise ValueError("不在所选账套月份或项目期间内，请核对日期")
            periods.add(period)
            match = WORD.fullmatch(item["凭证字号"].strip())
            if not match:
                raise ValueError("凭证字号应为凭证字-数字")
            word,number=match.groups()
            key=(period,word,number)
            account=item["科目编码"].strip()
            if not account:
                raise ValueError("科目编码为空")
            accounts.add(account)
            if bool(d)==bool(c):
                raise ValueError("借方或贷方应且仅应有一方为非零金额")
            total=signed_cents(item["凭证总金额"],True) if item.get("凭证总金额","").strip() else None
        except ValueError as error:
            raise AccountingError(f"第 {row} 行：{error}",422) from None
        if key not in groups:
            groups[key]=dict(word=word,number=number,start=row,date=date,total=total,debit=0,credit=0,lines=0)
        elif last!=key:
            issues.append(f"第 {row} 行凭证字号不连续，需确认是否重号")
        group=groups[key]
        if (group["date"],group["total"])!=(date,total):
            issues.append(f"第 {row} 行同一凭证日期或总金额不一致")
        group["end"]=row
        group["lines"]+=1
        group["debit"]+=d
        group["credit"]+=c
        debit+=d
        credit+=c
        count+=1
        negative+=int(d<0 or c<0)
        auxiliary+=int(bool(item.get("辅助项","").strip()))
        last=key
    if not count:
        raise AccountingError("没有可核对的凭证分录",422)
    balanced=zero_net=0
    for group in groups.values():
        d,c=group["debit"],group["credit"]
        group["balanced"]=d==c
        balanced+=int(d==c)
        zero_net+=int(d==c==0)
        if d!=c:
            issues.append(f"第 {group['start']} 行起的凭证借贷不平")
        if group["lines"]>MAX_LINES:
            issues.append(f"第 {group['start']} 行起的分录数超过 {MAX_LINES}，请保留整张凭证核实")
        total=group.pop("total")
        if total is not None and total!=d:
            issues.append(f"第 {group['start']} 行起的凭证总金额与明细不符")
        group.update(debit=_format(d),credit=_format(c))
    # Blank reviewer cells, presentation numbers and spreadsheet row numbers
    # never establish status, native IDs or stable line identities.
    missing=[]
    for label, aliases in [
        ("原凭证 ID", ("原凭证 ID","原凭证ID","external_id")),
        ("原凭证状态", ("原凭证状态","凭证状态","status")),
        ("分录序号", ("分录序号","ordinal")),
    ]:
        if not any(alias in headers and all(r[headers.index(alias)].strip() for r in table["rows"][:count]) for alias in aliases):
            missing.append(label)
    if negative:
        missing.append("负数分录的红冲依据")
    if auxiliary:
        missing.append("辅助项与档案对应关系")
    return dict(period=" / ".join(sorted(periods)), lines=count, vouchers=len(groups),
                max_lines=max(g["lines"] for g in groups.values()), accounts=len(accounts),
                with_auxiliary=auxiliary, negative=negative, zero_net=zero_net,
                debit=_format(debit),credit=_format(credit), balanced=balanced, footer=footer,
                missing=missing, issues=issues[:100], issue_count=len(issues),groups=list(groups.values()))
