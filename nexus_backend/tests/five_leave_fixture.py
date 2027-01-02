from datetime import datetime, timedelta, timezone
from test_opt15_pilot_dual_period import _call, _prepare_matrix, _provision, uuid4, BookMemberGrant


def exercise_leave(env, monkeypatch, matrix=None):
    suffix = uuid4().hex[:8]
    live = matrix is not None
    matrix = matrix or _prepare_matrix(env, suffix, shared=True)
    case = matrix.companies[0]
    book = case.books[0]["id"]
    base = f"/api/books/{book}/review-delegations"
    e = case.team["E"]
    backup = _provision(
        env,
        env.firm_id,
        f"reserve-{suffix}@example.test",
        "Leave-local-only-" + uuid4().hex,
        "合成独立替补",
        "reviewer",
    )
    env.directory.grant_book_member(
        env.owner_actor, book, backup.id, BookMemberGrant(role="viewer")
    )
    result = _call(env, "GET", base, e.headers)
    assert backup.id in {r["user_id"] for r in result["candidates"]}
    assert not {p.id for p in case.team.values()} & {r["user_id"] for r in result["candidates"]}
    now = datetime.now(timezone.utc)
    body = dict(
        to_user_id=backup.id,
        starts_at=(now - timedelta(minutes=1)).isoformat(),
        ends_at=(now + timedelta(days=1)).isoformat(),
        reason="复核员休假仅限本账套",
    )
    req = _call(env, "POST", base, e.headers, body, 201)
    approve = base + "/" + req["id"] + "/approve"
    assert req["status"] == "pending"
    pending = _call(env, "GET", base, env.owner_headers)["items"][0]
    assert pending["can_approve"] and not pending["effective"]
    _call(env, "POST", approve, e.headers, {}, 403)
    _call(env, "POST", approve, env.owner_headers, {})
    other = matrix.companies[1].books[0]["id"]
    _call(env, "GET", f"/api/books/{other}/trial-balance", backup.headers, expected=404)
    path = "/api/tplus/export-batches"
    payload = dict(book_id=book, dataset="vouchers", idempotency_key="leave")
    first = _call(
        env, "POST", path + "/review-preview", backup.headers, payload, 200 if live else 409
    )
    if not live:
        assert "没有可导出的已记账凭证" in first["detail"]
    _call(env, "POST", path, backup.headers, payload, 403)
    stale = {**body, "starts_at": now.isoformat()}
    _call(env, "POST", base, e.headers, stale, 409)
    env.directory.revoke_book_member(env.owner_actor, book, e.id)
    effective = _call(env, "GET", base, env.owner_headers)["items"][0]
    assert effective["effective"] and not effective["can_approve"]
    denied = env.client.get(f"/api/books/{book}/trial-balance", headers=e.headers)
    assert denied.status_code in (403, 404)
    _call(env, "POST", path + "/review-preview", backup.headers, payload, 200 if live else 409)
    if live:
        a = case.team["A"].headers
        prior = path + "/" + case.states[0]["batch_id"] + "/content"
        _call(env, "GET", prior, a, expected=409)
        view = _call(env, "POST", path + "/review-preview", backup.headers, payload)
        grant = _call(
            env,
            "POST",
            path + "/authorize",
            backup.headers,
            dict(**payload, preview_digest=view["digest"]),
        )
        overview = "/api/tplus/overview?book_id=" + book
        pending = _call(env, "GET", overview, a)["handoff_batch"]
        assert pending == {
            "id": case.states[0]["batch_id"],
            "status": "receipt_matched",
            "claimed": False,
        }
        result = _call(env, "POST", path, a, grant, 201)
        viewed = _call(env, "GET", overview, a)
        assert viewed["review_grant"] == grant
        assert viewed["handoff_batch"] == {**pending, "claimed": True}
        # Reauthorization after a leave must not mint another identical file.
        assert result["batch"]["id"] == case.states[0]["batch_id"] and result["idempotent_replay"]
        content = path + "/" + result["batch"]["id"] + "/content"
        _call(env, "GET", content, a)
    _call(
        env,
        "POST",
        base + "/" + req["id"] + "/revoke",
        env.owner_headers,
        {"reason": "复核员返岗结束替补"},
    )
    _call(env, "POST", path + "/review-preview", backup.headers, payload, 403)
    ended = _call(env, "GET", base, env.owner_headers)["items"][0]
    assert ended["status"] == "revoked" and not ended["effective"]
    if live:
        _call(env, "GET", content, a, expected=409)
        assert _call(env, "GET", overview, a)["handoff_batch"] is None
        return {
            "prior_invalidated": True,
            "substitute_release": True,
            "revoked": True,
            "extra_people": 1,
        }
