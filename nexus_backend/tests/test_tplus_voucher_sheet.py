"""Read-only T+ voucher checks. No client files or accounting facts in fixtures."""

import io
from uuid import uuid4
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest
from app.accounting.domain import AccountingError
from app.accounting.seed import LOCAL_ACTOR
from app.legacy_migration.normalization import inspect_file
from app.workspace.desks import DESKS
from test_stage13_migration_workspace import migration_workspace, query  # noqa: F401
from test_stage13_migration_api import client, auth  # noqa: F401

HEAD = "制单日期 凭证字号 凭证总金额 审核人 制单人 摘要 科目编码 科目名称 辅助项 借方 贷方".split()


def rows():
    return [
        [
            "2026-09-01",
            "记-0001",
            "5.31",
            "",
            "甲",
            "模拟",
            "1001",
            "现金",
            "部门:测试",
            "5.31",
            "",
        ],
        ["2026-09-01", "记-0001", "5.31", "", "甲", "模拟", "1002", "存款", "", "", "5.31"],
        ["2026-09-08", "记-0002", "0", "", "乙", "冲减", "1001", "现金", "", "-5.31", ""],
        ["2026-09-08", "记-0002", "0", "", "乙", "调整", "1002", "存款", "", "5.31", ""],
        ["合计"] + [""] * 8 + ["5.31", "5.31"],
    ]


def sheet(values, headers=HEAD):
    b = io.BytesIO()
    with ZipFile(b, "w") as z:
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="测试" sheetId="1" r:id="x"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships><Relationship Id="x" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        data = ""
        for i, row in enumerate([headers] + values, 1):
            data += (
                f'<row r="{i}">'
                + "".join(
                    f'<c r="{chr(65 + j)}{i}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
                    for j, v in enumerate(row)
                )
                + "</row>"
            )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{ns}"><sheetData>{data}</sheetData></worksheet>',
        )
    return b.getvalue()


def check(values):
    from app.legacy_migration.tplus_sheet import analyze

    return analyze(inspect_file("sample.xlsx", sheet(values)), "2026-09", "2026-09")


def test_signed_totals_and_status_not_inferred():
    r = check(rows())
    assert (r["vouchers"], r["lines"], r["negative"], r["zero_net"], r["with_auxiliary"]) == (
        2,
        4,
        1,
        1,
        1,
    )
    assert r["debit"] == r["credit"] == "5.31" and r["footer"] and r["balanced"] == 2
    assert r["issues"] == [] and "原凭证状态" in r["missing"] and "原凭证 ID" in r["missing"]
    assert r["groups"][0]["number"] == "0001" and r["groups"][0]["word"] == "记"
    assert r["groups"][1]["start"] == 4 and r["groups"][1]["end"] == 5
    assert "测试" not in str(r) and "冲减" not in str(r)


@pytest.mark.parametrize(
    "row,col,value",
    [
        (0, 9, "5.32"),
        (1, 2, "10"),
        (4, 9, "0"),
        (1, 0, "2026-09-09"),
        (4, 1, "记-0003"),
        (1, 9, "1"),
        (1, 6, ""),
        (0, 10, "0.001"),
        (0, 1, "#"),
    ],
)
def test_malformed_data_is_never_green(row, col, value):
    data = rows()
    data[row][col] = value
    try:
        assert check(data)["issues"]
    except AccountingError as e:
        assert e.status == 422


def test_period_and_recurrent_number():
    data = rows()
    data[0][0] = "2026-10-01"
    with pytest.raises(AccountingError, match="期间|月份"):
        check(data)
    data = rows()
    assert check([data[0], *data[2:4], data[1]])["issues"]


@pytest.mark.parametrize("size", [569, 960, 1001])
def test_complete_large_group_and_authoritative_import(size):
    from app.legacy_migration.normalization import _normalize_payload

    data = []
    lines = []
    for i in range(size):
        d, c = ("1", "0") if i < size - 1 else ("0", str(size - 1))
        data.append(["2026-09-01", "记-0011", str(size - 1), "", "", "", "1001", "现金", "", d, c])
        lines.append(dict(ordinal=str(i + 1), account_code="1001", debit=d, credit=c))
    payload = dict(
        date="2026-09-01",
        external_id="s",
        voucher_type="记",
        number="11",
        status="未记账",
        lines=lines,
    )
    normalized = _normalize_payload("voucher", payload, {}, dict(currency="CNY"))
    assert len(normalized["lines"]) == size
    r = check(data)
    assert r["lines"] == size and r["vouchers"] == r["balanced"] == 1 and r["max_lines"] == size
    lines[-1]["ordinal"] = "1"
    with pytest.raises(ValueError, match="重复"):
        _normalize_payload("voucher", payload, {}, dict(currency="CNY"))


def supplemented():
    columns = ["原凭证 ID", "分录序号", "原凭证状态", "凭证字", "凭证号", "辅助核算"]
    values = rows()[:2]
    for i, row in enumerate(values, 1):
        row.extend(
            [
                "t-original",
                str(i),
                "已记账",
                "记",
                "0001",
                '{"department":"demo"}' if i == 1 else "",
            ]
        )
    values.append(rows()[-1] + [""] * len(columns))
    return HEAD + columns, values


def supplement_mapping():
    return dict(
        confirmed=True,
        columns=dict(
            date=0,
            description=5,
            account_code=6,
            debit=9,
            credit=10,
            external_id=11,
            ordinal=12,
            status=13,
            voucher_type=14,
            number=15,
            auxiliaries=16,
        ),
    )


def normalize_supplement(headers, values):
    from app.legacy_migration.normalization import normalize_records

    return normalize_records(
        "supplement.xlsx",
        sheet(values, headers),
        "vouchers",
        supplement_mapping(),
        dict(
            currency="CNY",
            external_book_id="demo",
            history_start="2026-09-01",
            history_end="2026-09-30",
            cutover_date="2026-10-01",
        ),
    )


def test_verified_supplement_not_blocked_by_footer_or_one_sided_amount():
    headers, data = supplemented()
    records, issues, meta = normalize_supplement(headers, data)
    assert not issues
    assert len(records) == 1 and meta["voucher_line_count"] == 2
    lines = records[0]["payload"]["lines"]
    assert lines[0]["auxiliaries"] == {"department": "demo"}
    assert lines[0]["credit"] == "0.00" and lines[1]["debit"] == "0.00"


@pytest.mark.parametrize(
    "index,value",
    [(11, "different-id"), (12, "1"), (12, "3"), (13, "作废"), (14, "转"), (15, "0002")],
)
def test_native_columns_cannot_disagree_with_group_or_ordinal(index, value):
    from app.legacy_migration.tplus_sheet import analyze

    headers, data = supplemented()
    data[1][index] = value
    report = analyze(inspect_file("file.xlsx", sheet(data, headers)), "2026-09", "2026-09")
    assert report["issue_count"] and "第 3 行" in " ".join(report["issues"])
    records, issues, _ = normalize_supplement(headers, data)
    assert not records and issues


def test_missing_evidence_does_not_disappear_in_mapping():
    headers, data = supplemented()
    data[0][16] = "{}"
    data[0][10] = data[1][9] = "0"
    records, issues, _ = normalize_supplement(headers, data[:2])
    assert issues and not records, "原辅助项不可静默丢失"


def test_separate_columns_for_official_import_are_listed_in_checklist():
    assert {"凭证字", "凭证号"}.issubset(check(rows())["missing"])


def test_reviewer_inbox_resumable_and_scope(migration_workspace):
    c = migration_workspace
    raw = sheet(rows())

    def submit():
        return c.service.upload(
            c.owner,
            c.book["id"],
            c.project,
            "test.xlsx",
            raw,
            "vouchers",
            {},
            c.service.get(c.owner, c.book["id"], c.project)["project"]["version"],
            uuid4().hex,
        )

    result = submit()
    assert result["inspection"]["voucher_check"]["lines"] == 4
    assert submit()["duplicate"]
    assert "migration" in DESKS["reviewer"]
    task = query(c, c.owner)[0]
    assert task["action_label"] == "补充凭证资料" and task["bucket"] == "action"
    assert task["ref"] == c.project and task["batch_id"] == result["file"]["id"]
    assert (
        c.service.inspection(c.owner, c.book["id"], c.project, result["file"]["id"])[
            "voucher_check"
        ]["vouchers"]
        == 2
    )
    assert not query(c, c.person())
    with pytest.raises(AccountingError):
        c.service.inspection(c.person(), c.book["id"], c.project, result["file"]["id"])
    with c.db.transaction(actor=c.owner) as conn:
        for table in ("sources", "vouchers", "drafts", "exports", "migration_jobs"):
            assert conn.execute("select count(*) from " + table).fetchone()[0] == 0


def test_month_check_http_read_only(client):
    owner = auth(client, "accountant")
    book = client.post(
        "/api/books", headers=owner, json={"name": "SYNTHETIC-本月试算", "period": "2026-09"}
    ).json()
    path = "/api/books/" + book["id"] + "/legacy-migrations/tplus-check"

    def post(actor, content):
        return client.post(path, headers=actor, files={"file": ("sample.xlsx", content)})

    raw = sheet(rows())
    result = post(owner, raw)
    assert result.status_code == 200, result.text
    assert result.json()["check"]["balanced"] == 2
    assert post(auth(client, "employee"), raw).status_code in (403, 404)
    values = rows()
    values[1][0] = "2026-11-01"
    assert post(owner, sheet(values)).status_code == 422
    with client.app.state.legacy_migration.db.transaction(actor=LOCAL_ACTOR) as conn:
        assert conn.execute("SELECT count(*) FROM migration_files").fetchone()[0] == 0
