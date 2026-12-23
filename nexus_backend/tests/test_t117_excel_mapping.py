"""T117: Excel 容错（前置说明行、合并列头、括号负数、旧 .xls 安全拒绝、多表、异常公式）与跨月同企业列映射记忆。"""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.invariants import import_money_cents
from app.accounting.models import BookCreate, CompanyCreate
from app.accounting.seed import LOCAL_ACTOR
from app.import_wizard.models import MappingSettings, PreviewRequest
from app.import_wizard.parser import parse_file
from app.import_wizard.service import ImportWizardService
from test_accounting import book, service  # noqa: F401
from test_stage12_import_wizard import wizard  # noqa: F401


def _col_letter(idx: int) -> str:
    out = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        out = chr(65 + rem) + out
    return out


def build_xlsx(
    sheets: dict[str, list[list[str]]], merges: dict[str, list[str]] | None = None
) -> bytes:
    buf = io.BytesIO()
    merges = merges or {}
    sheet_items = list(sheets.items())
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                for i in range(1, len(sheet_items) + 1)
            )
            + "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>"
            + "".join(
                f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
                for i, (name, _) in enumerate(sheet_items, 1)
            )
            + "</sheets></workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                for i in range(1, len(sheet_items) + 1)
            )
            + "</Relationships>",
        )
        for i, (name, rows) in enumerate(sheet_items, 1):
            row_xml = []
            for r_idx, row in enumerate(rows, 1):
                cells = []
                for c_idx, val in enumerate(row, 1):
                    if val == "":
                        continue
                    ref = f"{_col_letter(c_idx)}{r_idx}"
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(val)}</t></is></c>')
                if cells:
                    row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
            merge_refs = merges.get(name, [])
            merge_xml = (
                "<mergeCells>"
                + "".join(f'<mergeCell ref="{ref}"/>' for ref in merge_refs)
                + "</mergeCells>"
                if merge_refs
                else ""
            )
            zf.writestr(
                f"xl/worksheets/sheet{i}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"<sheetData>{''.join(row_xml)}</sheetData>{merge_xml}</worksheet>",
            )
    return buf.getvalue()


def test_t117_preamble_rows_and_original_positions():
    """前置 3 行银行说明抬头自动识别跳过，且保留原始行号与前导零。"""
    csv_text = (
        "中国工商银行电子对账单明细\n"
        "查询账号：622200001234，起止日期：2026-10-01 至 2026-10-31\n"
        "币种：人民币，单位：元\n"
        "交易编号,交易日期,摘要,交易对方,收入金额,支出金额,凭据引用\n"
        "000123,2026-10-05,十月规费,001号驾驶员,1,200.50,,回单001\n"
    ).encode("gb18030")
    # 注意金额含逗号须用引号
    csv_text = (
        "中国工商银行电子对账单明细\n"
        "查询账号：622200001234，起止日期：2026-10-01 至 2026-10-31\n"
        "币种：人民币，单位：元\n"
        "交易编号,交易日期,摘要,交易对方,收入金额,支出金额,凭据引用\n"
        '000123,2026-10-05,十月规费,001号驾驶员,"1,200.50",,回单001\n'
    ).encode("gb18030")
    table = parse_file("icbc_preamble.csv", csv_text)
    assert table["headers"][0] == "交易编号"
    assert table["skipped_preamble_rows"] == 3
    assert table["row_positions"] == [5]
    assert table["rows"][0][0] == "000123"


def test_t117_xlsx_merged_header_and_multi_sheet():
    """XLSX 合并列头安全展平为唯一列名；多工作表显式指定页签读取；旧 .xls 拒绝。"""
    data = build_xlsx(
        {
            "封面说明": [["对账说明"]],
            "银行流水": [
                ["交易编号", "交易日期", "摘要", "交易对方", "发生额", ""],
                ["", "", "", "", "收入金额", "支出金额"],
                ["TX-01", "2026-10-06", "承包费", "合成客户甲", "800.00", ""],
            ],
        },
        merges={"银行流水": ["A1:A2", "B1:B2", "C1:C2", "D1:D2", "E1:F1"]},
    )
    with pytest.raises(AccountingError, match="另存为一个Excel"):
        parse_file("multi.xlsx", data)
    table = parse_file("multi.xlsx", data, sheet_name="银行流水")
    assert "发生额-收入金额" in table["headers"] or "收入金额" in table["headers"]
    assert len(table["rows"]) == 1
    assert table["rows"][0][0] == "TX-01"
    with pytest.raises(AccountingError, match="旧版.xls"):
        parse_file("legacy.xls", b"\xd0\xcf\x11\xe0dummy")


def test_t117_parenthesized_negative_money():
    """括号负数属会计歧义格式，一律拒绝并交人工整理，禁止猜金额；规范负号与人民币千分位正常解析。"""
    for ambiguous in ("(1,200.50)", "（35.20）"):
        with pytest.raises(ValueError):
            import_money_cents(ambiguous, allow_grouping=True, signed=True)
    assert import_money_cents("¥-1,200.50", allow_grouping=True, signed=True) == -120050
    assert import_money_cents("人民币 35.20", allow_grouping=False, signed=False) == 3520


def test_t117_profile_reuses_next_month_same_company_and_isolates_other_company(
    service, wizard: ImportWizardService
):
    """列映射按同企业次月自动复用，且严格隔离到本企业（跨企业不可见）。"""
    directory = DirectoryService(service.db)
    c1 = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T117出租车甲"))
    c2 = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T117物业乙"))
    b_oct = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c1["id"], name="甲-10月", period="2026-10")
    )
    b_nov = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c1["id"], name="甲-11月", period="2026-11")
    )
    b_other = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c2["id"], name="乙-11月", period="2026-11")
    )
    csv_oct = ("编号,日期,摘要,对方,收入,支出\nA1,2026-10-08,十月车份,驾驶员甲,500.00,\n").encode(
        "utf-8"
    )
    up = wizard.upload(LOCAL_ACTOR, b_oct["id"], "oct.csv", csv_oct)
    mapping = MappingSettings(
        columns={
            "external_id": 0,
            "date": 1,
            "description": 2,
            "counterparty": 3,
            "income": 4,
            "expense": 5,
        },
        date_format="ymd",
        amount_mode="split",
        allow_grouping=True,
    )
    prev = wizard.preview(
        LOCAL_ACTOR,
        b_oct["id"],
        PreviewRequest(
            file_id=up["file_id"],
            namespace="statement",
            bank_account="622200008888",
            mapping=mapping,
        ),
    )
    wizard.confirm(LOCAL_ACTOR, b_oct["id"], prev["id"], remember=True)

    # 同企业次月（b_nov）直接复用到该映射
    nov_profiles = wizard.profiles(LOCAL_ACTOR, b_nov["id"])["profiles"]
    assert len(nov_profiles) == 1
    assert nov_profiles[0]["bank_account"] == "****8888"
    assert nov_profiles[0]["headers"] == ["编号", "日期", "摘要", "对方", "收入", "支出"]

    # 另一企业（b_other）绝对不能看到甲企业的映射
    other_profiles = wizard.profiles(LOCAL_ACTOR, b_other["id"])["profiles"]
    assert other_profiles == []
