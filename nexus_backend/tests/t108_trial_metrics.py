"""Local P02 diagnostic only. No URLs, request contents or SQL text are recorded."""

import json
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from app.accounting.database import Database, PostgresConnection


def meter(app, path):
    context = ContextVar("trial", default=None)

    def instrument(owner, name, field):
        original = getattr(owner, name)

        @wraps(original)
        def wrap(*args, **kwargs):
            m = context.get()
            if m is None:
                return original(*args, **kwargs)
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                m[field] += (perf_counter() - start) * 1000
                if field == "sql":
                    m["queries"] += 1

        setattr(owner, name, wrap)

    instrument(Database, "connect", "connect")
    instrument(PostgresConnection, "execute", "sql")
    instrument(PostgresConnection, "executemany", "sql")

    phases = ("normal", "backup", "month", "large", "tasks", "revoked")

    async def tracked(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        row = dict(connect=0.0, sql=0.0, queries=0, status=0)
        stage = path.parent / "trial-phase"
        phase = stage.read_text("ascii") if stage.is_file() else ""
        row["phase"] = phase if phase in phases else "setup"
        token = context.set(row)
        start = perf_counter()

        async def reply(message):
            if message["type"] == "http.response.start":
                row["status"] = message["status"]
            await send(message)

        try:
            await app(scope, receive, reply)
        finally:
            row["ms"] = (perf_counter() - start) * 1000
            row["route"] = scope["method"] + " " + getattr(scope.get("route"), "path", "other")
            context.reset(token)
            with path.open("a", encoding="utf8") as out:
                print(json.dumps(row), file=out)

    return tracked
