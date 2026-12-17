#!/usr/bin/env python3
"""OPT14: loopback-only local alert receiver for dedupe/owner/ack/recovery proof.

The receiver binds to an ephemeral ``127.0.0.1`` port, accepts the existing
``accounting.alert.v1`` webhook payload produced by
``app.observability.alerting.AlertDispatcher``, and records every event in an
append-only JSONL file when configured.  It never performs outbound network
calls.

Semantics verified by the accompanying test:

* dedupe: one active incident per fingerprint; repeats increment ``seen_count``
  without reopening an acknowledged incident or discarding acknowledgement;
* owner: responsibility is derived on the receiver side from the alert name
  (allowlisted routes) or severity, never trusted from payload labels;
* acknowledgement: only the assigned owner can acknowledge with a reason;
  duplicate deliveries keep the acknowledgement;
* recovery: only the assigned owner can resolve; a later occurrence of the
  same fingerprint opens a new incident and records the recovery history.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

SEVERITIES = ("info", "warning", "critical")
OWNER_ROUTES = {
    "worker_unavailable": "platform-oncall",
    "queue_wait": "firm-ops",
    "task_failures": "intelligence-oncall",
    "exception_backlog": "close-oncall",
}
SEVERITY_OWNERS = {
    "critical": "incident-commander",
    "warning": "oncall-engineer",
    "info": "duty-logger",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def owner_for(payload: dict) -> str:
    """Receiver-side routing table; never trusts a sender-supplied owner label."""
    return OWNER_ROUTES.get(str(payload.get("name", "")), SEVERITY_OWNERS[payload["severity"]])


def validate_alert(payload) -> dict:
    if not isinstance(payload, dict) or payload.get("schema") != "accounting.alert.v1":
        raise ValueError("仅接受 accounting.alert.v1 告警负载")
    for key in ("fingerprint", "name", "severity", "summary"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise ValueError(f"告警缺少字段：{key}")
    if payload["severity"] not in SEVERITIES:
        raise ValueError("告警级别无效")
    if "labels" in payload and not isinstance(payload["labels"], dict):
        raise ValueError("告警标签必须是对象")
    return payload


class AlertReceiver:
    """In-memory incident store with append-only JSONL evidence."""

    def __init__(self, log_path: str | Path | None = None, *, clock=_now):
        self._clock = clock
        self._log_path = Path(log_path) if log_path else None
        self._lock = threading.RLock()
        self._incidents: dict[str, dict] = {}
        self._active: dict[str, str] = {}
        self._sequence = 0
        if self._log_path:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_path.write_text("", encoding="utf-8")

    def _record(self, event: dict) -> None:
        if self._log_path:
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")

    def ingest(self, payload) -> tuple[int, dict]:
        payload = validate_alert(payload)
        digest = payload["fingerprint"]
        with self._lock:
            stamp = self._clock()
            incident_id = self._active.get(digest)
            if incident_id:
                incident = self._incidents[incident_id]
                incident["seen_count"] += 1
                incident["last_seen_at"] = stamp
                if payload.get("summary"):
                    incident["summary"] = payload["summary"]
                event = {
                    "event": "duplicate",
                    "incident_id": incident_id,
                    "fingerprint": digest,
                    "state": incident["state"],
                    "owner": incident["owner"],
                    "seen_count": incident["seen_count"],
                    "at": stamp,
                }
                self._record(event)
                return 200, {
                    "status": "duplicate",
                    "incident_id": incident_id,
                    "state": incident["state"],
                    "owner": incident["owner"],
                    "seen_count": incident["seen_count"],
                }
            self._sequence += 1
            incident_id = f"inc-{self._sequence:04d}"
            owner = owner_for(payload)
            incident = {
                "id": incident_id,
                "fingerprint": digest,
                "name": payload["name"],
                "severity": payload["severity"],
                "summary": payload["summary"],
                "labels": dict(payload.get("labels") or {}),
                "owner": owner,
                "state": "open",
                "seen_count": 1,
                "opened_at": stamp,
                "last_seen_at": stamp,
                "acknowledged_at": None,
                "acknowledged_by": None,
                "ack_reason": None,
                "resolved_at": None,
                "resolved_by": None,
                "resolve_reason": None,
                "history": [],
            }
            self._incidents[incident_id] = incident
            self._active[digest] = incident_id
            self._record(
                {
                    "event": "created",
                    "incident_id": incident_id,
                    "fingerprint": digest,
                    "name": incident["name"],
                    "severity": incident["severity"],
                    "owner": owner,
                    "state": "open",
                    "at": stamp,
                }
            )
            return 201, {
                "status": "created",
                "incident_id": incident_id,
                "state": "open",
                "owner": owner,
            }

    def _transition(self, incident_id: str, action: str, body) -> tuple[int, dict]:
        if not isinstance(body, dict):
            return 400, {"error": "请求体必须是 JSON 对象"}
        actor = body.get("owner")
        reason = body.get("reason")
        if not isinstance(actor, str) or not actor.strip():
            return 422, {"error": "必须提供责任人 owner"}
        if not isinstance(reason, str) or not reason.strip():
            return 422, {"error": "必须填写原因 reason"}
        with self._lock:
            incident = self._incidents.get(incident_id)
            if not incident:
                return 404, {"error": "告警不存在"}
            if actor != incident["owner"]:
                self._record(
                    {
                        "event": "rejected",
                        "action": action,
                        "incident_id": incident_id,
                        "actor": actor,
                        "required_owner": incident["owner"],
                        "at": self._clock(),
                    }
                )
                return 403, {"error": "只有当前责任人可以处理该告警", "owner": incident["owner"]}
            if incident["state"] == "resolved":
                return 409, {"error": "告警已恢复，不能再次处理"}
            if action == "ack":
                if incident["state"] == "acknowledged":
                    return 200, self.view(incident_id)
                incident["state"] = "acknowledged"
                incident["acknowledged_at"] = self._clock()
                incident["acknowledged_by"] = actor
                incident["ack_reason"] = reason.strip()
                incident["history"].append(
                    {"action": "ack", "owner": actor, "reason": reason.strip(), "at": incident["acknowledged_at"]}
                )
                self._record(
                    {
                        "event": "acknowledged",
                        "incident_id": incident_id,
                        "owner": actor,
                        "reason": reason.strip(),
                        "at": incident["acknowledged_at"],
                    }
                )
                return 200, self.view(incident_id)
            if action == "resolve":
                incident["state"] = "resolved"
                incident["resolved_at"] = self._clock()
                incident["resolved_by"] = actor
                incident["resolve_reason"] = reason.strip()
                incident["history"].append(
                    {"action": "resolve", "owner": actor, "reason": reason.strip(), "at": incident["resolved_at"]}
                )
                if self._active.get(incident["fingerprint"]) == incident_id:
                    del self._active[incident["fingerprint"]]
                self._record(
                    {
                        "event": "resolved",
                        "incident_id": incident_id,
                        "owner": actor,
                        "reason": reason.strip(),
                        "at": incident["resolved_at"],
                    }
                )
                return 200, self.view(incident_id)
            return 404, {"error": "未知动作"}

    def view(self, incident_id: str) -> dict:
        with self._lock:
            incident = self._incidents.get(incident_id)
            if not incident:
                return {}
            return json.loads(json.dumps(incident))

    def list_incidents(self) -> list[dict]:
        with self._lock:
            return [json.loads(json.dumps(item)) for item in self._incidents.values()]


def make_handler(receiver: AlertReceiver):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002 - silence test output
            return

        def _send(self, code: int, data: dict) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64_000:
                return None
            raw = self.rfile.read(length) if length else b""
            try:
                return json.loads(raw.decode("utf-8")) if raw else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None

        def do_GET(self):  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/health":
                self._send(200, {"status": "ok", "receiver": "loopback-local"})
                return
            if path == "/alerts":
                self._send(200, {"incidents": receiver.list_incidents()})
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            path = urlsplit(self.path).path
            body = self._body()
            if body is None:
                self._send(400, {"error": "JSON 无效或过大"})
                return
            try:
                if path == "/alerts":
                    try:
                        code, data = receiver.ingest(body)
                    except ValueError as error:
                        code, data = 400, {"error": str(error)}
                    self._send(code, data)
                    return
                parts = [part for part in path.split("/") if part]
                if len(parts) == 3 and parts[0] == "alerts" and parts[2] in {"ack", "resolve"}:
                    code, data = receiver._transition(parts[1], parts[2], body)
                    self._send(code, data)
                    return
                self._send(404, {"error": "not found"})
            except Exception as error:  # noqa: BLE001 - keep receiver alive
                self._send(500, {"error": type(error).__name__})

    return Handler


class LocalReceiverServer:
    """Thread-managed loopback HTTP server; usable from tests and CLI."""

    def __init__(self, log_path: str | Path | None = None, *, clock=_now):
        self.receiver = AlertReceiver(log_path, clock=clock)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.receiver))
        self.httpd.daemon_threads = True
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=5)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def main(argv=None):
    parser = argparse.ArgumentParser(description="OPT14 本地回环告警接收器（仅 127.0.0.1）")
    parser.add_argument("--port", type=int, default=0, help="监听端口，默认 0 由系统分配")
    parser.add_argument("--log", default=None, help="追加事件 JSONL 路径")
    args = parser.parse_args(argv)
    if args.port < 0 or args.port > 65535:
        parser.error("端口无效")
    receiver = AlertReceiver(args.log)
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(receiver))
    httpd.daemon_threads = True
    print(json.dumps({"receiver": "loopback-local", "host": "127.0.0.1", "port": httpd.server_address[1]}), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
