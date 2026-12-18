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


def run_team(env, monkeypatch):
    matrix = _prepare_matrix(env, uuid4().hex[:8], shared=True)
    assert len({p.id for c in matrix.companies.values() for p in c.team.values()}) == 5
    from collections import Counter
    from test_opt15_pilot_dual_period import journey

    original = journey.call
    actions = Counter()
    people = {p.headers["Authorization"]: key for key, p in matrix.companies[0].team.items()}
    people[env.owner_headers["Authorization"]] = "administrator"

    def audited(client, method, path, headers, *args, **kwargs):
        result = original(client, method, path, headers, *args, **kwargs)
        if method != "GET" and result.status_code < 300:
            actions[people.get(headers["Authorization"], "external"), path.split("/")[2]] += 1
        return result

    monkeypatch.setattr(journey, "call", audited)
    monkeypatch.setattr("shared_month_fixture.call", audited)
    _run_flows(env, matrix, monkeypatch)
    for data in matrix.companies.values():
        first, second = data.states
        assert first["bank_closing_cents"] == 973190
        assert second["coverage_payload"]["opening"] == "9731.90"
        assert second["bank_closing_cents"] == 946380
        assert first["payable_remaining_cents"] == second["payable_remaining_cents"] == 1000000
        assert first["batch_id"] != second["batch_id"]
    _assert_matrix_and_isolation(env, matrix)
    _assert_separation_and_leave(env, matrix)
    assert actions["administrator", "reports"] and actions["administrator", "b04-close"]
    assert actions["A", "books"] and actions["administrator", "tplus"]
    evidence = {
        "strict_five": False,
        "augmented": True,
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
        "attachment_id",
        "bank_account_id",
        "report_id",
    ):
        assert len({r[key] for r in evidence["periods"] if r[key]}) == 10
    assert all(r["customer_acknowledged"] for r in evidence["periods"])
    import json

    (env.originals.parent / "team-evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8"
    )


def test_true_year_rollover():
    import p02_business_fixture as flow

    assert flow.opening_terms("2027-01", prior_close=973190)["3104"] == 26810
    import pytest

    with pytest.raises(ValueError):
        flow.opening_terms("2027-01", prior_close=1000000)
