"""Exercise original-sheet registration and consolidation with application roles only."""

from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate
from app.accounting.service import AccountingService, Actor
from app.fsc.imports import FscImportService
from app.reports.consolidation import ConsolidationService
from test_fsc04_imports_postgres import ADMIN_URL, pg, pytestmark  # noqa: F401


def test_industry_app_role_scope_and_idempotence(pg):
    db, psycopg = pg
    suffix = uuid4().hex
    actors = [Actor(user_id=f"sheet-{n}-{suffix}", firm_id=f"org-{n}-{suffix}") for n in range(2)]
    with psycopg.connect(ADMIN_URL) as conn:
        for actor in actors:
            conn.execute(
                "INSERT INTO accounting.users(id,name,email) VALUES(%s,%s,%s)",
                (actor.user_id, "合成核算", actor.user_id + "@example.test"),
            )
            conn.execute(
                "INSERT INTO accounting.firms(id,name,created_by) VALUES(%s,%s,%s)",
                (actor.firm_id, "合成共享中心", actor.user_id),
            )
            conn.execute(
                "INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES(%s,%s,'owner')",
                (actor.firm_id, actor.user_id),
            )
    manager, other = actors
    accounts = AccountingService(db)
    books = [
        accounts.create_book(a, BookCreate(name=f"合成公司{n}", period="2026-10"))
        for n, a in enumerate([manager, manager, other])
    ]
    service = FscImportService(db)
    source = "日期,项目编号,金额\n2026-10-03,ADV-9,120.06\n2026-10-05,ADV-9,-20.01\n合计,,100.05"

    def run(book, actor=manager, token="", text=source):
        return service.original_sheet(
            actor, book["id"], "media", "project.csv", "text/csv", text.encode(), token
        )

    with pytest.raises(AccountingError, match="差额"):
        run(books[0], text=source.replace("100.05", "100.04"))
    with pytest.raises(AccountingError):
        run(books[0], actor=other)
    token = run(books[0])["fingerprint"]
    with pytest.raises(AccountingError):
        run(books[1], token=token)
    assert service.list(manager, books[0]["id"])["items"] == []
    draft = run(books[0], token=token)["registration"]
    assert draft["status"] == "draft" and draft["total_cents"] == 10005
    assert run(books[0], token=token)["registration"]["replayed"]
    restored = service.registered_sheet(manager, books[0]["id"], "media")
    assert restored["groups"][0]["lines"] == [2, 3]
    assert restored["groups"][0]["total_cents"] == restored["total_cents"] == 10005
    with pytest.raises(AccountingError):
        service.registered_sheet(other, books[0]["id"], "media")
    with pytest.raises(AccountingError):
        service.confirm(manager, draft["id"], 1)
    assert service.row_receipt(manager, draft["id"], 2)["row"]["raw"]["source_line"] == 3
    with pytest.raises(AccountingError):
        service.row_receipt(other, draft["id"], 2)
    first, second, outside = [b["company_id"] for b in books]
    reports = ConsolidationService(db)
    reports.save_party(manager, first, "IC" + suffix, "合成关联方", second)
    result = reports.worksheet(manager, "2026-10", [first, second, outside])
    assert result["scope_summary"]["accessible_companies"] == 2
    assert result["scope_summary"]["denied_companies"] == 1
    assert not result["balances"]
