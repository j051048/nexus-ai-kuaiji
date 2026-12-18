"""Only used by the isolated investigation Playwright project."""

import os
import sys
import time
from pathlib import Path

if os.getenv("E2E_LOCAL_ISOLATION") != "1" or not os.environ["ACCOUNTING_DB_PATH"].startswith(
    ".codex/e2e/"
):
    raise RuntimeError("Local E2E only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nexus_backend"))
from app.main import app  # noqa: E402,F401
from app.agent.service import AgentOrchestratorService  # noqa: E402

_execute = AgentOrchestratorService._execute


def delayed(self, *args, **kwargs):
    # Reserve the real run first. Keep all normal authorization, lease and result checks.
    time.sleep(5)
    return _execute(self, *args, **kwargs)


AgentOrchestratorService._execute = delayed
