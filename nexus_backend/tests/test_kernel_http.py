from app.agent_runtime.worker import KernelWorker
from test_stage15_conversations_api import application, local_client, auth, SyntheticChatProvider


def test_api_real_session_commands_and_reconnect(tmp_path, monkeypatch):
    provider = SyntheticChatProvider()
    app = application(tmp_path, provider)
    url = "/api/agent-runtime/runs"
    with local_client(app) as client:
        headers = auth(client, "accountant")
        employee = auth(client, "employee")
        b = client.get("/api/workbench", headers=headers).json()["books"][0]
        body = {"book_id": b["id"], "period": b["period"], "idempotency_key": "http1"}
        monkeypatch.setenv("ACCOUNTING_KERNEL_ENABLED", "0")
        assert client.post(url, headers=headers, json=body).status_code == 404
        monkeypatch.setenv("ACCOUNTING_KERNEL_ENABLED", "1")
        monkeypatch.setenv("ACCOUNTING_KERNEL_BOOKS", b["id"])
        book_path = "/api/agent-runtime/books/" + b["id"]
        monkeypatch.setenv("ACCOUNTING_KERNEL_MEMORY", "0")
        monkeypatch.setenv("ACCOUNTING_KERNEL_INSPECTIONS", "0")
        assert client.get(book_path + "/templates", headers=headers).status_code == 404
        assert client.get(book_path + "/inspections", headers=headers).json() == {"enabled": False}
        assert client.post(book_path + "/inspections/missing", headers=headers).status_code == 404
        monkeypatch.setenv("ACCOUNTING_KERNEL_MEMORY", "1")
        assert client.get(book_path + "/templates", headers=headers).json()["items"] == []
        assert client.get(book_path + "/templates", headers=employee).status_code in {403, 404}
        caps = "/api/agent-runtime/capabilities?company_id=" + b["company_id"]
        assert client.get(caps, headers=headers).json()["items"][0]["book_id"] == b["id"]
        for target in (caps + "&book_id=other", caps + "other"):
            assert client.get(target, headers=headers).json()["items"] == []
        assert client.post(url, headers=headers, json=body).status_code == 503
        assert not KernelWorker(app.state.kernel).run_once()
        response = client.post(url, headers=headers, json=body)
        assert response.status_code == 202, response.text
        row = response.json()
        path = url + "/" + row["id"]
        assert (
            client.post(
                path + "/corrections",
                headers=headers,
                json={"prefer": "voucher.status", "acknowledged": True, "snippet": "untrusted"},
            ).status_code
            == 422
        )
        assert client.get(path, headers=employee).status_code in {403, 404}
        assert (
            client.post(url, headers=headers, json={**body, "actor_id": "other"}).status_code == 422
        )
        assert client.get(url, headers=headers).json()["items"][0]["id"] == row["id"]
        worker = KernelWorker(app.state.kernel)
        worker.run_once()
        events = client.get(path + "/events?after=1", headers=headers).json()["items"]
        assert len(events) == 1 and events[0]["seq"] == 2
        command = {"expected_version": 2, "idempotency_key": "cancel"}
        assert client.post(path + "/input", headers=headers, json=command).status_code == 422
        assert client.post(path + "/takeover", headers=headers, json=command).status_code == 422
        assert (
            client.post(path + "/cancel", headers=headers, json=command).json()["state"]
            == "cancelled"
        )
        assert client.get(path, headers=headers).json()["state"] == "cancelled"
        assert client.get(path + "/replay", headers=headers).json()["reason"] == "cancel"
        assert client.get(path + "/replay", headers=employee).status_code in {403, 404}
        assert not worker.run_once() and provider.calls == 0
