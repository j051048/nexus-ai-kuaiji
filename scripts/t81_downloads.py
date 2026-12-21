"""Check the actual T81 browser downloads against the frozen reports, offline."""

import json
import sys
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile


def check_sheet(path, period, content):
    with ZipFile(path) as book:
        assert book.testzip() is None
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
    assert period in "".join(sheet.itertext())
    amounts = {}
    for row in sheet.findall(".//{*}row"):
        cells = {cell.get("r")[0]: cell for cell in row}
        if "B" in cells and "C" in cells:
            value = cells["C"].findtext("{*}v")
            if value is not None:
                amounts["".join(cells["B"].itertext())] = Decimal(value) * 100
    for section, fields in {
        "balance_sheet": {
            "资产合计": "assets",
            "负债合计": "liabilities",
            "所有者权益合计": "equity",
            "未结转利润": "unclosed_profit",
        },
        "profit_statement": {
            "营业收入合计": "revenue_cents",
            "营业成本及费用合计": "expense_cents",
            "净利润": "profit_cents",
        },
        "cash_flow": {
            "期初现金": "opening_cash_cents",
            "期末现金": "closing_cash_cents",
            "净变动": "net_change_cents",
            "经营活动": "operating_cents",
            "投资活动": "investing_cents",
            "筹资活动": "financing_cents",
            "未分类": "unclassified_cents",
        },
    }.items():
        for label, key in fields.items():
            assert amounts[label] == content[section][key], label
    assert (
        amounts["资产合计"]
        == amounts["负债合计"] + amounts["所有者权益合计"] + amounts["未结转利润"]
    )
    assert amounts["净利润"] == amounts["营业收入合计"] - amounts["营业成本及费用合计"]
    assert amounts["减：所得税费用"] == sum(
        i["amount_cents"]
        for i in content["profit_statement"]["items"]
        if i["section"] == "expense" and i["code"].startswith("6801")
    )
    assert amounts["利润总额"] == amounts["净利润"] + amounts["减：所得税费用"]
    assert amounts["净变动"] == amounts["期末现金"] - amounts["期初现金"]
    assert amounts["净变动"] == sum(
        amounts[k] for k in ("经营活动", "投资活动", "筹资活动", "未分类")
    )
    for label in ("平衡校验", "利润校验"):
        assert next(v for k, v in amounts.items() if k.startswith(label)) == 0
    return amounts


def verify(host):
    if not __debug__ or not host.is_relative_to(Path("tmp_test").resolve()):
        raise ValueError("Run without -O against a local T81 directory under tmp_test")
    books = json.loads((host / "fixture-private.json").read_text(encoding="utf8"))["cases"]["t81"][
        "books"
    ]
    assert len(books) == 10 and len({(b["company_id"], b["period"]) for b in books}) == 10
    folder = host / "t81-browser"
    for index, b in enumerate(books):
        files = [folder / f"check-{w}-{index}.zip" for w in (1400, 390)]
        assert files[0].read_bytes() == files[1].read_bytes()
        with ZipFile(files[0]) as archive:
            assert archive.testzip() is None
            meta = json.loads(archive.read("manifest.json"))
            assert (meta["company_id"], meta["book_id"], meta["period"]) == (
                b["company_id"],
                b["id"],
                b["period"],
            )
            if index == 7:
                content = json.loads(archive.read("source/published_report.json"))["content"]
                assert check_sheet(folder / "check-1400.xlsx", b["period"], content) == check_sheet(
                    folder / "check-390.xlsx", b["period"], content
                )
    print(
        "T81: 20 ZIP downloads, 10 scoped pairs, both Excel files match all three frozen statements"
    )


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve())
