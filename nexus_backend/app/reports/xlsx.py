"""已发布财务报表的最小 XLSX 导出（仅标准库，不新增运行时依赖）。

设计约束：
- 只读已发布报表快照 ``content_json``，不重新计算、不取实时账簿；
- 金额以“分”为整数输入、以“元”为数值单元格输出，保留两位小数格式；
- 负数、真实零、未知（None）分别表达，未知不得落成零；
- 明细行下方提供 SUM 公式与缓存值，客户可在 Excel 中重算合计；
- 打印标题固定为第 1–4 行，跨页重复企业名/期间/表头。

本模块不负责权限、发布状态或版本校验，这些由 ``ReportService.export_xlsx`` 完成。
"""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal
from xml.sax.saxutils import escape

SHEET_NAME = "财务报表"
MONEY_FORMAT = "#,##0.00;[Red]-#,##0.00"

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_SECTIONS = {
    "asset": "资产",
    "liability": "负债",
    "equity": "所有者权益",
    "income": "收入",
    "expense": "费用",
}

# cellXfs 索引，与 styles.xml 保持一致
_STYLE_DEFAULT = 0
_STYLE_TITLE = 1
_STYLE_SUBTITLE = 2
_STYLE_HEADER = 3
_STYLE_SECTION = 4
_STYLE_NUMBER = 5
_STYLE_TEXT = 6
_STYLE_NOTE = 7


def _text(value: object) -> str:
    return escape(str(value))


def _known(value: object) -> bool:
    return isinstance(value, (int, Decimal)) and not isinstance(value, bool)


def _money(cents: object) -> str:
    return format(Decimal(int(cents)) / Decimal(100), "f")


def _column(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


class _Sheet:
    """按行收集单元格，同时记录公式需要引用的行号。"""

    def __init__(self) -> None:
        self.rows: list[list[tuple[str, object, int]]] = []
        self.merges: list[str] = []

    @property
    def next_row(self) -> int:
        return len(self.rows) + 1

    def add(self, cells: list[tuple[str, object, int]]) -> int:
        self.rows.append(cells)
        return len(self.rows)

    def inline(self, text: object, style: int = _STYLE_TEXT) -> tuple[str, object, int]:
        return ("s", text, style)

    def number(self, cents: object, style: int = _STYLE_NUMBER) -> tuple[str, object, int]:
        return ("n", cents, style)

    def formula(self, expression: str, cached_cents: object) -> tuple[str, object, int]:
        if not _known(cached_cents):
            return self.inline("未取得")
        return ("f", expression, int(cached_cents))


def _cell_xml(reference: str, cell: tuple[str, object, int]) -> str:
    kind, value, style = cell
    if kind == "n":
        return f'<c r="{reference}" s="{style}"><v>{_money(value)}</v></c>'
    if kind == "f":
        return (
            f'<c r="{reference}" s="{_STYLE_NUMBER}"><f>{_text(value)}</f>'
            f"<v>{_money(cell[2])}</v></c>"
        )
    if value is None or value == "":
        return f'<c r="{reference}" s="{style}"/>'
    return (
        f'<c r="{reference}" s="{style}" t="inlineStr"><is>'
        f'<t xml:space="preserve">{_text(value)}</t></is></c>'
    )


def _section_items(content: dict, section: str) -> list[dict]:
    block = (
        content.get("balance_sheet")
        if section in {"asset", "liability", "equity"}
        else content.get("profit_statement")
    )
    if not isinstance(block, dict):
        return []
    return [item for item in (block.get("items") or []) if item.get("section") == section]


def _append_section(
    sheet: _Sheet,
    label: str,
    items: list[dict],
    subtotal_cents: int | None,
) -> tuple[int | None, int | None, bool]:
    """追加一个小节及其中明细；返回（小节标题行, 小计行, 是否含未知金额）。

    只要该小节存在未知（None）金额，就不生成 SUM 公式，避免 Excel 把文本
    “未取得”当作零参与合计；该小节合计与上层合计都显示“未取得”。
    """

    if not items:
        return None, None, False
    title_row = sheet.add([sheet.inline(label, _STYLE_SECTION)])
    first = sheet.next_row
    has_unknown = False
    for item in items:
        amount = item.get("amount_cents")
        if _known(amount):
            amount_cell = sheet.number(amount)
        else:
            amount_cell = sheet.inline("未取得", _STYLE_TEXT)
            has_unknown = True
        sheet.add(
            [
                sheet.inline(item.get("code", ""), _STYLE_TEXT),
                sheet.inline(item.get("name", ""), _STYLE_TEXT),
                amount_cell,
                sheet.inline(label, _STYLE_TEXT),
            ]
        )
    last = sheet.next_row - 1
    if has_unknown:
        subtotal_cell = sheet.inline("未取得", _STYLE_TEXT)
    else:
        total = (
            subtotal_cents
            if subtotal_cents is not None
            else sum(int(item.get("amount_cents") or 0) for item in items)
        )
        subtotal_cell = sheet.formula(f"SUM(C{first}:C{last})", total)
    subtotal_row = sheet.add(
        [
            sheet.inline("", _STYLE_TEXT),
            sheet.inline("小计（按上方明细重算）", _STYLE_TEXT),
            subtotal_cell,
            sheet.inline("", _STYLE_TEXT),
        ]
    )
    return title_row, subtotal_row, has_unknown


def _rows(
    content: dict, *, company_name: str, period: str, report_version: int, published_at: str
) -> _Sheet:
    sheet = _Sheet()
    title_row = sheet.add([sheet.inline(f"{company_name} 财务报表", _STYLE_TITLE)])
    sheet.merges.append(f"A{title_row}:D{title_row}")
    sheet.add(
        [
            sheet.inline(
                f"报告期间：{period}｜报表版本：v{report_version}｜状态：已发布｜金额单位：人民币元",
                _STYLE_SUBTITLE,
            )
        ]
    )
    sheet.add([sheet.inline("", _STYLE_TEXT)])
    sheet.add(
        [
            sheet.inline("项目编码", _STYLE_HEADER),
            sheet.inline("项目名称", _STYLE_HEADER),
            sheet.inline("金额（元）", _STYLE_HEADER),
            sheet.inline("分类", _STYLE_HEADER),
        ]
    )
    # 第 4 行是表头，打印标题固定 1–4 行；后续内容跨页时重复标题与表头。
    sheet.add([sheet.inline("资产负债表", _STYLE_SECTION)])

    balance_refs: dict[str, int] = {}
    unknown_sections: set[str] = set()
    for section in ("asset", "liability", "equity"):
        items = _section_items(content, section)
        _, subtotal, has_unknown = _append_section(sheet, _SECTIONS[section], items, None)
        if subtotal:
            balance_refs[section] = subtotal
        if has_unknown:
            unknown_sections.add(section)

    balance_sheet = content.get("balance_sheet") or {}
    totals = (
        ("资产合计", "asset", balance_sheet.get("assets")),
        ("负债合计", "liability", balance_sheet.get("liabilities")),
        ("所有者权益合计", "equity", balance_sheet.get("equity")),
        ("未结转利润", None, balance_sheet.get("unclosed_profit")),
    )
    total_rows: dict[str, int] = {}
    for label, section, cents in totals:
        cells: list[tuple[str, object, int]] = [
            sheet.inline("", _STYLE_TEXT),
            sheet.inline(label, _STYLE_TEXT),
        ]
        if section in unknown_sections or not _known(cents):
            cells.append(sheet.inline("未取得", _STYLE_TEXT))
        elif section is not None and section in balance_refs:
            cells.append(sheet.formula(f"C{balance_refs[section]}", cents))
        else:
            cells.append(sheet.number(cents))
        cells.append(sheet.inline("", _STYLE_TEXT))
        total_rows[label] = sheet.add(cells)
    # Mirror ReportService: unclosed profit contributes only until closing.
    check_cell = sheet.inline("未取得")
    if not unknown_sections and all(_known(value) for _, _, value in totals):
        assets, liabilities, equity, pending = (int(value) for _, _, value in totals)
        formula = "-".join(f"C{total_rows[label]}" for label, _, _ in totals)
        check_cell = sheet.formula(f"ROUND({formula},2)", assets - liabilities - equity - pending)
    sheet.add(
        [
            sheet.inline(""),
            sheet.inline("平衡校验（资产−负债−所有者权益−未结转利润）"),
            check_cell,
            sheet.inline("结果应为 0"),
        ]
    )

    sheet.add([sheet.inline("", _STYLE_TEXT)])
    sheet.add([sheet.inline("利润表", _STYLE_SECTION)])
    profit_refs: dict[str, int] = {}
    for section in ("income", "expense"):
        items = _section_items(content, section)
        _, subtotal, has_unknown = _append_section(sheet, _SECTIONS[section], items, None)
        if subtotal:
            profit_refs[section] = subtotal
        if has_unknown:
            unknown_sections.add(section)
    profit = content.get("profit_statement") or {}
    income_unknown = "income" in unknown_sections or not _known(profit.get("revenue_cents"))
    expense_unknown = "expense" in unknown_sections or not _known(profit.get("expense_cents"))
    profit_unknown = income_unknown or expense_unknown or not _known(profit.get("profit_cents"))
    income_row = sheet.add(
        [
            sheet.inline("", _STYLE_TEXT),
            sheet.inline("营业收入合计", _STYLE_TEXT),
            sheet.inline("未取得", _STYLE_TEXT)
            if income_unknown
            else (
                sheet.formula(f"C{profit_refs['income']}", profit.get("revenue_cents"))
                if "income" in profit_refs
                else sheet.number(profit.get("revenue_cents", 0))
            ),
            sheet.inline("", _STYLE_TEXT),
        ]
    )
    expense_row = sheet.add(
        [
            sheet.inline("", _STYLE_TEXT),
            sheet.inline("营业成本及费用合计", _STYLE_TEXT),
            sheet.inline("未取得", _STYLE_TEXT)
            if expense_unknown
            else (
                sheet.formula(f"C{profit_refs['expense']}", profit.get("expense_cents"))
                if "expense" in profit_refs
                else sheet.number(profit.get("expense_cents", 0))
            ),
            sheet.inline("", _STYLE_TEXT),
        ]
    )
    from .profit_basis import profit_basis

    basis = profit_basis(profit)
    for label, value in (
        ("利润总额", basis.before_tax if basis else None),
        ("减：所得税费用", basis.income_tax if basis else None),
    ):
        sheet.add(
            [
                sheet.inline("", _STYLE_TEXT),
                sheet.inline(label, _STYLE_TEXT),
                sheet.number(value) if value is not None else sheet.inline("未取得", _STYLE_TEXT),
                sheet.inline("", _STYLE_TEXT),
            ]
        )
    profit_row = sheet.add(
        [
            sheet.inline("", _STYLE_TEXT),
            sheet.inline("净利润", _STYLE_TEXT),
            sheet.inline("未取得", _STYLE_TEXT)
            if profit_unknown
            else sheet.number(profit["profit_cents"]),
            sheet.inline("", _STYLE_TEXT),
        ]
    )
    sheet.add(
        [
            sheet.inline("", _STYLE_TEXT),
            sheet.inline("利润校验（收入−含所得税的费用−净利润）", _STYLE_TEXT),
            sheet.inline("未取得", _STYLE_TEXT)
            if profit_unknown
            else sheet.formula(
                f"ROUND(C{income_row}-C{expense_row}-C{profit_row},2)",
                int(profit.get("revenue_cents") or 0)
                - int(profit.get("expense_cents") or 0)
                - int(profit.get("profit_cents") or 0),
            ),
            sheet.inline("结果应为 0", _STYLE_TEXT),
        ]
    )
    cash = content.get("cash_flow") or {}
    sheet.add([sheet.inline("")])
    sheet.add([sheet.inline("现金流量表", _STYLE_SECTION)])
    for label, field in (
        ("期初现金", "opening_cash_cents"),
        ("期末现金", "closing_cash_cents"),
        ("净变动", "net_change_cents"),
        ("经营活动", "operating_cents"),
        ("投资活动", "investing_cents"),
        ("筹资活动", "financing_cents"),
        ("未分类", "unclassified_cents"),
    ):
        value = cash.get(field)
        sheet.add(
            [
                sheet.inline(""),
                sheet.inline(label),
                sheet.number(value) if _known(value) else sheet.inline("未取得"),
            ]
        )
    sheet.add([sheet.inline("", _STYLE_TEXT)])
    sheet.add(
        [
            sheet.inline(
                "数据来源：正式记账凭证与已发布报表快照；本表金额必须与 published_report.json 逐行一致。",
                _STYLE_NOTE,
            )
        ]
    )
    sheet.add(
        [
            sheet.inline(
                "未知金额显示为“未取得”，不得视为零；负数以负值显示，合计可用明细行公式重算。",
                _STYLE_NOTE,
            )
        ]
    )
    sheet.add([sheet.inline(f"发布记录时间：{published_at or '未记录'}", _STYLE_NOTE)])
    return sheet


def _sheet_xml(sheet: _Sheet) -> str:
    rows = []
    for index, cells in enumerate(sheet.rows, 1):
        rendered = "".join(
            _cell_xml(f"{_column(column)}{index}", cell) for column, cell in enumerate(cells)
        )
        rows.append(f'<row r="{index}" ht="20" customHeight="1">{rendered}</row>')
    merges = (
        f'<mergeCells count="{len(sheet.merges)}">'
        + "".join(f'<mergeCell ref="{ref}"/>' for ref in sheet.merges)
        + "</mergeCells>"
        if sheet.merges
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<worksheet xmlns="{_NS_MAIN}" xmlns:r="{_NS_REL}">'
        f'<dimension ref="A1:D{len(sheet.rows)}"/>'
        '<sheetViews><sheetView workbookViewId="0"/></sheetViews>'
        '<sheetFormatPr defaultRowHeight="18"/>'
        '<cols><col min="1" max="1" width="16" customWidth="1"/>'
        '<col min="2" max="2" width="44" customWidth="1"/>'
        '<col min="3" max="3" width="20" customWidth="1"/>'
        '<col min="4" max="4" width="18" customWidth="1"/></cols>'
        f"<sheetData>{''.join(rows)}</sheetData>"
        f"{merges}"
        '<printOptions horizontalCentered="1"/>'
        '<pageMargins left="0.4" right="0.4" top="0.6" bottom="0.6" header="0.3" footer="0.3"/>'
        '<pageSetup paperSize="9" orientation="landscape" fitToWidth="1"/>'
        "</worksheet>"
    )


def _content_types_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )


def _root_rels_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_NS_PKG_REL}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="xl/workbook.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/'
        'relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        "</Relationships>"
    )


def _workbook_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_REL}">'
        "<bookViews><workbookView/></bookViews>"
        f'<sheets><sheet name="{SHEET_NAME}" sheetId="1" r:id="rId1"/></sheets>'
        f'<definedNames><definedName name="_xlnm.Print_Titles" localSheetId="0">'
        f"'{SHEET_NAME}'!$1:$4</definedName></definedNames>"
        '<calcPr calcId="191029" fullCalcOnLoad="1"/>'
        "</workbook>"
    )


def _workbook_rels_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_NS_PKG_REL}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )


def _styles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<styleSheet xmlns="{_NS_MAIN}">'
        f'<numFmts count="1"><numFmt numFmtId="164" formatCode="{MONEY_FORMAT}"/></numFmts>'
        '<fonts count="3">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="14"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="4">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE7E6E6"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFD9E2F3"/><bgColor indexed="64"/></patternFill></fill>'
        "</fills>"
        '<borders count="2">'
        "<border/>"
        '<border><left style="thin"/><right style="thin"/><top style="thin"/><bottom style="thin"/></border>'
        "</borders>"
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="8">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1">'
        '<alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
        '<alignment vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" '
        'applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="1" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
        '<alignment vertical="top" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
        '<alignment vertical="center" wrapText="1"/></xf>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )


def _core_xml(company_name: str, period: str, created_at: str) -> str:
    created = (
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{_text(created_at)}</dcterms:created>'
        if created_at
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
        'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{_text(company_name)} {period} 财务报表</dc:title>"
        "<dc:creator>Nexus AI 会计</dc:creator>"
        f"{created}"
        "</cp:coreProperties>"
    )


def render_report_xlsx(
    content: dict,
    *,
    company_name: str,
    period: str,
    report_version: int,
    published_at: str = "",
) -> bytes:
    """把一张已发布报表快照渲染成 XLSX 字节串。"""

    sheet = _rows(
        content,
        company_name=company_name,
        period=period,
        report_version=report_version,
        published_at=published_at,
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        # ZIP entry defaults depend on the wall clock. Only core.xml and the
        # worksheet carry the actual published time of the frozen snapshot.
        def write(name, xml):
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            archive.writestr(entry, xml, compress_type=zipfile.ZIP_DEFLATED)

        write("[Content_Types].xml", _content_types_xml())
        write("_rels/.rels", _root_rels_xml())
        write("docProps/core.xml", _core_xml(company_name, period, published_at))
        write("xl/workbook.xml", _workbook_xml())
        write("xl/_rels/workbook.xml.rels", _workbook_rels_xml())
        write("xl/styles.xml", _styles_xml())
        write("xl/worksheets/sheet1.xml", _sheet_xml(sheet))
    return buffer.getvalue()
