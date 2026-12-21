"""Only for playwright.kernel.config.ts. No HTTP test-control endpoints."""

import asyncio
from contextlib import asynccontextmanager, closing
import os
from pathlib import Path
import sqlite3

path = Path(os.environ["ACCOUNTING_DB_PATH"]).resolve()
if (
    os.getenv("ACCOUNTING_ENV") != "local"
    or os.getenv("ACCOUNTING_AUTH_MODE") != "local"
    or path.parent != (Path.cwd() / ".codex" / "e2e").resolve()
    or not path.match("accounting-*.db")
):
    raise RuntimeError("requires fresh local e2e database")

from app.main import app
from app.agent_runtime.worker import KernelWorker
from app.agent_runtime.store import Runtime

original = app.router.lifespan_context


def allowed(worker=False):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return {
            row[0]
            for row in db.execute("SELECT id,name FROM books WHERE name LIKE 'K4-%'")
            if not worker or not row[1].startswith("K4-hold-")
        }


@asynccontextmanager
async def lifespan(application):
    async with original(application):
        runtime = application.state.kernel
        runtime.enabled = allowed
        runtime.goals = lambda: {"delivery_blocker", "settlement", "tplus_receipt", "tplus_report"}
        os.environ["ACCOUNTING_KERNEL_HANDOFF"] = "1"
        os.environ["ACCOUNTING_KERNEL_INSPECTIONS"] = "1"
        worker = KernelWorker(
            Runtime(runtime.db, enabled=lambda: allowed(worker=True), goals=runtime.goals)
        )
        stop = asyncio.Event()

        async def consume():
            while not stop.is_set():
                await asyncio.to_thread(worker.run_once)
                await asyncio.sleep(0.25)

        task = asyncio.create_task(consume())
        try:
            yield
        finally:
            stop.set()
            await task


app.router.lifespan_context = lifespan
