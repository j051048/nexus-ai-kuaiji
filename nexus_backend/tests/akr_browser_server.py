"""Optional T81 local rehearsal for the five operating roles and the kernel.

Use three independent terminals at the repository root. No credentials or
pre-existing database are needed. The test identity service is C01, not GoTrue.

1. python -B nexus_backend/tests/akr_browser_server.py --out tmp_test/akr-demo
2. In a clean shell set E2E_LOCAL_ISOLATION=1 and
   ACCOUNTING_API_PROXY=http://127.0.0.1:18980, then run
   node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 18981 --strictPort
3. Once ready.json exists, node scripts/t81_browser_gate.cjs tmp_test/akr-demo --akr
   Then python -B scripts/t81_downloads.py tmp_test/akr-demo --akr

Create tmp_test/akr-demo/stop and stop Vite after the run. Use a new output
directory for each rehearsal. Never attach fixture-private.json or identity/.
"""

import argparse
import json
import os
import socket
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def _isolate():
    for key in list(os.environ):
        if key.upper().startswith(
            ("ACCOUNTING_", "SUPABASE_", "OPENAI_", "DEEPSEEK_", "ZEABUR_", "PG", "VITE_", "SMTP_")
        ) or key.upper() in {"DATABASE_URL", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}:
            os.environ.pop(key, None)
    os.environ.update(ACCOUNTING_ENV="test", ACCOUNTING_ALLOWED_ORIGINS="http://127.0.0.1:18981")
    connect, resolve = socket.socket.connect, socket.getaddrinfo
    local = {"127.0.0.1", "localhost", "::1"}

    def local_connect(instance, address):
        if isinstance(address, tuple) and address[0] not in local:
            raise RuntimeError("AKR host forbids external connections")
        return connect(instance, address)

    def local_resolve(host, *args, **kwargs):
        if host not in local and host not in {None, b"127.0.0.1"}:
            raise RuntimeError("AKR host forbids external DNS")
        return resolve(host, *args, **kwargs)

    socket.socket.connect = local_connect
    socket.getaddrinfo = local_resolve


def _serve(stack, app, port):
    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            access_log=False,
            log_level="warning",
            lifespan="off",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    def stop():
        server.should_exit = True
        thread.join(15)

    stack.callback(stop)
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("AKR local HTTP server did not start")
        time.sleep(0.1)
    return thread


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    output = Path(parser.parse_args().out).resolve()
    if not output.is_relative_to(ROOT / "tmp_test") or output.exists():
        raise ValueError("Use a fresh directory inside tmp_test")
    _isolate()
    sys.path[:0] = [str(ROOT / "nexus_backend"), str(ROOT)]
    import pytest
    from app.accounting.database import Database
    from app.agent_runtime.store import Runtime
    from app.agent_runtime.worker import KernelWorker
    from c01_identity_fixture import _private_write, _secure
    from t81_browser_fixture import prepare
    from test_opt15_pilot_dual_period import _local_env

    output.mkdir(parents=True, mode=0o700)
    _secure(output)
    with ExitStack() as stack:
        patch = stack.enter_context(pytest.MonkeyPatch.context())
        env = stack.enter_context(_local_env(output, patch))
        # T81 accepts a GoTrue-style caller ID. C01 assigns the ID on creation.
        identity = SimpleNamespace(
            provision=lambda _, email, password: env.identity.provision(email, password),
            login=env.identity.login,
        )
        session = SimpleNamespace(
            client=env.client,
            app=env.app,
            provider=env.provider,
            ids={"firm": env.firm_id, "users": {"owner": env.owner_id}},
            headers={"owner": env.owner_headers},
        )
        data = prepare(session, identity)
        os.environ.update(
            ACCOUNTING_KERNEL_ENABLED="1",
            ACCOUNTING_KERNEL_BOOKS=",".join(b["id"] for b in data["books"] + data["live"]),
            ACCOUNTING_KERNEL_SCENARIOS="tplus_receipt,tplus_report,settlement",
            ACCOUNTING_KERNEL_HANDOFF="1",
        )
        if not env.app.state.kernel.require_worker:
            raise RuntimeError("API must require a recent kernel worker signal")
        db = Database(output / "opt15.db")
        stack.callback(db.close)
        stop = output / "stop"
        ready = output / "worker-ready"

        def consume():
            worker = KernelWorker(Runtime(db))
            while not stop.exists():
                job = worker.run_once()
                if not ready.exists():
                    ready.touch()
                if job:
                    print("KernelWorker claimed", job, flush=True)
                else:
                    time.sleep(0.2)

        thread = threading.Thread(target=consume, daemon=True)
        thread.start()
        stack.callback(thread.join, 15)
        stack.callback(stop.touch)
        auth = _serve(stack, env.identity.app, 18982)
        api = _serve(stack, env.app, 18980)
        deadline = time.monotonic() + 15
        while not ready.exists():
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("KernelWorker did not start")
            time.sleep(0.1)
        _private_write(
            output / "fixture-private.json",
            json.dumps(
                {
                    "auth_origin": env.identity.origin,
                    "auth_local_origin": "http://127.0.0.1:18982",
                    "cases": {"t81": data},
                },
                ensure_ascii=False,
            ).encode(),
        )
        (output / "ready.json").write_text(
            json.dumps({"api": "http://127.0.0.1:18980", "cases": ["t81"]}), encoding="utf-8"
        )
        print("Ready for local browser checks", flush=True)
        while not stop.exists():
            if not all(t.is_alive() for t in (thread, auth, api)):
                raise RuntimeError("A local rehearsal service stopped")
            time.sleep(0.5)


if __name__ == "__main__":
    main()
