"""Check the actual T81 browser downloads against the frozen reports, offline."""

import csv
import io
import json
from hashlib import sha256
import sqlite3
import sys
from contextlib import closing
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


def check_audit(path, book, frozen):
    """Tie each exported payload to the independently downloaded frozen package."""
    with ZipFile(path) as z:
        assert z.testzip() is None
        meta = json.loads(z.read("manifest.json"))
        assert (meta["company_id"], meta["book_id"], meta["period"]) == (
            book["company_id"],
            book["id"],
            book["period"],
        )
        paths = z.namelist()
        assert len(paths) == len(set(paths)) == 1 + len(meta["files"])
        assert {entry["path"] for entry in meta["files"]} == set(paths) - {"manifest.json"}
        for record in meta["files"]:
            data = z.read(record["path"])
            assert (
                len(data) == record["size_bytes"] and sha256(data).hexdigest() == record["sha256"]
            )
        assert {
            "source/account_balances.csv",
            "source/formal_vouchers.json",
            "source/formal_books.json",
            "vouchers.csv",
            "originals.csv",
        } <= set(paths)

        def rows(name):
            return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))))

        vouchers = json.loads(frozen.read("source/formal_vouchers.json"))
        assert z.read("source/formal_vouchers.json") == frozen.read("source/formal_vouchers.json")
        assert meta["voucher_count"] == len(vouchers)
        expected = {
            (voucher["id"], line["line_no"]): (line["debit_cents"], line["credit_cents"])
            for voucher in vouchers
            for line in voucher["lines"]
        }
        lines = rows("vouchers.csv")
        assert len(expected) == len(lines)
        for line in lines:
            assert expected.pop((line["凭证标识"], int(line["行次"]))) == (
                Decimal(line["借方（元）"]) * 100,
                Decimal(line["贷方（元）"]) * 100,
            )
        assert not expected
        assert len(rows("originals.csv")) == meta["original_count"]
        assert meta["original_count"] == sum(p.startswith("originals/") for p in paths)
        assert (
            meta["missing_count"]
            == len(list(csv.reader(io.StringIO(z.read("missing.csv").decode("utf-8-sig"))))) - 1
        )
        assert z.read("archive/manifest.json") == frozen.read("manifest.json")
        report = frozen.read("source/published_report.json")
        assert z.read("source/published_report.json") == report
        check_sheet(
            io.BytesIO(z.read("report.xlsx")), book["period"], json.loads(report)["content"]
        )
        return (
            meta["fingerprint"],
            meta["archive_sha256"],
            meta["missing_count"],
            meta["original_count"],
        )


def verify(host, *, audit=False):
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
            if audit:
                summaries = [
                    check_audit(folder / f"check-audit-{width}-{index}.zip", b, archive)
                    for width in (1400, 390)
                ]
                assert summaries[0] == summaries[1]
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
    if audit:
        print(
            "P2: 20 audit ZIPs checked against frozen archives, all file digests and statements match"
        )


def verify_akr(host):
    """Check T81 report amounts and the AKR browser runs against the local test DB."""
    if not __debug__ or not host.is_relative_to(Path("tmp_test").resolve()):
        raise ValueError("Run without -O against a local AKR directory under tmp_test")
    folder = host / "akr-browser"
    fixture = json.loads((host / "fixture-private.json").read_text(encoding="utf8"))["cases"]["t81"]
    report = json.loads((folder / "check-report.json").read_text(encoding="utf8"))
    assert not report["failures"] and len(report["evidence"]) == 10
    assert len({fixture["accounts"][k]["user_id"] for k in "ABCDE"}) == 5
    book = fixture["books"][7]
    seen = set()
    with closing(sqlite3.connect((host / "opt15.db").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        assert db.execute("SELECT count(*) FROM kernel_model_attempts").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM kernel_consumer_signals").fetchone()[0] == 60
        published = db.execute(
            "SELECT content_json FROM report_runs WHERE book_id=? AND period=? AND status='published'",
            (book["id"], book["period"]),
        ).fetchall()
        assert len(published) == 1
        content = json.loads(published[0]["content_json"])
        for width in (1366, 390):
            check_sheet(folder / f"check-{width}.xlsx", book["period"], content)
            rows = [item for item in report["evidence"] if item["width"] == width]
            assert {r["role"] for r in rows} == set("ABCDE")
            for item in rows:
                if item["role"] == "C":
                    assert item["hidden"] and not item["goals"]
                    continue
                rid = item["id"]
                assert rid not in seen
                seen.add(rid)
                run = db.execute("SELECT * FROM kernel_runs WHERE id=?", (rid,)).fetchone()
                assert run["actor_id"] == fixture["accounts"][item["role"]]["user_id"]
                assert run["company_id"] == book["company_id"] and run["book_id"] == book["id"]
                assert run["period"] == book["period"] and run["goal"] == item["goal"]
                assert run["mode"] == "rules" and run["state"] == "completed"
                assert json.loads(run["result_json"])["code"] == item["code"]
                steps = db.execute("SELECT count(*) FROM kernel_steps WHERE run_id=?", (rid,))
                assert steps.fetchone()[0] == run["reads"] > 0
                refs = db.execute(
                    "SELECT count(*) FROM kernel_evidence_refs WHERE run_id=?", (rid,)
                )
                assert refs.fetchone()[0] >= 2
    assert len(seen) == 8
    print("AKR: 5 roles x 2 widths, 8 scoped rule runs, zero model attempts, 2 frozen reports")


if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve()
    if sys.argv[2:] == ["--akr"]:
        verify_akr(target)
    elif sys.argv[2:] in ([], ["--audit"]):
        verify(target, audit=sys.argv[2:] == ["--audit"])
    else:
        raise SystemExit("Expected a local T81 directory and optional --akr or --audit")
