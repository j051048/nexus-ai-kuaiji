"""Additional fictional, separately granted accounts for the isolated desk suite."""

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

if os.getenv("FSC_DESK_E2E") != "1" or not os.environ["ACCOUNTING_DB_PATH"].startswith(
    ".codex/e2e/"
):
    raise RuntimeError("Disposable local browser environment required")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nexus_backend"))

from app.main import app, PERSONAS  # noqa: E402
from app.accounting.duty_roles import DutyRoleService  # noqa: E402
from app.accounting.seed import LOCAL_ACTOR  # noqa: E402
from app.accounting.models import BookMemberGrant, FirmMemberGrant  # noqa: E402

original = app.router.lifespan_context


@asynccontextmanager
async def with_desks(application):
    async with original(application) as state:
        ledger = app.state.service
        directory = app.state.directory
        assert not ledger.db.is_postgres
        with ledger.db.transaction(actor=LOCAL_ACTOR) as conn:
            book = conn.execute(
                "SELECT id FROM books WHERE name=? AND period='2026-10'",
                ("宁波澄光精密科技有限公司",),
            ).fetchone()["id"]
        for name, label, duty in (
            ("cash", "资金经办", "funds_operator"),
            ("tax", "税务经办", "tax_operator"),
            ("author", "核算经办", "accounting_operator"),
            ("registrar", "核算登记", "accounting_operator"),
            ("archive", "档案主管", "archive_manager"),
            ("reserve", "替补专员", None),
        ):
            uid = f"desk-{name}"
            email = f"{uid}@demo.example.invalid"
            directory.register_identity(
                SimpleNamespace(user_id=uid, email=email, display_name=label)
            )
            directory.grant_firm_member(
                LOCAL_ACTOR,
                FirmMemberGrant(
                    email=email, role="reviewer" if name in {"archive", "reserve"} else "operator"
                ),
            )
            directory.grant_book_member(
                LOCAL_ACTOR,
                book,
                uid,
                BookMemberGrant(role="editor" if name == "registrar" else "viewer"),
            )
            if duty:
                DutyRoleService(ledger.db).grant(
                    LOCAL_ACTOR, book, uid, role=duty, reason="独立岗位浏览器验收"
                )
            PERSONAS[uid] = {"user_id": uid, "label": label, "id": uid, "name": label}
        yield state


app.router.lifespan_context = with_desks
