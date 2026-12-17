"""OPT14: local loopback receiver proves alert dedupe, owner, ack and recovery.

No external network call is made: the receiver binds 127.0.0.1:0 and the sender
uses an opener with proxies disabled.  The existing AlertDispatcher is the
production alert assembly/silence/retry path; the receiver adds a receiver-side
owner routing table, acknowledgement ownership and resolve/reopen history.
"""

from __future__ import annotations

import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

from app.observability.alerting import Alert, AlertDispatcher
from tools.capacity.alert_local_receiver import LocalReceiverServer


def make_sender(base_url: str, *, token: str | None = None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def send(path: str, body: dict | None = None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Local-Receiver"] = token
        request = urllib.request.Request(base_url + path, data=data, headers=headers, method="POST" if body is not None else "GET")
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    return send


def alert_payload():
    return Alert(
        name="worker_unavailable",
        severity="critical",
        summary="有待处理任务，但后台进程心跳不可用",
        labels={"firm": "firm-local", "company": "company-local"},
        detail={"count": 2},
    )


def test_local_receiver_roundtrip_dedup_owner_ack_resolve_and_reopen(tmp_path: Path):
    now = [1000.0]
    log = tmp_path / "alert-events.jsonl"
    with LocalReceiverServer(log, clock=lambda: f"t-{int(now[0])}") as server:
        assert server.httpd.server_address[0] == "127.0.0.1"
        send = make_sender(server.base_url)
        assert send("/health")[0] == 200
        dispatcher = AlertDispatcher(
            lambda channel, payload: _expect_created_or_duplicate(send("/alerts", payload)),
            channel="webhook",
            silence_seconds=60,
            clock=lambda: now[0],
        )
        alert = alert_payload()
        first = dispatcher.dispatch(alert)
        assert first["status"] == "sent"
        incidents = server.receiver.list_incidents()
        assert len(incidents) == 1
        incident = incidents[0]
        assert incident["state"] == "open"
        # Owner is derived receiver-side from the name route, not payload labels.
        assert incident["owner"] == "platform-oncall"
        assert incident["seen_count"] == 1
        incident_id = incident["id"]

        # Duplicate inside the dispatcher silence window is not sent again.
        now[0] += 10
        assert dispatcher.dispatch(alert)["status"] == "silenced"
        assert server.receiver.list_incidents()[0]["seen_count"] == 1

        # After silence window the same fingerprint is delivered but receiver
        # deduplicates it into the same active incident.
        now[0] += 61
        assert dispatcher.dispatch(alert)["status"] == "sent"
        repeated = server.receiver.list_incidents()[0]
        assert repeated["id"] == incident_id
        assert repeated["seen_count"] == 2 and repeated["state"] == "open"

        # A different alert name/severity routes to a different owner.
        warning = Alert(name="queue_wait", severity="warning", summary="后台任务等待时间过长", labels={"firm": "firm-local"})
        now[0] += 1
        assert dispatcher.dispatch(warning)["status"] == "sent"
        assert len(server.receiver.list_incidents()) == 2
        second = server.receiver.list_incidents()[1]
        assert second["owner"] == "firm-ops"

        # Wrong owner cannot acknowledge; the assigned owner can, with reason.
        code, body = send(f"/alerts/{incident_id}/ack", {"owner": "firm-ops", "reason": "越权确认"})
        assert code == 403 and body["owner"] == "platform-oncall"
        code, body = send(f"/alerts/{incident_id}/ack", {"owner": "platform-oncall", "reason": "值班已接手排查"})
        assert code == 200 and body["state"] == "acknowledged"
        assert body["acknowledged_by"] == "platform-oncall" and body["ack_reason"] == "值班已接手排查"
        assert send(f"/alerts/{incident_id}/ack", {"owner": "platform-oncall", "reason": ""})[0] == 422

        # Duplicate refresh while acknowledged keeps acknowledgement and owner.
        now[0] += 61
        assert dispatcher.dispatch(alert)["status"] == "sent"
        kept = server.receiver.view(incident_id)
        assert kept["state"] == "acknowledged" and kept["seen_count"] == 3
        assert kept["acknowledged_by"] == "platform-oncall"

        # Resolve requires the assigned owner, records recovery, then a later
        # occurrence reopens as a new incident while preserving prior history.
        assert send(f"/alerts/{incident_id}/resolve", {"owner": "incident-commander", "reason": "非责任人"})[0] == 403
        code, body = send(f"/alerts/{incident_id}/resolve", {"owner": "platform-oncall", "reason": "后台心跳恢复并确认"})
        assert code == 200 and body["state"] == "resolved"
        assert send(f"/alerts/{incident_id}/ack", {"owner": "platform-oncall", "reason": "恢复后重开"})[0] == 409
        now[0] += 61
        assert dispatcher.dispatch(alert)["status"] == "sent"
        reopened = server.receiver.list_incidents()[2]
        assert reopened["id"] != incident_id
        assert reopened["state"] == "open" and reopened["owner"] == "platform-oncall"
        history = [incident["state"] for incident in server.receiver.list_incidents()]
        assert history == ["resolved", "open", "open"]

        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        kinds = [event["event"] for event in events]
        assert kinds.count("created") == 3 and "acknowledged" in kinds and "resolved" in kinds
        assert kinds.count("duplicate") == 2 and "rejected" in kinds
        assert any(event.get("action") == "resolve" for event in events if event["event"] == "rejected")


def _expect_created_or_duplicate(result):
    code, body = result
    assert code in {200, 201}, (code, body)
    return body


def test_dispatcher_retry_after_receiver_unavailable_then_recovery(tmp_path: Path):
    """Transport failure does not silence; once receiver is back alert is sent."""
    now = [2000.0]
    sleeps: list[float] = []
    attempts = {"count": 0}
    with LocalReceiverServer(tmp_path / "receiver.jsonl", clock=lambda: f"t-{int(now[0])}") as server:
        send = make_sender(server.base_url)

        def flaky_sender(channel, payload):
            attempts["count"] += 1
            if attempts["count"] <= 2:
                raise RuntimeError("本地接收器暂不可用（合成故障）")
            _expect_created_or_duplicate(send("/alerts", payload))

        dispatcher = AlertDispatcher(flaky_sender, silence_seconds=60, backoff_seconds=0.1, clock=lambda: now[0], sleep=sleeps.append)
        alert = alert_payload()
        result = dispatcher.dispatch(alert)
        assert result["status"] == "sent" and result["attempts"] == 3
        assert sleeps == [0.1, 0.2]
        assert len(server.receiver.list_incidents()) == 1

        def locked_sender(channel, payload):
            raise RuntimeError("接收器再次不可用")

        failing = AlertDispatcher(locked_sender, silence_seconds=60, max_attempts=2, backoff_seconds=0.1, clock=lambda: now[0], sleep=sleeps.append)
        other = Alert(name="queue_wait", severity="warning", summary="后台任务等待时间过长", labels={"firm": "firm-local"})
        failed = failing.dispatch(other)
        assert failed["status"] == "failed" and failed["attempts"] == 2
        # Failure is not remembered as sent: recovery after the backoff sends it.
        now[0] += 61
        recovered = dispatcher.dispatch(other)
        assert recovered["status"] == "sent" and recovered["attempts"] == 1
        assert len(server.receiver.list_incidents()) == 2
        assert server.receiver.list_incidents()[1]["owner"] == "firm-ops"


def test_local_receiver_rejects_malformed_and_missing_owner_fields(tmp_path: Path):
    with LocalReceiverServer(tmp_path / "receiver.jsonl") as server:
        send = make_sender(server.base_url)
        assert send("/alerts", {"schema": "wrong", "fingerprint": "x", "name": "a", "severity": "warning", "summary": "s"})[0] == 400
        assert send("/alerts", {"schema": "accounting.alert.v1", "fingerprint": "x", "name": "a", "severity": "fatal", "summary": "s"})[0] == 400
        code, body = send(
            "/alerts",
            {"schema": "accounting.alert.v1", "fingerprint": "f" * 64, "name": "unknown_name", "severity": "info", "summary": "仅信息", "labels": {"owner": "spoofed-owner"}},
        )
        assert code == 201 and body["owner"] == "duty-logger"
        incident_id = body["incident_id"]
        assert send(f"/alerts/{incident_id}/ack", {"reason": "无责任人"})[0] == 422
        assert send(f"/alerts/{incident_id}/ack", {"owner": "duty-logger"})[0] == 422
        assert send("/alerts/nope/ack", {"owner": "duty-logger", "reason": "不存在"})[0] == 404
        assert send("/alerts", "not-an-object")[0] == 400
        assert send("/missing")[0] == 404
