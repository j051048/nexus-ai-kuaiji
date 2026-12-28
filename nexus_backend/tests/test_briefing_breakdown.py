"""已复核报表下钻必须以整套分录核准总额，再分页或筛选。"""

import pytest

from test_group_briefing_trace import published, query  # noqa: F401


@pytest.mark.parametrize("metric", ["expenses_cents", "profit_cents", "cash_closing_cents"])
def test_group_totals_are_whole_report_not_just_visible_page(published, metric):
    all_rows = query(published, metric=metric).json()
    after = query(published, metric=metric, offset=30).json()
    assert after["lines"] == []
    assert after["groups"] == all_rows["groups"]
    assert (
        sum(r["amount_cents"] for r in after["groups"]) + after["opening_cents"]
        == after["total_cents"]
    )
    assert sum(r["count"] for r in after["groups"]) == all_rows["count"]
    for item in all_rows["groups"]:
        part = query(published, metric=metric, group_key=item["key"]).json()
        assert part["group_by"] == "account" and part["group_key"] == item["key"]
        assert part["total_cents"] == all_rows["total_cents"]
        assert item["count"] == part["count"] > 0
        assert all(line["group_key"] == item["key"] for line in part["lines"])
        assert sum(line["amount_cents"] for line in part["lines"]) == item["amount_cents"]


def test_project_missing_stays_separate_no_inference_from_description(published):
    data = query(published, group_by="project").json()
    assert data["groups"] == [
        dict(key="none", label="未列项目", count=data["count"], amount_cents=data["total_cents"])
    ]
    assert data["lines"][0]["group_key"] == "none"


@pytest.mark.parametrize(
    "params,status",
    [
        (dict(group_key="foreign"), 409),
        (dict(group_by="project", group_key="account:foreign"), 409),
        (dict(group_by="employee"), 422),
        (dict(group_by="project", role="finance"), 403),
    ],
)
def test_unknown_or_foreign_group_is_never_whole_report(published, params, status):
    r = query(published, **params)
    assert r.status_code == status
    assert "groups" not in r.json() and "lines" not in r.json()
