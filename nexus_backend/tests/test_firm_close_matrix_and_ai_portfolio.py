"""End-to-end API checks for group six-step close matrix and firm-wide AI portfolio control."""

from app.main import create_app
from test_business_api import auth
from test_firm_insights import local_client


def test_insights_returns_six_step_close_matrix_and_preserves_unopened_companies(tmp_path):
    app = create_app(tmp_path / "matrix.db", seed=True, attachment_root=tmp_path / "originals")
    with local_client(app) as client:
        manager = auth(client, "accountant")
        # 新增一家本期尚未开账的活跃企业，验证矩阵不丢人、不补零
        created = client.post(
            "/api/companies",
            headers=manager,
            json={"name": "测试未开账子公司"},
        )
        assert created.status_code == 201, created.text
        unopened_company = created.json()

        book = client.get("/api/workbench", headers=manager).json()["books"][0]
        response = client.get(
            "/api/firm/observability/insights",
            headers=manager,
            params={"period": book["period"]},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        matrix = body["close_matrix"]
        assert (
            sum(item["open_cases"] for item in matrix if item["book_id"])
            == body["kpis"]["exceptions"]
        )
        assert len(matrix) >= 2

        by_company = {row["company_id"]: row for row in matrix}
        assert unopened_company["id"] in by_company
        missing_row = by_company[unopened_company["id"]]
        assert missing_row["book_id"] is None
        assert missing_row["has_blocker"] is True
        assert missing_row["steps"]["book"]["status"] == "missing"
        assert missing_row["steps"]["sources"]["status"] == "missing"
        assert missing_row["steps"]["close"]["status"] == "missing"

        opened_row = next(row for row in matrix if row["book_id"] == book["id"])
        assert set(opened_row["steps"]) == {
            "book",
            "sources",
            "materials",
            "review",
            "report",
            "close",
        }
        assert opened_row["steps"]["book"]["status"] == "done"

        # 没有任何账套的未来月份依然完整列出全部纳管公司
        empty_res = client.get(
            "/api/firm/observability/insights",
            headers=manager,
            params={"period": "2030-01"},
        )
        assert empty_res.status_code == 200
        assert len(empty_res.json()["close_matrix"]) == body["kpis"]["managed_companies"]


def test_operations_portfolio_aggregates_and_audits_ai_switch_toggle(tmp_path):
    app = create_app(tmp_path / "portfolio.db", seed=True, attachment_root=tmp_path / "originals")
    with local_client(app) as client:
        manager = auth(client, "accountant")
        employee = auth(client, "employee")

        # 非事务所管理层严禁访问全所总控
        denied = client.get("/api/operations/portfolio", headers=employee)
        assert denied.status_code == 403

        res = client.get("/api/operations/portfolio", headers=manager, params={"period": "2026-10"})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["period"] == "2026-10"
        assert body["summary"]["total_companies"] == len(body["companies"])
        assert len(body["companies"]) >= 1

        target = body["companies"][0]
        next_enabled = not target["ai_enabled"]
        # 通过原生带并发锁与审计理由的开关接口完成切换
        toggle = client.patch(
            f"/api/admin/companies/{target['company_id']}/ai-control",
            headers=manager,
            json={
                "enabled": next_enabled,
                "reason": "一屏总控巡检后切换智能外发开关",
                "expected_enabled": target["ai_enabled"],
                "expected_updated_at": target["ai_updated_at"],
                "expected_company_version": target["company_version"],
            },
        )
        assert toggle.status_code == 200, toggle.text

        refreshed = client.get(
            "/api/operations/portfolio", headers=manager, params={"period": "2026-10"}
        ).json()
        updated = next(
            row for row in refreshed["companies"] if row["company_id"] == target["company_id"]
        )
        assert updated["ai_enabled"] is next_enabled
        assert (
            refreshed["summary"]["ai_enabled_count"] + refreshed["summary"]["ai_paused_count"]
            == refreshed["summary"]["total_companies"]
        )
