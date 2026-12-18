from test_firm_insights import local_client, auth, create_app


def test_entire_board_reconciles_with_authoritative_counts(tmp_path):
    app = create_app(tmp_path / "board.db", seed=True, attachment_root=tmp_path / "originals")
    with local_client(app) as client:
        headers = auth(client, "accountant")
        book = client.get("/api/workbench", headers=headers).json()["books"][0]
        data = client.get(
            "/api/firm/observability/insights", headers=headers, params={"period": book["period"]}
        ).json()
        assert data["risk_total"] >= len(data["risk"])
        assert data["risk_total"] == len(
            {r["book_id"] for r in data["close_matrix"] if r["book_id"] and r["has_risk"]}
        )
        assert "数据看板" in data["note"]
        for key in ("review_pending", "materials_pending"):
            assert sum(r[key] for r in data["close_matrix"] if r["book_id"]) == data["kpis"][key]
        assert (
            sum(1 for r in data["close_matrix"] if r.get("has_report"))
            == data["kpis"]["known_reports"]
        )

        for path in ("/api/workspace/tasks", "/api/documents/todos"):
            params = {"perspective": "reviewer", "period": book["period"], "book_id": book["id"]}
            response = client.get(path, headers=headers, params=params)
            assert response.status_code == 200
            rows = response.json().get("tasks", response.json().get("items"))
            assert response.json().get("pagination", response.json())["total"] >= 0
            assert all(r["book_id"] == book["id"] for r in rows)
            empty = client.get(
                path, headers=headers, params={**params, "book_id": "unavailable"}
            ).json()
            assert empty.get("pagination", empty)["total"] == 0
        assert (
            "management"
            not in client.get("/api/workspace/profile", headers=headers).json()["work_perspectives"]
        )
