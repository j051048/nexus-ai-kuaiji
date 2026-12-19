"""A single team must handle ten live, non-empty local periods."""

from test_opt15_pilot_dual_period import (
    local_pilot,
    _prepare_matrix,
    _run_flows,
    _assert_matrix_and_isolation,
    _assert_separation_and_leave,
    uuid4,
)


def test_shared_five(local_pilot, monkeypatch):
    run_team(local_pilot, monkeypatch)


def run_team(env, monkeypatch, *, independent=False):
    matrix = _prepare_matrix(env, uuid4().hex[:8], shared=True)
    assert len({p.id for c in matrix.companies.values() for p in c.team.values()}) == 5
    from collections import Counter
    from test_opt15_pilot_dual_period import journey

    original = journey.call
    actions = Counter()
    setup = Counter()
    daily = Counter()
    people = {p.headers["Authorization"]: key for key, p in matrix.companies[0].team.items()}
    people[env.owner_headers["Authorization"]] = "administrator"

    def audited(client, method, path, headers, *args, **kwargs):
        result = original(client, method, path, headers, *args, **kwargs)
        if method != "GET" and result.status_code < 300:
            person = people.get(headers["Authorization"], "external")
            area = path.split("/")[2]
            actions[person, area] += 1
            if independent and person == "administrator":
                assert (
                    path.startswith("/api/opening/")
                    or path.endswith("/ledger/managers")
                    or path.endswith("/intelligence/settings")
                ), path
                setup[area] += 1
            if independent and area == "reports":
                daily[person, path.split("/")[-1]] += 1
        return result

    monkeypatch.setattr(journey, "call", audited)
    monkeypatch.setattr("shared_month_fixture.call", audited)
    _run_flows(env, matrix, monkeypatch, independent=independent)
    for data in matrix.companies.values():
        first, second = data.states
        assert first["bank_closing_cents"] == 889971
        assert second["coverage_payload"]["opening"] == "8899.71"
        assert second["bank_closing_cents"] == 779942
        assert first["payable_remaining_cents"] == second["payable_remaining_cents"] == 1000000
        assert first["batch_id"] != second["batch_id"]
    _assert_matrix_and_isolation(env, matrix)
    if independent:
        assert daily == {
            ("B", "reports"): 20,
            ("B", "validate"): 20,
            ("E", "review"): 20,
            ("E", "publish"): 10,
        }, daily
        assert setup["books"] == 10 and setup["companies"] == 5
        # A real E -> A export qualifies as a trial only in its own unit and period.
        from app.accounting.admin_staffing import _trial_export

        with env.app.state.admin.db.transaction(actor=env.owner_actor) as conn:
            for unit in matrix.companies.values():
                for book in unit.books:
                    assert _trial_export(
                        conn, env.firm_id, unit.company["id"], book["id"], book["period"]
                    )
                    assert not _trial_export(
                        conn, env.firm_id, matrix.other_company["id"], book["id"], book["period"]
                    )
        assert actions["B", "b04-close"] == 20 and actions["E", "b04-close"] == 20
        assert actions["A", "tplus"] and actions["E", "tplus"]
        assert all(
            s["strict_five_blocker"] is None for d in matrix.companies.values() for s in d.states
        )
    else:
        _assert_separation_and_leave(env, matrix)
        assert actions["administrator", "reports"] and actions["administrator", "b04-close"]
        assert actions["A", "books"] and actions["administrator", "tplus"]
    evidence = {
        "strict_five": independent,
        "augmented": not independent,
        "admin_setup_only": dict(setup),
        "report_steps": [[a, b, n] for (a, b), n in sorted(daily.items())],
        "successful_mutating_requests_including_replays": [
            [actor, area, n] for (actor, area), n in sorted(actions.items())
        ],
        "periods": [
            dict(
                entity=i + 1,
                **{
                    k: s[k]
                    for k in (
                        "period",
                        "book_id",
                        "event_id",
                        "attachment_id",
                        "opening_version_id",
                        "bank_account_id",
                        "report_id",
                        "payment_voucher_id",
                        "workbook_voucher_id",
                        "voucher_id",
                        "batch_id",
                        "archive_id",
                        "package_id",
                        "bank_closing_cents",
                        "payable_remaining_cents",
                        "strict_five_blocker",
                        "customer_acknowledged",
                    )
                },
            )
            for i, d in matrix.companies.items()
            for s in d.states
        ],
        "roster": [
            [i + 1, b["period"], role, p.id]
            for i, d in matrix.companies.items()
            for b in d.books
            for role, p in d.team.items()
        ],
    }
    from scripts.plt09_measurement import ROLES

    evidence["scorecard"] = [
        [i + 1, b["period"], code, label, "未采集"]
        for i, d in matrix.companies.items()
        for b in d.books
        for code, label in ROLES
    ]
    assert len(evidence["roster"]) == 50 and len(evidence["scorecard"]) == 150
    for key in (
        "batch_id",
        "archive_id",
        "book_id",
        "package_id",
        "event_id",
        "voucher_id",
        "payment_voucher_id",
        "workbook_voucher_id",
        "attachment_id",
        "bank_account_id",
        "report_id",
    ):
        assert len({r[key] for r in evidence["periods"] if r[key]}) == 10
    assert all(r["customer_acknowledged"] for r in evidence["periods"])
    import json

    if independent:
        from scripts.shared_pilot_records import export_records

        export_records(evidence, env.originals.parent / "daily-records")
        from five_leave_fixture import exercise_leave

        evidence["separate_leave_drill"] = exercise_leave(env, monkeypatch, matrix)

    (env.originals.parent / "team-evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8"
    )


def test_true_year_rollover():
    import p02_business_fixture as flow

    assert flow.opening_terms("2027-01", prior_close=973190)["3104"] == 26810
    assert flow.opening_terms("2027-01", prior_close=889971, shared=True)["3104"] == 110029
    import pytest

    with pytest.raises(ValueError):
        flow.opening_terms("2027-01", prior_close=1000000)
