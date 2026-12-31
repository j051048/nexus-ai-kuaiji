"""集团汇报只能从本人可见的已复核报表追溯本期正式凭证。"""

import json

import pytest

from test_p1_01_document_chain import docs  # noqa: F401

from test_r05_report_export_permissions import _published_report, published  # noqa: F401


def query(case, *, role="owner", **changes):
    report = _published_report(case)
    params = dict(
        company_id=case.ids["company"],
        book_id=case.ids["book"],
        period=report["period"],
        report_id=report["id"],
        version=report["version"],
        metric="expenses_cents",
    )
    return case.client.get(
        "/api/reports/briefing", headers=case.headers[role], params=params | changes
    )


def test_real_published_amounts_trace_to_voucher_and_original(published):
    content = json.loads(_published_report(published)["content_json"])
    for metric, expected in (
        ("expenses_cents", content["profit_statement"]["expense_cents"]),
        ("profit_cents", content["profit_statement"]["profit_cents"]),
        ("revenue_cents", content["profit_statement"]["revenue_cents"]),
        ("cash_closing_cents", content["cash_flow"]["closing_cash_cents"]),
    ):
        response = query(published, metric=metric)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total_cents"] == expected
        assert (
            sum(item["amount_cents"] for item in body["lines"]) + body["opening_cents"] == expected
        )
        if metric == "expenses_cents":
            assert expected != 0
            voucher = body["lines"][0]["voucher_id"]
            detail = published.client.get(
                f"/api/posting/vouchers/{voucher}", headers=published.headers["owner"]
            )
            assert detail.status_code == 200, detail.text
            assert detail.json()["originals"]
            assert "originals" not in body["lines"][0]


@pytest.mark.parametrize(
    "args, code",
    [
        (dict(period="2026-09"), 409),
        (dict(company_id="wrong"), 409),
        (dict(report_id="wrong"), 409),
        (dict(version=701), 409),
        (dict(metric="identity"), 422),
        (dict(role="customer"), 403),
        (dict(role="finance"), 403),
    ],
)
def test_briefing_rejects_scope_or_permission_change(published, args, code):
    response = query(published, **args)
    assert response.status_code == code, response.text
    assert "lines" not in response.json()


def test_r29a_projection_only_returns_aggregates_and_validates_scope(published):
    s = published
    period = _published_report(s)["period"]
    url = "/api/firm/observability/group-snapshot"
    def read(role="owner", **kwargs):
        return s.client.get(url, headers=s.headers[role], params={"period": period, **kwargs})

    resp = read()
    assert resp.status_code == 200, resp.text
    page = resp.json()
    assert page["period"] == period and page["official"] is None
    assert page["official_companies"] == 0 and page["posted_companies"] >= 1
    assert page["locked_books"] >= 1 and page["work_companies"] <= page["companies"]
    assert page["budget"] is None
    for needle in (s.ids["company"], s.ids["book"], "book_id", "voucher", "report_id", "user_id", "company_id", "name", "units", "details"):
        assert needle not in resp.text
    assert read(through="2025-04-02").status_code == 422
    assert read(through=period+"-32").status_code == 422
    assert read("customer",detail=True).status_code == 403
    personal = read(detail=True).json()
    assert s.ids["company"] in [r["company_id"] for r in personal["units"]]


def test_r29a_contributions_keep_exact_cents_and_reject_unmatched_ledgers():
    from app.observability.group_snapshot import movement
    def inputs(delta):
        return {("c"+str(i),"ledger"+str(i),"enterprise"): value for i,value in enumerate(delta)}
    current = inputs([9901, 60, -91, 120, 74, 77])
    base = inputs([10001, 59, 10, 21, 70, 75])
    change = movement(current, base)
    assert [r["cents"] for r in change["top"]] == [-101, -100, 99]
    assert change["other_cents"] == 7
    assert sum(r["cents"] for r in change["top"]) + change["other_cents"] == change["delta_cents"] == -95
    for key in (("c0","another","enterprise"), ("c0","ledger0","small_enterprise")):
        wrong = base.copy()
        wrong[key] = wrong.pop(next(iter(wrong)))
        assert movement(current, wrong) is None
    assert movement(current, inputs([0])) is None
    assert movement({}, {}) is None


def test_r29a_five_six_or_twenty_one_companies_no_default_page_cap(docs):
    from app.observability.group_snapshot import GroupSnapshot
    from app.accounting.models import BookCreate
    from app.accounting.service import AccountingService

    service = AccountingService(docs.db)
    board = GroupSnapshot(docs.db)
    service.create_book(docs.manager, BookCreate(name="独立明细账",period="2026-10",company_id=docs.book["company_id"]))
    for i in range(3,22):
        service.create_book(docs.manager, BookCreate(name=f"合成{i}",period="2026-10"))
        if i not in (5,6,21):
            continue
        page=board.read(docs.manager, "2026-10", detail=True)
        ids={r["company_id"] for r in page["units"]}
        assert len(ids)==page["companies"]==page["covered_companies"]==i
        assert docs.other_tenant_book["company_id"] not in ids
        assert page["books"]==i+2
        assert page["official"] is page["posted"] is page["previous"]["change"] is None
        assert page["measured_books"]==page["work_companies"]==0
