"""原表核对从实际登录、字节流到原行回执，全程不调用模型。"""

from hashlib import sha256
import pytest
from app.accounting.domain import AccountingError
from app.main import create_app
from test_fsc01_profiles import local_client
from test_business_api import auth
from test_stage12_import_wizard import xlsx

MONTH = "2026-10"
HEADER = "日期,单据号,车牌号,金额\n"
ROW = "2026-10-01,A01,川A12345,2.50\n"
TAXI = HEADER + ROW + "合计,,,2.50\n"


def read(source, kind="taxi", encoding="utf-8-sig"):
    from app.fsc.original_sheet import check_sheet

    return check_sheet(kind, MONTH, "示例单位", "表.csv", "text/csv", source.encode(encoding))


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_physical_lines_signed_subtotals_and_fingerprint(encoding):
    source = (
        '收款明细表\n\n日期,单据号,摘要,金额\n2026-10-01,A01,收 川A·12345 月租,"1,000.10"\n'
        "本页小计,,,1000.10\n\n2026/10/02,A02,退 川A12345 月租,-2.05\n"
        "小计,,,-2.05\n总计,,,998.05\n"
    )
    result = read(source, encoding=encoding)
    assert result["sha256"] == sha256(source.encode(encoding)).hexdigest()
    assert result["total_cents"] == 99805
    assert result["groups"] == [
        {"keys": ["川A12345"], "count": 2, "total_cents": 99805, "lines": [4, 7]}
    ]
    assert [c["line"] for c in result["checks"]] == [5, 8, 9]
    assert result["header_line"] == 3 and result["detail_count"] == 2
    assert result["verified"] is True


@pytest.mark.parametrize(
    "source,message",
    [
        (TAXI.replace("合计,,,2.50", "合计,,,2.51"), "第 3 行.*差额"),
        (HEADER + ROW + "小计,,,2.49\n合计,,,2.50", "第 3 行.*差额"),
        (TAXI.replace("10-01", "11-01"), "期间"),
        (TAXI.replace("10-01", "02-30"), "日期"),
        (HEADER + ROW + ROW, "重复"),
        (TAXI.replace("2.50", "2.505"), "金额"),
        (TAXI.replace("A01", "合计"), "汇总"),
        (TAXI.replace("金额", "金额,实收金额"), "金额"),
        (TAXI + ROW.replace("A01", "B02"), "合计"),
        (TAXI.replace("川A12345", "川A12345 川B12345"), "车牌"),
        ("单位名称：其他企业\n" + TAXI, "单位"),
        (
            TAXI.replace("车牌号", "单位名称,车牌号")
            .replace("川A12345", "别家,川A12345")
            .replace("合计,,,", "合计,,,,"),
            "单位",
        ),
        (
            TAXI.replace("金额", "币种,金额")
            .replace("川A12345,", "川A12345,USD,")
            .replace("合计,,,", "合计,,,,"),
            "币种",
        ),
        (TAXI.replace("A01", "=9+8"), "公式"),
    ],
)
def test_rejects_ambiguous_or_inconsistent_rows(source, message):
    with pytest.raises(AccountingError, match=message):
        read(source)


def test_no_fabricated_verification_when_no_total():
    assert read(HEADER + ROW)["verified"] is False
    assert read(HEADER + ROW + "小计,,,2.50")["verified"] is False


@pytest.mark.parametrize(
    "source",
    [
        TAXI.replace("2.50", "².50"),
        TAXI.replace("2.50", "②.50"),
        TAXI.replace("车牌号", "车牌号,摘要")
        .replace("川A12345,", "川A12345,代付 川B12345,")
        .replace("合计,,,", "合计,,,,"),
        TAXI.replace("车牌号", "车牌号,借贷方向")
        .replace("川A12345,", "川A12345,贷,")
        .replace("合计,,,", "合计,,,,"),
    ],
)
def test_do_not_reinterpret_amounts_or_silently_choose_conflicting_vehicle(source):
    with pytest.raises(AccountingError):
        read(source)


@pytest.mark.parametrize(
    "kind,cols,values",
    [
        ("property", "小区,收费项目,收款方式", "东区,物业费,微信"),
        ("hospital", "科室,就诊类型,结算类型", "内科,门诊,医保"),
        ("media", "项目编号", "XM-01"),
        ("management", "部门,关联方", "财务部,示例乙公司"),
    ],
)
def test_group_recipes(kind, cols, values):
    result = read(
        f"日期,{cols},金额\n2026-10-01,{values},10.00\n合计{',' * (cols.count(',') + 2)}10", kind
    )
    assert result["groups"][0]["keys"] == values.split(",")
    assert result["total_cents"] == 1000


def test_large_property_sample_preserves_all_contributions():
    source = "日期,单号,小区,费项,支付方式,金额\n"
    source += "".join(f"2026-10-02,{i},小区{i % 15},水费,现金,0.01\n" for i in range(3000))
    result = read(source + "合计,,,,,30.00", "property")
    assert len(result["groups"]) == 15 and result["total_cents"] == 3000
    assert sorted(n for g in result["groups"] for n in g["lines"]) == list(range(2, 3002))


@pytest.mark.parametrize(
    "source",
    [
        "姓名,日期,科室,就诊类型,结算类型,金额\n李某,2026-10-03,外科,门诊,医保,10",
        "患者姓名：李某\n日期,科室,就诊类型,结算类型,金额\n2026-10-03,内科,门诊,医保,10",
        "日期,科室,就诊类型,结算类型,金额\n2026-10-01,李某,门诊,医保,10",
        "日期,科室,就诊类型,结算类型,金额\n2026-10-01,内科,门诊,李某,10",
    ],
)
def test_hospital_refuses_non_aggregate_without_echo(source):
    with pytest.raises(AccountingError) as exc:
        read(source, "hospital")
    assert "李某" not in str(exc.value)


def test_xlsx_merged_heading_and_physical_positions():
    from app.fsc.original_sheet import check_sheet

    rows = [
        (1, ["收款明细表"]),
        (3, HEADER.strip().split(",")),
        (7, ROW.strip().split(",")),
        (9, ["合计", "", "", "2.50"]),
    ]
    body = ""
    for i, values in rows:
        cells = "".join(
            f'<c r="{col}{i}" t="inlineStr"><is><t>{v}</t></is></c>'
            for col, v in zip("ABCD", values)
        )
        body += f'<row r="{i}">{cells}</row>'
    xml = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        + body
        + '</sheetData><mergeCells><mergeCell ref="A1:D1"/></mergeCells></worksheet>'
    )

    def check(xml):
        return check_sheet("taxi", MONTH, "示例单位", "原表.xlsx", "", xlsx(xml))

    result = check(xml)
    assert result["sheet"] == "流水" and result["groups"][0]["lines"] == [7]
    for bad in [
        xml.replace("A1:D1", "C7:C9"),
        xml.replace('r="A7"', 'r="A8"'),
        xml.replace("<is><t>2.50", "<f>1+1</f><is><t>2.50"),
    ]:
        with pytest.raises(AccountingError):
            check(bad)


def test_scoped_http_preview_confirm_replay_and_receipt(tmp_path):
    app = create_app(tmp_path / "test.db", seed=True, attachment_root=tmp_path / "originals")
    with local_client(app) as client:
        manager = auth(client, "accountant")
        book = next(
            b
            for b in client.get("/api/workbench", headers=manager).json()["books"]
            if b["period"] == MONTH and b["permissions"]["manage"]
        )
        bid = book["id"]
        url = f"/api/fsc/books/{bid}/original-sheet"

        def post(source=TAXI, token="", headers=manager, endpoint=url):
            return client.post(
                endpoint,
                headers=headers,
                files={"file": ("原表.csv", source.encode(), "text/csv")},
                data={"recipe": "taxi", "confirm_fingerprint": token},
            )

        def history():
            return client.get("/api/fsc/imports", headers=manager, params={"book_id": bid}).json()[
                "items"
            ]

        before = history()
        assert post(headers=auth(client, "employee")).status_code in (403, 404)
        assert post(endpoint=url.replace(bid, "unknown-book")).status_code == 404
        result = post()
        assert result.status_code == 200, result.text
        preview = result.json()
        assert preview["can_register"] and preview["company_id"] == book["company_id"]
        token = preview["fingerprint"]
        assert post(TAXI.replace("2.50", "2.51"), token).status_code == 409
        assert post(HEADER + ROW, post(HEADER + ROW).json()["fingerprint"]).status_code == 409
        assert history() == before
        draft = post(token=token).json()["registration"]
        assert draft["status"] == "draft" and draft["total_cents"] == 250
        assert post(token=token).json()["registration"]["replayed"]
        assert len(history()) == len(before) + 1
        receipt = client.get(
            f"/api/fsc/imports/{draft['id']}/rows/1/receipt", headers=manager
        ).json()
        assert receipt["row"]["raw"]["source_line"] == 2
        assert receipt["sha256"] == preview["sha256"]
        previous = client.get(url, params={"recipe": "taxi"}, headers=manager)
        assert previous.status_code == 200
        recovered = previous.json()
        assert recovered["groups"] == preview["groups"]
        assert recovered["details"] == preview["details"]
        assert recovered["checks"] == preview["checks"]
        assert recovered["registration"]["id"] == draft["id"]
        origin = url + "/" + draft["id"] + "/file"
        assert client.get(origin, headers=manager).content == TAXI.encode()
        assert client.get(origin, headers=auth(client, "employee")).status_code in (403, 404)
        assert (
            client.post(
                url + "/" + draft["id"] + "/drafts",
                headers=manager,
                json={"accounts": {"debit": "1002", "credit": "1122"}},
            ).status_code
            == 409
        )
        assert recovered["can_register"] is False
        assert client.get(url, params={"recipe": "media"}, headers=manager).status_code == 404
        assert client.get(
            url, params={"recipe": "taxi"}, headers=auth(client, "employee")
        ).status_code in (403, 404)
        assert (
            client.post(
                f"/api/fsc/imports/{draft['id']}/confirm",
                headers=manager,
                json={"expected_version": 1},
            ).status_code
            == 403
        )
        changed = TAXI.replace("2.50", "2.60")
        assert post(changed, post(changed).json()["fingerprint"]).status_code == 409
