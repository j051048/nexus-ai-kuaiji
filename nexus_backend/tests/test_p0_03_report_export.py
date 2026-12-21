"""P1-01：已发布报表的 Excel 导出必须与客户拿到的冻结快照逐行逐分一致。"""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from xml.etree import ElementTree as ET

import p02_business_fixture as journey
import pytest
from test_p0_03_taxi_dual_period import drill  # noqa: F401 - pytest fixture

from app.reports.xlsx import render_report_xlsx

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _read_xlsx(data: bytes) -> tuple[dict[str, bytes], list[dict[str, dict]]]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    sheet = ET.fromstring(files["xl/worksheets/sheet1.xml"])
    rows: list[dict[str, dict]] = []
    for row in sheet.findall("m:sheetData/m:row", NS):
        cells: dict[str, dict] = {}
        for cell in row.findall("m:c", NS):
            reference = cell.get("r") or ""
            column = "".join(character for character in reference if character.isalpha())
            formula = cell.find("m:f", NS)
            value = cell.find("m:v", NS)
            if cell.get("t") == "inlineStr":
                cells[column] = {"text": "".join(cell.itertext())}
            elif value is not None:
                cells[column] = {
                    "value": value.text,
                    "formula": formula.text if formula is not None else None,
                }
            else:  # pragma: no cover - 空单元格不参与断言
                cells[column] = {}
        rows.append(cells)
    return files, rows


def _cell_by_name(rows: list[dict[str, dict]], name: str) -> dict:
    for row in rows:
        if row.get("B", {}).get("text") == name:
            return row
    raise AssertionError(f"找不到行：{name}")


def _amount(row: dict, column: str = "C") -> Decimal:
    value = row.get(column, {}).get("value")
    assert value is not None, row
    return Decimal(value)


@pytest.mark.parametrize("pending", [-110029, 0, 12034, None])
def test_t81_balance_check_matches_unclosed_profit(pending):
    sheet = {
        "assets": 779942,
        "liabilities": 1000000,
        "equity": -110029,
        "unclosed_profit": pending,
    }
    _, rows = _read_xlsx(
        render_report_xlsx(
            {"balance_sheet": sheet},
            company_name="合成法人4",
            period="2027-01",
            report_version=2,
            published_at="2026-12-21T00:00:00Z",
        )
    )
    check = next(r for r in rows if r.get("B", {}).get("text", "").startswith("平衡校验"))
    if pending is None:
        assert check["C"]["text"] == "未取得"
    else:
        assert _amount(check) == Decimal(-110029 - pending) / 100
        refs = [
            i
            for i, r in enumerate(rows, 1)
            if r.get("B", {}).get("text")
            in {"资产合计", "负债合计", "所有者权益合计", "未结转利润"}
        ]
        assert len(refs) == 4
        assert check["C"]["formula"] == "ROUND(" + "-".join(f"C{i}" for i in refs) + ",2)"


def test_t81_cash_sections_and_unknown_totals():
    content = {
        "balance_sheet": {"assets": None, "liabilities": 0, "equity": 0, "unclosed_profit": 0},
        "profit_statement": {"expense_cents": 1, "profit_cents": -1},
        "cash_flow": {
            "opening_cash_cents": 890000,
            "closing_cash_cents": 779942,
            "net_change_cents": -110058,
            "operating_cents": -110029,
            "investing_cents": -29,
            "financing_cents": 0,
            "unclassified_cents": None,
        },
    }
    _, rows = _read_xlsx(
        render_report_xlsx(
            content,
            company_name="合成法人4",
            period="2027-01",
            report_version=2,
            published_at="",
        )
    )
    assert _amount(_cell_by_name(rows, "经营活动")) == Decimal("-1100.29")
    assert _amount(_cell_by_name(rows, "筹资活动")) == 0
    for label in ("未分类", "资产合计", "营业收入合计"):
        assert _cell_by_name(rows, label)["C"]["text"] == "未取得"
    for label in ("平衡校验", "利润校验"):
        assert (
            next(r for r in rows if r.get("B", {}).get("text", "").startswith(label))["C"]["text"]
            == "未取得"
        )


def test_renderer_keeps_negative_zero_unknown_and_long_names():
    long_name = "四川成都出租车有限公司（虚构试点主体，名称用于验证跨页标题与列宽）"
    content = {
        "balance_sheet": {
            "items": [
                {"section": "asset", "code": "1001", "name": "库存现金", "amount_cents": 0},
                {"section": "asset", "code": "1002", "name": "银行存款", "amount_cents": -123456},
                {"section": "liability", "code": "2202", "name": "应付账款", "amount_cents": 26810},
                {"section": "equity", "code": "3103", "name": "本年利润", "amount_cents": None},
            ],
            "assets": -123456,
            "liabilities": 26810,
            "equity": 0,
            "unclosed_profit": None,
        },
        "profit_statement": {
            "items": [
                {"section": "income", "code": "6001", "name": "营业收入", "amount_cents": 100050},
                {"section": "expense", "code": "6401", "name": "营业成本", "amount_cents": 67450},
            ],
            "revenue_cents": 100050,
            "expense_cents": 67450,
            "profit_cents": 32600,
        },
    }
    data = render_report_xlsx(
        content,
        company_name=long_name,
        period="2026-10",
        report_version=3,
        published_at="2026-12-03T12:00:00Z",
    )
    files, rows = _read_xlsx(data)

    assert long_name in rows[0]["A"]["text"]
    assert "2026-10" in rows[1]["A"]["text"] and "v3" in rows[1]["A"]["text"]
    assert rows[3]["A"]["text"] == "项目编码" and rows[3]["C"]["text"] == "金额（元）"

    assert _amount(_cell_by_name(rows, "库存现金")) == Decimal("0")
    assert _amount(_cell_by_name(rows, "银行存款")) == Decimal("-1234.56")
    assert _cell_by_name(rows, "本年利润")["C"]["text"] == "未取得"
    assert _cell_by_name(rows, "资产合计")["C"]["value"] == "-1234.56"
    assert _cell_by_name(rows, "所有者权益合计")["C"]["text"] == "未取得"
    assert _amount(_cell_by_name(rows, "利润总额")) == Decimal("326")

    # 每个小节都有可用 Excel 重算的 SUM 公式，缓存值等于明细分之和。
    subtotals = [row for row in rows if row.get("B", {}).get("text") == "小计（按上方明细重算）"]
    assert len(subtotals) == 5
    first = subtotals[0]["C"]
    assert first["formula"].startswith("SUM(C")
    assert Decimal(first["value"]) == Decimal("-1234.56")

    # 打印标题覆盖第 1–4 行，跨页时企业名、期间与表头会重复。
    workbook = ET.fromstring(files["xl/workbook.xml"])
    titles = [
        node
        for node in workbook.findall(".//m:definedName", NS)
        if node.get("name") == "_xlnm.Print_Titles"
    ]
    assert titles and titles[0].text.endswith("!$1:$4")

    styles = files["xl/styles.xml"].decode("utf-8")
    assert 'numFmtId="164"' in styles and "[Red]" in styles
    assert b"landscape" in files["xl/worksheets/sheet1.xml"]


def test_published_report_exports_excel_identical_to_customer_snapshot(drill):  # noqa: F811
    client, headers, ids = drill.client, drill.headers, drill.ids
    state = journey.seed_nonzero_flow(client, headers, ids)

    # 报表只完成核验/复核、尚未发布时，不允许导出。
    blocked = client.get(
        f"/api/reports/{state['report_id']}/export.xlsx", headers=headers["accountant"]
    )
    assert blocked.status_code == 409, blocked.text
    assert "xlsx" not in blocked.headers.get("content-disposition", "")

    journey.complete_close_delivery(client, headers, ids, state)
    assert state["report_status"] == "published"

    exported = client.get(
        f"/api/reports/{state['report_id']}/export.xlsx", headers=headers["accountant"]
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert (
        f"report-{journey.PERIOD}-v{state['report_version']}.xlsx"
        in exported.headers["content-disposition"]
    )
    assert len(exported.content) > 4000

    # 旧链接/同一报表重复导出是同一版本、同一字节，不会随新内容漂移。
    again = client.get(
        f"/api/reports/{state['report_id']}/export.xlsx", headers=headers["accountant"]
    )
    assert again.status_code == 200
    assert again.content == exported.content

    # 另一家企业的人不能导出本企业报表，也不能从错误信息里看到企业名。
    denied = client.get(
        f"/api/reports/{state['report_id']}/export.xlsx", headers=headers["outsider"]
    )
    assert denied.status_code in {403, 404}, denied.text
    assert "合成出租车有限公司" not in denied.text

    # 客户从月包拿到的 published_report.json 是冻结快照；Excel 必须逐行逐分一致。
    package = client.get(
        f"/api/books/{state['book_id']}/delivery/monthly-package/{state['package_id']}/download",
        headers=headers["customer"],
    )
    assert package.status_code == 200, package.text
    with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
        published = json.loads(archive.read("published_report.json"))
        manifest = json.loads(archive.read("manifest.json"))
    content = published["content"]

    _, rows = _read_xlsx(exported.content)
    by_code = {
        row["A"]["text"]: row
        for row in rows
        if row.get("A", {}).get("text") and row.get("C", {}).get("value") is not None
    }
    for section_name in ("balance_sheet", "profit_statement"):
        for item in content[section_name]["items"]:
            row = by_code[item["code"]]
            expected = Decimal(item["amount_cents"]) / Decimal(100)
            assert _amount(row) == expected, (item, row)
            assert row["B"]["text"] == item["name"]

    for name, field in (
        ("期初现金", "opening_cash_cents"),
        ("期末现金", "closing_cash_cents"),
        ("净变动", "net_change_cents"),
        ("经营活动", "operating_cents"),
        ("投资活动", "investing_cents"),
        ("筹资活动", "financing_cents"),
        ("未分类", "unclassified_cents"),
    ):
        assert _amount(_cell_by_name(rows, name)) == Decimal(content["cash_flow"][field]) / 100
    assert manifest["package_id"] == state["package_id"]
    assert manifest["version"] == state["package_version"]
    assert manifest["report_id"] == state["report_id"]
    assert (
        _amount(_cell_by_name(rows, "资产合计"))
        == Decimal(content["balance_sheet"]["assets"]) / 100
    )
    net = Decimal(content["profit_statement"]["profit_cents"]) / 100
    tax = sum(
        Decimal(i["amount_cents"]) / 100
        for i in content["profit_statement"]["items"]
        if i["code"].startswith("6801") and i["section"] == "expense"
    )
    assert _amount(_cell_by_name(rows, "净利润")) == net
    assert _amount(_cell_by_name(rows, "减：所得税费用")) == tax
    assert _amount(_cell_by_name(rows, "利润总额")) == net + tax


def test_unpublished_report_cannot_be_exported_by_another_company(drill):  # noqa: F811
    state = journey.seed_nonzero_flow(drill.client, drill.headers, drill.ids)
    response = drill.client.get(
        f"/api/reports/{state['report_id']}/export.xlsx", headers=drill.headers["outsider"]
    )
    assert response.status_code in {403, 404}, response.text
    assert "合成出租车有限公司" not in response.text
