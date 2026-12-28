"""集团汇报只能从本人可见的已复核报表追溯本期正式凭证。"""

import json

import pytest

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
