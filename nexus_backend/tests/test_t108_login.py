"""Only a bare shared desk may omit the unused, unscoped home queue."""

from fastapi.testclient import TestClient
from app.main import create_app


def test_desk_login_skips_only_generic_queue_and_rechecks_role(tmp_path, monkeypatch):
    app = create_app(tmp_path / "t108.db", seed=True)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40083)) as client:
        workspace = app.state.workspace
        seen = []
        real = workspace.list_in_connection

        def record(*a, **kw):
            seen.append(True)
            return real(*a, **kw)

        monkeypatch.setattr(workspace, "list_in_connection", record)
        for persona, omit in [("accountant", True), ("employee", False)]:
            token = client.get("/api/session", params={"persona": persona}).json()["token"]
            headers = {"Authorization": "Bearer " + token}
            normal = client.get("/api/workspace/bootstrap", headers=headers)
            assert normal.status_code == 200 and normal.json()["tasks"] is not None
            seen.clear()
            desk = client.get("/api/workspace/bootstrap?desk_landing=true", headers=headers)
            assert desk.status_code == 200
            payload = normal.json()
            if omit:
                payload["tasks"] = None
            assert len(seen) == int(not omit)
            assert desk.json() == payload


def test_desk_read_disables_jit_only_within_the_read_transaction(tmp_path, monkeypatch):
    app = create_app(tmp_path / "t108-jit.db", seed=True)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40084)) as client:
        token = client.get("/api/session", params={"persona": "accountant"}).json()["token"]
        headers = {"Authorization": "Bearer " + token}
        db = app.state.workspace.db
        original = db.transaction
        reads = []

        def observe(*args, **kwargs):
            reads.append((kwargs.get("jit"), kwargs.get("write", False)))
            return original(*args, **kwargs)

        monkeypatch.setattr(db, "transaction", observe)
        response = client.get("/api/workspace/tasks?perspective=accountant", headers=headers)
        assert response.status_code == 200
        assert (False, False) in reads
        reads.clear()
        assert client.get("/api/workspace/profile", headers=headers).status_code == 200
        assert reads and all(jit is None for jit, _ in reads)
