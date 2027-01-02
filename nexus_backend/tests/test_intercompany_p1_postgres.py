"""Same two legal entities under the restricted application role as on SQLite."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, CompanyCreate, FirmCreate, FirmMemberGrant
from app.accounting.service import AccountingService
from app.reports.consolidation import ConsolidationService
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_intercompany_p1 import exercise_pair
import test_posting_service


def test_pg_consolidation_pair_and_preview(pg, monkeypatch, tmp_path):
    db, _ = pg
    directory = DirectoryService(db)

    def identity():
        uid = uuid4().hex
        person = SimpleNamespace(
            user_id=uid, display_name="合成复核人", email=uid + "@example.test"
        )
        directory.register_identity(person)
        return person

    uid = identity().user_id
    firm = directory.create_firm(uid, FirmCreate(name="合成核对" + uid[:8]))
    actor = Actor(uid, firm["id"])
    reviewer = identity()
    directory.grant_firm_member(actor, FirmMemberGrant(email=reviewer.email, role="admin"))
    # Use a unique existing independent administrator for this fixture only.
    monkeypatch.setattr(
        test_posting_service, "admin", lambda _: Actor(reviewer.user_id, firm["id"])
    )

    def pair(label):
        company = directory.create_company(actor, CompanyCreate(name=label + uid[:8]))
        book = AccountingService(db).create_book(
            actor, BookCreate(name=label + "账套", period="2026-10", company_id=company["id"])
        )
        return company, book

    a, first = pair("合成集团总部")
    b, second = pair("合成出租车")
    case = SimpleNamespace(
        db=db, manager=actor, directory=directory, company=a, book=first, other=b, other_book=second
    )
    from test_intercompany_p1 import exercise_allocation

    exercise_allocation(case, Actor(reviewer.user_id, firm["id"]), tmp_path)
    exercise_pair(case)
    service = ConsolidationService(db)
    assert (
        service.allocation_preview(actor, "2026-10", a["id"], 101, [(a["id"], 1), (b["id"], 2)])[
            "tail_cents"
        ]
        == 1
    )
    outside = identity().user_id
    other_firm = directory.create_firm(outside, FirmCreate(name="外部" + outside[:8]))
    with pytest.raises(AccountingError):
        service.allocation_preview(
            Actor(outside, other_firm["id"]), "2026-10", a["id"], 101, [(b["id"], 1)]
        )

    from test_industry_period import exercise_posted

    company, book = pair("跨月核对")
    exercise_posted(
        SimpleNamespace(db=db, manager=actor, directory=directory, company=company, book=book),
        tmp_path / "posted",
    )
