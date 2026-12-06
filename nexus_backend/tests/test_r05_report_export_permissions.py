"""R05：已发布报表 Excel 导出的服务端权限矩阵与下载入口。

关键反例是同企业“能看不能导”：只读/编辑人员可以打开报表，但没有
``export`` 能力时接口必须拒绝，且列表要告诉前端不能给下载入口。
"""

from __future__ import annotations

import pytest

import p02_business_fixture as journey
from app.accounting.domain import Actor
from app.accounting.models import FirmMemberGrant
from pytest import MonkeyPatch
from test_p0_03_taxi_dual_period import _build, drill  # noqa: F401

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture(scope="module")
def published(tmp_path_factory):
    monkeypatch = MonkeyPatch()
    monkeypatch.setattr("app.main.validate_environment", lambda settings, path: False)
    session = _build(tmp_path_factory.mktemp("r05") / "drill")
    try:
        state = journey.seed_nonzero_flow(session.client, session.headers, session.ids)
        journey.complete_close_delivery(session.client, session.headers, session.ids, state)
        yield session
    finally:
        session.stack.close()
        monkeypatch.undo()


def _reports(session, headers):
    response = session.client.get(
        f"/api/reports?book_id={session.ids['book']}", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["reports"]


def _published_report(session):
    reports = _reports(session, session.headers["accountant"])
    published = [row for row in reports if row["status"] == "published"]
    assert published, reports
    return published[0]


def test_same_company_viewer_can_see_but_not_download(published):
    report = _published_report(published)
    rows = _reports(published, published.headers["customer"])
    target = next(row for row in rows if row["id"] == report["id"])
    assert target["status"] == "published"
    # 列表明确标记不可导出，页面据此不显示/禁用下载入口。
    assert target["can_export"] is False
    assert all(row["can_export"] is False for row in rows)

    denied = published.client.get(
        f"/api/reports/{report['id']}/export.xlsx", headers=published.headers["customer"]
    )
    assert denied.status_code == 403, denied.text
    assert "导出" in denied.json()["detail"]
    assert denied.headers.get("content-type", "").startswith("application/json")


def test_accountant_can_download_a_published_snapshot(published):
    report = _published_report(published)
    rows = _reports(published, published.headers["accountant"])
    assert rows[0]["can_export"] is True

    response = published.client.get(
        f"/api/reports/{report['id']}/export.xlsx", headers=published.headers["accountant"]
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(XLSX)
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.content[:2] == b"PK"


def test_other_company_cannot_download(published):
    report = _published_report(published)
    response = published.client.get(
        f"/api/reports/{report['id']}/export.xlsx", headers=published.headers["outsider"]
    )
    assert response.status_code in {403, 404}, response.text
    assert response.content[:2] != b"PK"


@pytest.mark.parametrize("role", ["finance", "customer"])
def test_editor_and_viewer_report_rows_expose_no_export(published, role):
    rows = _reports(published, published.headers[role])
    assert rows
    assert all(row["can_export"] is False for row in rows)


def test_unpublished_report_is_not_downloadable(drill):  # noqa: F811
    # seed_nonzero_flow 会生成草稿报表并停在发布之前。
    state = journey.seed_nonzero_flow(drill.client, drill.headers, drill.ids)
    response = drill.client.get(
        f"/api/reports/{state['report_id']}/export.xlsx", headers=drill.headers["accountant"]
    )
    assert response.status_code == 409, response.text
    assert "发布" in response.json()["detail"] or "重新生成" in response.json()["detail"]


def test_revoked_exporter_is_refused_even_with_a_live_session(published):
    # 放在最后：降级会改变后续用例的状态。把事务所复核员降为经办人，
    # 账套仍可读，但 export 能力立即消失。
    report = _published_report(published)
    owner = Actor(published.ids["users"]["owner"], published.ids["firm"])
    published.app.state.directory.grant_firm_member(
        owner,
        FirmMemberGrant(
            email=published.credentials["accountant"]["email"],
            role="operator",
        ),
    )

    # 已打开的页面还持有旧令牌；服务端必须按实时能力拒绝。
    denied = published.client.get(
        f"/api/reports/{report['id']}/export.xlsx", headers=published.headers["accountant"]
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == "当前账号没有导出该报表的权限"
