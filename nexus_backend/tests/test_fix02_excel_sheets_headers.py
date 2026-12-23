"""FIX02: Excel 表头识别、明细合并拒绝、前置说明、分组表头与多工作表选择（反例 C）。"""

from __future__ import annotations

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate, CompanyCreate
from app.accounting.seed import LOCAL_ACTOR
from app.import_wizard.models import MappingSettings, PreviewRequest
from app.import_wizard.parser import parse_file, parse_xlsx
from test_accounting import service  # noqa: F401
from test_stage12_import_wizard import wizard  # noqa: F401
from test_t117_excel_mapping import build_xlsx

HEADER = ["交易编号", "交易日期", "摘要", "交易对方", "收入金额", "支出金额"]
ROW1 = ["A001", "2026-10-05", "十月承包费", "客户甲", "100.00", ""]
ROW2 = ["A002", "2026-10-06", "十月规费", "客户乙", "200.00", ""]

SPLIT_MAP = MappingSettings(
    columns={
        "stable_transaction_id": 0,
        "date": 1,
        "description": 2,
        "counterparty": 3,
        "income": 4,
        "expense": 5,
    },
    date_format="ymd",
    amount_mode="split",
)


def test_fix02_c0_normal_and_title_merged_baseline(service, wizard):
    """正常对照：普通表与 A1:F1 合并大标题均准确确认 2 笔、收入 30,000 分、支出 0 分。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX02正常对照"))
    book1 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="普通表", period="2026-10")
    )
    book2 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="大标题表", period="2026-10")
    )

    normal_xlsx = build_xlsx({"流水": [HEADER, ROW1, ROW2]})
    up1 = wizard.upload(LOCAL_ACTOR, book1["id"], "normal.xlsx", normal_xlsx)
    prev1 = wizard.preview(
        LOCAL_ACTOR,
        book1["id"],
        PreviewRequest(
            file_id=up1["file_id"],
            namespace="statement",
            bank_account="622200001001",
            mapping=SPLIT_MAP,
        ),
    )
    assert prev1["error_count"] == 0 and prev1["new_count"] == 2
    assert prev1["totals"] == {"income": "300.00", "expense": "0.00"}
    res1 = wizard.confirm(LOCAL_ACTOR, book1["id"], prev1["id"])
    assert res1["imported"] == 2

    titled_xlsx = build_xlsx(
        {"流水": [["某银行对账单导出明细", "", "", "", "", ""], HEADER, ROW1, ROW2]},
        merges={"流水": ["A1:F1"]},
    )
    up2 = wizard.upload(LOCAL_ACTOR, book2["id"], "titled.xlsx", titled_xlsx)
    assert up2["headers"] == HEADER
    prev2 = wizard.preview(
        LOCAL_ACTOR,
        book2["id"],
        PreviewRequest(
            file_id=up2["file_id"],
            namespace="statement",
            bank_account="622200001002",
            mapping=SPLIT_MAP,
        ),
    )
    assert prev2["error_count"] == 0 and prev2["new_count"] == 2
    assert prev2["totals"] == {"income": "300.00", "expense": "0.00"}


@pytest.mark.parametrize("rows_count", [1, 2])
def test_fix02_c1_first_detail_row_merged_e2_f2_rejected(rows_count):
    """反例 C1：正常首行表头 + 第一笔明细合并 E2:F2，无论 1 笔还是 2 笔均必须拒绝，绝不当作表头放行。"""
    rows = [HEADER, ["A001", "2026-10-05", "十月承包费", "客户甲", "100.00", ""]]
    if rows_count == 2:
        rows.append(ROW2)
    data = build_xlsx({"流水": rows}, merges={"流水": ["E2:F2"]})
    with pytest.raises(AccountingError) as err:
        parse_file("merged_detail.xlsx", data)
    assert err.value.status == 422
    assert "合并" in err.value.detail


def test_fix02_c2_equal_width_preamble_not_treated_as_header():
    """反例 C2：正式表头前有等宽 6 列说明行，正式表头不可变成交易行。"""
    preamble = ["抬头", "分行", "币种", "账户", "起始", "截止"]
    data = build_xlsx({"流水": [preamble, HEADER, ROW1, ROW2]})
    table = parse_file("preamble6.xlsx", data)
    assert table["headers"] == HEADER
    assert len(table["rows"]) == 2
    assert table["rows"][0][0] == "A001"
    assert table["row_positions"] == [3, 4]


def test_fix02_c3_title_plus_two_row_grouped_header_and_vertical_merges():
    """反例 C3：A1:F1 大标题 + E2:F2 合并发生额 + 第 3 行收入/支出 + 前四列纵向合并，子标题不得沦为交易行。"""
    rows = [
        ["成都银行对账单", "", "", "", "", ""],
        ["交易编号", "交易日期", "摘要", "交易对方", "发生额", ""],
        ["", "", "", "", "收入金额", "支出金额"],
        ROW1,
        ROW2,
    ]
    data = build_xlsx(
        {"流水": rows},
        merges={"流水": ["A1:F1", "A2:A3", "B2:B3", "C2:C3", "D2:D3", "E2:F2"]},
    )
    table = parse_file("grouped3.xlsx", data)
    assert len(table["rows"]) == 2
    assert table["rows"][0][0] == "A001"
    assert table["rows"][1][0] == "A002"
    assert table["row_positions"] == [4, 5]
    assert "发生额-收入金额" in table["headers"] and "发生额-支出金额" in table["headers"]


def test_fix02_c4_multi_sheet_service_selection_and_sheet_mismatch_guard(service, wizard):
    """反例 C4：同簿两张候选流水表可在服务层列举、按 sheet_name 上传并确认；错表名预览被拒。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX02多工作表公司"))
    book = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="10月", period="2026-10")
    )
    multi = build_xlsx(
        {
            "说明页": [["说明", "值"], ["币种", "CNY"]],
            "工行流水": [HEADER, ROW1],
            "建行流水": [HEADER, ROW2],
        }
    )
    assert parse_xlsx(multi, list_sheets=True) == ["说明页", "工行流水", "建行流水"]
    sheets_info = wizard.inspect_sheets(LOCAL_ACTOR, book["id"], "multi.xlsx", multi)
    assert sheets_info["sheets"] == ["说明页", "工行流水", "建行流水"]

    up_icbc = wizard.upload(LOCAL_ACTOR, book["id"], "multi.xlsx", multi, sheet_name="工行流水")
    assert up_icbc["sheet_name"] == "工行流水"
    assert up_icbc["available_sheets"] == ["说明页", "工行流水", "建行流水"]
    assert up_icbc["row_count"] == 1

    # 传错 sheet_name 预览必须拒绝，防止换表复用旧文件/旧预览
    with pytest.raises(AccountingError) as mismatch:
        wizard.preview(
            LOCAL_ACTOR,
            book["id"],
            PreviewRequest(
                file_id=up_icbc["file_id"],
                namespace="statement",
                bank_account="622200001001",
                sheet_name="建行流水",
                mapping=SPLIT_MAP,
            ),
        )
    assert mismatch.value.status == 409

    # 正确 sheet_name 确认导入 1 笔 100.00
    prev = wizard.preview(
        LOCAL_ACTOR,
        book["id"],
        PreviewRequest(
            file_id=up_icbc["file_id"],
            namespace="statement",
            bank_account="622200001001",
            sheet_name="工行流水",
            mapping=SPLIT_MAP,
        ),
    )
    assert prev["totals"] == {"income": "100.00", "expense": "0.00"}
    assert wizard.confirm(LOCAL_ACTOR, book["id"], prev["id"])["imported"] == 1
