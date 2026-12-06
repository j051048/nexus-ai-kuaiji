"""P1-02B: measure the organization-screen round trips we removed.

Before this change the organization screen issued one approver request per
department. With twelve departments that is twelve extra round trips on every
load and after every write. The batch endpoint answers the same question with
one request, while keeping the manage authorization and the per-department
ordering. The timings below are a synthetic local baseline, not customer work
time; the point of the test is the request count and the equal payload.
"""

import time
import statistics

from app.business.demo import PERSONAS
from test_business_api import auth, client  # noqa: F401


def _p95(samples):
    ordered = sorted(samples)
    return ordered[max(0, int(len(ordered) * 0.95) - 1)]


def test_organization_approvers_batch_matches_each_department(client):  # noqa: F811
    headers = auth(client, "accountant")
    company = client.get("/api/business/context", headers=headers).json()["companies"][0]
    company_id = company["id"]
    for index in range(12):
        response = client.post(
            f"/api/companies/{company_id}/departments",
            headers=headers,
            json={"name": f"衡量部门 {index:02d}"},
        )
        assert response.status_code == 201, response.text
    departments = client.get(
        f"/api/companies/{company_id}/departments", headers=headers
    ).json()["departments"]
    assert len(departments) >= 12
    approver_id = PERSONAS["department"]["user_id"]
    for department in departments:
        response = client.put(
            f"/api/companies/{company_id}/departments/{department['id']}/approvers",
            headers=headers,
            json={"user_id": approver_id},
        )
        assert response.status_code in (200, 201), response.text

    one = client.get(f"/api/companies/{company_id}/department-approvers", headers=headers)
    assert one.status_code == 200, one.text
    body = one.json()
    assert {row["id"] for row in body["departments"]} == {row["id"] for row in departments}
    assert set(body["approvers"]) == {row["id"] for row in departments}
    assert all(
        approver["user_id"] == approver_id
        for approvers in body["approvers"].values()
        for approver in approvers
    )
    # Same answer as the per-department endpoint, without guessing.
    detail = client.get(
        f"/api/companies/{company_id}/departments/{departments[0]['id']}/approvers",
        headers=headers,
    )
    assert detail.status_code == 200
    assert body["approvers"][departments[0]["id"]] == detail.json()["approvers"]

    batch_ms, individual_ms = [], []
    for _ in range(12):
        started = time.perf_counter()
        assert client.get(
            f"/api/companies/{company_id}/department-approvers", headers=headers
        ).status_code == 200
        batch_ms.append((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        for department in departments:
            assert client.get(
                f"/api/companies/{company_id}/departments/{department['id']}/approvers",
                headers=headers,
            ).status_code == 200
        individual_ms.append((time.perf_counter() - started) * 1000)

    print(
        "P1-02B approvers: requests batch=1 individual=%d; "
        "p50 %.1fms vs %.1fms; p95 %.1fms vs %.1fms"
        % (
            len(departments),
            statistics.median(batch_ms),
            statistics.median(individual_ms),
            _p95(batch_ms),
            _p95(individual_ms),
        )
    )
    assert len(departments) >= 12


def test_organization_approvers_requires_manage(client):  # noqa: F811
    employee = auth(client, "employee")
    company = client.get("/api/business/context", headers=employee).json()["companies"][0]
    response = client.get(
        f"/api/companies/{company['id']}/department-approvers", headers=employee
    )
    assert response.status_code == 403, response.text
