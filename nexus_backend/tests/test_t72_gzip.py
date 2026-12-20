"""Exercise the compression middleware shared by local API and browser gates."""

import asyncio
import gc
import gzip
import sys
from unittest.mock import patch

import pytest
from starlette.middleware.gzip import GZipMiddleware


def test_gzip_request_lifetimes_and_integrity():
    # A disconnected request can keep frames reachable through traceback cycles.
    # Release them during this test, not at interpreter shutdown.
    problems = []
    payload = bytes(range(256)) * 1024
    encoded = gzip.compress(payload)

    async def check(parts, *, headers=(), cancel=False, accepts=True):
        output = []

        async def send(msg):
            output.append(msg)
            if cancel and msg["type"] == "http.response.body":
                raise asyncio.CancelledError

        async def endpoint(scope, receive, respond):
            retained = [respond]
            retained.append(retained)
            await respond({"type": "http.response.start", "status": 200, "headers": list(headers)})
            for i, body in enumerate(parts):
                await respond(
                    {"type": "http.response.body", "body": body, "more_body": i + 1 < len(parts)}
                )

        async def receive():
            return {"type": "http.disconnect"}

        middleware = GZipMiddleware(endpoint, minimum_size=512, compresslevel=6)
        request = {"type": "http", "headers": [(b"accept-encoding", b"gzip")] if accepts else []}

        async def transact():
            # Emulate a server retaining request callbacks until GC.
            await middleware(request, receive, send)

        if cancel:
            with pytest.raises(asyncio.CancelledError):
                await transact()
            return
        await transact()
        return dict(output[0]["headers"]), b"".join(m["body"] for m in output[1:])

    async def run():
        for _ in range(5):
            await check([payload[:2048], payload[2048:]], cancel=True)
            headers, body = await check([b"ok"])
            assert b"content-encoding" not in headers and body == b"ok"
            headers, body = await check([encoded], headers=[(b"content-encoding", b"gzip")])
            assert headers[b"content-encoding"] == b"gzip" and body == encoded
        headers, body = await check([payload], accepts=False)
        assert b"content-encoding" not in headers and body == payload
        for parts in ([payload], [payload[:512], payload[512:]]):
            headers, raw = await check(
                parts, headers=[(b"content-length", str(len(payload)).encode())]
            )
            assert headers[b"content-encoding"] == b"gzip"
            assert gzip.decompress(raw) == payload
            if len(parts) == 1:
                assert int(headers[b"content-length"]) == len(raw)
            else:
                assert b"content-length" not in headers

    gc.collect()
    with patch.object(sys, "unraisablehook", lambda info: problems.append(str(info.exc_value))):
        asyncio.run(run())
        gc.collect()
    assert problems == [], problems


def test_browser_rejects_stale_middleware(monkeypatch):
    from scripts import e2e_api

    real_version = e2e_api.version
    monkeypatch.setattr(
        e2e_api, "version", lambda p: "0.35.1" if p == "starlette" else real_version(p)
    )
    with pytest.raises(SystemExit, match="starlette 0.35.1"):
        e2e_api.check_runtime()
