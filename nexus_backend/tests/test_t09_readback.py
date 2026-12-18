import base64, csv, io
import pytest
from app.accounting.domain import AccountingError
from app.documents.month_end import MonthEnd, Upload
from app.documents.service import DocumentService
from test_d4_voucher_archive import ready_case, close_case, business, archive, freeze, service  # noqa: F401


def readback(c):
    s = MonthEnd(DocumentService(c.db))
    b = c.book["id"]
    blank = s.readback_template(c.manager, b)
    rows = list(csv.reader(io.StringIO(blank["csv"].lstrip("\ufeff"))))
    assert all(not r[-1] for r in rows[1:])
    assert {r[4] for r in rows[1:]} == {
        "科目余额表",
        "明细账",
        "辅助账",
        "资产负债表",
        "利润表",
        "现金流量表",
    }

    def upload(source, rev):
        f = io.StringIO()
        csv.writer(f).writerows(source)
        return s.submit(
            c.manager,
            b,
            Upload(
                kind="external", revision=rev, data=base64.b64encode(f.getvalue().encode()).decode()
            ),
        )

    with pytest.raises(AccountingError):
        s.readback_template(c.foreign, b)
    for r in rows[1:]:
        r[-1] = "0.00"
    bad = [r.copy() for r in rows]
    bad[1][-1] = "0.01"
    bad[2][-1] = ""
    bad[3][5] = "多余项"
    changed = upload(bad, 0)
    assert changed["status"] == "blocked"
    assert {"差额", "空值", "缺行", "多行"} <= {r.get("issue") for r in changed["rows"]}
    with pytest.raises(AccountingError):
        s.sign(c.reviewer, b, "external", 1)
    old = [r.copy() for r in rows]
    old[1][3] = "其他版本"
    assert upload(old, 1)["status"] == "blocked"
    ok = upload(rows, 2)
    assert ok["status"] == "ready", ok["errors"]
    with pytest.raises(AccountingError):
        s.sign(c.manager, b, "external", 3)
    assert s.sign(c.reviewer, b, "external", 3)["status"] == "signed"


def test_full_readback_archive(ready_case):
    c = ready_case
    s = MonthEnd(DocumentService(c.db))
    b = c.book["id"]
    blank = s.readback_template(c.manager, b)
    rows = list(csv.reader(io.StringIO(blank["csv"].lstrip("\ufeff"))))
    for r in rows[1:]:
        r[-1] = "0.00"
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    review = s.submit(
        c.manager,
        b,
        Upload(
            kind="external", revision=0, data=base64.b64encode(buf.getvalue().encode()).decode()
        ),
    )
    assert review["scope"] == "ledger_v1"
    freeze(c)
    created = archive(c)
    detail = service(c).detail(c.manager, b, created["id"])
    assert any(r["kind"] == "tplus_readback" for r in detail["items"])


def test_cash_split(business):
    from test_tax02_closing import _account, _post, _line
    from test_b04_pilot import setup_b03
    from app.reports.service import ReportService

    c = business
    opening, p = setup_b03(c)
    asset = _account(c, "1601", "营运车辆", "asset", "debit")
    _post(
        c,
        p,
        [
            _line(opening["expense"], debit="2.00"),
            _line(asset, debit="3.01"),
            _line(opening["bank"], credit="5.01"),
        ],
        "t09-split",
    )
    flow = ReportService(c.db).create(c.manager, c.book["id"], c.book["period"])["content"][
        "cash_flow"
    ]
    assert (flow["operating_cents"], flow["investing_cents"], flow["net_change_cents"]) == (
        -200,
        -301,
        -501,
    )
    assert not flow["unclassified_count"]
    assert sum(a["amount_cents"] for a in flow["allocations"]) == -501


def test_assignment_date_and_contract(business):
    from test_h3_fleet import (
        test_fleet_contribution_keeps_unallocated_cost_and_does_not_fake_net_profit as fixture,
    )
    from app.reports.fleet import FleetMetricsService

    fixture(business)
    c = business
    result = FleetMetricsService(c.db).overview(c.manager, c.book["id"], c.book["period"])
    rows = result["contracts"]
    assert len(rows) == 2
    assert {r["contract"] for r in rows} == {"C1"}
    assert sum(r["fee_cents"] for r in rows) == 22500
    assert sum(r["cost_cents"] for r in rows) == 0
    assert result["contract_unassigned_cost_cents"] == 5000
    assert all(
        r["outstanding_cents"] is None or r["outstanding_cents"] == r["fee_cents"] for r in rows
    )


def test_drill_published_to_reversed_document(close_case):
    from test_d4_voucher_archive import (
        test_red_reversal_chain_is_archived_and_v1_stays_unchanged as prepare,
    )

    c = close_case
    prepare(c)
    s = MonthEnd(DocumentService(c.db))
    b = c.book["id"]
    blank = s.readback_template(c.manager, b)
    template = list(csv.reader(io.StringIO(blank["csv"].lstrip("\ufeff"))))
    for row in template[1:]:
        row[-1] = "0.00"
    buf = io.StringIO()
    csv.writer(buf).writerows(template)
    view = s.submit(
        c.manager,
        b,
        Upload(
            kind="external", revision=0, data=base64.b64encode(buf.getvalue().encode()).decode()
        ),
    )
    assert view["status"] == "blocked"
    assert any(x["issue"] == "差额" for x in view["rows"] if x["sheet"] == "明细账")
    rows = [x for x in view["rows"] if x["sheet"] == "利润表" and x.get("account_id")]
    assert rows
    found = []
    for row in rows:
        trace = s.readback_trace(c.manager, b, view["report_id"], row["account_id"])
        found.extend(e for e in trace["entries"] if e["documents"])
    assert len({x["voucher_id"] for x in found}) >= 2
    with pytest.raises(AccountingError):
        s.readback_trace(c.manager, b, "旧版本", rows[0]["account_id"])
    with pytest.raises(AccountingError):
        s.readback_trace(c.actors["employee"], b, view["report_id"], rows[0]["account_id"])
    with pytest.raises(AccountingError):
        s.readback_trace(c.manager, c.other_book["id"], view["report_id"], rows[0]["account_id"])
