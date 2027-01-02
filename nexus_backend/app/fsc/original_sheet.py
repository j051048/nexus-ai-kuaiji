"""Read-only reconciliation of one original industry sheet. No executable mappings."""

from hashlib import sha256
import re

from ..accounting.domain import AccountingError
from ..accounting.invariants import MAX_CENTS, import_money_cents
from ..import_wizard.parser import convert_date, parse_original_rows
from .industry_period import (
    COLUMNS,
    DIMENSIONS_EXTRA,
    OPTIONAL_COLUMNS,
    HOSPITAL_KINDS,
    SCHEDULES,
    period_line,
    period_summary,
)
from .privacy import find_patient_privacy
from .sheet_preamble import CNY_UNITS, reject_cell, validate_preamble

VERSION = "industry-sheet-v1"
DIMENSIONS = {
    **DIMENSIONS_EXTRA,
    "taxi": ("车牌号",),
    "property": ("小区", "收费项目", "收款方式"),
    "hospital": ("科室", "就诊类型", "结算类型"),
    "media": ("项目编号",),
    "management": ("部门", "关联方"),
}
FIELDS = {
    "日期": ("业务日期", "发生日期", "记账日期", "收款日期", "交易日期", "结算日期", "收费日期"),
    "金额": ("金额(元)", "实收金额", "收款金额", "交易金额", "费用金额", "本期金额", "收入金额"),
    "单据号": ("单号", "流水号", "业务单号", "单据编号"),
    "单位名称": ("公司名称", "核算单位", "所属公司"),
    "币种": ("货币",),
    "方向": ("收支方向",),
    "车牌号": ("车牌号码", "车牌", "车辆号牌"),
    "小区": ("小区名称",),
    "收费项目": ("费项", "收费项目名称"),
    "收款方式": ("支付方式",),
    "科室": ("科室名称",),
    "就诊类型": ("门诊/住院",),
    "结算类型": ("结算方式", "医保/自费"),
    "项目编号": ("项目号", "项目编码", "广告项目号"),
    "部门": ("所属部门", "部门名称"),
    "关联方": ("关联单位", "关联方名称"),
    "摘要": ("说明", "业务摘要"),
}
HEADINGS = {label: key for key, aliases in FIELDS.items() for label in (key, *aliases)}
# Decode full-width presentation characters only. Compatibility normalization
# would silently turn circled numbers and superscripts into money.
WIDTH = str.maketrans("０１２３４５６７８９（）．，：－＋", "0123456789().,:-+")
SUB = {"小计", "本页小计"}
TOTAL = {"合计", "总计", "本月合计"}
GROSS = {"收入合计", "支出合计"}
PLATE = re.compile(
    r"(?<![A-Z0-9])[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼][A-Z][·. ]?[A-Z0-9]{5,6}(?![A-Z0-9])"
)
# Only aggregate codes/approved department labels. No untrusted free text in a hospital result.
AGGREGATE = {
    "类别": {"药品", "耗材"},
    "科室": {
        "内科",
        "外科",
        "妇产科",
        "儿科",
        "口腔科",
        "皮肤科",
        "眼科",
        "耳鼻喉科",
        "中医科",
        "急诊科",
        "康复科",
        "放射科",
        "检验科",
        "全科医学科",
        "骨科",
        "药剂科",
    },
    "就诊类型": {"门诊", "住院", "急诊"},
    "结算类型": {"医保", "自费", "职工医保", "居民医保", "异地医保"},
}


def _fail(line, reason):
    raise AccountingError(f"第 {line} 行{reason}，请核对原表后重新上传")


def _header(rows, positions, recipe, company, period, sheet):
    for i, row in enumerate(rows[:10]):
        fields = [HEADINGS.get(value, value) for value in row]
        if "金额" in fields and "日期" in fields:
            validate_preamble(rows[:i], positions[:i], sheet, recipe, company, period, VERSION)
            if recipe == "management" and {"实收金额", "收款金额", "收入金额"}.intersection(row):
                _fail(positions[i], "不能用收入或收款列登记管理费用，请上传费用明细")
            if recipe in COLUMNS and any(
                key == "金额" and raw not in {"金额", "金额(元)"} for raw, key in zip(row, fields)
            ):
                _fail(positions[i], "请使用明确的金额列，不能将实收或本期金额当作合同额或应收额")
            if {"借贷方向", "借方金额", "贷方金额", "支出金额", "借贷标志", "收入支出"} & set(
                fields
            ):
                _fail(positions[i], "存在独立借贷或收支列，请使用对应的银行流水模板核对")
            if "" in fields or len(set(fields)) != len(fields):
                _fail(positions[i], "表头为空或重复，请检查金额等字段")
            if recipe in HOSPITAL_KINDS and set(fields) - {
                *DIMENSIONS[recipe],
                *COLUMNS.get(recipe, ()),
                "日期",
                "金额",
                "单位名称",
                "币种",
            }:
                _fail(positions[i], "只能包含科室汇总列")
            for key in (*DIMENSIONS[recipe], *COLUMNS.get(recipe, ())):
                if key not in fields and not (recipe == "taxi" and "摘要" in fields):
                    _fail(positions[i], f"缺少{key}列")
            return i, fields
    raise AccountingError("前 10 行未找到日期和金额列，请检查表格类型与原表表头")


def _dimensions(recipe, row, line):
    if recipe in {"taxi", "taxi_ledger"}:
        value = row.get("车牌号") or row.get("摘要", "")
        match = PLATE.findall(value.upper())
        if len(match) != 1 or (row.get("车牌号") and match[0] != value.upper()):
            _fail(line, "车牌未识别或不唯一")
        plate = re.sub(r"[·. ]", "", match[0])
        if any(
            re.sub(r"[·. ]", "", other) != plate
            for other in PLATE.findall(row.get("摘要", "").upper())
        ):
            _fail(line, "摘要与车牌列不一致")
        return (plate,)
    keys = DIMENSIONS[recipe]
    for key in keys:
        value = row[key]
        if not value or len(value) > 80 or value.startswith(("-", "+")):
            _fail(line, f"{key}缺失或格式不符")
        if recipe in HOSPITAL_KINDS and value not in AGGREGATE[key]:
            _fail(line, f"{key}不在允许的汇总范围内")
    return tuple(row[key] for key in keys)


def _amount(row, line, recipe, sheet, column):
    try:
        cents = import_money_cents(row["金额"], allow_grouping=True, signed=True)
    except ValueError:
        reject_cell(sheet, line, column, "金额格式无效，须精确到分")
    direction = row.get("方向", "")
    if recipe == "management" and direction in {"支出", "付款"}:
        # The expense amount is the debit, not a signed bank movement.
        return cents
    if direction in {"退费", "退款", "支出", "付款"}:
        return -abs(cents)
    if direction and (direction not in {"收入", "收款"} or cents < 0):
        _fail(line, "金额与收支方向不明确")
    return cents


def _date(row, period, line, excel, sheet, column):
    value = row["日期"]
    if re.fullmatch(r"\d{8}", value):
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    mode = "excel_serial" if excel and re.fullmatch(r"\d{5}(?:\.0+)?", value) else "ymd"
    try:
        day = convert_date(value, mode)
    except (ValueError, OverflowError):
        reject_cell(sheet, line, column, "日期无效")
    if day[:7] != period:
        reject_cell(sheet, line, column, "日期不在所选账套期间内", day)
    return day


def add_contribution(groups, keys, line, cents):
    group = groups.setdefault(
        tuple(keys), {"keys": list(keys), "count": 0, "total_cents": 0, "lines": []}
    )
    group["lines"].append(line)
    group["count"] += 1
    group["total_cents"] += cents
    if abs(group["total_cents"]) > MAX_CENTS:
        _fail(line, "分组汇总金额超出范围")


def header_keys(rows):
    for row in rows[:10]:
        keys = tuple(HEADINGS.get(cell, cell) for cell in row)
        if "金额" in keys and "日期" in keys:
            return keys
    return ()


def identify_recipe(fields):
    common = {"日期", "金额", "单据号", "单位名称", "币种", "方向", "摘要"}
    matches = []
    for name, dimensions in DIMENSIONS.items():
        required = set(dimensions) | set(COLUMNS.get(name, ()))
        if required <= fields <= required | common | OPTIONAL_COLUMNS.get(name, set()):
            matches.append(name)
    if len(matches) != 1:
        raise AccountingError("表头不能唯一确定资料类型，请按原表类别单独核对", 422)
    return matches[0]


def check_sheet(recipe, period, company, filename, media_type, data, *, detection=None):
    if recipe != "auto" and recipe not in DIMENSIONS:
        raise AccountingError("请选择支持的原表类别")
    try:
        raw, positions, merges, sheet, encoding = parse_original_rows(filename, media_type, data)
    except AccountingError as exc:
        if recipe == "auto":
            raise AccountingError("无法解析原表，请核对文件格式并移除公式", exc.status) from None
        if recipe in HOSPITAL_KINDS:
            raise AccountingError(
                "医院只接收单工作表的科室汇总，请核对格式并移除公式", exc.status
            ) from None
        raise
    rows = [[cell.translate(WIDTH).strip() for cell in row] for row in raw]
    # Inspect even titles, notes and subtotal cells before dropping anything.
    if find_patient_privacy([filename, sheet]) or any(
        find_patient_privacy({cell: cell for cell in row}) for row in rows
    ):
        raise AccountingError("原表含敏感信息，请仅上传脱敏的业务汇总")
    for line, values in zip(positions, rows):
        if any(v.startswith(("=", "@")) or re.search(r"[\x00-\x1f]", v) for v in values):
            _fail(line, "含公式标记或控制字符")
    company = company.translate(WIDTH).strip()
    if recipe == "auto":
        keys = header_keys(rows)
        recipe = identify_recipe(set(keys))
        if detection is not None:
            detection["keys"] = keys
    start, fields = _header(rows, positions, recipe, company, period, sheet)
    columns = {key: index for index, key in enumerate(fields, 1)}
    display = "科室汇总" if recipe in HOSPITAL_KINDS else sheet
    known = {"日期", "金额", "单据号", "单位名称", "币种", "方向", "摘要", *DIMENSIONS[recipe]}
    known.update(COLUMNS.get(recipe, ()))
    known.update(OPTIONAL_COLUMNS.get(recipe, ()))
    identities = set()
    blocker = "表内含未映射的字段，请分开核算" if set(fields) - known else ""
    schedule_issue = ""
    if any(
        end >= positions[start] or end < begin or last < first for begin, first, end, last in merges
    ):
        raise AccountingError("表头或明细存在合并区域，无法确定每行归属")
    details, checks, groups, seen = [], [], {}, set()
    gross_checks = set()
    inflow = outflow = 0
    unnumbered = {}
    total = segment = segment_count = 0
    checked = False
    for line, values in zip(positions[start + 1 :], rows[start + 1 :]):
        if checked:
            _fail(line, "出现在合计之后")
        if len(values) > len(fields) or (encoding != "XLSX" and len(values) != len(fields)):
            _fail(line, "列数与表头不符")
        row = dict(zip(fields, values + [""] * (len(fields) - len(values))))
        if row.get("单位名称") and row["单位名称"] != company:
            reject_cell(display, line, columns["单位名称"], "单位与当前账套不符")
        if row.get("币种") and row["币种"] not in CNY_UNITS:
            reject_cell(display, line, columns["币种"], "币种不符，仅支持人民币元")
        markers = [v for v in values if v in SUB | TOTAL | GROSS]
        if gross_checks and not (set(markers) & (GROSS | TOTAL)):
            _fail(line, "收支合计之后不应再有明细或小计")
        if markers:
            if len(markers) != 1 or [v for k, v in row.items() if v and k != "金额"] != markers:
                _fail(line, "汇总标记与明细字段混用")
            label = markers[0]
            part = label in SUB
            if not (segment_count if part else details):
                _fail(line, "汇总行缺少对应明细")
            cents = _amount(row, line, recipe, display, columns["金额"])
            if label in GROSS:
                # Only cash collections have an unambiguous signed flow. A
                # contract value, expense debit or receivable is not cash.
                if recipe not in {"taxi", "property"}:
                    _fail(line, "本表不适用收支合计")
                if label in gross_checks:
                    _fail(line, f"{label}重复")
                gross_checks.add(label)
                expected = inflow if label == "收入合计" else outflow
            else:
                expected = segment if part else total
            delta = cents - expected
            if delta:
                reject_cell(
                    display, line, columns["金额"], f"{label}与明细差额 {delta:+d} 分", row["金额"]
                )
            checks.append({"line": line, "label": label, "total_cents": cents})
            segment = segment_count = 0
            checked = label in TOTAL
            continue
        for key in ("单位名称", "币种", "方向", "单据号"):
            if key in fields and not row[key]:
                _fail(line, f"{key}为空")
        day = _date(row, period, line, encoding == "XLSX", display, columns["日期"])
        external = row.get("单据号", f"row-{line}")
        # Use the same case-insensitive identity as the cross-batch check.
        if external.casefold() in seen or len(external) > 100 or external.startswith(("+", "-")):
            reject_cell(display, line, columns["单据号"], "单据号重复或格式错误")
        seen.add(external.casefold())
        keys = _dimensions(recipe, row, line)
        cents = _amount(row, line, recipe, display, columns["金额"])
        if recipe == "taxi" and "单据号" not in fields:
            first = unnumbered.setdefault((day, keys, cents), line)
            if first != line:
                _fail(line, f"与第 {first} 行车牌、日期和金额相同，请核实并提供不同单据号")
        if recipe == "management" and row.get("方向") in {"收入", "收款"}:
            blocker = f"第 {line} 行的收支方向与管理费用不符"
        if recipe in {"property", "property_prepaid"}:
            item = re.sub(r"\s+", "", row["收费项目"])
            if any(x in item for x in ("代收", "水费", "电费", "押金", "保证金")):
                blocker = f"第 {line} 行代收款或押金不适用物业收入核算，请分开核对"
            elif recipe == "property" and "预收" in item:
                blocker = f"第 {line} 行是预收款，请改用物业预收摊销核对"
        if cents <= 0 and not blocker:
            blocker = f"第 {line} 行含退费、冲销或非正金额，请单独核算"
        details.append({"line": line, "external_id": external, "date": day, "amount_cents": cents})
        if recipe in COLUMNS:
            try:
                info = period_line(recipe, row, cents, period)
            except ValueError as exc:
                _fail(line, str(exc))
            identity = None
            if recipe in SCHEDULES:
                identity = (
                    row["项目编号"]
                    if recipe == "media_schedule"
                    else (row["合同号"], row["收费项目"])
                )
                if info.get("issue"):
                    # 退款要进入巡检，但不能掩盖混入代收款等禁止登记的错误。
                    schedule_issue = info["issue"]
            elif recipe == "media_followup":
                if blocker:
                    _fail(line, blocker)
                identity = row["项目编号"].casefold()
            elif recipe in HOSPITAL_KINDS:
                identity = keys if recipe == "hospital_stock" else (day, keys)
            else:
                if recipe == "taxi_ledger":
                    identity = (keys, info["contract"], info["due_date"])
                blocker = "本表仅用于核对，不能将应收或代收款直接确认为收入"
            if identity is not None:
                if identity in identities:
                    _fail(line, "项目、合同明细或科室汇总重复")
                identities.add(identity)
            details[-1]["industry"] = info
        add_contribution(groups, keys, line, cents)
        total += cents
        segment += cents
        segment_count += 1
        inflow += max(cents, 0)
        outflow += max(-cents, 0)
        if max(abs(total), abs(segment), inflow, outflow) > MAX_CENTS:
            _fail(line, "汇总金额超出范围")
    if gross_checks and gross_checks != GROSS:
        _fail(checks[-1]["line"], f"缺少{next(iter(GROSS - gross_checks))}")
    if not details or len(details) > 5000:
        raise AccountingError("每次核对须有 1 至 5,000 行明细")
    if recipe in {"property", "property_prepaid"} and len({key[1:] for key in groups}) > 1:
        blocker = "收费项目或收款方式不同，请分开核算"
    if len(groups) > 1000:
        blocker = "超过 1,000 组，请核对汇总维度"
    invalid_property = recipe in {"property", "property_prepaid"} and bool(blocker)
    blocker = blocker or schedule_issue
    if recipe == "media_followup":
        blocker = "结项补票与回款只更新项目核对记录，不重复生成收入凭证"
    return {
        **period_summary(recipe, details, groups.values()),
        **({"registration_blocker": blocker} if invalid_property else {}),
        **({"voucher_blocker": blocker} if blocker and recipe not in HOSPITAL_KINDS else {}),
        "recipe": recipe,
        "version": VERSION,
        "dimensions": list(DIMENSIONS[recipe]),
        "sheet": sheet if recipe not in HOSPITAL_KINDS else "科室汇总",
        "encoding": encoding,
        "sha256": sha256(data).hexdigest(),
        "header_line": positions[start],
        "verified": checked,
        "total_cents": total,
        "groups": list(groups.values()),
        "checks": checks,
        "detail_count": len(details),
        "details": details,
        "company_column": "单位名称" in fields,
    }
