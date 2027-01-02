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
    for needle in (
        s.ids["company"],
        s.ids["book"],
        "book_id",
        "voucher",
        "report_id",
        "user_id",
        "company_id",
        "name",
        "units",
        "details",
    ):
        assert needle not in resp.text
    assert read(through="2025-04-02").status_code == 422
    assert read(through=period + "-32").status_code == 422
    assert read("customer", detail=True).status_code == 403
    personal = read(detail=True).json()
    assert s.ids["company"] in [r["company_id"] for r in personal["units"]]


def test_r29a_contributions_keep_exact_cents_and_reject_unmatched_ledgers():
    from app.observability.group_snapshot import movement

    def inputs(delta):
        return {
            ("c" + str(i), "ledger" + str(i), "enterprise"): value for i, value in enumerate(delta)
        }

    current = inputs([9901, 60, -91, 120, 74, 77])
    base = inputs([10001, 59, 10, 21, 70, 75])
    change = movement(current, base)
    assert [r["cents"] for r in change["top"]] == [-101, -100, 99]
    assert change["other_cents"] == 7
    assert (
        sum(r["cents"] for r in change["top"]) + change["other_cents"]
        == change["delta_cents"]
        == -95
    )
    for key in (("c0", "another", "enterprise"), ("c0", "ledger0", "small_enterprise")):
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
    service.create_book(
        docs.manager,
        BookCreate(name="独立明细账", period="2026-10", company_id=docs.book["company_id"]),
    )
    for i in range(3, 22):
        service.create_book(docs.manager, BookCreate(name=f"合成{i}", period="2026-10"))
        if i not in (5, 6, 21):
            continue
        page = board.read(docs.manager, "2026-10", detail=True)
        ids = {r["company_id"] for r in page["units"]}
        assert len(ids) == page["companies"] == page["covered_companies"] == i
        assert docs.other_tenant_book["company_id"] not in ids
        assert page["books"] == i + 2
        assert page["official"] is page["posted"] is page["previous"]["change"] is None
        assert page["measured_books"] == page["work_companies"] == 0


def test_fifth_detail_only_coverage_and_report_draft(published):
    s = published
    period = _published_report(s)["period"]

    def fetch(role="owner", **args):
        return s.client.get(
            "/api/firm/observability/group-snapshot",
            headers=s.headers[role],
            params={"period": period, "analysis": True, **args},
        )

    assert fetch().status_code == 422
    assert fetch("customer", detail=True).status_code == 403
    r = fetch(detail=True)
    assert r.status_code == 200, r.text
    assert "no-store" in r.headers["Cache-Control"]
    page = r.json()
    x = page["analysis"]
    assert x["period"] == period and x["through"] == page["through"]
    assert x["weekly"]["start"] <= page["through"]
    assert x["previous"] is None and not x["year"]
    item = next(row for row in x["ledgers"] if row["book_id"] == s.ids["book"])
    assert len(item["cash_plan"]["weeks"]) == 13
    assert item["budget"]["limit_cents"] is None
    assert item["fleet"] is None
    assert not any(
        word in json.dumps(x)
        for word in ("counterparty", "user_id", "driver", "plate", "account_number")
    )
    assert (
        "analysis"
        not in s.client.get(
            "/api/firm/observability/group-snapshot",
            headers=s.headers["owner"],
            params={"period": period},
        ).json()
    )


def test_fifth_movements_compare_standards_do_not_invent_expense_or_totals():
    from app.observability.management import changes

    k = ("a", "ledger", "enterprise")
    j = ("a", "another", "enterprise")

    def money(c, r, p):
        return dict(cash_cents=c, revenue_cents=r, profit_cents=p)

    curr = {k: money(107, 203, -20), j: money(-7, 200, 5)}
    base = {k: money(97, 202, 62), j: money(-8, 201, 6)}
    out = changes(curr, base)
    assert {k: v["delta_cents"] for k, v in out.items()} == {
        "cash": 11,
        "revenue": 0,
        "expense": 83,
        "profit": -83,
    }
    assert out["profit"]["top"] == [dict(company_id="a", cents=-83)]
    assert changes(curr, {k: base[k]}) is None
    assert changes(curr, {k: base[k], ("a", "another", "small"): base[j]}) is None


def test_fifth_funds_plan_boundaries_and_missing_dates():
    from app.observability.management import cash_plan
    from datetime import date, timedelta

    now = date(2026, 10, 31)

    def item(days, kind="receivable", n=101):
        return kind, (now + timedelta(days=days)).isoformat() if days is not None else None, n

    p = cash_plan(
        now,
        [item(i) for i in [-91, -90, -60, -30, -1, 0, 1, 7, 8, 91, 92, None]]
        + [item(1, "payable", 200)],
    )
    assert p["past_receivable"] == [202, 101, 101, 101]
    assert p["today"] == [101, 0] and p["unknown"] == [101, 0]
    assert p["weeks"][0] == [202, 200] and p["weeks"][1] == p["weeks"][12] == [101, 0]
    assert p["later"] == [101, 0]
    assert p["weeks"][2] == [0, 0]
    assert cash_plan(now, [])["items"] == 0
    from app.accounting.domain import AccountingError

    with pytest.raises(AccountingError):
        cash_plan(now, [item(-1, n=-1)])


def test_payment_ceiling_is_not_multiplied_or_assumed():
    from app.observability.management import budget

    class Rows:
        def execute(self, sql, args):
            return entries

    b = dict(firm_id="f", company_id="c", id="b", period="2026-10")
    line = dict(
        budget_code="维修",
        amount_cents=51,
        budget_amount_cents=100,
        status="approved",
        duplicate_of=None,
    )
    entries = [line, line]
    p = budget(Rows(), b, "2026-10-31")
    assert p["limit_cents"] == 100 and p["registered_cents"] == 102 and p["over"] == 1
    for change in [
        dict(budget_code=None),
        dict(duplicate_of="old"),
        dict(budget_amount_cents=102),
        dict(status="exception"),
    ]:
        entries = [line, {**line, **change}]
        p = budget(Rows(), b, "2026-10-31")
        assert (
            p["unverified"] == 1
            and p["limit_cents"] is None
            and p["registered_cents"] is None
            and p["over"] is None
        )
