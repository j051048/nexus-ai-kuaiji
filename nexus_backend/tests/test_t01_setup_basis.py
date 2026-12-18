from test_onboarding_setup import _context, _factory


def test_setup_requires_exact_period_and_shows_unconfirmed_basis(tmp_path):
    app, client = _factory(tmp_path, "t01-scope.db")
    with client:
        headers = {"Authorization": "Bearer " + client.get("/api/session").json()["token"]}
        book = _context(app)
        params = dict(company_id=book["company_id"], book_id=book["id"], period=book["period"])
        url = "/api/firm/onboarding/setup"
        wrong = "2027-01" if book["period"] != "2027-01" else "2027-02"
        assert (
            client.get(url, params={**params, "period": wrong}, headers=headers).status_code == 404
        )
        result = client.get(url, params=params, headers=headers)
        assert result.status_code == 200
        basis = result.json()["accounting_basis"]
        assert basis["ledger_source"] == "default"
        assert basis["closing_mode"] == "unconfirmed"
        assert basis["ledger_selected"] is False
        assert basis["status"] == "needs_confirmation"
