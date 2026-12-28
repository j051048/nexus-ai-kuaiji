"""Bounded CSV and XLSX parsing; no formulas, external resources or rounding."""

import csv
import io
import re
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

from ..accounting.domain import AccountingError
from ..accounting.invariants import import_money_cents as convert_money
from ..accounting.models import SourceRow, cents_to_money
from .models import MappingSettings

# 月度流水在部分银行导出中可达数 MB、数千行；与全局单文件上限（10 MB）对齐。
MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 64
MAX_CELL = 2000
MAX_EXPANDED = 12 * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_CLAIMS = {
    "",
    "text/csv",
    "text/plain",
    "application/csv",
    "application/vnd.ms-excel",
    "application/octet-stream",
}
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
ALIASES = {
    "external_id": ("external_id", "交易编号", "流水号", "交易流水号", "交易序号", "流水编号"),
    "stable_transaction_id": (
        "stable_transaction_id",
        "银行原始交易号",
        "银行交易号",
        "原始交易号",
    ),
    "date": ("date", "交易日期", "记账日期", "发生日期", "日期", "交易时间"),
    "description": ("description", "摘要", "交易摘要", "用途", "附言", "备注"),
    "counterparty": ("counterparty", "交易对方", "对方名称", "对方户名", "收款人", "付款人"),
    "amount": ("amount", "金额", "交易金额", "收支金额"),
    "direction": ("direction", "方向", "收支方向", "借贷标志", "收入支出"),
    "income": ("收入金额", "收入", "贷方发生额", "入账金额"),
    "expense": ("支出金额", "支出", "借方发生额", "出账金额"),
    "evidence_ref": ("evidence_ref", "凭据引用", "票据引用", "证据引用", "凭证资料"),
}


_ALL_ALIAS_TERMS = {term.lower() for terms in ALIASES.values() for term in terms}


def _col_letters(index: int) -> str:
    out = []
    n = index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(65 + rem))
    return "".join(reversed(out))


def _header_score(row: list[str]) -> int:
    cleaned = [cell.strip() for cell in row]
    if len(cleaned) < 2 or any(not cell for cell in cleaned) or len(cleaned) != len(set(cleaned)):
        return -1
    score = 0
    for cell in cleaned:
        low = cell.lower()
        if low in _ALL_ALIAS_TERMS or low.split("-")[-1] in _ALL_ALIAS_TERMS:
            score += 1
    return score


def _locate_header_index(rows: list[list[str]]) -> int:
    """Skip up to 6 leading bank/export preamble lines (including equal-width metadata rows)
    when a real bank-statement header row follows."""
    first = [x.strip() for x in rows[0]]
    first_valid = (
        bool(first)
        and all(first)
        and len(first) == len(set(first))
        and all(len(r) == len(first) for r in rows[1:])
    )
    first_score = _header_score(first) if first_valid else -1
    if first_valid and first_score >= 2:
        return 0
    limit = min(7, len(rows) - 1)
    for idx in range(1, limit):
        candidate = [x.strip() for x in rows[idx]]
        if _header_score(candidate) >= 2 and all(len(r) == len(candidate) for r in rows[idx + 1 :]):
            return idx
    return 0


def _table(rows, encoding, *, header_locked=False, **extra):
    if not rows or len(rows) < 2:
        raise AccountingError("文件须包含一行表头和至少一条流水", 422)
    header_index = 0 if header_locked else _locate_header_index(rows)
    if header_index > 0:
        rows = rows[header_index:]
        if "row_positions" in extra and extra["row_positions"] is not None:
            # extra["row_positions"] originally corresponds to rows[1:] before skipping preamble
            extra["row_positions"] = extra["row_positions"][header_index:]
    if len(rows) < 2:
        raise AccountingError("文件须包含一行表头和至少一条流水", 422)
    if len(rows) > MAX_ROWS + 1 or any(len(row) > MAX_COLUMNS for row in rows):
        raise AccountingError("每次最多5,000条流水、64列，请拆分文件", 413)
    if any(len(cell) > MAX_CELL for row in rows for cell in row):
        raise AccountingError("单元格内容超过2,000字，请检查文件", 413)
    headers = [x.strip() for x in rows[0]]
    if any(not x for x in headers) or len(headers) != len(set(headers)):
        raise AccountingError("表头不能为空或重复，请先整理表头", 422)
    if any(len(row) != len(headers) for row in rows[1:]):
        raise AccountingError("部分行的列数与表头不同，请检查引号及分隔符", 422)
    suggested, ambiguous = {}, []
    for field, aliases in ALIASES.items():
        matches = [
            i
            for i, value in enumerate(headers)
            if value.strip().lower() in aliases or value.strip().lower().split("-")[-1] in aliases
        ]
        if len(matches) == 1:
            suggested[field] = matches[0]
        elif matches:
            ambiguous.append(field)
    skipped = extra.pop("skipped_preamble_rows", header_index)
    return {
        "headers": headers,
        "rows": rows[1:],
        "encoding": encoding,
        "suggested_columns": suggested,
        "ambiguous_fields": ambiguous,
        "skipped_preamble_rows": skipped,
        **extra,
    }


def parse_csv(data, *, original_rows=False):
    try:
        text, encoding = data.decode("utf-8-sig"), "UTF-8"
    except UnicodeDecodeError:
        try:
            text, encoding = data.decode("gb18030"), "GB18030 / GBK"
        except UnicodeDecodeError:
            raise AccountingError("无法识别编码，请另存为UTF-8或GBK CSV", 422) from None
    if "\x00" in text:
        raise AccountingError("CSV含有无效控制字符", 422)
    try:
        reader = csv.reader(io.StringIO(text), strict=True)
        rows, positions, previous_line = [], [], 0
        for row in reader:
            first_line = previous_line + 1
            previous_line = reader.line_num
            if not any(cell.strip() for cell in row):
                continue
            rows.append(row)
            positions.append(first_line)
            if len(rows) > MAX_ROWS + 1 or len(row) > MAX_COLUMNS:
                raise AccountingError("每次最多5,000条流水、64列，请拆分文件", 413)
        if original_rows:
            return rows, positions, [], "CSV", encoding
        return _table(rows, encoding, row_positions=positions[1:])
    except csv.Error:
        raise AccountingError("CSV引号或分隔符无效，请检查文件", 422) from None


def _xml(archive, name):
    with archive.open(name) as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    if (
        len(data) > 4 * 1024 * 1024
        or b"\x00" in data
        or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", data, re.I)
    ):
        raise AccountingError("Excel内部XML过大或含有不允许的实体定义", 422)
    return ET.fromstring(data)


def parse_xlsx(data, sheet_name=None, *, list_sheets=False, original_rows=False):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if any(
                entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                for entry in entries
            ):
                raise AccountingError("Excel包含非标准压缩方式，请另存为.xlsx后上传", 422)
            if len(entries) > 200 or sum(entry.file_size for entry in entries) > MAX_EXPANDED:
                raise AccountingError("Excel解压内容超过限制，请拆分文件", 413)
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)) or any(
                PurePosixPath(name).is_absolute()
                or ".." in PurePosixPath(name).parts
                or "\\" in name
                for name in names
            ):
                raise AccountingError("Excel内部文件路径无效", 422)
            if any(
                entry.flag_bits & 1
                or (
                    entry.file_size > 100_000
                    and entry.file_size > max(1, entry.compress_size) * 150
                )
                for entry in entries
            ):
                raise AccountingError("不支持加密或异常压缩的Excel", 422)
            if any(
                "vbaproject" in name.lower() or "externallinks" in name.lower() for name in names
            ):
                raise AccountingError("请移除宏和外部链接后上传", 422)
            for name in names:
                if name.endswith(".rels") and any(
                    node.get("TargetMode") == "External" for node in _xml(archive, name)
                ):
                    raise AccountingError("请移除外部链接后上传", 422)
            workbook = _xml(archive, "xl/workbook.xml")
            props = workbook.find("s:workbookPr", NS)
            if props is not None and props.get("date1904") in {"1", "true"}:
                raise AccountingError("此Excel使用1904日期制，请将日期列转成文本后上传", 422)
            sheets = workbook.findall("s:sheets/s:sheet", NS)
            sheet_names = [item.get("name", "") for item in sheets]
            if list_sheets:
                return sheet_names
            if sheet_name is None:
                if len(sheets) != 1:
                    raise AccountingError("请将目标流水工作表单独另存为一个Excel文件", 422)
                chosen = sheets[0]
            else:
                matches = [item for item in sheets if item.get("name") == sheet_name]
                if len(matches) != 1:
                    raise AccountingError("Excel中找不到指定工作表，请核对页签名", 422)
                chosen = matches[0]
            sheet_id = chosen.get(
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            )
            rels = _xml(archive, "xl/_rels/workbook.xml.rels")
            target = next(
                (entry.get("Target") for entry in rels if entry.get("Id") == sheet_id), None
            )
            if not target:
                raise AccountingError("Excel工作表关系无效", 422)
            sheet_path = (
                target.lstrip("/") if target.startswith("/") else str(PurePosixPath("xl") / target)
            )
            if sheet_path not in names or ".." in PurePosixPath(sheet_path).parts:
                raise AccountingError("Excel工作表路径无效", 422)
            strings = []
            if "xl/sharedStrings.xml" in names:
                for item in _xml(archive, "xl/sharedStrings.xml").findall("s:si", NS):
                    value = "".join(node.text or "" for node in item.iterfind(".//s:t", NS))
                    if len(value) > MAX_CELL or len(strings) > 64064:
                        raise AccountingError("Excel文本内容超过限制", 413)
                    strings.append(value)
            sheet_xml = _xml(archive, sheet_path)
            merges = []
            for mc in sheet_xml.findall("s:mergeCells/s:mergeCell", NS):
                mref = re.fullmatch(
                    r"([A-Z]{1,3})([1-9][0-9]*):([A-Z]{1,3})([1-9][0-9]*)", mc.get("ref", "")
                )
                if not mref:
                    if original_rows:
                        raise AccountingError("合并范围无效，请检查工作表", 422)
                    continue
                c1 = c2 = 0
                for ch in mref[1]:
                    c1 = c1 * 26 + ord(ch) - 64
                for ch in mref[3]:
                    c2 = c2 * 26 + ord(ch) - 64
                merges.append((int(mref[2]), c1, int(mref[4]), c2))
            rows, positions = [], []
            count = 0
            for element in sheet_xml.findall("s:sheetData/s:row", NS):
                cells = {}
                for cell in element.findall("s:c", NS):
                    count += 1
                    ref = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", cell.get("r", ""))
                    if not ref or count > 64064:
                        raise AccountingError("Excel单元格位置或数量超过限制", 413)
                    if original_rows and ref[2] != element.get("r"):
                        raise AccountingError("Excel单元格与原表行号不符", 422)
                    column = 0
                    for char in ref[1]:
                        column = column * 26 + ord(char) - 64
                    if column > MAX_COLUMNS:
                        raise AccountingError("Excel最多64列，请删除多余空列", 413)
                    if cell.find("s:f", NS) is not None:
                        raise AccountingError(
                            f"{chosen.get('name')}!{ref[0]} Excel含公式，请复制并粘贴为数值后上传；系统不执行公式",
                            422,
                        )
                    value = cell.findtext("s:v", "", NS)
                    if cell.get("t") == "s":
                        if original_rows and not re.fullmatch("[0-9]{1,6}", value):
                            raise AccountingError("Excel共享文本索引无效", 422)
                        value = strings[int(value)]
                    elif cell.get("t") == "inlineStr":
                        value = "".join(node.text or "" for node in cell.iterfind(".//s:t", NS))
                    elif cell.get("t") in {"e", "b"}:
                        raise AccountingError("流水字段不能包含Excel错误值或布尔值", 422)
                    if column in cells:
                        raise AccountingError("Excel有重复单元格位置", 422)
                    cells[column] = value
                if any(value.strip() for value in cells.values()):
                    rows.append([cells.get(i, "") for i in range(1, max(cells) + 1)])
                    row_index = element.get("r", "")
                    if not re.fullmatch(r"[1-9][0-9]{0,6}", row_index):
                        raise AccountingError("Excel行号无效", 422)
                    positions.append(int(row_index))
                if len(rows) > MAX_ROWS + 2:
                    raise AccountingError("每次最多5,000条流水，请拆分文件", 413)
            header_locked = False
            skipped_preamble = 0
            sheet_title = chosen.get("name", "Sheet1")
            if original_rows:
                return rows, positions, merges, sheet_title, "XLSX"
            if rows:
                width = max(len(r) for r in rows)
                rows = [row + [""] * (width - len(row)) for row in rows]
                rows, positions, header_locked, skipped_preamble = _resolve_xlsx_headers_and_merges(
                    rows, positions, merges, width, sheet_title
                )
            return _table(
                rows,
                "Excel原始单元格值",
                header_locked=header_locked,
                skipped_preamble_rows=skipped_preamble,
                sheet_name=sheet_title,
                available_sheets=sheet_names,
                row_positions=positions[1:],
            )
    except AccountingError:
        raise
    except (
        zipfile.BadZipFile,
        ET.ParseError,
        KeyError,
        ValueError,
        IndexError,
        RuntimeError,
        OSError,
    ):
        raise AccountingError("Excel文件无法安全解析，请检查或另存为CSV", 422) from None


def _resolve_xlsx_headers_and_merges(
    rows: list[list[str]],
    positions: list[int],
    merges: list[tuple[int, int, int, int]],
    width: int,
    sheet_name: str,
) -> tuple[list[list[str]], list[int], bool, int]:
    """Identify header boundaries (skipping up to 6 title/preamble rows and optionally
    flattening a two-row grouped header) BEFORE rejecting ANY merged cell inside data rows."""
    if len(rows) < 2:
        if merges:
            r1, c1, r2, c2 = merges[0]
            raise AccountingError(
                f"{sheet_name}!{_col_letters(c1)}{r1}:{_col_letters(c2)}{r2} 含无法解析的合并单元格，请取消合并后上传",
                422,
            )
        return rows, positions, False, 0

    def _is_banner_row(idx: int) -> bool:
        pos = positions[idx]
        non_empty = [c.strip() for c in rows[idx] if c.strip()]
        if len(non_empty) <= 1:
            return True
        return any(m[0] == pos and m[2] == pos and m[1] == 1 and m[3] >= width for m in merges)

    def _try_grouped_header(idx: int) -> list[str] | None:
        if idx + 2 >= len(rows):
            return None
        pos_top, pos_sub = positions[idx], positions[idx + 1]
        if _is_banner_row(idx):
            return None
        top_merges = [m for m in merges if m[0] == pos_top and m[2] <= pos_sub]
        # A grouped header must have at least one horizontal group span (< full width)
        # or vertical column span covering pos_top..pos_sub; never consume a normal data row!
        has_group_merge = any(
            (m[0] == pos_top and m[2] == pos_top and m[3] > m[1] and (m[3] - m[1] + 1) < width)
            or (m[0] == pos_top and m[2] == pos_sub)
            for m in top_merges
        )
        if not has_group_merge:
            return None
        # Reject merges on the sub-header row that extend horizontally or downward into data.
        if any(m[0] == pos_sub and (m[2] > pos_sub or m[3] > m[1]) for m in merges):
            return None
        top_vals = list(rows[idx])
        sub_vals = list(rows[idx + 1])
        vertical_cols: set[int] = set()
        for r1, c1, r2, c2 in top_merges:
            if r1 == pos_top and r2 == pos_top:
                label = top_vals[c1 - 1].strip()
                for col in range(c1, min(c2, width) + 1):
                    top_vals[col - 1] = label
            elif r1 == pos_top and r2 == pos_sub:
                for col in range(c1, min(c2, width) + 1):
                    vertical_cols.add(col - 1)
        merged_headers = []
        for col in range(width):
            t_val = top_vals[col].strip()
            s_val = "" if col in vertical_cols else sub_vals[col].strip()
            if t_val and s_val and t_val != s_val:
                merged_headers.append(f"{t_val}-{s_val}")
            else:
                merged_headers.append(s_val or t_val)
        if _header_score(merged_headers) >= 2:
            return merged_headers
        return None

    def _validate_data_merges(header_end_pos: int) -> None:
        for r1, c1, r2, c2 in merges:
            if r1 > header_end_pos or r2 > header_end_pos:
                raise AccountingError(
                    f"{sheet_name}!{_col_letters(c1)}{r1}:{_col_letters(c2)}{r2} Excel数据区含合并单元格，收支方向或字段边界不明确，请取消合并后上传",
                    422,
                )

    max_skip = min(7, len(rows) - 1)
    # Pass 1: find the earliest explicit bank header (single-row or two-row grouped) within 0..6.
    chosen_start = None
    chosen_end = None
    chosen_headers = None
    for idx in range(max_skip):
        grouped = _try_grouped_header(idx)
        if grouped is not None:
            chosen_start, chosen_end, chosen_headers = idx, idx + 1, grouped
            break
        if _is_banner_row(idx):
            continue
        pos = positions[idx]
        cross_down = any(m[0] <= pos < m[2] for m in merges)
        if not cross_down and _header_score(rows[idx]) >= 2:
            chosen_start, chosen_end, chosen_headers = idx, idx, [c.strip() for c in rows[idx]]
            break

    # Pass 2: fallback for custom single-column/unaliased headers (e.g., single column "金额")
    if chosen_headers is None:
        for idx in range(max_skip):
            if _is_banner_row(idx):
                continue
            cand = [c.strip() for c in rows[idx]]
            if cand and all(cand) and len(cand) == len(set(cand)):
                chosen_start, chosen_end, chosen_headers = idx, idx, cand
                break
        if chosen_headers is None:
            chosen_start, chosen_end = 0, 0
            chosen_headers = [c.strip() for c in rows[0]]

    # Mandatory guard: ANY merged cell touching rows below the header end is rejected!
    _validate_data_merges(positions[chosen_end])
    # Also reject partial merges inside a single-row header unless handled by banner/group above.
    if chosen_end == chosen_start:
        hpos = positions[chosen_start]
        for r1, c1, r2, c2 in merges:
            if r1 == hpos or r2 == hpos:
                raise AccountingError(
                    f"{sheet_name}!{_col_letters(c1)}{r1}:{_col_letters(c2)}{r2} 表头存在无法自动识别的合并单元格，请取消合并后上传",
                    422,
                )

    new_rows = [chosen_headers, *rows[chosen_end + 1 :]]
    new_positions = [positions[chosen_start], *positions[chosen_end + 1 :]]
    return new_rows, new_positions, True, chosen_start


def parse_file(filename, data, sheet_name=None):
    if not data or len(data) > MAX_BYTES:
        raise AccountingError("文件不能为空，单个文件最多10MB", 413)
    if filename.lower().endswith(".csv"):
        return parse_csv(data)
    if filename.lower().endswith(".xlsx") and data[:2] == b"PK":
        return parse_xlsx(data, sheet_name=sheet_name)
    raise AccountingError("仅支持CSV与.xlsx；旧版.xls请另存为.xlsx或CSV", 422)


def validate_import_upload_original(filename, claimed_type, data):
    """两段式直传预落盘校验：允许合法多工作表 .xlsx 先保存原件，选定工作表后再严格解析表体。"""
    name = re.sub(
        r"[\x00-\x1f\x7f]", "", (filename or "").replace("\\", "/").split("/")[-1]
    ).strip()
    if not 1 <= len(name) <= 150:
        raise AccountingError("文件名称须为1–150字", 422)
    if not data or len(data) > MAX_BYTES:
        raise AccountingError("文件不能为空，单个文件最多10MB", 413)
    claimed = (claimed_type or "").split(";", 1)[0].strip().lower()
    if name.lower().endswith(".csv"):
        parse_csv(data)
        if claimed and claimed not in CSV_CLAIMS:
            raise AccountingError("CSV 声明格式与实际内容不符", 422)
        return name, "text/csv"
    if name.lower().endswith(".xlsx") and data[:2] == b"PK":
        sheets = parse_xlsx(data, list_sheets=True)
        if not sheets:
            raise AccountingError("Excel 缺少可读工作表", 422)
        if claimed and claimed not in {XLSX, "application/octet-stream"}:
            raise AccountingError("XLSX 声明格式与实际内容不符", 422)
        return name, XLSX
    raise AccountingError("仅支持CSV与.xlsx；旧版.xls请另存为.xlsx或CSV", 422)


def parse_original_rows(filename, claimed_type, data):
    """Read one bounded sheet before bank-specific header inference or any row filtering."""
    if not data or len(data) > MAX_BYTES:
        raise AccountingError("文件不能为空，单个文件最多10MB", 413)
    media = (claimed_type or "").split(";", 1)[0].strip().lower()
    name = (filename or "").lower()
    if name.endswith(".csv") and media in CSV_CLAIMS:
        raw = parse_csv(data, original_rows=True)
    elif (
        name.endswith(".xlsx")
        and data[:2] == b"PK"
        and media in {"", XLSX, "application/octet-stream"}
    ):
        raw = parse_xlsx(data, original_rows=True)
    else:
        raise AccountingError("请选择格式相符的 CSV 或单工作表 XLSX 原表", 422)
    rows, positions = raw[:2]
    if len(rows) < 2 or any(a >= b for a, b in zip(positions, positions[1:])):
        raise AccountingError("原表缺少明细或存在重复、错序行号", 422)
    if any(len(cell) > MAX_CELL for row in rows for cell in row):
        raise AccountingError("单元格内容超过2,000字，请检查文件", 413)
    return raw


def validate_import_original(filename, claimed_type, data, sheet_name=None):
    """两步式上传校验器：返回（归一化文件名, 探测到的媒体类型）。"""
    name = re.sub(
        r"[\x00-\x1f\x7f]", "", (filename or "").replace("\\", "/").split("/")[-1]
    ).strip()
    if not 1 <= len(name) <= 150:
        raise AccountingError("文件名称须为1–150字", 422)
    parse_file(name, data, sheet_name=sheet_name)
    claimed = (claimed_type or "").split(";", 1)[0].strip().lower()
    if name.lower().endswith(".csv"):
        if claimed and claimed not in CSV_CLAIMS:
            raise AccountingError("CSV 声明格式与实际内容不符", 422)
        return name, "text/csv"
    if claimed and claimed not in {XLSX, "application/octet-stream"}:
        raise AccountingError("XLSX 声明格式与实际内容不符", 422)
    return name, XLSX


def convert_date(value, mode):
    value = value.strip()
    if mode == "excel_serial":
        if not re.fullmatch(r"[0-9]+(?:\.0+)?", value):
            raise ValueError("Excel日期序号必须是整数，日期时间请先转成日期文本")
        serial = int(Decimal(value))
        if not 61 <= serial <= 73050:
            raise ValueError("Excel日期序号超出支持范围")
        return (date(1899, 12, 30) + timedelta(days=serial)).isoformat()
    normalized = (
        value.replace("年", "-")
        .replace("月", "-")
        .replace("日", "")
        .replace("/", "-")
        .replace(".", "-")
    )
    parts = normalized.split("-")
    if len(parts) != 3 or any(not x.isdigit() for x in parts):
        raise ValueError("日期无法按所选格式解析，请确认年、月、日顺序")
    if mode == "ymd":
        y, m, d = parts
    elif mode == "dmy":
        d, m, y = parts
    else:
        m, d, y = parts
    if len(y) != 4:
        raise ValueError("年份必须为四位，模糊日期不能自动推断")
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        raise ValueError("日期不正确，请核对月份和日是否存在") from None


def convert_row(raw, mapping: MappingSettings, file_sha, index, sheet_name=None):
    def take(field):
        return raw[mapping.columns[field]].strip() if field in mapping.columns else ""

    date_value = convert_date(take("date"), mapping.date_format)
    if mapping.amount_mode == "split":
        income = convert_money(take("income") or "0", mapping.allow_grouping)
        expense = convert_money(take("expense") or "0", mapping.allow_grouping)
        if (income > 0) == (expense > 0):
            raise ValueError("收入和支出必须且只能有一侧大于零")
        cents, direction = (income, "income") if income else (expense, "expense")
    else:
        cents = convert_money(
            take("amount"), mapping.allow_grouping, mapping.amount_mode != "direction"
        )
        if mapping.amount_mode == "direction":
            direction = {
                "income": "income",
                "收入": "income",
                "收": "income",
                "入": "income",
                "收款": "income",
                "expense": "expense",
                "支出": "expense",
                "支": "expense",
                "出": "expense",
                "付款": "expense",
            }.get(take("direction").lower())
            if not direction:
                raise ValueError("方向须明确为收入/支出；借/贷含义请先转换后导入")
        else:
            direction = (
                "income" if (cents > 0) == (mapping.amount_mode == "income_positive") else "expense"
            )
        cents = abs(cents)
    stable = take("stable_transaction_id") or take("external_id")
    generated = not bool(stable)
    fallback_id = (
        f"file:{file_sha}:{sheet_name}:{index}" if sheet_name else f"file:{file_sha}:{index}"
    )
    external = take("external_id") or stable or fallback_id
    source = SourceRow(
        external_id=external,
        stable_transaction_id=stable or external,
        date=date_value,
        description=take("description"),
        counterparty=take("counterparty"),
        amount=cents_to_money(cents),
        direction=direction,
        evidence_ref=take("evidence_ref"),
    )
    return source, generated
