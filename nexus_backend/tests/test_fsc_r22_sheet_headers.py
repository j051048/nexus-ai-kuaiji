"""FSC-R22. Accept known export metadata without dropping source checks."""

import pytest

from app.accounting.domain import AccountingError
from app.fsc.original_sheet import check_sheet
from app.main import create_app
from test_business_api import auth
from test_fsc01_profiles import local_client
from test_stage12_import_wizard import xlsx


COMPANY = "示例出租车公司"
DETAILS = (
    "日期,单据号,车牌号,方向,金额\n"
    "2026-10-03,S1,川A12345,收入,18.03\n"
    "2026-10-04,S2,川A12345,退款,1.01\n"
    "收入合计,,,,18.03\n"
    "支出合计,,,,1.01\n"
    "合计,,,,17.02\n"
)
META = (
    "2026年10月示例出租车公司收款明细表\n"
    "单位名称：示例出租车公司,,统计期间：2026-10,币种：人民币\n"
    "制表人,张三,导出时间,2026-11-02 08:15:01\n"
    "原表类型：taxi,模板版本：industry-sheet-v1\n"
)


def read(text):
    return check_sheet("taxi", "2026-10", COMPANY, "收款.csv", "text/csv", text.encode())


def workbook(source):
    xml = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
    for line, raw in enumerate(source.splitlines(), 2):
        cells = "".join(
            f'<c r="{column}{line}" t="inlineStr"><is><t>{value}</t></is></c>'
            for column, value in zip("ABCDE", raw.split(","))
            if value
        )
        xml += f'<row r="{line}">{cells}</row>'
    return xlsx(xml + '</sheetData><mergeCells><mergeCell ref="A2:E2"/></mergeCells></worksheet>')


def test_raw_excel_keeps_physical_lines_and_compares_gross_and_net():
    result = check_sheet("taxi", "2026-10", COMPANY, "收款.xlsx", "", workbook(META + DETAILS))
    assert result["header_line"] == 6
    assert result["groups"] == [
        {"keys": ["川A12345"], "lines": [7, 8], "total_cents": 1702, "count": 2}
    ]
    assert result["checks"] == [
        {"label": "收入合计", "line": 9, "total_cents": 1803},
        {"label": "支出合计", "line": 10, "total_cents": 101},
        {"label": "合计", "line": 11, "total_cents": 1702},
    ]
    assert result["verified"] and "退费" in result["voucher_blocker"]
    assert "张三" not in str(result)


@pytest.mark.parametrize(
    "old,new,reason",
    [
        ("单位名称：示例出租车公司", "单位名称：其他出租车公司", "单位"),
        ("统计期间：2026-10", "统计期间：2026-09", "期间"),
        ("统计期间：2026-10", "统计期间：2026-10-01至2026-11-01", "期间"),
        ("币种：人民币", "币种：美元", "币种"),
        ("2026-11-02 08:15:01", "2026-11-31 08:15:01", "导出时间"),
        ("原表类型：taxi", "原表类型：media", "原表类型"),
        ("industry-sheet-v1", "industry-sheet-v2", "模板版本"),
        ("制表人,张三", "制表人,5000", "制表人"),
        ("制表人,张三", "制表人,其他公司", "制表人"),
        ("制表人,张三", "制表人,张三,金额:100", "表头前"),
        ("制表人,张三", "制表人,张三,制表人,李四", "重复"),
        ("制表人,张三", "患者姓名,张三", "敏感信息"),
        ("制表人,张三", "制表人,=SUM(B2:B9)", "公式"),
    ],
)
def test_preamble_is_not_a_free_text_skip_list(old, new, reason):
    with pytest.raises(AccountingError, match=reason) as exc:
        read(META.replace(old, new) + DETAILS)
    assert "张三" not in str(exc.value)
    assert "其他出租车公司" not in str(exc.value)


def test_period_error_points_to_actual_sheet_and_cell_without_echoing_names():
    data = workbook(META.replace("统计期间：2026-10", "统计期间：2026-09") + DETAILS)
    with pytest.raises(AccountingError) as exc:
        check_sheet("taxi", "2026-10", COMPANY, "收款.xlsx", "", data)
    message = str(exc.value)
    assert all(v in message for v in ("流水", "第 3 行", "第 3 列", "2026-09", "出纳"))


@pytest.mark.parametrize("title", ["2025年10月收款表", "2026年09月收款表", "2026-09月租收款表"])
def test_title_with_another_period_is_not_authoritative_for_this_book(title):
    with pytest.raises(AccountingError, match="期间"):
        read(title + "\n日期,车牌号,金额\n2026-10-03,川A12345,2\n总计,,2")


@pytest.mark.parametrize(
    "source,message",
    [
        (
            DETAILS.replace("收入合计,,,,18.03", "收入合计,,,,19.03").replace(
                "支出合计,,,,1.01", "支出合计,,,,2.01"
            ),
            "收入合计.*差额",
        ),
        (DETAILS.replace("支出合计,,,,1.01", "支出合计,,,,1.02"), "支出合计.*差额"),
        (DETAILS.replace("收入合计,,,,18.03\n", ""), "收入合计"),
        (DETAILS.replace("支出合计,,,,1.01\n", ""), "支出合计"),
        (DETAILS.replace("收入合计,,,,18.03", "收入合计,,,,18.03\n收入合计,,,,18.03"), "重复"),
        (
            DETAILS.replace("合计,,,,17.02", "2026-10-05,S3,川A12345,收入,1.00\n合计,,,,18.02"),
            "明细",
        ),
        (DETAILS.replace("合计,,,,17.02", "合计,,,,17.01"), "合计.*差额"),
        (DETAILS.replace("S2", "S1"), "单据号重复"),
    ],
)
def test_offsetting_differences_cannot_mask_mismatched_receipts_and_refunds(source, message):
    with pytest.raises(AccountingError, match=message):
        read(source)


def test_gross_checks_do_not_substitute_for_final_total():
    assert read(DETAILS.replace("合计,,,,17.02", ""))["verified"] is False


@pytest.mark.parametrize(
    "title,problem",
    [
        ("2025年出租车收款表", "期间"),
        ("示例出租车公司收款(万元)汇总表", "币种"),
        ("收款USD明细表", "币种"),
        ("统计期间：2026年10月1日至2026年10月32日", "期间"),
        ("导出时间：2026年10月32日", "导出时间"),
        ("统计期间：2026-10-31至2026-10-01", "期间"),
    ],
)
def test_wrong_year_or_unit_cannot_hide_in_a_title(title, problem):
    with pytest.raises(AccountingError, match=problem):
        read(title + "\n" + DETAILS)


def test_period_range_and_cny_title_do_not_confuse_export_date_with_transaction_month():
    prefix = META.replace("统计期间：2026-10", "统计期间：2026年10月1日至2026年10月31日")
    assert read(prefix + DETAILS)["verified"] is True


def test_export_title_can_share_its_first_row_only_with_validated_metadata():
    prefix = "收款明细表,单位名称：示例出租车公司,导出日期：2026/11/2\n"
    result = read(prefix + "日期,车牌号,金额\n2026-10-01,川A12345,4.67\n合计,,4.67")
    assert result["verified"] and result["total_cents"] == 467
    assert "voucher_blocker" not in result
    with pytest.raises(AccountingError, match="表头前"):
        read(prefix.replace("导出日期：2026/11/2", "不明金额：2.00") + DETAILS)


@pytest.mark.parametrize(
    "source, expected",
    [
        (DETAILS.replace("S2", "s1"), ("第 3 行", "第 2 列", "单据号重复")),
        (DETAILS.replace("支出合计,,,,1.01", "支出合计,,,,1.03"), ("第 5 行", "第 5 列", "1.03")),
        (DETAILS.replace("2026-10-04", "2026-11-04"), ("第 3 行", "第 1 列", "2026-11-04")),
        (DETAILS.replace("2026-10-04", "2026-10-999999999999"), ("第 3 行", "第 1 列", "日期无效")),
    ],
)
def test_detail_error_names_cell_and_handler_but_not_identifiers(source, expected):
    with pytest.raises(AccountingError) as exc:
        read(source)
    assert all(v in str(exc.value) for v in ("CSV", "出纳", *expected))
    assert "川A12345" not in str(exc.value)


def test_scoped_preview_registration_retry_and_reopen_use_the_same_checks(tmp_path):
    app = create_app(tmp_path / "local.db", seed=True, attachment_root=tmp_path / "originals")
    with local_client(app) as client:
        actor = auth(client, "accountant")
        book = next(
            b
            for b in client.get("/api/workbench", headers=actor).json()["books"]
            if b["period"] == "2026-10" and b["permissions"]["manage"]
        )
        url = f"/api/fsc/books/{book['id']}/original-sheet"
        data = META.replace(COMPANY, book["company_name"]) + DETAILS

        def submit(source, token=""):
            return client.post(
                url,
                headers=actor,
                files={"file": ("原表.csv", source.encode(), "text/csv")},
                data={"recipe": "taxi", "confirm_fingerprint": token},
            )

        preview = submit(data)
        assert preview.status_code == 200, preview.text
        token = preview.json()["fingerprint"]
        assert submit(data.replace("08:15:01", "08:15:02"), token).status_code == 409
        registered = submit(data, token)
        assert registered.status_code == 200, registered.text
        replay = submit(data, token).json()
        assert replay["registration"]["replayed"]
        assert replay["registration"]["id"] == registered.json()["registration"]["id"]
        loaded = client.get(url, params={"recipe": "taxi"}, headers=actor).json()
        assert loaded["checks"] == preview.json()["checks"]
        assert loaded["voucher_blocker"] == preview.json()["voucher_blocker"]
