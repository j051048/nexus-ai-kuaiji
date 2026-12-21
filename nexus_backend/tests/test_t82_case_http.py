"""A copied case URL must not allow stale selection or attachment writes."""

from test_stage8_cases_api import client, prepare, cmd, uuid4, attachment_bytes  # noqa: F401


def test_case_scope_rejects_wrong_company_book_period_before_upload_or_submit(client):
    emp, dept, _, accountant, event, mapping, task = prepare(client)
    path = "/api/cases/" + task["id"]
    scope = dict(
        company_id=event["company_id"],
        book_id=mapping["book_id"],
        period=event["payload"]["occurred_on"][:7],
    )
    assert client.get(path, headers=accountant, params=scope).status_code == 200
    for mismatch in (dict(company_id="other"), dict(book_id="other"), dict(period="2120-01")):
        bad = scope | mismatch
        assert client.get(path, headers=accountant, params=bad).status_code == 404
        assert client.get(path + "/assignees", headers=accountant, params=bad).status_code == 404
        assert (
            client.post(
                path + "/respond", headers=emp, params=bad, json=cmd(task, fields={"用途": "申请"})
            ).status_code
            == 404
        )
        assert (
            client.post(
                path + "/attachments",
                headers=emp,
                params=dict(**bad, expected_version=task["version"], idempotency_key=uuid4().hex),
                files={"file": ("补件.png", attachment_bytes(), "image/png")},
            ).status_code
            == 404
        )
        assert (
            client.post(
                path + "/attachments",
                headers=emp,
                params=dict(**bad, expected_version=task["version"], idempotency_key=uuid4().hex),
                data={"upload_id": "expired"},
            ).status_code
            == 404
        )
    assert client.get(path, headers=emp).json()["version"] == task["version"]
    assert client.get(path, headers=dept, params=scope).status_code == 404
    assert (
        client.post(
            path + "/attachments",
            headers=emp,
            params=dict(**scope, expected_version=task["version"], idempotency_key=uuid4().hex),
            files={"file": ("补件.png", attachment_bytes(), "image/png")},
        ).status_code
        == 200
    )
